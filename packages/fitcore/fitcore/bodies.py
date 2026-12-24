from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from fitcore.errors import InvalidInput
from fitcore.measurements import Measurement, Measurements

BODY_FIELDS = (
    "height_cm",
    "chest_circ_cm",
    "waist_circ_cm",
    "hips_circ_cm",
    "shoulder_width_cm",
    "arm_length_cm",
)
PRESET_CONFIDENCE = 0.4


@lru_cache(maxsize=1)
def load_presets() -> dict[str, Any]:
    path = Path(__file__).parent / "config" / "body_presets.json"
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def get_preset(preset_id: str) -> dict[str, Any]:
    for preset in load_presets()["presets"]:
        if preset["id"] == preset_id:
            return dict(preset)
    raise InvalidInput(
        "unknown_preset",
        "There is no body preset with this id",
        {"supported": [p["id"] for p in load_presets()["presets"]]},
    )


def resolve_body(preset_id: str, overrides: dict[str, float]) -> Measurements:
    """Combine a preset with the user's values.

    Shoulder width and arm length follow the user's height when they are not given.
    """
    preset = get_preset(preset_id)
    base = preset["measurements"]
    ranges = preset["ranges"]
    out_of_range = {}
    for name, value in overrides.items():
        if name not in BODY_FIELDS:
            raise InvalidInput("unknown_measurement", f"Unknown body measurement {name!r}", {"field": name})
        low, high = ranges[name]
        if not low <= value <= high:
            out_of_range[name] = {"minimum": low, "maximum": high}
    if out_of_range:
        raise InvalidInput(
            "body_out_of_range",
            "Some measurements are outside the range this preset can reach",
            {"fields": out_of_range},
        )
    scale = overrides.get("height_cm", base["height_cm"]) / base["height_cm"]
    result: Measurements = {}
    for name in BODY_FIELDS:
        if name in overrides:
            result[name] = Measurement(float(overrides[name]), "user", 1.0)
            continue
        value = base[name]
        if name in ("shoulder_width_cm", "arm_length_cm"):
            low, high = ranges[name]
            value = min(max(value * scale, low), high)
        result[name] = Measurement(round(value, 1), "template_default", PRESET_CONFIDENCE)
    return result
