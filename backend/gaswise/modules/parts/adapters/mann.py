"""Live manufacturer application rows, including per-row restrictions (no vehicle table)."""

import re
from html.parser import HTMLParser
from urllib.parse import parse_qs, unquote

from gaswise.modules.parts.adapters.product import clean


class MannRows(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.depth = 0
        self.params = []
        self.text = []
        self.notes = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "tr":
            if not self.depth:
                self.params, self.text, self.notes = [], [], []
            self.depth += 1
        if self.depth:
            for key, value in attrs.items():
                if value and "vehicleName%3D" in value:
                    self.params.append(value)
                if value and key in {"title", "data-original-title", "data-tippy-content"}:
                    self.notes.append(clean(re.sub("<[^>]*>", " ", value)))

    def handle_data(self, data):
        if self.depth:
            self.text.append(data)

    def handle_endtag(self, tag):
        if tag == "tr" and self.depth:
            self.depth -= 1
            if not self.depth:
                for encoded in self.params:
                    row = {
                        k: v[0]
                        for k, v in parse_qs(unquote(encoded).lstrip("?"), keep_blank_values=True).items()
                    }
                    allowed = (
                        "vehicleMake",
                        "vehicleName",
                        "modelSeriesName",
                        "vehicleModel",
                        "engineCode",
                        "ccm",
                        "vehicleManufacturedFrom",
                        "vehicleManufacturedTo",
                        "serialNumberRange",
                    )
                    row = {k: row.get(k, "") for k in allowed}
                    row["notes"] = " | ".join(dict.fromkeys(self.notes))
                    row["description"] = clean(" ".join(self.text))
                    # Serial restrictions can be visible text instead of a tooltip attribute.
                    if re.search(
                        r"(?:housing|plastic stem|center tube|engine number|chassis|serial number)",
                        row["description"],
                        re.I,
                    ):
                        row["notes"] = row["notes"] or row["description"]
                    existing = next((r for r in self.rows if all(r[k] == row[k] for k in allowed)), None)
                    if existing is None:
                        self.rows.append(row)
                    elif row["notes"]:
                        existing["notes"] = " | ".join(
                            dict.fromkeys(filter(None, [existing["notes"], row["notes"]]))
                        )


class ApplicationParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []

    def handle_starttag(self, tag, attrs):
        value = dict(attrs).get("data-g-binding-params", "")
        if tag == "a" and "vehicleName%3D" in value:
            row = {k: v[0] for k, v in parse_qs(unquote(value).lstrip("?"), keep_blank_values=True).items()}
            keys = (
                "vehicleMake",
                "vehicleName",
                "modelSeriesName",
                "engineCode",
                "ccm",
                "vehicleManufacturedFrom",
                "vehicleManufacturedTo",
                "serialNumberRange",
            )
            if all(row.get(k) for k in keys[:-1]):
                row = {k: row.get(k, "") for k in keys}
                if row not in self.rows:
                    self.rows.append(row)
