from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from gaswise.domain.pricing.collection_bases import BASES


class PriceSourceSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    url: HttpUrl
    token: SecretStr = SecretStr("")
    enabled: bool = True
    timeout_seconds: float = Field(default=15, ge=0.1, le=45)

    @model_validator(mode="after")
    def secure_endpoint(self):
        if self.url.scheme != "https":
            raise ValueError("Price source requires HTTPS")
        return self


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="GASWISE_",
        env_file=".env",
        extra="ignore",
        hide_input_in_errors=True,
    )
    environment: Literal["development", "test", "production"] = "development"
    snapshot_key_version: int | None = Field(default=None, ge=1, le=999999999)
    quotes_read_model: bool = False
    quotes_shadow: bool = False
    database_url: SecretStr = SecretStr("")
    collection_telegram_enabled: bool = False
    collection_telegram_bot_token: SecretStr = SecretStr("")
    collection_telegram_chat_id: SecretStr = SecretStr("")
    collection_telegram_thread_id: int | None = Field(default=None, ge=1)
    smart_alerts_enabled: bool = False
    push_vapid_public_key: SecretStr = SecretStr("")
    push_vapid_private_key: SecretStr = SecretStr("")
    push_vapid_subject: str = "mailto:admin@example.com"
    push_subscription_key: SecretStr = SecretStr("")
    base_collection_enabled: bool = False
    base_collection_preset: Literal["custom", "socal"] = "custom"
    base_collection_bases: list[str] = Field(default_factory=lambda: ["la", "irvine", "sd"], min_length=1, max_length=200)
    base_collection_interval_seconds: int = Field(default=86400, ge=86400, le=604800)
    base_collection_coverage_strategy: Literal["legacy", "isolated_radius_v1"] = "isolated_radius_v1"
    base_collection_radius_meters: int = Field(default=10000, ge=1000, le=50000)
    base_collection_max_radius_meters: int = Field(default=20000, ge=1000, le=50000)
    base_collection_cycle_request_budget: int = Field(default=2300, ge=1, le=10000)
    base_collection_gasbuddy_max_pages: int = Field(default=8, ge=1, le=10)
    gasbuddy_background_daily_requests: int | None = Field(default=None, ge=1, le=1000)
    gasbuddy_background_pacing_enabled: bool = True
    pricing_daily_ramp_enabled: bool = False
    pricing_daily_ramp_floor: int = Field(default=40, ge=1, le=1000)
    pricing_daily_ramp_max: int = Field(default=800, ge=1, le=1000)
    hot_pricing_refresh_enabled: bool = False
    hot_pricing_refresh_daily_requests: int = Field(default=100, ge=1, le=1000)
    # Legacy environment compatibility; durable demand registrations have no process-local cap.
    hot_pricing_refresh_max_queries: int = Field(default=20, ge=1, le=100)
    hot_pricing_refresh_interval_seconds: int = Field(default=900, ge=900, le=3600)
    pricing_cache_fresh_seconds: int = Field(default=900, ge=60, le=3600)
    gasbuddy_requests_per_minute: int = Field(default=12, ge=1, le=120)
    maps_requests_per_minute: int = Field(default=60, ge=1, le=300)
    waze_requests_per_minute: int = Field(default=20, ge=1, le=120)
    price_sources: list[PriceSourceSettings] = Field(default_factory=list, max_length=20)
    mode: Literal["demo", "google", "prices_only"] = "demo"
    google_routes_enabled: bool = False
    route_corridor_enabled: bool = False
    maps_web_routes_enabled: bool = False
    google_api_key: SecretStr = SecretStr("")
    maps_web_session_file: Path | None = None
    waze_enabled: bool = False
    waze_auto_login: bool = True
    waze_session_file: Path = Path.home() / ".config/gaswise/waze-http-session.json"
    waze_login_file: Path = Path.home() / ".config/gaswise/waze-http-login.bin"
    gasbuddy_web_enabled: bool = False
    # TOP TIER licensed-brand list: scheduled refresh, never per search; a bundled snapshot is the fallback.
    top_tier_refresh_enabled: bool = True
    top_tier_refresh_hours: int = Field(default=168, ge=24, le=2160)
    top_tier_cache_file: Path | None = Path.home() / ".cache/gaswise/top-tier-brands.json"
    gasbuddy_web_transport: Literal["http", "browser", "session_http"] = "http"
    gasbuddy_http_client: Literal["httpx", "curl", "curl_chrome"] = "httpx"
    gasbuddy_session_seconds: int = Field(default=600, ge=60, le=1800)
    # One fixed operator-owned US egress (GasBuddy serves US traffic only); never user supplied.
    gasbuddy_http_proxy: HttpUrl | None = None
    pricing_egress_health_file: Path | None = None
    pricing_egress_proxies: list[HttpUrl] = Field(default_factory=list, max_length=3)
    gasbuddy_browser_channel: Literal["chrome", "chromium"] = "chrome"
    gasbuddy_browser_headless: bool = True
    gasbuddy_browser_timeout_seconds: int = Field(default=35, ge=5, le=45)
    gasbuddy_feed_url: HttpUrl | None = None
    gasbuddy_feed_token: SecretStr = SecretStr("")
    api_token: SecretStr = SecretStr("")
    agent_connector_enabled: bool = False
    agent_connector_token: SecretStr = SecretStr("")
    agent_connector_allowed_sources: list[str] = Field(default_factory=list, max_length=20)
    plate_lookup_enabled: bool = False
    plate_lookup_source: Literal["vehicle_databases", "autozone"] = "vehicle_databases"
    vehicle_databases_api_key: SecretStr = SecretStr("")
    parts_sources_enabled: bool = True
    parts_http_transport: Literal["curl", "httpx"] = "curl"
    vehicle_specifications_enabled: bool = True
    vehicle_specifications_transport: Literal["curl", "httpx"] = "curl"
    cors_origins: list[str] = ["http://localhost:5173"]
    refresh_seconds: int = Field(default=300, ge=60, le=3600)
    max_concurrent_searches: int = Field(default=6, ge=1, le=20)

    @model_validator(mode="after")
    def expand_collection_preset(self):
        if (self.environment == "production" or self.snapshot_key_version is not None) and not self.database_url.get_secret_value().strip():
            raise ValueError("Production and snapshot key rotation require GASWISE_DATABASE_URL")
        if self.smart_alerts_enabled and not (
            self.database_url.get_secret_value()
            and self.push_vapid_public_key.get_secret_value()
            and self.push_vapid_private_key.get_secret_value()
            and self.push_subscription_key.get_secret_value()
            and (self.push_vapid_subject.startswith("mailto:") or self.push_vapid_subject.startswith("https://"))
        ):
            raise ValueError("Smart alerts require PostgreSQL, VAPID keys, subscription encryption key and subject")
        if self.pricing_daily_ramp_enabled and not (self.pricing_daily_ramp_floor <= self.hot_pricing_refresh_daily_requests <= self.pricing_daily_ramp_max):
            raise ValueError("Daily ramp requires floor <= initial allowance <= maximum")
        if self.pricing_daily_ramp_enabled and self.gasbuddy_background_daily_requests is not None and not (
                self.pricing_daily_ramp_floor <= self.gasbuddy_background_daily_requests <= self.pricing_daily_ramp_max):
            raise ValueError("GasBuddy daily allowance must be between ramp floor and maximum")
        if self.pricing_egress_proxies and len(set(map(str, self.pricing_egress_proxies))) != len(self.pricing_egress_proxies):
            raise ValueError("Pricing egress proxies must be distinct")
        if self.pricing_egress_proxies and not self.database_url.get_secret_value():
            raise ValueError("Pricing egress pool requires a shared database budget")
        if self.pricing_egress_proxies and self.gasbuddy_web_transport != "http":
            raise ValueError("Pricing egress pool requires HTTP transport")
        if self.collection_telegram_enabled and not (
                self.base_collection_enabled and self.database_url.get_secret_value()
                and self.collection_telegram_bot_token.get_secret_value() and self.collection_telegram_chat_id.get_secret_value()):
            raise ValueError("Collection Telegram requires fixed collection, shared DB and private bot target configuration")
        if self.base_collection_preset == "socal":
            self.base_collection_bases = list(BASES)
        if self.base_collection_max_radius_meters < self.base_collection_radius_meters:
            raise ValueError("Base collection maximum radius must not be smaller than its base radius")
        return self

    @field_validator("base_collection_bases")
    @classmethod
    def valid_collection_bases(cls, value):
        if len(set(value)) != len(value) or any(base not in BASES for base in value):
            raise ValueError("Fixed collection bases must be unique configured public base IDs")
        return value

    @field_validator("maps_web_session_file", "top_tier_cache_file", mode="before")
    @classmethod
    def empty_maps_session_is_anonymous(cls, value):
        return None if value == "" else value

    @model_validator(mode="after")
    def live_credentials(self):
        if self.database_url.get_secret_value() and self.gasbuddy_web_enabled and self.gasbuddy_web_transport != "http":
            raise ValueError("Shared pricing request budgets require the GasBuddy HTTP transport")
        if self.plate_lookup_enabled and (
            not self.api_token.get_secret_value()
            or (
                self.plate_lookup_source == "vehicle_databases"
                and not self.vehicle_databases_api_key.get_secret_value()
            )
        ):
            raise ValueError("Plate lookup requires API_TOKEN and a key when using Vehicle Databases")
        if self.maps_web_routes_enabled and (self.mode == "demo" or not self.api_token.get_secret_value()):
            raise ValueError("Maps website routing requires live mode and API_TOKEN")
        if self.google_api_key.get_secret_value() and not self.api_token.get_secret_value():
            raise ValueError("Google prices require API_TOKEN")
        if self.maps_web_session_file and not self.api_token.get_secret_value():
            raise ValueError("Google Maps session source requires API_TOKEN")
        if self.mode == "prices_only" and not (
            self.gasbuddy_web_enabled
            or self.waze_enabled
            or self.maps_web_session_file
            or any(s.enabled for s in self.price_sources)
        ):
            raise ValueError("prices_only mode requires GasBuddy website source enabled")
        ids = [source.source_id for source in self.price_sources]
        if len(ids) != len(set(ids)) or set(ids) & {
            "gasbuddy",
            "gasbuddy_web",
            "google_places",
            "google_maps_web",
            "synthetic",
            "gasbuddy_demo",
            "waze",
        }:
            raise ValueError("Price source IDs must be unique and not reserved")
        if any(s.enabled for s in self.price_sources) and not self.api_token.get_secret_value():
            raise ValueError("Live price sources require API_TOKEN")
        if self.waze_enabled and not self.api_token.get_secret_value():
            raise ValueError("Live Waze source requires API_TOKEN")
        if self.waze_enabled and self.mode == "demo":
            raise ValueError("Live Waze source cannot be mixed into demo mode")
        if self.mode == "demo" and any(s.enabled for s in self.price_sources):
            raise ValueError("Live price sources cannot be mixed into demo mode")
        if self.mode == "google" and (
            not self.google_api_key.get_secret_value() or not self.api_token.get_secret_value()
        ):
            raise ValueError("Google mode requires GOOGLE_API_KEY and API_TOKEN")
        if (self.gasbuddy_web_enabled or self.gasbuddy_feed_url) and not self.api_token.get_secret_value():
            raise ValueError("Live GasBuddy sources require API_TOKEN")
        if self.gasbuddy_feed_url and (
            self.gasbuddy_feed_url.scheme != "https" or not self.gasbuddy_feed_token.get_secret_value()
        ):
            raise ValueError("GasBuddy feed requires HTTPS and feed token")
        return self
