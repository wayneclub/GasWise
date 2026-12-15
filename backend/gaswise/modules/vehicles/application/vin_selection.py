"""Conservative NHTSA-to-EPA crosswalk; bounded candidates, never guessed MPG from a VIN."""

import re
from decimal import Decimal

from gaswise.contracts.vehicles import VehicleChoice, VinResolution
from gaswise.domain.ports import ProviderError, UnsupportedPowertrainError
from gaswise.modules.vehicles.application.selection import body, compact
from gaswise.modules.vehicles.domain.matching import drive_class


def compatible(decoded, vehicle):
    if decoded.fuel_primary == "Diesel" and vehicle.powertrain != "diesel":
        return False
    if decoded.fuel_primary == "Gasoline" and vehicle.powertrain == "diesel":
        return False
    if decoded.engine_liters is not None:
        if vehicle.engine_liters is None or abs(decoded.engine_liters - vehicle.engine_liters) > Decimal(
            "0.06"
        ):
            return False
    if decoded.cylinders is not None and decoded.cylinders != vehicle.cylinders:
        return False
    if decoded.drive and drive_class(decoded.drive):
        if drive_class(decoded.drive) != drive_class(vehicle.drive):
            return False
    if decoded.transmission:
        value = decoded.transmission.casefold()
        if "manual" in value and "manual" not in vehicle.transmission.casefold():
            return False
        if "automatic" in value and "automatic" not in vehicle.transmission.casefold():
            return False
    if decoded.transmission_speeds is not None:
        speeds = re.search(r"\b(\d+)-spd\b|\(S(\d+)\)", vehicle.transmission)
        if speeds is None or int(speeds[1] or speeds[2]) != decoded.transmission_speeds:
            return False
    return True


class VinSelector:
    def __init__(self, decoder, catalog):
        self.decoder, self.catalog = decoder, catalog

    async def resolve(self, request):
        decoded = await self.decoder.decode(request)
        return await self.resolve_decoded(request, decoded)

    async def resolve_decoded(self, request, decoded):
        result = VinResolution(
            decoded=decoded,
            status="decoded",
            upstream_calls={"nhtsa_decode": 1, "epa_lookup": 0},
            warnings=["VIN decoding does not directly provide MPG or verified minimum octane."],
        )
        if not screen_decoded(decoded, result):
            return result

        async def menu(kind, **params):
            result.upstream_calls["epa_lookup"] += 1
            return await self.catalog.menu(kind, **params)

        makes = await menu("make", year=decoded.year)
        makes = [m.value for m in makes.items if compact(m.value) == compact(decoded.make)]
        if len(makes) != 1:
            return stop(result, "no_match", "VIN 品牌無法唯一對應 EPA 目錄；請改用文字選車。")
        make = makes[0]
        models = await menu("model", year=decoded.year, make=make)
        names = candidate_names(decoded, [m.value for m in models.items])
        if not names or len(names) > 5:
            return stop(result, "no_match", "VIN 車型無法在有限候選內可靠對應 EPA；請改用文字選車確認。")
        options = []
        for name in names:
            selected = await menu("options", year=decoded.year, make=make, model=name)
            options.extend((name, option) for option in selected.items)
        if len(options) > 10:
            return stop(result, "needs_input", "符合 VIN 的配置仍超過查詢上限，請改用文字選車縮小範圍。")
        candidates = await self._candidates(request, decoded, make, options, result)
        if not candidates:
            return stop(result, "no_match", "沒有與 VIN 引擎、燃料和已知驅動資訊一致的 EPA 配置。")
        apply_shared_fuel(candidates, result)
        if len(candidates) > 1 or (request.vehicle_id is None and decoded.engine_liters is None):
            result.mpg_status = "needs_confirmation"
            result.choices = [
                VehicleChoice(
                    value=str(v.id), label=f"{v.model} · {v.engine_liters} L · {v.transmission} · {v.drive}"
                )
                for v in candidates
            ]
            return stop(result, "needs_input", "VIN 未唯一確定配置，請確認下列 EPA 車型。")
        vehicle = candidates[0]
        result.status = "resolved"
        result.mpg_status = "confirmed"
        if vehicle.fuel_recommendation:
            result.fuel_status = fuel_status(vehicle.fuel_recommendation.source)
        result.vehicle = vehicle
        result.fuel_recommendation = vehicle.fuel_recommendation
        result.warnings.append(
            "Selected the unique EPA candidate consistent with available decoded fields; not factory build-sheet verification."
        )
        return result

    async def _candidates(self, request, decoded, make, options, result):
        """Catalog vehicles for the options that agree with every decoded field."""
        candidates = []
        for name, option in options:
            try:
                vehicle_id = int(option.value)
                if request.vehicle_id is not None and vehicle_id != request.vehicle_id:
                    continue
                result.upstream_calls["epa_lookup"] += 1
                vehicle = await self.catalog.vehicle(vehicle_id)
            except ValueError:
                raise ProviderError("vehicle_catalog_invalid_option") from None
            except UnsupportedPowertrainError:
                continue
            if vehicle.year != decoded.year or vehicle.make != make or vehicle.model != name:
                raise ProviderError("vehicle_catalog_selection_mismatch")
            if compatible(decoded, vehicle):
                candidates.append(vehicle)
        return candidates


def stop(result, status, question):
    result.status = status
    result.question = question
    return result


def screen_decoded(decoded, result):
    """False (with result filled in) when the decode cannot be crosswalked at all."""
    if set(decoded.error_codes) != {"0"} or not decoded.check_digit_matches:
        stop(result, "partial", "VIN 解碼有錯誤或檢查碼未通過，請確認 VIN；未自動套用車型油耗。")
        return False
    if not decoded.year or not decoded.make or not decoded.model:
        stop(result, "partial", "解碼缺少年份、品牌或車型；請改用文字選車確認。")
        return False
    if (
        decoded.year < 1984
        or decoded.year > 2100
        or decoded.fuel_primary not in {"Gasoline", "Diesel"}
        or "plug" in (decoded.electrification or "").casefold()
        or decoded.fuel_secondary not in {None, "", "Electric"}
    ):
        result.status = "unsupported"
        return False
    return True


def model_matches(term, name):
    term = compact(term)
    name = compact(re.sub(r"\b4\s*matic\b", "", name, flags=re.IGNORECASE))
    return name.startswith(term) and (len(name) == len(term) or not name[len(term)].isdigit())


BODY_CLASSES = (("coupe", "coupe"), ("convertible", "convertible"), ("wagon", "wagon"), ("sedan", "other"))


def candidate_names(decoded, models):
    """EPA model names consistent with the decoded model, series, trim and body class."""
    names = [m for m in models if model_matches(decoded.model, m)]
    series = [m for m in models if decoded.series and model_matches(decoded.series, m)]
    if series:
        names = series
    # Family names can differ: NHTSA E-Class trim E 400 maps to EPA E400.
    if not names and decoded.trim:
        names = [m for m in models if model_matches(decoded.trim, m)]
    if decoded.trim:
        trimmed = [name for name in names if compact(decoded.trim) in compact(name)]
        if trimmed:
            names = trimmed
    if decoded.body_class:
        style = decoded.body_class.casefold()
        wanted = next((kind for word, kind in BODY_CLASSES if word in style), None)
        if wanted is not None:
            names = [name for name in names if body(name) == wanted]
    return names


def fuel_status(source, same_requirement=True):
    if same_requirement and source in {"specification_consensus", "fuel_grade_policy"}:
        return "specification_estimate"
    return "manufacturer_manual" if same_requirement and source == "manufacturer_manual" else "epa_catalog"


def apply_shared_fuel(candidates, result):
    """Report a fuel grade only when every candidate shares it; octane only if requirements agree."""
    # Common grade does not establish MPG, drive or numeric octane.
    grades = {v.fuel_recommendation.fuel_type for v in candidates if v.fuel_recommendation}
    if len(grades) != 1 or not all(v.fuel_recommendation for v in candidates):
        return
    first = candidates[0]
    result.fuel_recommendation = first.fuel_recommendation.model_copy(
        update={
            "evidence": "EPA candidates "
            + ", ".join(str(v.id) for v in candidates)
            + ": "
            + first.fuel_type
            + "; "
            + first.fuel_recommendation.evidence,
        }
    )
    requirements = [v.fuel_recommendation for v in candidates]
    same_requirement = len(
        {(r.source, r.recommended_octane_aki, r.minimum_octane_aki, r.assessment_status) for r in requirements}
    ) == 1
    if not same_requirement:
        result.fuel_recommendation = result.fuel_recommendation.model_copy(
            update={
                "source": "fueleconomy_gov",
                "octane_aki": None,
                "minimum_octane_aki": None,
                "recommended_octane_aki": None,
                "temporary_octane_aki": None,
                "manufacturer_requirement_verified": False,
                "source_urls": [],
                "assessment_status": "not_assessed",
                "specification_evidence": [],
                "assessment_warnings": [],
            }
        )
    result.fuel_status = fuel_status(requirements[0].source, same_requirement)
