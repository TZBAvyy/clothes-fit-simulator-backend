"""Measurement schema for each supported garment type.

To add a type: subclass GarmentSchema, add it to GARMENTS, then add its pattern class to
apps/worker/garments/.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fitcore.errors import InvalidInput
from fitcore.measurements import Measurement, Measurements

TEMPLATE_CONFIDENCE = 0.3


@dataclass(frozen=True)
class Field:
    name: str
    required: bool
    minimum: float
    maximum: float
    description: str


class GarmentSchema:
    garment_type: str = ""
    fields: tuple[Field, ...] = ()

    def field(self, name: str) -> Field:
        for item in self.fields:
            if item.name == name:
                return item
        raise InvalidInput(
            "unknown_measurement", f"{self.garment_type} has no measurement {name!r}", {"field": name}
        )

    @property
    def required(self) -> list[str]:
        return [f.name for f in self.fields if f.required]

    def missing(self, measurements: Measurements) -> list[str]:
        return [name for name in self.required if name not in measurements]

    def defaults(self, measurements: Measurements) -> dict[str, float]:
        """Values for absent optional fields, derived only from the garment."""
        raise NotImplementedError

    def flags(self, measurements: Measurements) -> list[dict[str, Any]]:
        """Warnings for the user to check. They never change a value."""
        raise NotImplementedError

    def check_shape(self, values: dict[str, float]) -> None:
        """Raise InvalidInput if no pattern can be drawn from the values."""
        raise NotImplementedError

    def complete(self, measurements: Measurements) -> Measurements:
        missing = self.missing(measurements)
        if missing:
            raise InvalidInput(
                "missing_measurements", "Required garment measurements are missing", {"fields": missing}
            )
        full = dict(measurements)
        for name, value in self.defaults(measurements).items():
            if name not in full:
                full[name] = Measurement(round(value, 2), "template_default", TEMPLATE_CONFIDENCE)
        for name, item in full.items():
            spec = self.field(name)
            if not spec.minimum <= item.value <= spec.maximum:
                raise InvalidInput(
                    "measurement_out_of_range",
                    f"{name} must be between {spec.minimum:g} and {spec.maximum:g} cm",
                    {"field": name, "minimum": spec.minimum, "maximum": spec.maximum},
                )
        self.check_shape({name: item.value for name, item in full.items()})
        return full


class TShirtSchema(GarmentSchema):
    garment_type = "tshirt"
    fields = (
        Field("pit_to_pit_cm", True, 25, 100, "Flat chest width from armpit to armpit"),
        Field("length_cm", True, 30, 120, "High point of the shoulder to the hem"),
        Field("shoulder_width_cm", True, 25, 90, "Shoulder seam to shoulder seam across the back"),
        Field("sleeve_length_cm", True, 6, 90, "Shoulder seam to cuff along the top of the sleeve"),
        Field("hem_width_cm", False, 25, 110, "Flat width at the hem"),
        Field("sleeve_opening_cm", False, 6, 45, "Flat width of the cuff"),
        Field("armhole_depth_cm", False, 12, 45, "Vertical drop from the shoulder tip to the armpit"),
        Field("neck_width_cm", False, 12, 35, "Neck opening width at the shoulder seams"),
        Field("neck_drop_cm", False, 4, 30, "Shoulder neck point down to the front neckline"),
    )
    long_sleeve_from_cm = 40.0

    def defaults(self, measurements: Measurements) -> dict[str, float]:
        pit = measurements["pit_to_pit_cm"].value
        shoulder = measurements["shoulder_width_cm"].value
        sleeve = measurements["sleeve_length_cm"].value
        armhole = 9.0 + 0.26 * pit
        armhole = min(armhole, 0.45 * measurements["length_cm"].value)
        opening = 0.8 * armhole if sleeve < self.long_sleeve_from_cm else 0.45 * armhole
        return {
            "hem_width_cm": pit,
            "sleeve_opening_cm": max(opening, 7.0),
            "armhole_depth_cm": armhole,
            "neck_width_cm": min(max(13.0 + 0.1 * pit, 14.0), 0.55 * shoulder),
            "neck_drop_cm": 9.0,
        }

    def check_shape(self, values: dict[str, float]) -> None:
        problems = []
        if values["neck_width_cm"] > values["shoulder_width_cm"] - 6:
            problems.append("neck_width_cm")
        if values["armhole_depth_cm"] > values["length_cm"] - 12:
            problems.append("armhole_depth_cm")
        if values["neck_drop_cm"] > values["length_cm"] - 12:
            problems.append("neck_drop_cm")
        ratio = values["shoulder_width_cm"] / values["pit_to_pit_cm"]
        if not 0.5 <= ratio <= 1.25:
            problems.append("shoulder_width_cm")
        if problems:
            raise InvalidInput(
                "inconsistent_measurements",
                "These measurements cannot describe one T-shirt together",
                {"fields": problems},
            )

    def flags(self, measurements: Measurements) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []

        def flag(code: str, field: str, message: str) -> None:
            found.append({"code": code, "field": field, "message": message})

        for name, item in measurements.items():
            spec = self.field(name)
            if not spec.minimum <= item.value <= spec.maximum:
                flag("out_of_range", name, f"Expected {spec.minimum:g} to {spec.maximum:g} cm")
        pit = measurements.get("pit_to_pit_cm")
        shoulder = measurements.get("shoulder_width_cm")
        hem = measurements.get("hem_width_cm")
        if pit:
            too_wide_for_shoulder = shoulder is not None and pit.value > 1.65 * shoulder.value
            if pit.value > 80 or too_wide_for_shoulder:
                flag(
                    "possible_circumference",
                    "pit_to_pit_cm",
                    "This looks like a full circumference. A flat width is half of it.",
                )
            if hem and hem.value > 1.7 * pit.value:
                flag(
                    "possible_circumference",
                    "hem_width_cm",
                    "This looks like a full circumference. A flat width is half of it.",
                )
        length = measurements.get("length_cm")
        if pit and length and length.value < 0.8 * pit.value:
            flag("unusual_proportion", "length_cm", "The length is short for this chest width")
        return found


GARMENTS: dict[str, GarmentSchema] = {s.garment_type: s for s in (TShirtSchema(),)}


def get_garment(garment_type: str) -> GarmentSchema:
    try:
        return GARMENTS[garment_type]
    except KeyError:
        raise InvalidInput(
            "unsupported_garment",
            "This garment type is not supported yet",
            {"garment_type": garment_type, "supported": sorted(GARMENTS)},
        ) from None
