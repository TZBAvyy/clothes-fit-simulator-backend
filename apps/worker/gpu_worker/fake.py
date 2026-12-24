from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any

from fitcore.jobs import DRAPE_STAGES
from gpu_worker.simulator import StageReporter

FIXTURES = Path(__file__).parent / "fixtures"


class FakeSimulator:
    """Returns the same saved drape for every request. Its numbers do not describe the request."""

    name = "fake"

    def __init__(self, stage_seconds: float = 0.0):
        self.stage_seconds = stage_seconds

    def drape(self, request: dict[str, Any], out_dir: Path, report: StageReporter) -> dict[str, Any]:
        for stage in DRAPE_STAGES:
            report(stage)
            time.sleep(self.stage_seconds)
        for name in ("garment.glb", "body.glb", "vertex_data.bin"):
            shutil.copyfile(FIXTURES / name, out_dir / name)
        result: dict[str, Any] = json.loads((FIXTURES / "result.json").read_text(encoding="utf-8"))
        result["is_simulated"] = False
        result["simulator"] = self.name
        result["warnings"] = ["fixture_result"]
        # The fixture's body and garment belong to another request, so do not present them as this one.
        result["body"] = None
        result["garment"] = None
        result["timing"] = None
        return result
