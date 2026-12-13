"""Catalog-grounded text selection. Ask only differences; never choose the first ambiguous match."""

import re
import unicodedata
from difflib import SequenceMatcher

from gaswise.contracts.vehicles import VehicleChoice, VehicleResolution
from gaswise.domain.ports import ProviderError, UnsupportedPowertrainError

ALIASES = {
    "benz": "Mercedes-Benz",
    "mercedes": "Mercedes-Benz",
    "mb": "Mercedes-Benz",
    "mercedes benz": "Mercedes-Benz",
    "賓士": "Mercedes-Benz",
    "奔驰": "Mercedes-Benz",
    "宾士": "Mercedes-Benz",
    "vw": "Volkswagen",
    "chevy": "Chevrolet",
}
# Market-facing series names do not always match EPA's model labels. These aliases
# expand only to known members of that series; the user must still confirm the
# exact EPA model and configuration.
MODEL_QUERY_PREFIXES = {
    ("Ford", "fseries"): ("f150",),
    ("BMW", "3series"): ("330i", "m340i", "m3"),
    ("BMW", "4series"): ("430i", "m440i", "m4"),
    ("Mercedes-Benz", "gclass"): ("g550", "amgg63"),
}

# Prefix matching is useful for trims (RAV4 AWD) but these extensions are distinct
# nameplates. Keep the list deliberately narrow and backed by market regression
# cases instead of guessing from string length.
SEPARATE_NAMEPLATE_PREFIXES = {
    ("Toyota", "corolla"): ("corollacross",),
    ("Ford", "bronco"): ("broncosport",),
    ("Jeep", "wagoneer"): ("wagoneers",),
}

UNSUPPORTED_MODEL_PATTERN = re.compile(
    r"\b(?:electric|ev|phev|plug[ -]?in|e[ -]?fcev|4xe|lightning)\b", re.IGNORECASE
)
BODY_LABELS = {
    "coupe": "Coupe 雙門",
    "convertible": "Convertible 敞篷",
    "wagon": "Wagon 旅行車",
    "other": "其他／目錄未標示車身",
}


def compact(text):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", text).casefold())


def body(text):
    value = text.casefold()
    if "coupe" in value or "coupé" in value:
        return "coupe"
    if "convertible" in value or "cabriolet" in value:
        return "convertible"
    if "wagon" in value:
        return "wagon"
    return "other"


def question(year, make, models, field, prompt, choices):
    return VehicleResolution(
        status="needs_input",
        year=year,
        make=make,
        matched_models=models,
        answer_field=field,
        question=prompt,
        choices=[VehicleChoice(value=value, label=label) for value, label in choices],
    )


def make_matches(text, aliases, fuzzy=False):
    found = []
    if not fuzzy:
        for alias, make in sorted(aliases, key=lambda pair: len(pair[0]), reverse=True):
            parts = re.findall(r"[\w]+", alias)
            pattern = r"(?<!\w)" + r"[\s_-]*".join(re.escape(p) for p in parts) + r"(?!\w)"
            for match in re.finditer(pattern, text, re.IGNORECASE):
                found.append((make, match.span(), 1.0))
        return found
    tokens = list(re.finditer(r"[A-Za-z0-9]+|[\u4e00-\u9fff]+", text))
    for start in range(len(tokens)):
        for end in range(start, min(start + 3, len(tokens))):
            span = tokens[start].start(), tokens[end].end()
            fragment = text[span[0] : span[1]]
            if any(c.isdigit() for c in fragment):
                continue
            normalized = compact(fragment)
            if len(normalized) < 4:
                continue
            for alias, make in aliases:
                if len(compact(alias)) < 4:
                    continue
                score = SequenceMatcher(None, normalized, compact(alias)).ratio()
                if score >= 0.82:
                    found.append((make, span, score))
    return sorted(found, key=lambda item: (item[2], item[1][1] - item[1][0]), reverse=True)


def model_core(name):
    return compact(
        re.sub(
            r"\b(?:coupe|coupé|convertible|cabriolet|station|wagon|4\s*matic)\b",
            "",
            name,
            flags=re.IGNORECASE,
        )
    )


def model_prefixes(make, base):
    return MODEL_QUERY_PREFIXES.get((make, base), (base,))


def is_separate_nameplate(make, base, name):
    return any(
        compact(name).startswith(prefix)
        for prefix in SEPARATE_NAMEPLATE_PREFIXES.get((make, base), ())
    )


def unsupported_powertrain_label(name):
    return bool(UNSUPPORTED_MODEL_PATTERN.search(name))


class Answer(Exception):
    """Stops resolution with a question or a final no-match for the user."""

    def __init__(self, resolution):
        super().__init__(resolution.status)
        self.resolution = resolution


def ask(*args):
    return Answer(question(*args))


DRIVE_CHOICES = [("standard", "標準版（非 4MATIC）"), ("4matic", "4MATIC")]
YEAR_PATTERN = r"(?<!\d)(?:19[89]\d|20\d{2})(?!\d)"


def strip_variant_words(text, extra=""):
    return compact(
        re.sub(
            r"\b(?:coupe|coupé|convertible|cabriolet|station|wagon|4\s*matic" + extra + r")\b" + ("|標準|後驅" if extra else ""),
            "",
            text,
            flags=re.IGNORECASE,
        )
    )


def fits_constraints(make, base, name, selected_body, drive):
    """Shared filters for exact matches and suggestions."""
    if is_separate_nameplate(make, base, name) or unsupported_powertrain_label(name):
        return False
    if selected_body is not None and body(name) != selected_body:
        return False
    return drive is None or ("4matic" in compact(name)) == (drive == "4matic")


class VehicleSelector:
    def __init__(self, catalog):
        self.catalog = catalog

    async def resolve(self, request):
        selection = request.model_copy(deep=True)
        try:
            result = await self._resolve(selection)
        except Answer as answer:
            result = answer.resolution
        result.selection = selection
        result.missing_fields = [key for key in ("year", "make", "model") if not getattr(selection, key)]
        return result

    async def _resolve(self, request):
        text = unicodedata.normalize("NFKC", request.text)
        year = self._year(request, text)
        text = re.sub(YEAR_PATTERN, "", text).strip()
        make, remainder = await self._make(request, year, text)
        base, selected_body, drive, menu = await self._model_text(request, year, make, remainder)
        matches = self._catalog_matches(request, make, base, selected_body, drive, menu)
        self._disambiguate(request, year, make, base, matches)
        return await self._configuration(request, year, make, matches)

    def _year(self, request, text):
        if request.year is not None:
            return request.year
        years = re.findall(YEAR_PATTERN, text)
        if len(set(years)) != 1:
            raise ask(None, None, [], "year", "你的車是哪一年的？", [(year, year) for year in sorted(set(years))])
        request.year = int(years[0])
        if request.year < 1984:
            request.year = None
            raise ask(None, None, [], "year", "目前車型目錄從 1984 年起，請確認年份。", [])
        return request.year

    async def _make(self, request, year, text):
        """The make, and the text left after removing the make's own words."""
        makes = await self.catalog.menu("make", year=year)
        aliases = [(item.text, item.value) for item in makes.items]
        available = {compact(item.value): item.value for item in makes.items}
        aliases.extend(
            (alias, available[compact(make)]) for alias, make in ALIASES.items() if compact(make) in available
        )
        fallback = [(i.value, i.text) for i in makes.items[:50]]
        found = make_matches(text, aliases)
        distinct = {item[0] for item in found}
        if request.make:
            explicit = {canonical for alias, canonical in aliases if compact(alias) == compact(request.make)}
            if len(explicit) != 1:
                found = make_matches(request.make, aliases, fuzzy=True)
                choices = list(dict.fromkeys(item[0] for item in found))[:5]
                request.make = None
                raise ask(year, None, [], "make", "請確認車廠。", [(value, value) for value in choices] or fallback)
            make = explicit.pop()
        elif len(distinct) == 1:
            make = found[0][0]
        else:
            fuzzy = make_matches(text, aliases, fuzzy=True) if not distinct else []
            choices = sorted(distinct) if distinct else list(dict.fromkeys(item[0] for item in fuzzy))[:5]
            raise ask(year, None, [], "make", "你的車是哪個車廠／品牌？", [(value, value) for value in choices] or fallback)
        request.make = make
        spans = [item[1] for item in found if item[0] == make]
        fuzzy = [item for item in make_matches(text, aliases, fuzzy=True) if item[0] == make]
        if spans:
            exact = max(spans, key=lambda s: s[1] - s[0])
            # Expand a misspelled prefix (mercedez benz), never consume the E in E 400.
            spans.extend(item[1] for item in fuzzy if item[1][1] == exact[1] and item[1][0] < exact[0])
            span = max(spans, key=lambda s: s[1] - s[0])
        else:
            span = fuzzy[0][1] if fuzzy else None
        remainder = text[: span[0]] + text[span[1] :] if span else text
        return make, remainder

    async def _model_text(self, request, year, make, remainder):
        """Model words, body style and drivetrain from the text or explicit answers."""
        if request.model:
            remainder = unicodedata.normalize("NFKC", request.model)
        selected_body = request.body_style
        if selected_body is None and body(remainder) != "other":
            selected_body = body(remainder)
        drive = request.drivetrain
        has_4matic = bool(re.search(r"\b4\s*matic\b", remainder, re.IGNORECASE))
        has_standard = bool(re.search(r"\b(?:standard|rwd)\b|標準|後驅", remainder, re.IGNORECASE))
        if has_4matic and has_standard and drive is None:
            raise ask(year, make, [], "drivetrain", "請確認標準版或 4MATIC。", DRIVE_CHOICES)
        if drive is None:
            drive = "4matic" if has_4matic else "standard" if has_standard else None
        base = strip_variant_words(remainder, extra="|standard|rwd")
        menu = await self.catalog.menu("model", year=year, make=make)
        if not base:
            raise ask(year, make, [], "model", "你的車是哪個型號？", [(i.value, i.text) for i in menu.items[:50]])
        request.model = base
        request.body_style = selected_body
        request.drivetrain = drive
        return base, selected_body, drive, menu

    def _catalog_matches(self, request, make, base, selected_body, drive, menu):
        prefixes = model_prefixes(make, base)
        matches = []
        for item in menu.items:
            model_base = model_core(item.value)
            matched_prefix = next((prefix for prefix in prefixes if model_base.startswith(prefix)), None)
            if matched_prefix is None or (
                matched_prefix[-1:].isdigit()
                and len(model_base) > len(matched_prefix)
                and model_base[len(matched_prefix)].isdigit()
            ):
                continue
            if fits_constraints(make, base, item.value, selected_body, drive):
                matches.append(item.value)
        if request.catalog_model is not None:
            matches = [name for name in matches if name == request.catalog_model]
        if not matches:
            self._suggest(request, make, base, selected_body, drive, menu)
        return matches

    def _suggest(self, request, make, base, selected_body, drive, menu):
        year = request.year
        suggestions = []
        for item in menu.items:
            if not fits_constraints(make, base, item.value, selected_body, drive):
                continue
            core = model_core(item.value)
            if len(base) >= 2 and core.startswith(base):
                suggestions.append((1.0, item.value))
                continue
            # Preserve numeric model identities: E499 must not silently become E400.
            if re.findall(r"\d+", base) != re.findall(r"\d+", core):
                continue
            score = SequenceMatcher(None, base, core).ratio()
            if score >= 0.78:
                suggestions.append((score, item.value))
        if suggestions and request.catalog_model is None:
            values = [name for score, name in sorted(suggestions, reverse=True)[:10]]
            raise ask(year, make, values, "model", "你是指以下哪個型號？", [(name, name) for name in values])
        raise Answer(VehicleResolution(
            status="no_match", year=year, make=make, answer_field="model",
            question="找不到這個型號，請確認或重新輸入。",
        ))

    def _disambiguate(self, request, year, make, base, matches):
        bodies = sorted({body(name) for name in matches})
        if len(bodies) > 1:
            raise ask(year, make, matches, "body_style", "你的車身是哪一種？", [(value, BODY_LABELS[value]) for value in bodies])
        drives = {"4matic" in compact(name) for name in matches}
        if make == "Mercedes-Benz" and len(drives) > 1:
            raise ask(year, make, matches, "drivetrain", "是標準版還是 4MATIC 四輪驅動？", DRIVE_CHOICES)
        core = strip_variant_words(matches[0])
        if len(matches) > 1 or (core != base and request.catalog_model is None):
            raise ask(year, make, matches, "catalog_model", "請確認確切車型。", [(name, name) for name in matches])

    async def _configuration(self, request, year, make, matches):
        options = await self.catalog.menu("options", year=year, make=make, model=matches[0])
        choices = options.items
        if request.option_vehicle_id is not None:
            choices = [item for item in choices if item.value == str(request.option_vehicle_id)]
        if len(choices) > 1:
            raise ask(year, make, matches, "option_vehicle_id", "請確認引擎與變速箱配置。", [(item.value, item.text) for item in choices])
        if not choices:
            return VehicleResolution(
                status="no_match", year=year, make=make, question="選擇的配置不屬於這個車型，請確認。"
            )
        try:
            vehicle_id = int(choices[0].value)
            if vehicle_id <= 0 or vehicle_id > 1000000:
                raise ValueError("invalid_vehicle_id")
        except ValueError:
            raise ProviderError("vehicle_catalog_invalid_option") from None
        try:
            vehicle = await self.catalog.vehicle(vehicle_id)
        except UnsupportedPowertrainError:
            return VehicleResolution(
                status="no_match",
                year=year,
                make=make,
                matched_models=matches,
                question="這個配置不是目前支援的汽油、柴油或非插電式油電車。",
            )
        if vehicle.year != year or vehicle.make != make or vehicle.model != matches[0]:
            raise ProviderError("vehicle_catalog_selection_mismatch")
        return VehicleResolution(
            status="resolved",
            year=year,
            make=make,
            matched_models=matches,
            vehicle=vehicle,
            fuel_recommendation=vehicle.fuel_recommendation,
        )
