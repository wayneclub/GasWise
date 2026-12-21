import asyncio
import contextlib
import logging
import secrets
from contextlib import AsyncExitStack, asynccontextmanager
from contextvars import copy_context

import httpx

from gaswise.app.capabilities import register_capabilities
from gaswise.app.runtime import ProviderOverrides, Services
from gaswise.app.settings import Settings
from gaswise.infrastructure.provider_runtime.budget import RequestBudget
from gaswise.infrastructure.provider_runtime.egress import PooledGasBuddySession, PooledHTTPClient
from gaswise.infrastructure.workload import background
from gaswise.modules.acquisition.public.types import AcquisitionPorts
from gaswise.modules.alerts.application.alerts import SmartAlerts
from gaswise.modules.pricing.adapters.latest import LatestQuotes
from gaswise.modules.vehicles.application.popular_cache import warm_popular_vehicle_records
from gaswise.providers.gasbuddy.feed import GasBuddyFeedProvider
from gaswise.providers.gasbuddy.http_session import GasBuddyHTTPSession
from gaswise.providers.gasbuddy.web import GasBuddyWebProvider
from gaswise.providers.geocoding import LocationProvider
from gaswise.providers.google.maps_web import MapsWebProvider
from gaswise.providers.google.places import GoogleProvider
from gaswise.providers.google.routes import MapsWebRouteProvider
from gaswise.providers.http.curl_client import CurlHTTPClient
from gaswise.providers.http.parts import PartsHTTP
from gaswise.providers.http.public import PublicHTTP
from gaswise.providers.notifications.telegram import TelegramSender
from gaswise.providers.notifications.webpush import PushSubscriptionCipher, WebPushSender
from gaswise.providers.parts.fitment import PartsProvider
from gaswise.providers.pricing.aaa import AAAProvider
from gaswise.providers.pricing.aaa_http import AAAHTTP
from gaswise.providers.pricing.demo import DemoComparisonSource, DemoProvider
from gaswise.providers.pricing.feed import HTTPPriceSource
from gaswise.providers.pricing.registry import SourceRegistry
from gaswise.providers.quality.top_tier import TopTierProvider
from gaswise.providers.storage.postgres import PostgresPricingCache
from gaswise.providers.vehicles.catalog import VehicleProvider
from gaswise.providers.vehicles.hertz import HertzProvider
from gaswise.providers.vehicles.plate import AutoZonePlateProvider, PlateProvider
from gaswise.providers.vehicles.specifications import SpecificationProvider
from gaswise.providers.vehicles.vin import VinProvider
from gaswise.providers.waze.provider import WazeProvider
from gaswise.services.pricing.base_collection import BaseCollection
from gaswise.services.pricing.collection_notifications import CollectionNotifications
from gaswise.services.pricing.demand_refresh import DemandQueryRefresh
from gaswise.services.pricing.inventory_patrol import InventoryPatrol
from gaswise.services.pricing.search import SearchService
from gaswise.services.pricing.shared_cache import SharedPricingCache
from gaswise.services.pricing.smart import SmartService


def run_in_background(stack: AsyncExitStack, coroutine):
    """Start a long-running task that is cancelled and awaited when the stack closes."""
    context = copy_context()
    context.run(background.set, True)
    task = asyncio.create_task(coroutine, context=context)

    async def stop():
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    stack.push_async_callback(stop)
    return task


def plate_lookup(settings: Settings, client):
    if not settings.plate_lookup_enabled:
        return None
    if settings.plate_lookup_source == "autozone":
        return AutoZonePlateProvider(client)
    return PlateProvider(client, settings.vehicle_databases_api_key.get_secret_value())


def gasbuddy_worker(settings: Settings):
    if settings.gasbuddy_web_transport == "http":
        proxy = str(settings.gasbuddy_http_proxy) if settings.gasbuddy_http_proxy else None
        factory = None
        if settings.gasbuddy_http_client != "httpx":
            def factory():
                return CurlHTTPClient(
                    allowed_hosts={"www.gasbuddy.com"},
                    preserve_cookies=True,
                    profile="chrome" if settings.gasbuddy_http_client == "curl_chrome" else None,
                    proxy=proxy,
                )
        return GasBuddyHTTPSession(session_seconds=settings.gasbuddy_session_seconds, client_factory=factory, proxy=proxy)
    # Browser transports are optional. The default HTTP service never imports Playwright.
    from gaswise.providers.gasbuddy.anonymous_session import GasBuddyAnonymousSession
    from gaswise.providers.gasbuddy.browser_worker import GasBuddyBrowserWorker

    session = settings.gasbuddy_web_transport == "session_http"
    worker_class = GasBuddyAnonymousSession if session else GasBuddyBrowserWorker
    worker_args = {"session_seconds": settings.gasbuddy_session_seconds} if session else {}
    return worker_class(
        settings.gasbuddy_browser_channel,
        settings.gasbuddy_browser_timeout_seconds,
        settings.gasbuddy_browser_headless,
        **worker_args,
    )


async def egress_pool(settings: Settings, stack: AsyncExitStack):
    """Route GasBuddy, Maps and Waze through one shared, health-checked proxy pool."""
    quarantine = {}
    proxies, health = settings.pricing_egress_proxies, settings.pricing_egress_health_file
    worker = PooledGasBuddySession(proxies, worker_factory=GasBuddyHTTPSession,
                                   client_factory=CurlHTTPClient, session_seconds=settings.gasbuddy_session_seconds,
                                   health_file=health, quarantine=quarantine)
    maps_client = PooledHTTPClient(proxies, health_file=health, quarantine=quarantine)
    waze_client = PooledHTTPClient(proxies, health_file=health, quarantine=quarantine)
    stack.push_async_callback(maps_client.aclose)
    stack.push_async_callback(waze_client.aclose)
    stack.push_async_callback(worker.close)  # The probe must stop before its sessions close.

    async def probe_forever():
        await asyncio.sleep(2)
        while True:
            try:
                await worker.probe_all()
            except asyncio.CancelledError:
                break
            except Exception:
                pass
            await asyncio.sleep(180)

    run_in_background(stack, probe_forever())
    return worker, maps_client, waze_client


def source_registry(settings: Settings, client, selected, maps_web, waze, web):
    registry = SourceRegistry()
    if settings.mode == "demo":
        registry.register("synthetic", selected)
        registry.register("gasbuddy_demo", DemoComparisonSource())
        return registry
    if settings.maps_web_session_file:
        registry.register("google_maps_web", maps_web)
    if waze is not None:
        registry.register("waze", waze, 50)
    if settings.mode == "google":
        registry.register("google_places", selected)
    if settings.gasbuddy_web_enabled and settings.mode == "google":
        registry.register("gasbuddy_web", web, 45)
    elif settings.gasbuddy_web_enabled:
        registry.disabled(
            "gasbuddy_web",
            "raw quotes available at /v1/sources/gasbuddy/prices; station locator required for normalized coordinates",
        )
    if settings.gasbuddy_feed_url:
        registry.register(
            "gasbuddy",
            GasBuddyFeedProvider(client, str(settings.gasbuddy_feed_url), settings.gasbuddy_feed_token.get_secret_value()),
        )
    for config in settings.price_sources:
        if not config.enabled:
            registry.disabled(config.source_id)
            continue
        registry.register(
            config.source_id,
            HTTPPriceSource(client, config.source_id, str(config.url), config.token.get_secret_value(), config.timeout_seconds),
            config.timeout_seconds,
        )
    return registry


async def configure_budget(settings: Settings, store):
    budget = RequestBudget(store, {
        "gasbuddy": settings.gasbuddy_requests_per_minute,
        "maps": settings.maps_requests_per_minute,
        "waze": settings.waze_requests_per_minute,
    }, background_daily_limit=settings.hot_pricing_refresh_daily_requests)
    await store.configure_background_pacing("gasbuddy", settings.gasbuddy_background_pacing_enabled)
    if not settings.pricing_daily_ramp_enabled:
        await store.disable_daily_ramp(list(budget.limits))
        return budget
    for source in budget.limits:
        initial = settings.hot_pricing_refresh_daily_requests
        if source == "gasbuddy" and settings.gasbuddy_background_daily_requests is not None:
            initial = settings.gasbuddy_background_daily_requests
        await store.configure_daily_ramp([source], initial, settings.pricing_daily_ramp_floor, settings.pricing_daily_ramp_max)
    return budget


def base_collection(settings: Settings, ports: AcquisitionPorts, budget):
    """Background acquisition that keeps the shared cache warm. Requires shared PostgreSQL."""
    if ports is None or settings.mode == "demo":
        raise ValueError("Fixed base collection requires shared PostgreSQL and live mode")
    return BaseCollection(
        ports, settings.base_collection_bases, interval=settings.base_collection_interval_seconds,
        limits=budget.limits, daily_limit=settings.hot_pricing_refresh_daily_requests,
        egress_lanes=len(settings.pricing_egress_proxies) or 1,
        coverage_strategy=settings.base_collection_coverage_strategy,
        base_radius=settings.base_collection_radius_meters,
        max_radius=settings.base_collection_max_radius_meters,
        cycle_request_budget=settings.base_collection_cycle_request_budget,
        gasbuddy_max_pages=settings.base_collection_gasbuddy_max_pages)


@asynccontextmanager
async def build_services(settings: Settings, overrides: ProviderOverrides):
    """Composition root: own transports, adapters and application services."""
    provider = overrides.provider
    async with AsyncExitStack() as stack:
        client = await stack.enter_async_context(
            httpx.AsyncClient(timeout=httpx.Timeout(15), limits=httpx.Limits(max_connections=30))
        )
        top_tier = TopTierProvider(client, settings.top_tier_cache_file, settings.top_tier_refresh_hours)
        if settings.top_tier_refresh_enabled:
            run_in_background(stack, top_tier.run())

        # Vehicles and parts.
        public_specs = PublicHTTP() if settings.vehicle_specifications_transport == "curl" else None
        vehicles = overrides.vehicles or VehicleProvider(
            client,
            SpecificationProvider(client, public_specs) if settings.vehicle_specifications_enabled else None,
        )
        vin = overrides.vin or VinProvider(client)
        hertz = HertzProvider(client, public_specs)
        parts = PartsProvider(
            client,
            PartsHTTP() if settings.parts_http_transport == "curl" else None,
            retailers_enabled=settings.parts_sources_enabled,
        )
        plate = overrides.plate or plate_lookup(settings, client)

        # Price sources.
        google_key = settings.google_api_key.get_secret_value()
        google_prices = GoogleProvider(client, google_key) if google_key else None
        selected = provider or (
            DemoProvider() if settings.mode == "demo"
            else GoogleProvider(client, google_key) if settings.mode == "google"
            else None
        )
        if settings.pricing_egress_proxies:
            price_worker, maps_client, waze_client = await egress_pool(settings, stack)
        else:
            maps_client = await stack.enter_async_context(httpx.AsyncClient(timeout=httpx.Timeout(15)))
            price_worker = gasbuddy_worker(settings)
            waze_client = client
            stack.push_async_callback(price_worker.close)
        web = GasBuddyWebProvider(
            client,
            locator=selected if settings.mode == "google" else None,
            snapshot_loader=price_worker.snapshot,
            transport=settings.gasbuddy_web_transport,
        )
        aaa = AAAProvider(AAAHTTP())
        maps_web = MapsWebProvider(maps_client, settings.maps_web_session_file)
        waze = (
            WazeProvider(waze_client, settings.waze_session_file, settings.waze_login_file, settings.waze_auto_login)
            if settings.waze_enabled
            else None
        )
        registry = source_registry(settings, client, selected, maps_web, waze, web)
        price_provider = registry.provider()
        if provider is None and settings.mode != "prices_only":
            selected = registry.provider(selected)

        # Routing and ranking.
        website_router = MapsWebRouteProvider(maps_client, maps_web) if settings.maps_web_routes_enabled else None
        live_router = website_router or (
            selected if settings.mode == "google" and settings.google_routes_enabled else None
        )
        if settings.mode == "demo":
            service = SearchService(selected, settings.mode, vehicles=vehicles, top_tier=top_tier)
        elif live_router:
            service = SearchService(registry.provider(live_router), settings.mode, vehicles=vehicles, top_tier=top_tier)
        else:
            service = None

        # Shared PostgreSQL state: cross-user cache, request budgets and alerts.
        store = shared_cache = alerts = budget = None
        if settings.database_url.get_secret_value():
            store = await PostgresPricingCache.connect(settings.database_url.get_secret_value())
            stack.push_async_callback(store.close)
            signing_keys = await store.security.snapshot_keys(settings.snapshot_key_version)
            await store.seed_station_inventory()
            if isinstance(vehicles, VehicleProvider):
                vehicles.persistent_cache = store.vehicles
                run_in_background(stack, warm_popular_vehicle_records(vehicles))
            shared_cache = SharedPricingCache(
                store, settings.pricing_cache_fresh_seconds,
                quote_reader=LatestQuotes(store.pool) if settings.quotes_read_model or settings.quotes_shadow else None,
                shadow=settings.quotes_shadow and not settings.quotes_read_model,
            )
            stack.push_async_callback(shared_cache.close)
            budget = await configure_budget(settings, store)
            for budgeted in (price_worker, maps_web, website_router, waze):
                if budgeted is not None:
                    budgeted.request_budget = budget
            run_in_background(stack, shared_cache.maintain())
            if settings.smart_alerts_enabled:
                alerts = SmartAlerts(
                    store.alerts,
                    PushSubscriptionCipher(settings.push_subscription_key.get_secret_value()),
                    WebPushSender(settings.push_vapid_private_key.get_secret_value(), settings.push_vapid_subject),
                    settings.push_vapid_public_key.get_secret_value(),
                )
                run_in_background(stack, alerts.run())

        else:
            logging.getLogger(__name__).warning("Using a process-local snapshot key without PostgreSQL")
            signing_keys = secrets.token_bytes(32)

        caps = register_capabilities(
            shared_cache=shared_cache, vehicles=vehicles, aaa=aaa, parts=parts,
            gasbuddy=web if settings.gasbuddy_web_enabled else None,
            google=google_prices,
            waze=waze,
            maps_web=maps_web if settings.maps_web_session_file and settings.mode != "demo" else None,
            router=live_router,
        )
        smart = SmartService(
            signing_keys,
            settings.mode,
            gasbuddy=caps.gasbuddy, google=caps.google, waze=caps.waze,
            maps_web=caps.maps_web, router=caps.router, vehicles=caps.vehicles,
            aaa=caps.aaa, gate=caps.gate, top_tier=top_tier,
            demo=provider or DemoProvider() if settings.mode == "demo" else None,
            road_geometry=(
                google_prices.road_geometry
                if settings.route_corridor_enabled and settings.google_routes_enabled
                and google_prices is not None and settings.mode != "demo" else None
            ),
        )
        stack.push_async_callback(smart.close)

        # Workers share the runtime and adapters, without owning a search workflow.
        ports = AcquisitionPorts(shared_cache, caps.gate, caps.gasbuddy, caps.maps_web, caps.waze) if shared_cache else None
        bases = demand = None
        if settings.base_collection_enabled:
            bases = base_collection(settings, ports, budget)
            await bases.initialize()
            run_in_background(stack, bases.run())
            if caps.maps_web is not None:
                run_in_background(stack, InventoryPatrol(ports, settings.hot_pricing_refresh_daily_requests).run())
        if settings.collection_telegram_enabled:
            sender = TelegramSender(settings.collection_telegram_bot_token, settings.collection_telegram_chat_id,
                                    settings.collection_telegram_thread_id)
            run_in_background(stack, CollectionNotifications(store, sender).run())
        if settings.hot_pricing_refresh_enabled:
            if shared_cache is None or settings.mode == "demo":
                raise ValueError("Hot pricing refresh requires shared PostgreSQL cache and live mode")
            demand = DemandQueryRefresh(
                ports,
                interval=max(settings.hot_pricing_refresh_interval_seconds, settings.pricing_cache_fresh_seconds),
                limits=budget.limits,
                daily_limit=settings.hot_pricing_refresh_daily_requests,
            )
            caps.gate.demand_refresh = demand
            run_in_background(stack, demand.run())
        yield Services(
            vehicles=caps.vehicles,
            vin=vin,
            hertz=hertz,
            parts=caps.parts,
            plate=plate,
            google_prices=google_prices,
            locations=LocationProvider(maps_web),
            aaa=caps.aaa,
            maps_web=maps_web,
            waze=waze,
            gasbuddy_web=web,
            source_registry=registry,
            price_provider=price_provider,
            service=service,
            smart=smart,
            top_tier=top_tier,
            alerts=alerts,
            base_collection=bases,
            demand_refresh=demand,
        )
