from __future__ import annotations

import numpy as np
import pytest
import yaml

pytest.importorskip("trimesh")
pytest.importorskip("scipy")

from fitcore.bodies import load_presets, resolve_body
from fitcore.errors import InvalidInput
from gpu_worker.body import assets_dir, build_body, girth, load_bases

if not (assets_dir() / "bodies").exists():
    pytest.skip("GarmentCode is not installed (GARMENTCODE_DIR)", allow_module_level=True)

PRESETS = [p["id"] for p in load_presets()["presets"]]


def values(preset_id, **overrides):
    return {name: m.value for name, m in resolve_body(preset_id, overrides).items()}


@pytest.mark.parametrize("preset_id", PRESETS)
def test_presets_reach_their_measurements(preset_id):
    body = build_body(preset_id, values(preset_id))
    for name, wanted in body.requested.items():
        assert body.achieved[name] == pytest.approx(wanted, abs=1.0), name


@pytest.mark.parametrize(
    "overrides",
    [
        {"chest_circ_cm": 110.0},
        {"waist_circ_cm": 72.0, "hips_circ_cm": 112.0},
        {"height_cm": 188.0, "arm_length_cm": 56.0},
        {"shoulder_width_cm": 47.0, "chest_circ_cm": 90.0},
    ],
)
def test_adjusted_bodies_are_within_a_centimetre(overrides):
    body = build_body("neutral_average", values("neutral_average", **overrides))
    for name, wanted in body.requested.items():
        assert body.achieved[name] == pytest.approx(wanted, abs=1.0), name


def test_topology_is_unchanged():
    body = build_body("male_average", values("male_average", chest_circ_cm=112.0))
    assert body.vertices_cm.shape == (23752, 3)
    assert np.array_equal(body.faces, load_bases().faces)


def test_girths_agree_with_an_independent_mesh_slice():
    import trimesh
    from scipy.spatial import ConvexHull

    body = build_body("neutral_average", values("neutral_average", waist_circ_cm=95.0))
    # The arms hang clear of the waist, so the slice can be cut from the whole body.
    mesh = trimesh.Trimesh(body.vertices_cm, body.faces, process=False)
    section = mesh.section(plane_origin=[0, body.levels["waist"], 0], plane_normal=[0, 1, 0])
    points = np.asarray(section.vertices)
    points = points[np.abs(points[:, 0]) < 25][:, [0, 2]]
    assert ConvexHull(points).area == pytest.approx(95.0, abs=1.0)


def test_mean_body_matches_the_authors_yaml():
    bases = load_bases()
    parameters = bases.yaml["mean_all"]
    level = parameters["height"] - parameters["head_l"] - parameters["vert_bust_line"]
    vertices = bases.vertices["mean_all"].copy()
    vertices[:, 1] -= vertices[:, 1].min()
    assert girth(vertices, bases.torso_faces, level) == pytest.approx(parameters["bust"], abs=1.0)


def test_unreachable_shape_is_rejected():
    wanted = {**values("female_slim"), "height_cm": 150.0, "waist_circ_cm": 160.0}
    with pytest.raises(InvalidInput) as error:
        build_body("female_slim", wanted)
    assert error.value.code == "body_unreachable"
    assert "waist_circ_cm" in error.value.details["fields"]


def test_saved_body_is_in_metres_with_a_matching_yaml(tmp_path):
    body = build_body("neutral_average", values("neutral_average", chest_circ_cm=108.0))
    body.save(tmp_path, "body")
    lines = (tmp_path / "body.obj").read_text().splitlines()
    points = np.array([line.split()[1:] for line in lines if line.startswith("v ")], dtype=float)
    assert np.ptp(points[:, 1]) == pytest.approx(body.achieved["height_cm"] / 100, abs=1e-3)
    parameters = yaml.safe_load((tmp_path / "body.yaml").read_text())["body"]
    assert set(parameters) == set(load_bases().yaml["mean_all"])
    assert parameters["bust"] == pytest.approx(108.0, abs=1.0)
