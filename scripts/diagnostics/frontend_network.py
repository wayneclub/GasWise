"""Cold-load/optional offline check against a local production build with a demo/fixture backend.

Run from backend/: uv run python ../scripts/diagnostics/frontend_network.py --url http://127.0.0.1:4173
For a synthetic API with confirmed opening hours, run from backend/ with a disposable
GASWISE_API_TOKEN shared by the local gateway and the following server:
uv run uvicorn --app-dir ../scripts/diagnostics frontend_network:open_demo_app --factory
Uses disposable Chrome state, synthetic location/preferences, and never logs tokens or response bodies.
"""
import argparse
import asyncio
import json
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit

from playwright.async_api import async_playwright


def open_demo_app():
    """The UI requires confirmed opening hours before it recommends a station."""
    from gaswise.app.settings import Settings
    from gaswise.main import create_app
    from gaswise.providers.pricing.demo import DemoProvider

    class OpenDemo(DemoProvider):
        async def stations(self, query):
            return [row.model_copy(update={"open_now": True}) for row in await super().stations(query)]

    settings = Settings(_env_file=None, mode="demo", database_url="", top_tier_refresh_enabled=False,
                        parts_sources_enabled=False, vehicle_specifications_enabled=False)
    return create_app(settings=settings, provider=OpenDemo())


def hidden_chunks(requests):
    # Vite names directory entry chunks after the slice, not its React component.
    return [r["path"] for r in requests if Path(r["path"]).name.lower().startswith(("my-", "mypage-", "parts-"))]


async def run(args):
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel="chrome", headless=True)
        try:
            context = await browser.new_context(
                geolocation={"latitude": 34.0522, "longitude": -118.2437}, permissions=["geolocation"],
                service_workers="allow" if args.offline else "block",
            )
            await context.add_init_script("localStorage.setItem('gaswise.prefs.v1',JSON.stringify({onboarded:true,fuelType:'premium',mpg:'22',locale:'en'}))")
            page = await context.new_page()
            session = await context.new_cdp_session(page)
            await session.send("Network.enable")
            await session.send("Network.emulateNetworkConditions", {
                "offline": False, "latency": 400, "downloadThroughput": 750000 / 8, "uploadThroughput": 250000 / 8,
            })
            requests, sizes = [], {}
            session.on("Network.requestWillBeSent", lambda event: requests.append({
                "id": event["requestId"], "path": urlsplit(event["request"]["url"]).path,
                "method": event["request"]["method"], "uploadBytes": len(event["request"].get("postData", "").encode()),
            }))
            session.on("Network.loadingFinished", lambda event: sizes.update({event["requestId"]: event["encodedDataLength"]}))
            started = monotonic()
            await page.goto(args.url, wait_until="domcontentloaded", timeout=60000)
            await page.locator("#hero-pick").wait_for(timeout=60000)
            ready = round(monotonic() - started, 2)
            hero_bytes = sum(sizes.values())
            await page.wait_for_timeout(1000)
            report = {"readySeconds": ready, "bytesAtReady": sum(sizes.values()), "requests": [
                {**request, "bytes": sizes.get(request["id"], 0)} for request in requests
            ]}
            # Preserve the historical one-second settle window for baseline comparisons.
            report["bytesAtHero"] = hero_bytes
            report["hiddenChunks"] = hidden_chunks(requests)
            if args.repeat:
                requests.clear()
                sizes.clear()
                started = monotonic()
                await page.reload(wait_until="domcontentloaded", timeout=60000)
                await page.locator("#hero-pick").wait_for(timeout=60000)
                report["repeatReadySeconds"] = round(monotonic() - started, 2)
                await page.wait_for_timeout(1000)
                report["repeatEncodedBytes"] = sum(sizes.values())
                report["hiddenChunks"].extend(hidden_chunks(requests))
            if args.offline:
                await page.wait_for_function("navigator.serviceWorker.controller !== null", timeout=15000)
                await page.wait_for_function("""async () => {
                    const cache = await caches.open('gaswise-shell-v1');
                    const keys = (await cache.keys()).map(request => request.url);
                    return keys.includes(location.origin + '/') && performance.getEntriesByType('resource')
                      .filter(entry => entry.name.includes('/assets/')).every(entry => keys.includes(entry.name));
                }""", timeout=30000)
                keys = await page.evaluate("(async()=>{const c=await caches.open('gaswise-shell-v1');return(await c.keys()).map(r=>r.url)})()")
                assert not any("/api/" in key for key in keys), "API data must never enter shell caches"
                await context.set_offline(True)
                # This probe owns a separate CDP throttling session; update it too.
                await session.send("Network.emulateNetworkConditions", {
                    "offline": True, "latency": 0, "downloadThroughput": 0, "uploadThroughput": 0,
                })
                assert await page.evaluate("navigator.onLine") is False
                started = monotonic()
                await page.reload(wait_until="domcontentloaded", timeout=15000)
                await page.locator("#hero-pick").wait_for(timeout=10000)
                await page.get_by_text("Offline: showing previously loaded data. Prices and traffic have not been updated.", exact=True).wait_for()
                report.update(offlineReloadSeconds=round(monotonic() - started, 2), cachedApiResponses=0)
            if args.output:
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(json.dumps(report, indent=2) + "\n")
            print(json.dumps({key: value for key, value in report.items() if key != "requests"}, indent=2))
            if args.max_ready_seconds:
                assert ready <= args.max_ready_seconds, f"cold load {ready}s exceeds budget {args.max_ready_seconds}s"
            assert not report["hiddenChunks"], "unvisited tabs should not download at startup"
        finally:
            await browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:4173")
    parser.add_argument("--repeat", action="store_true", help="measure a second online load before going offline")
    parser.add_argument("--offline", action="store_true", help="also verify a same-tab offline reload")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--max-ready-seconds", type=float)
    asyncio.run(run(parser.parse_args()))
