from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, HttpUrl, StringConstraints

Source = Literal["listing", "user", "template_default"]
JobStatus = Literal["queued", "running", "succeeded", "failed"]
ListingStatus = Literal[
    "extracting",
    "needs_confirmation",
    "needs_screenshot",
    "needs_garment_measurements",
    "unsupported_garment",
    "failed",
    "confirmed",
]
SizeName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)]
Centimetres = Annotated[float, Field(gt=0, lt=400, allow_inf_nan=False)]
# SQLite drops the time zone. Put it back, or a browser reads the time as local.
UtcTime = Annotated[datetime, AfterValidator(lambda t: t if t.tzinfo else t.replace(tzinfo=UTC))]
Label = Literal["too_tight", "tight", "fitted", "relaxed", "loose", "no_data"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ErrorOut(BaseModel):
    code: str = Field(examples=["unsupported_garment"])
    message: str
    details: dict[str, Any] = {}


class MeasurementOut(BaseModel):
    value: float = Field(description="Centimetres")
    source: Source
    confidence: float = Field(ge=0, le=1)
    original_value: float | None = None
    original_unit: str | None = None


class Fabric(Strict):
    composition: dict[str, float] = Field(default={}, description="Fibre name to percent", max_length=12)
    stretch_percent: float | None = Field(default=None, ge=0, le=200)


class JobOut(BaseModel):
    id: str
    kind: Literal["extract", "drape"]
    status: JobStatus
    stage: str | None = Field(description="For a drape: pattern, body, simulation, analysis")
    error: ErrorOut | None


class ListingUrlIn(Strict):
    url: HttpUrl


class ListingManualIn(Strict):
    garment_type: str = Field(max_length=40, examples=["tshirt"])
    sizes: dict[SizeName, dict[str, Centimetres]] = Field(
        min_length=1,
        max_length=30,
        description="Size name to measurements in cm",
        examples=[
            {"M": {"pit_to_pit_cm": 52, "length_cm": 72, "shoulder_width_cm": 45, "sleeve_length_cm": 21}}
        ],
    )
    fabric: Fabric = Fabric()
    title: str | None = Field(default=None, max_length=300)


class ListingPatchIn(Strict):
    garment_type: str | None = Field(default=None, max_length=40)
    sizes: dict[SizeName, dict[str, Centimetres | None] | None] | None = Field(
        default=None,
        max_length=30,
        description="Values to change, in cm. null removes a measurement or a whole size.",
    )
    fabric: Fabric | None = None
    confirm: bool = Field(default=False, description="Accept the measurements so that fits can use them")


class FlagOut(BaseModel):
    code: str
    size: str
    field: str
    message: str


class ChartOut(BaseModel):
    kind: Literal["garment_measurements", "body_size_chart", "unknown"]
    source: Literal["html", "image", "text"]
    unit: str | None
    title: str | None
    columns: list[str]
    rows: list[list[str]]


class ListingOut(BaseModel):
    id: str
    origin: Literal["url", "screenshot", "manual"]
    url: str | None
    status: ListingStatus
    garment_type: str | None
    title: str | None
    sizes: dict[str, dict[str, MeasurementOut]]
    missing: dict[str, list[str]] = Field(description="Required measurements each size still lacks")
    flags: list[FlagOut] = Field(description="Likely mistakes for the user to check")
    fabric: Fabric
    tables: list[ChartOut] = Field(description="Tables found, including body size charts")
    job: JobOut | None
    created_at: UtcTime


class RangeOut(BaseModel):
    minimum: float
    maximum: float


class PresetOut(BaseModel):
    id: str
    label: str
    measurements: dict[str, float]
    ranges: dict[str, RangeOut]


class BodyIn(Strict):
    preset_id: str = Field(max_length=40, examples=["male_average"])
    height_cm: Centimetres | None = None
    chest_circ_cm: Centimetres | None = None
    waist_circ_cm: Centimetres | None = None
    hips_circ_cm: Centimetres | None = None
    shoulder_width_cm: Centimetres | None = Field(
        default=None, description="Straight across, from one outer shoulder edge to the other"
    )
    arm_length_cm: Centimetres | None = Field(
        default=None, description="Straight line from the shoulder edge to the thinnest part of the wrist"
    )


class BodyOut(BaseModel):
    id: str
    preset_id: str
    measurements: dict[str, MeasurementOut]
    achieved: dict[str, float] | None = Field(
        description="What the mannequin reached. Filled after the first real drape of this body."
    )
    created_at: UtcTime


class FitIn(Strict):
    listing_id: str = Field(max_length=36)
    size: SizeName
    body_id: str = Field(max_length=36)


class EaseRegionOut(BaseModel):
    label: Label
    reason: str | None = Field(default=None, description="Why there is no label")
    garment_circ_cm: float | None = None
    body_circ_cm: float | None = None
    ease_cm: float | None = None
    required_stretch: float | None = Field(default=None, description="Fraction: 0.045 is 4.5%")
    garment_cm: float | None = None
    body_cm: float | None = None
    difference_cm: float | None = None
    confidence: float
    uses_template_default: bool


class EaseOut(BaseModel):
    regions: dict[Literal["chest", "waist", "hips", "shoulder", "sleeve"], EaseRegionOut]
    stretch_percent: float
    stretch_source: str
    thresholds_status: str


class StatOut(BaseModel):
    mean: float
    p95: float


class DrapeRegionOut(BaseModel):
    vertices: int
    score: StatOut | None = Field(description="-1 loose, 0 fitted, +1 tight")
    gap_cm: StatOut | None
    strain: StatOut | None = Field(description="Relative, not a force or pressure")


class VertexDataOut(BaseModel):
    file: str
    vertex_count: int
    fields: list[str]
    dtype: str
    byte_order: str
    layout: str


class DrapeOut(BaseModel):
    is_simulated: bool = Field(description="False for the fixture of the fake simulator")
    simulator: str
    warnings: list[str]
    regions: dict[str, DrapeRegionOut]
    thresholds_status: str
    vertex_data: VertexDataOut
    body: dict[str, dict[str, float]] | None
    garment: dict[str, dict[str, float]] | None
    timing: dict[str, float | None] | None
    urls: dict[str, str]


class FitOut(BaseModel):
    id: str
    listing_id: str
    body_id: str
    size: str
    ease: EaseOut
    job: JobOut | None
    drape: DrapeOut | None
    created_at: UtcTime


class HealthOut(BaseModel):
    status: Literal["ok", "degraded"]
    checks: dict[str, bool] = {}
