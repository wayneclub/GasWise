"""Bounded public product identification and manufacturer application evidence."""

import asyncio
import re

from gaswise.contracts.parts import PartsCrossCheck as PartsCrossCheck
from gaswise.contracts.parts import PartsEvidence as PartsEvidence
from gaswise.contracts.parts import PartsRequest as PartsRequest
from gaswise.contracts.parts import PartsResult as PartsResult
from gaswise.domain.ports import ProviderError
from gaswise.domain.validation.urls import amazon_url as amazon_url
from gaswise.modules.parts.adapters import mann as _mann
from gaswise.modules.parts.public import queries
from gaswise.providers.http.httpx_public import HTTPXPublicReader
from gaswise.providers.parts.autozone import AutoZoneParts
from gaswise.providers.parts.mann import MannRows, match_mann_rows
from gaswise.providers.parts.oreilly import OReillyParts
from gaswise.providers.parts.product import brand_key, identify_amazon
from gaswise.providers.parts.search import search_parts

ApplicationParser = _mann.ApplicationParser
assess_applications = queries.assess_applications
compact = queries.compact
decide_fitment = queries.decide_fitment
reconcile_supplied_identity = queries.reconcile_supplied_identity
retailer_cross_check = queries.retailer_cross_check


class PartsProvider:
    def __init__(self, client, public_http=None, retailers_enabled=False):
        self.client = client
        self.public_http = public_http
        self.retailers_enabled = retailers_enabled

    async def read(self, url, **kwargs):
        if self.public_http is not None:
            return await self.public_http.read(url, **kwargs)
        return await self.public_html(url, **kwargs)

    async def public_html(self, url, params=None, headers=None, json_body=None, max_bytes=4_000_000):
        return await HTTPXPublicReader(self.client).read(
            url,
            params=params,
            headers=headers,
            json_body=json_body,
            max_bytes=max_bytes,
        )

    async def vehicle_identity(self, query, decoder, plate_provider):
        warnings = []
        identity = query.vin
        vehicle_context = None
        if query.plate:
            if plate_provider is None:
                raise ProviderError("plate_provider_not_configured")
            if hasattr(plate_provider, "vehicle_context"):
                identity, make, model, vehicle_context = await plate_provider.vehicle_context(query.plate)
            else:
                identity, make, model = await plate_provider.vin(query.plate)
            warnings.append("Confirm returned identity; plate records may lag transfers.")
        vehicle = await decoder.decode(identity)
        if query.plate and compact(make) != compact(vehicle.make):
            raise ProviderError("plate_vin_vehicle_mismatch")
        return identity, vehicle, vehicle_context, warnings

    async def search(self, query, decoder, plate_provider):
        return await search_parts(query, self, decoder, plate_provider)

    async def resolve(self, query, decoder, plate_provider):
        identity, vehicle, vehicle_context, warnings = await self.vehicle_identity(query, decoder, plate_provider)
        product = identify_amazon(
            await self.read(query.amazon_url, headers={"Accept": "text/html"}), query.amazon_url
        )
        reconcile_supplied_identity(product, query)
        result = PartsResult(
            status="needs_confirmation",
            amazon_url=query.amazon_url,
            product_status=product["status"],
            title=product["title"],
            brand=product["brand"],
            part_number=product["mpn"],
            model_number=product["model_number"],
            category=product["category"],
            vehicle=vehicle,
            source_urls=[query.amazon_url],
            warnings=warnings,
        )
        result.evidence.append(
            PartsEvidence(
                source="amazon",
                scope="product_identity",
                source_url=query.amazon_url,
                status="matched"
                if product["status"] == "identified"
                else "ambiguous"
                if product["status"] == "conflict"
                else "unavailable",
                detail="Selected ASIN, labeled brand, manufacturer part number and model number are distinct identity fields.",
            )
        )
        if product["status"] == "conflict":
            result.status = "conflict"
            result.reasons.append("Supplied part identity conflicts with the selected Amazon ASIN.")
            return result
        if not product["identifiers"]:
            result.reasons.append("Selected product could not be identified; no fitment guess was made.")
            return result
        await self._manufacturer_evidence(product, vehicle, result)
        if self.retailers_enabled:
            await self._retailer_evidence(product, vehicle, vehicle_context, identity, query, result)
        result.cross_check = retailer_cross_check(result.evidence)
        decide_fitment(result)
        if product["status"] != "identified":
            result.status = "needs_confirmation"
            result.warnings.append(
                "Supplied part identity was not verified against the selected Amazon ASIN."
            )
        if not vehicle.check_digit_matches or set(vehicle.error_codes) != {"0"}:
            result.status = "needs_confirmation"
            result.reasons.append("Vehicle decode must be valid before automatic compatibility.")
        return result

    async def _manufacturer_evidence(self, product, vehicle, result):
        """MANN-FILTER catalog rows for MANN part numbers; other brands have no manufacturer adapter."""
        if brand_key(product["brand"]) != "MANN" or not re.fullmatch(
            r"[A-Z]+[0-9]{2,6}[A-Z]?", compact(product["mpn"])
        ):
            return
        number = compact(product["mpn"]).lower()
        url = (
            "https://www.mann-filter.com/us-en/catalog/search-results/product.html/"
            + number
            + "_mann-filter.html"
        )
        result.source_urls.append(url)
        html = await self.read(url, headers={"Accept": "text/html"})
        if not html or compact(product["mpn"]) not in compact(html):
            result.evidence.append(
                PartsEvidence(source="manufacturer", status="unavailable", scope="catalog_application", source_url=url)
            )
            return
        parsed = MannRows()
        parsed.feed(html)
        status, rows, conditions, reasons = match_mann_rows(vehicle, parsed.rows)
        # Retain old complete-engine global catalog matching when explicit US-year rows are absent.
        old = ApplicationParser()
        old.feed(html)
        old_status, old_rows, old_reasons = assess_applications(vehicle, old.rows)
        exact = old_status == "compatible"
        result.applications = rows or old_rows
        result.evidence.append(
            PartsEvidence(
                source="manufacturer",
                status="matched" if exact else status,
                scope="engine_application" if exact else "catalog_application",
                source_url=url,
                conditions=conditions,
                matched_fields=["year", "make", "model", "engine_liters"],
                detail="; ".join(old_reasons if exact else reasons),
            )
        )

    async def _retailer_evidence(self, product, vehicle, vehicle_context, identity, query, result):
        """AutoZone and O'Reilly are assessed independently; one failing never hides the other."""
        outcomes = await asyncio.gather(
            AutoZoneParts(self).assess(product, vehicle, vehicle_context, identity),
            OReillyParts(self).assess(product, vehicle, query.oreilly_product_url, identity),
            return_exceptions=True,
        )
        supplier_results = []
        for source, outcome in zip(("autozone", "oreilly"), outcomes, strict=True):
            if isinstance(outcome, Exception):
                outcome = retailer_unavailable(source)
            elif isinstance(outcome, BaseException):
                raise outcome
            supplier_results.append(outcome)
        result.evidence.extend(PartsEvidence.model_validate(e) for e in supplier_results)
        result.source_urls = list(
            dict.fromkeys([*result.source_urls, *[e["source_url"] for e in supplier_results]])
        )


RETAILER_HOMES = {"autozone": "https://www.autozone.com", "oreilly": "https://www.oreillyauto.com"}


def retailer_unavailable(source):
    return {
        "source": source,
        "status": "unavailable",
        "scope": "catalog_application",
        "source_url": RETAILER_HOMES[source],
        "provider_error": "provider_lookup_failed",
        "detail": "Retailer lookup failed; the other retailer is assessed independently.",
    }
