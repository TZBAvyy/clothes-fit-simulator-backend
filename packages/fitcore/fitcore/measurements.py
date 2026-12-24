from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Optional

SOURCES = ("listing", "user", "template_default")


@dataclass(frozen=True)
class Measurement:
    value: float
    source: str
    confidence: float
    original_value: Optional[float] = None
    original_unit: Optional[str] = None

    def __post_init__(self) -> None:
        if self.source not in SOURCES:
            raise ValueError(f"Unknown measurement source: {self.source!r}")
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("Confidence must be between 0 and 1")

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v is not None}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Measurement:
        return cls(
            value=float(data["value"]),
            source=data["source"],
            confidence=float(data["confidence"]),
            original_value=data.get("original_value"),
            original_unit=data.get("original_unit"),
        )


Measurements = dict[str, Measurement]
