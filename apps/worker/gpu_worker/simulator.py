from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any, Callable, Protocol

StageReporter = Callable[[str], None]


class Simulator(Protocol):
    """Turns a drape request into files.

    Writes garment.glb, body.glb and vertex_data.bin into `out_dir` and returns the content of
    result.json. Raises FitError for failures that a retry cannot fix.
    """

    name: str

    def drape(self, request: dict[str, Any], out_dir: Path, report: StageReporter) -> dict[str, Any]: ...


def simulator_from_env(env: Mapping[str, str]) -> Simulator:
    # Imported here so that the fake worker needs none of the 3D packages.
    name = env.get("SIMULATOR", "fake")
    if name == "fake":
        from gpu_worker.fake import FakeSimulator

        return FakeSimulator(float(env.get("FAKE_STAGE_SECONDS", "0.5")))
    if name == "warp":
        from gpu_worker.warp_simulator import WarpSimulator

        return WarpSimulator.from_env(env)
    raise ValueError(f"Unknown SIMULATOR: {name!r}")
