"""Gap and strain of a draped garment. Input lengths are in cm."""

from __future__ import annotations

import json
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

import igl
import numpy as np

REGIONS = ("chest", "waist", "hips", "shoulders", "sleeves")


@lru_cache(maxsize=1)
def load_config() -> dict[str, Any]:
    path = Path(__file__).parent / "config" / "analysis.json"
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def unique_edges(faces: np.ndarray) -> np.ndarray:
    edges = np.vstack([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [0, 2]]])
    return np.unique(np.sort(edges, axis=1), axis=0)


def edge_lengths(vertices: np.ndarray, edges: np.ndarray) -> np.ndarray:
    return np.asarray(np.linalg.norm(vertices[edges[:, 0]] - vertices[edges[:, 1]], axis=1))


def rest_lengths(
    box_vertices: np.ndarray, edges: np.ndarray, seam_lengths: dict[tuple[int, int], float]
) -> np.ndarray:
    """Length of each edge in the flat pattern.

    Panels are flat in the box mesh, so its edges already have their rest length, except next to
    seams: joining the panels moved those vertices, so the saved original lengths replace them.
    """
    lengths = edge_lengths(box_vertices, edges)
    saved = {(min(a, b), max(a, b)): length for (a, b), length in seam_lengths.items()}
    for i, (a, b) in enumerate(edges):
        original = saved.get((int(a), int(b)))
        if original is not None:
            lengths[i] = original
    return lengths


def vertex_strain(
    draped: np.ndarray, edges: np.ndarray, rest: np.ndarray, minimum_rest_cm: float = 1e-3
) -> np.ndarray:
    """Mean of (length - rest) / rest over the edges at each vertex."""
    valid = rest > minimum_rest_cm
    edges, rest = edges[valid], rest[valid]
    strain = (edge_lengths(draped, edges) - rest) / rest
    total, count = np.zeros(len(draped)), np.zeros(len(draped))
    for column in (0, 1):
        np.add.at(total, edges[:, column], strain)
        np.add.at(count, edges[:, column], 1)
    return total / np.maximum(count, 1)


def signed_gap(points: np.ndarray, body_vertices: np.ndarray, body_faces: np.ndarray) -> np.ndarray:
    """Distance to the body surface: positive outside, negative inside."""
    distance = igl.signed_distance(
        np.asfortranarray(points, dtype=np.float64),
        np.asfortranarray(body_vertices, dtype=np.float64),
        np.asfortranarray(body_faces, dtype=np.int64),
    )[0]
    return np.asarray(distance)


def fit_score(strain: np.ndarray, gap: np.ndarray) -> np.ndarray:
    """-1 loose, 0 fitted, +1 tight. Provisional thresholds."""
    c = load_config()
    tight = (strain - c["strain_dead_zone"]) / (c["strain_full_tight"] - c["strain_dead_zone"])
    loose = (gap - c["gap_fitted_cm"]) / (c["gap_full_loose_cm"] - c["gap_fitted_cm"])
    return np.asarray(np.clip(tight, 0, 1) - np.clip(loose, 0, 1))


def sleeve_vertices(segmentation: Sequence[str], edges: np.ndarray) -> np.ndarray:
    """Which vertices belong to a sleeve. Seam vertices follow the majority of their neighbours."""
    named = np.array(
        [0 if s.startswith("stitch") else (1 if s.startswith("sleeve") else -1) for s in segmentation]
    )
    votes = np.zeros(len(named))
    np.add.at(votes, edges[:, 0], named[edges[:, 1]])
    np.add.at(votes, edges[:, 1], named[edges[:, 0]])
    return np.where(named == 0, votes > 0, named > 0)


def region_masks(
    draped: np.ndarray, is_sleeve: np.ndarray, levels: dict[str, float]
) -> dict[str, np.ndarray]:
    band = load_config()["band_half_height_cm"]
    y = draped[:, 1]
    masks = {name: ~is_sleeve & (np.abs(y - levels[name]) <= band) for name in ("chest", "waist", "hips")}
    masks["shoulders"] = ~is_sleeve & (y >= levels["shoulder"] - 3)
    masks["sleeves"] = is_sleeve
    return masks


def summarise(values: np.ndarray, mask: np.ndarray) -> Optional[dict[str, float]]:
    chosen = values[mask]
    return {"mean": round(float(chosen.mean()), 4), "p95": round(float(np.percentile(chosen, 95)), 4)}


def analyse(
    draped: np.ndarray,
    box_vertices: np.ndarray,
    faces: np.ndarray,
    seam_lengths: dict[tuple[int, int], float],
    segmentation: Sequence[str],
    body_vertices: np.ndarray,
    body_faces: np.ndarray,
    levels: dict[str, float],
) -> tuple[np.ndarray, np.ndarray, np.ndarray, dict[str, Any]]:
    """Return score, gap and strain per vertex, and a summary per region."""
    if not len(draped) == len(box_vertices) == len(segmentation):
        raise ValueError("The meshes do not share one vertex order")
    edges = unique_edges(faces)
    strain = vertex_strain(draped, edges, rest_lengths(box_vertices, edges, seam_lengths))
    gap = signed_gap(draped, body_vertices, body_faces)
    score = fit_score(strain, gap)
    regions: dict[str, Any] = {}
    for name, mask in region_masks(draped, sleeve_vertices(segmentation, edges), levels).items():
        if mask.sum() < load_config()["minimum_region_vertices"]:
            regions[name] = {"vertices": int(mask.sum()), "score": None, "gap_cm": None, "strain": None}
            continue
        regions[name] = {
            "vertices": int(mask.sum()),
            "score": summarise(score, mask),
            "gap_cm": summarise(gap, mask),
            "strain": summarise(strain, mask),
        }
    return score, gap, strain, regions
