"""Real simulations. Skipped by default: run with `-m gpu` on a GPU, or `-m cpu_sim` to wait for a CPU."""

from __future__ import annotations

import json

import numpy as np
import pytest

from gpu_worker.meshes import VERTEX_FIELDS


def drape(pit, folder, measurements=None, **options):
    from gpu_worker.smoke import tshirt_request
    from gpu_worker.warp_simulator import WarpSimulator

    folder.mkdir()
    stages = []
    request = tshirt_request(pit, **(measurements or {}))
    result = WarpSimulator(**options).drape(request, folder, stages.append)
    assert stages == ["pattern", "body", "simulation", "analysis"]
    return result


def check_files(result, folder):
    import trimesh

    from gpu_worker.analysis import signed_gap

    json.dumps(result, allow_nan=False)
    assert result["is_simulated"] is True
    garment = trimesh.load(folder / "garment.glb", force="mesh", process=False)
    body = trimesh.load(folder / "body.glb", force="mesh", process=False)
    data = np.fromfile(folder / "vertex_data.bin", dtype="<f4").reshape(len(VERTEX_FIELDS), -1)
    assert len(garment.vertices) == data.shape[1] == result["vertex_data"]["vertex_count"]
    assert np.isfinite(data).all()
    assert 1.4 < np.ptp(body.vertices[:, 1]) < 2.1  # metres
    # The gap in the data matches the meshes, so vertex order and alignment are both right.
    gap = signed_gap(garment.vertices * 100, body.vertices * 100, body.faces)
    assert gap == pytest.approx(data[1], abs=0.01)


@pytest.mark.gpu
def test_tighter_strains_more_and_looser_stands_off_more(tmp_path):
    shirts = {"tight": 46, "regular": 52, "loose": 62}
    results = {name: drape(pit, tmp_path / name) for name, pit in shirts.items()}
    for name, result in results.items():
        check_files(result, tmp_path / name)
    chest = {name: result["regions"]["chest"] for name, result in results.items()}
    assert chest["tight"]["strain"]["mean"] > chest["regular"]["strain"]["mean"]
    assert chest["loose"]["gap_cm"]["mean"] > chest["regular"]["gap_cm"]["mean"]
    assert chest["tight"]["score"]["mean"] > chest["loose"]["score"]["mean"]


@pytest.mark.cpu_sim
def test_one_real_drape_on_the_cpu(tmp_path):
    result = drape(52, tmp_path / "shirt", allow_cpu=True, resolution=2.0, timeout_seconds=1500)
    check_files(result, tmp_path / "shirt")
    assert result["warnings"] == []
    assert result["regions"]["chest"]["gap_cm"]["mean"] < 2


@pytest.mark.cpu_sim
def test_a_long_sleeve_is_not_left_stretched_along_the_arm(tmp_path):
    long = {"sleeve_length_cm": 50.0}
    result = drape(52, tmp_path / "shirt", long, allow_cpu=True, resolution=2.0, timeout_seconds=1500)
    assert result["regions"]["sleeves"]["strain"]["mean"] < 0.01
    assert result["collisions"]["body"] < 5


@pytest.mark.cpu_sim
def test_a_simulation_that_takes_too_long_is_stopped(tmp_path):
    from fitcore.errors import FitError

    with pytest.raises(FitError) as error:
        drape(52, tmp_path / "shirt", allow_cpu=True, timeout_seconds=8)
    assert error.value.code == "simulation_timeout"
