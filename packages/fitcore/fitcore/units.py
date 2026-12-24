from __future__ import annotations

CM_PER_INCH = 2.54


def to_cm(value: float, unit: str) -> float:
    if unit == "cm":
        return float(value)
    if unit == "in":
        return float(value) * CM_PER_INCH
    if unit == "mm":
        return float(value) / 10.0
    raise ValueError(f"Unknown unit: {unit!r}")


def flat_to_circ(flat_width_cm: float) -> float:
    """A flat width is half of the circumference: flat 50 is 100 around."""
    return 2.0 * flat_width_cm


def circ_to_flat(circumference_cm: float) -> float:
    return circumference_cm / 2.0
