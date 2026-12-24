from __future__ import annotations

import ctypes
import json
import logging
import pickle
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import igl
import numpy as np
import yaml

from fitcore.errors import FitError
from garments import PATTERNS
from garments.placement import DEFAULT_PLACEMENT, Placement
from gpu_worker.analysis import analyse, load_config
from gpu_worker.body import Body, assets_dir, build_body
from gpu_worker.meshes import VERTEX_FIELDS, write_glb, write_vertex_data
from gpu_worker.simulator import StageReporter

log = logging.getLogger(__name__)
NAME = "garment"
# The other kinds of failure leave a usable shape, so they become warnings.
FATAL = {"crashes", "frame_timeout", "simulation_timeout", "gt_edges_creation", "fast_finish"}
MAX_MEAN_STRAIN = 0.25
_libc = ctypes.CDLL(None)


def _die_with_parent() -> None:
    """If the worker is killed, the simulation must not keep running on the GPU."""
    _libc.prctl(1, signal.SIGKILL)


@dataclass
class WarpSimulator:
    timeout_seconds: int = 900
    allow_cpu: bool = False
    resolution: float = 1.0
    max_steps: Optional[int] = None
    keep_folder: Optional[Path] = None
    name = "warp"

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> WarpSimulator:
        steps = env.get("SIM_MAX_STEPS", "")
        return cls(
            timeout_seconds=int(env.get("SIM_TIMEOUT_SECONDS", "900")),
            allow_cpu=env.get("SIM_ALLOW_CPU", "0") == "1",
            resolution=float(env.get("SIM_RESOLUTION", "1.0")),
            max_steps=int(steps) if steps else None,
        )

    def drape(self, request: dict[str, Any], out_dir: Path, report: StageReporter) -> dict[str, Any]:
        started = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="drape-") as temporary:
            folder = Path(temporary)
            try:
                return self._drape(request, folder, out_dir, report, started)
            finally:
                if self.keep_folder:
                    shutil.copytree(folder, self.keep_folder, dirs_exist_ok=True)

    def _drape(
        self, request: dict[str, Any], folder: Path, out_dir: Path, report: StageReporter, started: float
    ) -> dict[str, Any]:
        report("pattern")
        garment_class = PATTERNS[request["garment_type"]]
        # Drawn once at a neutral place to reject an impossible pattern before any slow work.
        # It is drawn again below, because the body decides where (never how big) the panels are.
        garment_class(NAME, request["garment"], DEFAULT_PLACEMENT)
        report("body")
        body = build_body(request["body"]["preset_id"], request["body"]["measurements"])
        arm_centre, arm_half_thickness = body.upper_arm()
        placement = Placement(
            neck_y=body.levels["neck"] + 4.0,
            arm_angle_deg=body.parameters["arm_pose_angle"],
            arm_centre=arm_centre,
            arm_half_thickness=arm_half_thickness,
            front_z=max(25.0, float(body.vertices_cm[:, 2].max()) + 6.0),
            back_z=min(-20.0, float(body.vertices_cm[:, 2].min()) - 4.0),
        )
        garment = garment_class(NAME, request["garment"], placement)
        (folder / "pattern").mkdir()
        garment.assembly().serialize(
            folder / "pattern", to_subfolder=False, with_3d=False, with_text=False, view_ids=False
        )
        (folder / "bodies").mkdir()
        body.save(folder / "bodies", "body")

        report("simulation")
        status = self._simulate(folder)
        report("analysis")
        return self._analyse(request, folder, out_dir, body, garment, status, started)

    def _simulate(self, folder: Path) -> dict[str, Any]:
        segmentation = "ggg_body_segmentation.json"
        shutil.copyfile(assets_dir() / "bodies" / segmentation, folder / "bodies" / segmentation)
        props = yaml.safe_load((Path(__file__).parent / "config" / "sim_props.yaml").read_text())
        config = props["sim"]["config"]
        config["resolution_scale"] = self.resolution
        config["max_sim_time"] = max(60, self.timeout_seconds - 120)
        if self.max_steps:
            config["max_sim_steps"] = self.max_steps
        texture = props["render"]["config"]["uv_texture"]
        texture["fabric_grain_texture_path"] = str(assets_dir() / "img" / "fabric_texture.png")
        (folder / "sim_props.yaml").write_text(yaml.safe_dump(props))
        system = {
            "output": str(folder / "out"),
            "datasets_path": "",
            "datasets_sim": "",
            "sim_configs_path": str(folder),
            "bodies_default_path": str(folder / "bodies"),
            "body_samples_path": "",
        }
        (folder / "system.json").write_text(json.dumps(system))
        settings = {"name": NAME, "sim_props": str(folder / "sim_props.yaml"), "allow_cpu": self.allow_cpu}
        (folder / "sim_request.json").write_text(json.dumps(settings))

        with open(folder / "sim.log", "wb") as output:
            try:
                process = subprocess.run(
                    [sys.executable, "-m", "gpu_worker.sim_runner", str(folder)],
                    cwd=folder,
                    stdout=output,
                    stderr=subprocess.STDOUT,
                    timeout=self.timeout_seconds,
                    preexec_fn=_die_with_parent,
                )
            except subprocess.TimeoutExpired:
                raise FitError("simulation_timeout", "The simulation took too long") from None
        status_file = folder / "sim_status.json"
        if process.returncode != 0 or not status_file.exists():
            tail = (folder / "sim.log").read_text(errors="replace")[-3000:]
            log.error("The simulation process exited with %s:\n%s", process.returncode, tail)
            # Not a FitError: this may be a passing GPU problem, so the job is retried.
            raise RuntimeError("The simulation process crashed")
        status: dict[str, Any] = json.loads(status_file.read_text())
        if status.get("error") == "gpu_unavailable":
            raise FitError("gpu_unavailable", "This worker has no usable NVIDIA GPU")
        fatal = sorted(FATAL.intersection(status["fails"]))
        if fatal:
            log.error(
                "Simulation failed (%s):\n%s", fatal, (folder / "sim.log").read_text(errors="replace")[-3000:]
            )
            raise FitError("simulation_failed", "The garment could not be simulated", {"fails": fatal})
        return status

    def _analyse(
        self,
        request: dict[str, Any],
        folder: Path,
        out_dir: Path,
        body: Body,
        garment: Any,
        status: dict[str, Any],
        started: float,
    ) -> dict[str, Any]:
        out = folder / "out" / NAME
        if not (out / f"{NAME}_sim.obj").exists():
            raise FitError("simulation_failed", "The simulation produced no mesh")
        draped, faces = igl.read_triangle_mesh(str(out / f"{NAME}_sim.obj"))
        box, box_faces = igl.read_triangle_mesh(str(out / f"{NAME}_boxmesh.obj"))
        if not np.isfinite(draped).all():
            raise FitError("simulation_failed", "The simulated mesh has invalid positions")
        if draped.shape != box.shape or not np.array_equal(faces, box_faces):
            raise RuntimeError("The draped mesh does not match its box mesh")
        # The files are local output of our own subprocess, so unpickling is safe.
        with open(out / f"{NAME}_orig_lens.pickle", "rb") as handle:
            seam_lengths = pickle.load(handle)
        segmentation = (out / f"{NAME}_sim_segmentation.txt").read_text().splitlines()

        # The simulator lifts a body that reaches below zero and moves the garment with it.
        lift = max(0.0, -float(body.vertices_cm[:, 1].min()))
        body_vertices = body.vertices_cm + [0.0, lift, 0.0]
        levels = {name: y + lift for name, y in body.levels.items()}
        score, gap, strain, regions = analyse(
            draped, box, faces, seam_lengths, segmentation, body_vertices, body.faces, levels
        )
        # A garment that never closed around the body keeps the huge seam gaps of its start position.
        if float(np.abs(strain).mean()) > MAX_MEAN_STRAIN:
            raise FitError("simulation_failed", "The garment did not close around the body")
        write_glb(out_dir / "garment.glb", draped, faces)
        write_glb(out_dir / "body.glb", body_vertices, body.faces)
        write_vertex_data(out_dir / "vertex_data.bin", score, gap, strain)

        built = garment.measure()
        return {
            "is_simulated": True,
            "simulator": self.name,
            "device": status["device"],
            "warnings": status["fails"],
            "regions": regions,
            "thresholds_status": load_config()["status"],
            "vertex_data": {
                "file": "vertex_data.bin",
                "vertex_count": len(draped),
                "fields": list(VERTEX_FIELDS),
                "dtype": "float32",
                "byte_order": "little",
                "layout": "one array per field, one after another",
            },
            "body": {"requested": body.requested, "achieved": body.achieved},
            "garment": {
                "requested": request["garment"],
                "built": {name: round(built[name], 2) for name in request["garment"]},
            },
            "collisions": {"body": status["body_collisions"], "self": status["self_collisions"]},
            "timing": {
                "simulation_seconds": round(status["seconds"], 1),
                "total_seconds": round(time.monotonic() - started, 1),
                "frames": status["frames"],
            },
        }
