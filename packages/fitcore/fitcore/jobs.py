"""Messages between the API and the workers.

Both sides run different Python versions, so a message is plain JSON and names its function as
a string. It holds ids and storage keys only: measurements stay in storage.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Any

from fitcore import PIPELINE_VERSION
from fitcore.measurements import Measurements

EXTRACT_QUEUE = "extract"
DRAPE_QUEUE = "drape"
EXTRACT_FUNCTION = "fitapi.extraction.job.run_extraction"
DRAPE_FUNCTION = "gpu_worker.jobs.run_drape"

DRAPE_STAGES = ("pattern", "body", "simulation", "analysis")
MAX_RETRIES = 2

REQUEST_FILE = "request.json"
RESULT_FILE = "result.json"
ERROR_FILE = "error.json"
DRAPE_FILES = {
    "garment.glb": "model/gltf-binary",
    "body.glb": "model/gltf-binary",
    "vertex_data.bin": "application/octet-stream",
    "result.json": "application/json",
}


@dataclass(frozen=True)
class JobMessage:
    job_id: str
    prefix: str  # storage folder holding request.json; outputs go to the same folder
    schema_version: int = 1

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> JobMessage:
        if data.get("schema_version") != 1:
            raise ValueError("Unsupported job message version; rebuild the worker and the API together")
        return cls(job_id=str(data["job_id"]), prefix=str(data["prefix"]))


def drape_request(
    garment_type: str,
    garment: Measurements,
    preset_id: str,
    body: Measurements,
    fabric: dict[str, Any],
    simulator: str,
) -> dict[str, Any]:
    """The full input of a drape. `garment` must be complete, so that defaults are hashed too."""
    return {
        "garment_type": garment_type,
        "garment": {name: round(m.value, 3) for name, m in sorted(garment.items())},
        "body": {
            "preset_id": preset_id,
            "measurements": {name: round(m.value, 3) for name, m in sorted(body.items())},
        },
        "fabric": fabric,
        "simulator": simulator,
        "pipeline_version": PIPELINE_VERSION,
    }


def drape_cache_key(request: dict[str, Any]) -> str:
    text = json.dumps(request, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
