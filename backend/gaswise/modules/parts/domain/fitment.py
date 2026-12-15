"""Evaluate identity and fitment from normalized evidence without supplier I/O."""

import re

from gaswise.contracts.parts import PartsCrossCheck


def compact(value):
    return re.sub(r"[^A-Z0-9]", "", value.upper()) if isinstance(value, str) else ""


def brand_key(value):
    # Normalize company descriptors; exact part identifiers are still mandatory.
    text = re.sub(
        r"\b(?:filters?|engineering|automotive|inc|llc|ltd)\b",
        "",
        value if isinstance(value, str) else "",
        flags=re.I,
    )
    return compact(text) or compact(value)


def retailer_cross_check(evidence):
    retailers = [e for e in evidence if e.source in {"autozone", "oreilly"}]
    states = {"autozone": "not_queried", "oreilly": "not_queried"}
    states.update({e.source: e.status for e in retailers})
    direct = [e for e in retailers if e.product_relation in {"direct_product", "verified_interchange"}]
    decisions = {
        e.source: e.status
        for e in direct
        if e.scope == "vehicle_fitment" and e.status in {"matched", "incompatible"}
    }
    result = PartsCrossCheck(source_statuses=states, verified_sources=sorted(decisions))
    if any(e.status == "matched" for e in direct) and any(e.status == "incompatible" for e in direct):
        result.status = "conflict"
        result.detail = (
            "Sources disagree about the requested product's application, not about store-brand availability."
        )
    elif "matched" in decisions.values():
        result.status = "supported"
        result.detail = "The requested product has verified vehicle fitment; another retailer need not stock the same brand or part."
    elif "incompatible" in decisions.values():
        result.status = "rejected"
        result.detail = (
            "Exact-product or manufacturer-verified OEM-reference fitment rejects the requested application."
        )
    return result


def assess_applications(vehicle, rows):
    """Absence from a regional catalog is not evidence of incompatibility."""
    names = [compact(v) for v in (vehicle.trim, vehicle.model, vehicle.series) if v]
    candidates = []
    for row in rows:
        name = compact(row["vehicleName"])
        if compact(row["vehicleMake"]) != compact(vehicle.make):
            continue
        if not any(name == n or name == n + "4MATIC" for n in names):
            continue
        try:
            first, last = int(row["vehicleManufacturedFrom"][:4]), int(row["vehicleManufacturedTo"][:4])
            liters = float(row["ccm"]) / 1000
        except (ValueError, TypeError):
            continue
        if vehicle.year is None or not first <= vehicle.year <= last:
            continue
        if vehicle.engine_liters is None or abs(float(vehicle.engine_liters) - liters) > 0.06:
            continue
        candidates.append(row)
    if not candidates:
        return (
            "needs_confirmation",
            [],
            ["No exact application candidate; regional catalog absence does not prove non-fitment."],
        )
    # Exact engine-code evidence is necessary; displacement alone is insufficient.
    confirmed = []
    for row in candidates:
        if not vehicle.model or compact(vehicle.model) not in compact(row["modelSeriesName"]):
            continue
        if not vehicle.series or compact(vehicle.series) not in compact(row["modelSeriesName"]):
            continue
        if not vehicle.engine_model or compact(vehicle.engine_model) != compact(row["engineCode"]):
            continue
        if "4MATIC" in compact(row["vehicleName"]) and not vehicle.drive:
            continue
        if "4MATIC" in compact(row["vehicleName"]) and not any(
            x in vehicle.drive.lower() for x in ("all-wheel", "4wd", "4-wheel", "awd")
        ):
            continue
        if row["serialNumberRange"] or vehicle.year in {
            int(row["vehicleManufacturedFrom"][:4]),
            int(row["vehicleManufacturedTo"][:4]),
        }:
            continue
        confirmed.append(row)
    if confirmed and set(vehicle.error_codes) == {"0"} and vehicle.check_digit_matches:
        return (
            "compatible",
            confirmed,
            [
                "Manufacturer application matches decoded identity and exact engine code; no serial restriction in the matched row."
            ],
        )
    return (
        "needs_confirmation",
        candidates,
        [
            "Application candidates found, but engine code, chassis series, drivetrain or production/serial restrictions need confirmation."
        ],
    )


def match_mann_rows(vehicle, rows):
    candidates = []
    for row in rows:
        make = re.sub(r"\s*\(USA\)\s*$", "", row["vehicleMake"], flags=re.I)
        names = {compact(v) for v in (vehicle.model, vehicle.trim) if v}
        name = compact(row["vehicleName"])
        if compact(make) != compact(vehicle.make) or name not in names:
            continue
        year = row["vehicleModel"] if re.fullmatch(r"\d{4}", row["vehicleModel"]) else None
        try:
            first, last = int(row["vehicleManufacturedFrom"][:4]), int(row["vehicleManufacturedTo"][:4])
            liters = float(row["ccm"]) / 1000
        except (ValueError, TypeError):
            continue
        if (
            vehicle.year is None
            or (year is not None and int(year) != vehicle.year)
            or not first <= vehicle.year <= last
        ):
            continue
        if vehicle.engine_liters is None or abs(float(vehicle.engine_liters) - liters) > 0.06:
            continue
        candidates.append(row)
    if not candidates:
        return (
            "no_match",
            [],
            [],
            ["No matching manufacturer application; absence is not an explicit rejection."],
        )
    notes = list(dict.fromkeys(v for r in candidates for v in [r["notes"], r["serialNumberRange"]] if v))
    if notes:
        return "conditional", candidates, notes, ["Manufacturer lists production or equipment restrictions."]
    # This matches the catalog's YMM/displacement record, not an exact factory build sheet.
    return "matched", candidates, [], ["Manufacturer year/make/model/displacement application found."]


def reconcile_supplied_identity(product, query):
    """A user-supplied brand and part number either confirm, conflict with, or stand in for the ASIN."""
    if not (query.brand and query.part_number):
        return
    if product["status"] == "identified" and (
        brand_key(product["brand"]) != brand_key(query.brand)
        or compact(query.part_number) not in {compact(n) for n in product["identifiers"]}
    ):
        product["status"] = "conflict"
    elif product["status"] != "identified":
        product.update(
            status="user_supplied_unverified",
            brand=query.brand,
            mpn=query.part_number,
            identifiers=[query.part_number],
        )


def decide_fitment(result):
    """Combine direct and interchange evidence; any disagreement suppresses a verdict."""
    fit = [
        e
        for e in result.evidence
        if e.scope != "product_identity"
        and e.product_relation in {"direct_product", "verified_interchange"}
    ]
    positives = [e for e in fit if e.status == "matched"]
    negatives = [e for e in fit if e.status == "incompatible"]
    if positives and negatives:
        result.status = "conflict"
        result.reasons.append("Catalog sources disagree; automatic compatibility is suppressed.")
    elif negatives:
        result.status = "incompatible"
        result.verification_scope = next(
            (e.scope for e in negatives if e.scope == "vehicle_fitment"), "catalog_application"
        )
        result.reasons.extend(e.detail or "Supplier rejects this application." for e in negatives)
    elif any(e.status == "conditional" for e in fit):
        result.reasons.extend(c for e in fit for c in e.conditions)
    elif positives:
        strong = next(
            (e for e in positives if e.scope in {"engine_application", "vehicle_fitment"}), None
        )
        if strong:
            result.status = "compatible"
            result.verification_scope = strong.scope
            result.reasons.append(strong.detail or "Supplier vehicle configuration and exact product match.")
        else:
            result.verification_scope = "catalog_application"
            result.reasons.append("Catalog application found; native selected-vehicle fitment remains unverified.")
    else:
        result.reasons.append(
            "No verified application; missing records or blocked sources are not incompatibility."
        )
