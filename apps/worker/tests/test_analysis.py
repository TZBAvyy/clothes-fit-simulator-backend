from __future__ import annotations

import numpy as np
import pytest

pytest.importorskip("igl")
trimesh = pytest.importorskip("trimesh")

from gpu_worker.analysis import (
    analyse,
    fit_score,
    load_config,
    rest_lengths,
    signed_gap,
    unique_edges,
    vertex_strain,
)
from gpu_worker.meshes import VERTEX_FIELDS, write_glb, write_vertex_data


def tube(radius, rings=30, around=40, low=80.0, high=140.0):
    """An open tube, as a stand-in for a shirt."""
    angle = np.linspace(0, 2 * np.pi, around, endpoint=False)
    heights = np.linspace(low, high, rings)
    vertices = np.array([[radius * np.cos(a), y, radius * np.sin(a)] for y in heights for a in angle])
    faces = []
    for r in range(rings - 1):
        for i in range(around):
            a, b = r * around + i, r * around + (i + 1) % around
            faces += [[a, a + around, b], [b, a + around, b + around]]
    return vertices, np.array(faces)


def body(radius=14.0):
    mesh = trimesh.creation.cylinder(radius=radius, height=170, sections=64)
    turn = trimesh.transformations.rotation_matrix(-np.pi / 2, [1, 0, 0])
    mesh.apply_transform(turn)
    mesh.apply_translation([0, 85, 0])
    return np.asarray(mesh.vertices), np.asarray(mesh.faces)


def test_gap_is_positive_outside_and_negative_inside():
    vertices, faces = body()
    gap = signed_gap(np.array([[20.0, 100, 0], [10.0, 100, 0]]), vertices, faces)
    assert gap == pytest.approx([6.0, -4.0], abs=0.1)


def test_strain_of_a_known_stretch():
    vertices, faces = tube(15.0)
    edges = unique_edges(faces)
    rest = rest_lengths(vertices, edges, {})
    assert vertex_strain(vertices, edges, rest) == pytest.approx(0.0, abs=1e-12)
    assert vertex_strain(vertices * 1.1, edges, rest) == pytest.approx(0.1)


def test_saved_seam_lengths_replace_box_mesh_lengths():
    vertices, faces = tube(15.0)
    edges = unique_edges(faces)
    a, b = (int(i) for i in edges[0])
    plain = rest_lengths(vertices, edges, {})
    seams = rest_lengths(vertices, edges, {(b, a): 9.0})  # the saved order can be either way round
    assert seams[0] == 9.0
    assert np.array_equal(plain[1:], seams[1:])


def test_score_has_the_agreed_signs():
    c = load_config()
    full_tight, full_loose = c["strain_full_tight"], c["gap_full_loose_cm"]
    score = fit_score(np.array([0.0, full_tight, 0.0, 1.0]), np.array([0.3, 0.3, full_loose, 0.0]))
    assert score == pytest.approx([0, 1, -1, 1])
    assert c["status"] == "provisional"


def test_regions_tell_tight_from_loose():
    body_vertices, body_faces = body()
    levels = {"hips": 90.0, "waist": 105.0, "chest": 122.0, "shoulder": 138.0}
    names = ["torso_front"] * len(tube(1)[0])
    regions = {}
    for name, flat_radius, worn_radius in (("tight", 13.0, 14.3), ("loose", 20.0, 20.0)):
        flat, faces = tube(flat_radius)
        worn, _ = tube(worn_radius)
        regions[name] = analyse(worn, flat, faces, {}, names, body_vertices, body_faces, levels)[3]
    assert regions["tight"]["chest"]["strain"]["mean"] > regions["loose"]["chest"]["strain"]["mean"] + 0.03
    assert regions["loose"]["chest"]["gap_cm"]["mean"] > regions["tight"]["chest"]["gap_cm"]["mean"] + 5
    assert regions["tight"]["chest"]["score"]["mean"] > 0 > regions["loose"]["chest"]["score"]["mean"]
    assert regions["tight"]["sleeves"]["score"] is None


def test_glb_keeps_vertex_order(tmp_path):
    vertices, faces = tube(15.0)
    vertices = np.random.default_rng(1).permutation(vertices)  # an order no exporter would choose
    write_glb(tmp_path / "garment.glb", vertices, faces)
    loaded = trimesh.load(tmp_path / "garment.glb", force="mesh", process=False)
    assert np.asarray(loaded.vertices) * 100 == pytest.approx(vertices, abs=1e-3)
    assert np.array_equal(loaded.faces, faces)


def test_vertex_data_layout(tmp_path):
    arrays = [np.arange(5) + 10.0 * i for i in range(3)]
    write_vertex_data(tmp_path / "data.bin", *arrays)
    data = np.fromfile(tmp_path / "data.bin", dtype="<f4").reshape(len(VERTEX_FIELDS), -1)
    assert np.array_equal(data, np.stack(arrays))
