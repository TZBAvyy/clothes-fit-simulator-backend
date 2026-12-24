"""Runs one simulation in its own process: python -m gpu_worker.sim_runner <job folder>.

Only this module imports warp. It needs its own process because GarmentCode's frame timeout uses
SIGALRM, as RQ does, and because a crash inside CUDA must not take the worker down.
The current directory must hold system.json, which GarmentCode reads from there.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def keep_previous_positions(cloth_class: type) -> None:
    """Make GarmentCode's settling test work on CPU.

    It compares the positions of two frames. On CPU both are views of the same warp buffer, so
    every garment looks settled at the first test. Copying the older frame fixes that.
    """
    original = cloth_class.update

    def update(self, frame):
        self.current_verts = self.current_verts.copy()
        original(self, frame)

    cloth_class.update = update


def main(folder: Path) -> int:
    import warp as wp

    settings = json.loads((folder / "sim_request.json").read_text())
    wp.init()
    device = wp.get_device()
    if not device.is_cuda and not settings["allow_cpu"]:
        (folder / "sim_status.json").write_text(json.dumps({"error": "gpu_unavailable"}))
        return 0

    import pygarment.data_config as data_config
    from pygarment.meshgen.boxmeshgen import BoxMesh
    from pygarment.meshgen.garment import Cloth
    from pygarment.meshgen.sim_config import PathCofig
    from pygarment.meshgen.simulation import run_sim

    if not device.is_cuda:
        keep_previous_positions(Cloth)
    name = settings["name"]
    props = data_config.Properties(settings["sim_props"])
    props.set_section_stats(
        "sim", fails={}, sim_time={}, spf={}, fin_frame={}, body_collisions={}, self_collisions={}
    )
    props.set_section_stats("render", render_time={})
    paths = PathCofig(
        in_element_path=folder / "pattern",
        out_path=folder / "out",
        in_name=name,
        body_name="body",
        smpl_body=False,
        add_timestamp=False,
    )
    mesh = BoxMesh(paths.in_g_spec, props["sim"]["config"]["resolution_scale"])
    mesh.load()
    mesh.serialize(paths, store_panels=False, uv_config=props["render"]["config"]["uv_texture"])
    props.serialize(paths.element_sim_props)

    run_sim(mesh.name, props, paths, save_v_norms=False, store_usd=False, optimize_storage=False)

    # run_sim hides its own exceptions and records them here instead.
    stats = props["sim"]["stats"]
    status = {
        "fails": sorted(kind for kind, names in stats["fails"].items() if names),
        "device": str(device.name),
        "is_cuda": bool(device.is_cuda),
        "seconds": stats["sim_time"].get(name),
        "frames": stats["fin_frame"].get(name),
        "body_collisions": stats["body_collisions"].get(name),
        "self_collisions": stats["self_collisions"].get(name),
    }
    (folder / "sim_status.json").write_text(json.dumps(status))
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
