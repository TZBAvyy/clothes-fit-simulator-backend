"""The finished pattern file is measured here on its own, without the garment class's help."""

from __future__ import annotations

import json
from dataclasses import replace

import numpy as np
import pytest

pytest.importorskip("pygarment")
pytest.importorskip("igl")

from fitcore.garments import get_garment
from fitcore.measurements import Measurement
from garments import PATTERNS
from garments.placement import DEFAULT_PLACEMENT

SHIRTS = {
    "regular": (52, 72, 45, 21),
    "tight": (42, 65, 38, 18),
    "oversized": (65, 75, 62, 24),
    "long_sleeve": (52, 72, 45, 62),
    "cap_sleeve": (40, 60, 34, 8),
    "very_wide": (80, 80, 70, 25),
}


def complete(pit, length, shoulder, sleeve, **extra):
    values = {
        "pit_to_pit_cm": pit,
        "length_cm": length,
        "shoulder_width_cm": shoulder,
        "sleeve_length_cm": sleeve,
        **extra,
    }
    full = get_garment("tshirt").complete({k: Measurement(v, "user", 1) for k, v in values.items()})
    return {name: item.value for name, item in full.items()}


def write_pattern(folder, values, placement=DEFAULT_PLACEMENT):
    shirt = PATTERNS["tshirt"]("shirt", values, placement)
    shirt.assembly().serialize(folder, to_subfolder=False, with_3d=False, with_text=False, view_ids=False)
    return json.loads((folder / "shirt_specification.json").read_text())["pattern"]


def edge_points(panel, edge, count=200):
    """Points along an edge. The file stores curve controls relative to the edge."""
    start, end = (np.array(panel["vertices"][i], dtype=float) for i in edge["endpoints"])
    if "curvature" not in edge:
        return np.linspace(start, end, 2)
    along = end - start
    across = np.array([-along[1], along[0]])
    c1, c2 = (start + x * along + y * across for x, y in edge["curvature"]["params"])
    t = np.linspace(0, 1, count)[:, None]
    return (1 - t) ** 3 * start + 3 * (1 - t) ** 2 * t * c1 + 3 * (1 - t) * t**2 * c2 + t**3 * end


def length(points):
    return float(np.linalg.norm(np.diff(points, axis=0), axis=1).sum())


def measure_file(pattern):
    front, sleeve = pattern["panels"]["torso_front"], pattern["panels"]["sleeve_front_r"]
    corners = np.array(front["vertices"])
    heights = np.unique(corners[:, 1].round(6))
    hem, pit, tip, neck = (corners[np.isclose(corners[:, 1], y, atol=1e-5)] for y in heights)
    lines = [edge_points(sleeve, e) for e in sleeve["edges"] if "curvature" not in e]
    top = max(v[1] for v in sleeve["vertices"])
    overarm = next(line for line in lines if np.allclose(line[:, 1], top))
    curve = next(
        edge_points(front, e)
        for e in front["edges"]
        if set(map(tuple, neck)) == {tuple(front["vertices"][i]) for i in e["endpoints"]}
    )
    cuff_x = max(abs(v[0]) for v in sleeve["vertices"])
    cuff = [v for v in sleeve["vertices"] if np.isclose(abs(v[0]), cuff_x)]
    return {
        "pit_to_pit_cm": np.ptp(pit[:, 0]),
        "hem_width_cm": np.ptp(hem[:, 0]),
        "shoulder_width_cm": np.ptp(tip[:, 0]),
        "neck_width_cm": np.ptp(neck[:, 0]),
        "length_cm": heights[3] - heights[0],
        "armhole_depth_cm": heights[2] - heights[1],
        "neck_drop_cm": heights[3] - curve[:, 1].min(),
        "sleeve_length_cm": length(overarm),
        "sleeve_opening_cm": np.ptp([v[1] for v in cuff]),
    }


@pytest.mark.parametrize("name", SHIRTS)
def test_pattern_measures_what_was_asked(tmp_path, name):
    values = complete(*SHIRTS[name])
    built = measure_file(write_pattern(tmp_path, values))
    assert set(built) == set(values)
    for field, wanted in values.items():
        assert built[field] == pytest.approx(wanted, abs=0.5), field


def test_optional_measurements_are_used(tmp_path):
    extra = {"hem_width_cm": 58.0, "sleeve_opening_cm": 15.0, "armhole_depth_cm": 25.0, "neck_width_cm": 20.0}
    built = measure_file(write_pattern(tmp_path, complete(52, 72, 45, 21, neck_drop_cm=12.0, **extra)))
    for field, wanted in {**extra, "neck_drop_cm": 12.0}.items():
        assert built[field] == pytest.approx(wanted, abs=0.5), field


@pytest.mark.parametrize("name", SHIRTS)
def test_sleeve_cap_is_as_long_as_the_armhole(tmp_path, name):
    pattern = write_pattern(tmp_path, complete(*SHIRTS[name]))
    joined = 0
    for first, second in pattern["stitches"]:
        lengths = []
        for side in (first, second):
            panel = pattern["panels"][side["panel"]]
            lengths.append(length(edge_points(panel, panel["edges"][side["edge"]])))
        assert lengths[0] == pytest.approx(lengths[1], abs=0.05)
        joined += {first["panel"][:6], second["panel"][:6]} == {"torso_", "sleeve"}
    assert joined == 4


def test_the_body_never_changes_panel_sizes(tmp_path):
    values = complete(*SHIRTS["regular"])
    other = replace(
        DEFAULT_PLACEMENT, neck_y=110.0, arm_angle_deg=30.0, arm_centre=(40.0, 95.0), arm_half_thickness=9.0
    )
    shapes, positions = [], []
    for i, placement in enumerate((DEFAULT_PLACEMENT, other)):
        (tmp_path / str(i)).mkdir()
        panels = write_pattern(tmp_path / str(i), values, placement)["panels"]
        shapes.append({name: (p["vertices"], p["edges"]) for name, p in panels.items()})
        positions.append({name: p["translation"] for name, p in panels.items()})
    assert shapes[0] == shapes[1]
    assert positions[0] != positions[1]


def test_panels_have_the_labels_the_simulator_uses(tmp_path):
    panels = write_pattern(tmp_path, complete(*SHIRTS["regular"]))["panels"]
    assert {p["label"] for n, p in panels.items() if n.startswith("torso")} == {"body"}
    assert {p["label"] for n, p in panels.items() if n.startswith("sleeve")} == {"arm"}


@pytest.mark.parametrize("name", ["regular", "long_sleeve", "cap_sleeve"])
def test_box_mesh_builds(tmp_path, name):
    from pygarment.meshgen.boxmeshgen import BoxMesh

    write_pattern(tmp_path, complete(*SHIRTS[name]))
    mesh = BoxMesh(tmp_path / "shirt_specification.json", 2.0)
    mesh.load()
    assert len(mesh.vertices) > 500
    assert np.isfinite(np.array(mesh.vertices)).all()
