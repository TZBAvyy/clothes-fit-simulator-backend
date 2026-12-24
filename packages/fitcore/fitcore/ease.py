"""Ease: how much bigger the garment is than the body. Needs no GPU, worker or network."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

from fitcore.garments import get_garment
from fitcore.measurements import Measurement, Measurements
from fitcore.units import flat_to_circ


@lru_cache(maxsize=1)
def load_thresholds() -> dict[str, Any]:
    path = Path(__file__).parent / "config" / "ease_thresholds.json"
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def ease_cm(garment_circ: float, body_circ: float) -> float:
    return garment_circ - body_circ


def required_stretch(garment_circ: float, body_circ: float) -> float:
    """Fraction the fabric must stretch to go around the body. 0.045 means 4.5%."""
    return max(0.0, (body_circ - garment_circ) / garment_circ)


def label_circumference(region: str, garment: float, body: float, stretch_percent: float) -> str:
    config = load_thresholds()
    limits = config["regions"][region]
    usable = max(
        stretch_percent / 100.0 * config["usable_stretch_fraction"], config["minimum_usable_stretch"]
    )
    ease = ease_cm(garment, body)
    if required_stretch(garment, body) > usable:
        return "too_tight"
    # Stretchy fabric is worn closer, so part of its stretch counts as ease.
    if ease < max(0.0, limits["tight_below"] - usable * garment):
        return "tight"
    if ease < limits["relaxed_from"]:
        return "fitted"
    if ease < limits["loose_from"]:
        return "relaxed"
    return "loose"


def label_difference(region: str, difference: float) -> str:
    limits = load_thresholds()["regions"][region]
    if difference < limits["too_tight_below"]:
        return "too_tight"
    if difference < limits["tight_below"]:
        return "tight"
    if difference < limits["relaxed_from"]:
        return "fitted"
    if difference < limits["loose_from"]:
        return "relaxed"
    return "loose"


def _provenance(*used: Measurement) -> dict[str, Any]:
    return {
        "confidence": round(min(m.confidence for m in used), 3),
        "uses_template_default": any(m.source == "template_default" for m in used),
    }


def _no_data(reason: str) -> dict[str, Any]:
    return {
        "label": "no_data",
        "reason": reason,
        "ease_cm": None,
        "required_stretch": None,
        "confidence": 0.0,
        "uses_template_default": False,
    }


def _circumference(
    region: str, garment_flat: float, body: Measurement, stretch: float, used: list[Measurement]
) -> dict[str, Any]:
    garment = flat_to_circ(garment_flat)
    return {
        "label": label_circumference(region, garment, body.value, stretch),
        "garment_circ_cm": round(garment, 2),
        "body_circ_cm": round(body.value, 2),
        "ease_cm": round(ease_cm(garment, body.value), 2),
        "required_stretch": round(required_stretch(garment, body.value), 4),
        **_provenance(*used, body),
    }


def _difference(region: str, garment: Measurement, body: Measurement) -> dict[str, Any]:
    difference = garment.value - body.value
    return {
        "label": label_difference(region, difference),
        "garment_cm": round(garment.value, 2),
        "body_cm": round(body.value, 2),
        "difference_cm": round(difference, 2),
        **_provenance(garment, body),
    }


def width_at_drop(garment: Measurements, drop_from_neck_cm: float) -> Optional[float]:
    """Flat torso width at a distance below the shoulder neck point, or None below the hem."""
    pit, hem = garment["pit_to_pit_cm"].value, garment["hem_width_cm"].value
    length = garment["length_cm"].value
    if drop_from_neck_cm > length:
        return None
    pit_drop = min(garment["armhole_depth_cm"].value + 4.0, length - 1.0)
    t = min(max((drop_from_neck_cm - pit_drop) / (length - pit_drop), 0.0), 1.0)
    return pit + t * (hem - pit)


def compute_ease(
    garment_type: str,
    garment_measurements: Measurements,
    body: Measurements,
    stretch_percent: Optional[float] = None,
) -> dict[str, Any]:
    config = load_thresholds()
    garment = get_garment(garment_type).complete(garment_measurements)
    stretch_source = "listing"
    if stretch_percent is None:
        stretch_percent = float(config["default_stretch_percent"][garment_type])
        stretch_source = "template_default"

    pit, hem = garment["pit_to_pit_cm"], garment["hem_width_cm"]
    regions: dict[str, Any] = {
        "chest": _circumference("chest", pit.value, body["chest_circ_cm"], stretch_percent, [pit])
    }
    height = body["height_cm"].value
    for region in ("waist", "hips"):
        width = width_at_drop(garment, config["body_levels"][f"{region}_drop"] * height)
        if width is None:
            regions[region] = _no_data("garment_ends_above")
        else:
            regions[region] = _circumference(
                region, width, body[f"{region}_circ_cm"], stretch_percent, [pit, hem]
            )
    regions["shoulder"] = _difference("shoulder", garment["shoulder_width_cm"], body["shoulder_width_cm"])
    sleeve = _difference("sleeve", garment["sleeve_length_cm"], body["arm_length_cm"])
    if sleeve["garment_cm"] < config["short_sleeve_below_arm_fraction"] * sleeve["body_cm"]:
        # A short sleeve is meant to end above the wrist, so the difference says nothing about fit.
        sleeve.update(label="no_data", reason="short_sleeve")
    regions["sleeve"] = sleeve

    return {
        "regions": regions,
        "stretch_percent": stretch_percent,
        "stretch_source": stretch_source,
        "thresholds_status": config["status"],
    }
