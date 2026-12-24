from __future__ import annotations

from pathlib import Path

import numpy as np
import trimesh

VERTEX_FIELDS = ("score", "gap_cm", "strain")


def write_glb(path: Path, vertices_cm: np.ndarray, faces: np.ndarray) -> None:
    """Write metres. No texture coordinates, so the exporter has no reason to split vertices."""
    mesh = trimesh.Trimesh(vertices_cm / 100.0, faces, process=False, validate=False)
    path.write_bytes(trimesh.exchange.gltf.export_glb(trimesh.Scene(mesh), include_normals=True))


def write_vertex_data(path: Path, score: np.ndarray, gap: np.ndarray, strain: np.ndarray) -> None:
    """Three little-endian float32 arrays, one after another, in VERTEX_FIELDS order."""
    path.write_bytes(np.stack([score, gap, strain]).astype("<f4").tobytes())
