"""Turns size tables into measurements. Plain rules, so HTML tables need no AI."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal

from fitcore.measurements import Measurement
from fitcore.units import circ_to_flat, to_cm

Kind = Literal["garment_measurements", "body_size_chart", "unknown"]
Unit = Literal["cm", "in", "mm"]

HTML_CONFIDENCE = 0.9
IMAGE_CONFIDENCE = 0.5

_SIZE = re.compile(
    r"^(size\s*)?(one size|os|xxs|xs|s|m|l|xl|xxl|xxxl|xxxxl|[2-6]xl|[2-4]xs|x-?small|small|medium|large|"
    r"x-?large|xx-?large|(uk|us|eu)?\s?\d{1,2})(\s*[/(-]\s*[a-z0-9 ]+\)?)?$",
    re.I,
)
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?(?:\s+\d/\d|\s*[¼½¾])?|[¼½¾]")
_RANGE = re.compile(r"\d\s*(?:cm|in|\"|”)?\s*(?:-|–|—|~|to)\s*\d", re.I)
_FRACTIONS = {"¼": 0.25, "½": 0.5, "¾": 0.75}
_BODY_WORDS = re.compile(
    r"\bto fit\b|\bfits\b|\byour\b|\bbody\b(?!\s*(length|width))|\bbust\b|\bheight\b|\binseam\b|"
    r"\binside leg\b|\bnatural waist\b|\brecommended\b",
    re.I,
)
_GARMENT_WORDS = re.compile(
    r"pit\s*to\s*pit|p2p|half chest|1/2 chest|½ chest|chest width|width|laid flat|lay flat|flat|"
    r"garment|product measure|armpit|across|length|sleeve",
    re.I,
)

# The first match wins, so the more specific labels come first.
_COLUMNS: list[tuple[str, re.Pattern[str]]] = [
    ("sleeve_opening_cm", re.compile(r"sleeve (opening|hem|width)|cuff", re.I)),
    ("sleeve_length_cm", re.compile(r"sleeve", re.I)),
    ("neck_drop_cm", re.compile(r"neck.*(drop|depth)", re.I)),
    ("neck_width_cm", re.compile(r"neck.*(width|opening)|collar width", re.I)),
    ("shoulder_width_cm", re.compile(r"shoulder", re.I)),
    ("armhole_depth_cm", re.compile(r"arm\s?hole", re.I)),
    ("hem_width_cm", re.compile(r"\bhem\b|bottom width|hem width", re.I)),
    ("pit_to_pit_cm", re.compile(r"pit\s*to\s*pit|p2p|chest|bust|armpit|\bwidth\b", re.I)),
    ("length_cm", re.compile(r"length|\bhps\b", re.I)),
]
_CIRCUMFERENCE = re.compile(r"circumference|\bcirc\b|\bgirth\b|\baround\b", re.I)


@dataclass
class RawTable:
    """A table as it was read, before any interpretation. Cells are text."""

    rows: list[list[str]]
    title: str = ""
    source: Literal["html", "image", "text"] = "html"
    unit_hint: Unit | None = None
    kind_hint: Kind | None = None


@dataclass
class Chart:
    """A table with one row per size."""

    kind: Kind
    columns: list[str]
    rows: list[list[str]]
    title: str
    source: Literal["html", "image", "text"]
    unit: Unit | None
    sizes: dict[str, dict[str, Any]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        names = ("kind", "source", "unit", "title", "columns", "rows")
        return {name: getattr(self, name) for name in names}


def is_size(text: str) -> bool:
    return bool(_SIZE.match(text.strip()))


def find_unit(text: str) -> Unit | None:
    lowered = text.lower()
    if re.search(r"\bcms?\b|centimet|\dcm\b", lowered):
        return "cm"
    if re.search(r"\binch(es)?\b|\bins?\b(?=[\s).]*$)|\(in\)|\din\b|\d\s*[\"”″]", lowered):
        return "in"
    if re.search(r"\bmm\b|millimet", lowered):
        return "mm"
    return None


def parse_number(text: str) -> float | None:
    match = _NUMBER.search(text)
    if match is None:
        return None
    token = match.group().strip()
    total = 0.0
    for part in re.findall(r"\d/\d|\d+(?:[.,]\d+)?|[¼½¾]", token):
        if "/" in part:
            top, bottom = part.split("/")
            if bottom == "0":
                return None
            total += int(top) / int(bottom)
        elif part in _FRACTIONS:
            total += _FRACTIONS[part]
        else:
            total += float(part.replace(",", "."))
    return total


def _value_in(cell: str, unit: Unit) -> tuple[float, Unit] | None:
    """Read one cell. "50 cm / 19.7 in" gives the cm part."""
    for piece in re.split(r"[/|](?!\d\b)|\(", cell):
        if find_unit(piece) == "cm" and (value := parse_number(piece)) is not None:
            return value, "cm"
    value = parse_number(cell)
    return None if value is None else (value, find_unit(cell) or unit)


def orient(rows: list[list[str]]) -> tuple[list[str], list[list[str]]] | None:
    """Return the headers and one row per size, turning the table if sizes run across the top."""
    rows = [[cell.strip() for cell in row] for row in rows if any(cell.strip() for cell in row)]
    if len(rows) < 2:
        return None
    width = max(len(row) for row in rows)
    rows = [row + [""] * (width - len(row)) for row in rows]
    down = sum(is_size(row[0]) for row in rows[1:])
    across = sum(is_size(cell) for cell in rows[0][1:])
    # Numbers in a data row can look like sizes, so sizes across the top must also be labels there.
    if across > down or (across and not any(measurement_for(c) for c in rows[0][1:])):
        rows = [list(row) for row in zip(*rows, strict=True)]
        down = across
    if not down:
        return None
    return rows[0], [row for row in rows[1:] if is_size(row[0])]


def measurement_for(label: str) -> str | None:
    return next((name for name, pattern in _COLUMNS if pattern.search(label)), None)


def classify(title: str, headers: list[str], rows: list[list[str]], hint: Kind | None = None) -> Kind:
    """Decide what a table describes. When in doubt the answer is never garment_measurements."""
    labels = " | ".join(headers[1:])
    cells = [cell for row in rows for cell in row[1:] if cell]
    ranges = sum(bool(_RANGE.search(cell)) for cell in cells)
    if cells and ranges >= 0.3 * len(cells):
        return "body_size_chart"
    if _BODY_WORDS.search(labels) or _BODY_WORDS.search(title):
        return "body_size_chart"
    if hint == "body_size_chart":
        return hint
    garment_words = _GARMENT_WORDS.search(labels) or re.search(r"garment|product", title, re.I)
    if garment_words and any(measurement_for(h) for h in headers[1:]):
        return "garment_measurements"
    # Only "chest" and "waist": this could be either, so it is not used.
    return "unknown"


def read_table(table: RawTable, garment_fields: set[str]) -> Chart | None:
    oriented = orient(table.rows)
    if oriented is None:
        return None
    headers, rows = oriented
    kind = classify(table.title, headers, rows, table.kind_hint)
    cells = " ".join(cell for row in rows for cell in row[1:])
    unit = find_unit(" ".join(headers)) or find_unit(table.title) or find_unit(cells) or table.unit_hint
    chart = Chart(kind, headers, rows, table.title, table.source, unit)
    if kind != "garment_measurements":
        return chart

    confidence = HTML_CONFIDENCE if table.source == "html" else IMAGE_CONFIDENCE
    guessed = unit is None
    if unit is None:
        unit = _guess_unit(headers, rows)
        confidence = min(confidence, 0.4)
    chart.unit = unit
    for row in rows:
        found: dict[str, Any] = {}
        for header, cell in zip(headers[1:], row[1:], strict=True):
            name = measurement_for(header)
            read = _value_in(cell, find_unit(header) or unit)
            if name is None or name in found or name not in garment_fields or read is None:
                continue
            value, used_unit = read
            if value <= 0:
                continue
            centimetres = to_cm(value, used_unit)
            if name in ("pit_to_pit_cm", "hem_width_cm") and _CIRCUMFERENCE.search(header):
                centimetres = circ_to_flat(centimetres)
            found[name] = Measurement(
                round(centimetres, 2), "listing", confidence, value, used_unit
            ).to_dict()
        if found:
            chart.sizes[row[0]] = found
    if guessed:
        chart.title = f"{chart.title} (unit not stated, assumed {unit})".strip()
    return chart


def _guess_unit(headers: list[str], rows: list[list[str]]) -> Unit:
    """No unit anywhere. A shirt is 60 to 80 cm or 24 to 32 inches long, so the length decides."""
    for name, limit in (("length_cm", 45.0), ("pit_to_pit_cm", 33.0)):
        for index, header in enumerate(headers[1:], start=1):
            if measurement_for(header) == name:
                values = [v for row in rows if (v := parse_number(row[index])) is not None]
                if values:
                    return "in" if sum(values) / len(values) < limit else "cm"
    return "cm"
