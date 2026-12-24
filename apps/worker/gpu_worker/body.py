"""Adjustable mannequin built from the GarmentCode mean bodies. All lengths are in cm."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
import trimesh
import yaml
from scipy.interpolate import PchipInterpolator
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import dijkstra
from scipy.spatial import ConvexHull

from fitcore.bodies import BODY_FIELDS, get_preset
from fitcore.errors import InvalidInput

BASES = ("mean_all", "mean_male", "mean_female")
GIRTHS = {"chest_circ_cm": "chest", "waist_circ_cm": "waist", "hips_circ_cm": "hips"}
TOLERANCE_CM = 1.0
TARGET_CM = 0.1
MAX_ITERATIONS = 40
FACTOR_LIMITS = (0.7, 1.45)
ARM_BLEND_CM = 14.0


def assets_dir() -> Path:
    return Path(os.environ.get("GARMENTCODE_DIR", "/opt/GarmentCode")) / "assets"


@dataclass(frozen=True)
class BaseBodies:
    vertices: dict[str, np.ndarray]
    yaml: dict[str, dict[str, float]]
    faces: np.ndarray
    torso_faces: np.ndarray
    arms: dict[int, np.ndarray]  # side (+1 or -1) -> vertex ids
    arm_weight: np.ndarray  # 0 at the arm's root, 1 further along it
    shoulder_ids: dict[int, int]
    wrist_ids: dict[int, np.ndarray]


@dataclass(frozen=True)
class Body:
    vertices_cm: np.ndarray
    faces: np.ndarray
    parameters: dict[str, float]  # GarmentCode's body YAML
    levels: dict[str, float]  # heights above the floor
    requested: dict[str, float]
    achieved: dict[str, float]

    def upper_arm(self) -> tuple[tuple[float, float], float]:
        """A point (x, y) on the middle line of the +x upper arm, and half its thickness."""
        bases = load_bases()
        angle = np.deg2rad(self.parameters["arm_pose_angle"])
        up = np.array([np.sin(angle), np.cos(angle)])
        axis = _arm_axis(1, self.parameters["arm_pose_angle"])[:2]
        points = self.vertices_cm[bases.arms[1]][:, :2] - self.vertices_cm[bases.shoulder_ids[1]][:2]
        along = points @ axis
        across = points[(along > 10) & (along < 25)] @ up
        low, high = float(across.min()), float(across.max())
        centre = self.vertices_cm[bases.shoulder_ids[1]][:2] + 15 * axis + (low + high) / 2 * up
        return (float(centre[0]), float(centre[1])), (high - low) / 2

    def save(self, folder: Path, name: str) -> None:
        """Write the OBJ (metres) and YAML (cm) that the simulator reads."""
        lines = [f"v {x:.8f} {y:.8f} {z:.8f}\n" for x, y, z in self.vertices_cm / 100.0]
        lines += [f"f {a} {b} {c}\n" for a, b, c in self.faces + 1]
        (folder / f"{name}.obj").write_text("".join(lines), encoding="utf-8")
        with open(folder / f"{name}.yaml", "w", encoding="utf-8") as handle:
            yaml.safe_dump({"body": self.parameters}, handle)


def _smoothstep(x: np.ndarray) -> np.ndarray:
    x = np.clip(x, 0.0, 1.0)
    return x * x * (3 - 2 * x)


def _arm_axis(side: int, angle_deg: float) -> np.ndarray:
    angle = np.deg2rad(angle_deg)
    return np.array([side * np.cos(angle), -np.sin(angle), 0.0])


@lru_cache(maxsize=1)
def load_bases() -> BaseBodies:
    folder = assets_dir() / "bodies"
    vertices, parameters, faces = {}, {}, None
    for name in BASES:
        mesh = trimesh.load(folder / f"{name}.obj", process=False)
        vertices[name] = np.asarray(mesh.vertices, dtype=float) * 100.0
        if faces is None:
            faces = np.asarray(mesh.faces)
        elif not np.array_equal(faces, mesh.faces):
            raise RuntimeError("The base bodies no longer share one topology")
        parameters[name] = yaml.safe_load((folder / f"{name}.yaml").read_text())["body"]
    segmentation = json.loads((folder / "ggg_body_segmentation.json").read_text())

    base = vertices["mean_all"]
    arms = {}
    for key in ("left_arm", "right_arm"):
        ids = np.asarray(segmentation[key])
        arms[1 if base[ids, 0].mean() > 0 else -1] = ids
    is_arm = np.zeros(len(base), dtype=bool)
    for ids in arms.values():
        is_arm[ids] = True

    # Distance along the surface from where each arm joins the body.
    edges = np.unique(
        np.sort(np.vstack([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [0, 2]]]), axis=1), axis=0
    )
    lengths = np.linalg.norm(base[edges[:, 0]] - base[edges[:, 1]], axis=1)
    graph = coo_matrix((lengths, (edges[:, 0], edges[:, 1])), shape=(len(base),) * 2).tocsr()
    crossing = edges[is_arm[edges[:, 0]] != is_arm[edges[:, 1]]].ravel()
    roots = np.unique(crossing[~is_arm[crossing]])
    distance = dijkstra(graph, directed=False, indices=roots, min_only=True)
    weight = np.where(is_arm, _smoothstep(distance / ARM_BLEND_CM), 0.0)

    normals = trimesh.Trimesh(base, faces, process=False).vertex_normals
    angle = parameters["mean_all"]["arm_pose_angle"]
    shoulder_ids, wrist_ids = {}, {}
    for side, ids in arms.items():
        # Shoulder point: on top of the shoulder where the surface tilts outwards by 45 degrees.
        # This is about where the shoulder seam of a fitted garment sits.
        near = np.flatnonzero((base[:, 0] * side > 15) & (base[:, 0] * side < 26) & (base[:, 1] > 134))
        direction = np.array([side, 1.0, 0.0]) / np.sqrt(2)
        shoulder_ids[side] = int(near[np.argmax(normals[near] @ direction)])
        # Wrist: the thinnest place of the lower arm.
        along = (base[ids] - base[shoulder_ids[side]]) @ _arm_axis(side, angle)
        best = None
        for position in np.arange(45.0, 65.0, 0.5):
            band = ids[np.abs(along - position) < 0.8]
            if len(band) < 8:
                continue
            across = np.stack(
                [
                    base[band] @ np.array([side * np.sin(np.deg2rad(angle)), np.cos(np.deg2rad(angle)), 0]),
                    base[band, 2],
                ],
                axis=1,
            )
            girth = ConvexHull(across).area
            if best is None or girth < best[0]:
                best = (girth, band)
        if best is None:
            raise RuntimeError("No wrist was found on the base body")
        wrist_ids[side] = best[1]

    return BaseBodies(
        vertices=vertices,
        yaml=parameters,
        faces=faces,
        torso_faces=faces[~is_arm[faces].any(axis=1)],
        arms=arms,
        arm_weight=weight,
        shoulder_ids=shoulder_ids,
        wrist_ids=wrist_ids,
    )


def slice_points(vertices: np.ndarray, faces: np.ndarray, height: float) -> np.ndarray:
    """Points (x, z) where a horizontal plane cuts the mesh."""
    y = vertices[:, 1] - height
    points = []
    for a, b in ((0, 1), (1, 2), (2, 0)):
        ya, yb = y[faces[:, a]], y[faces[:, b]]
        cut = (ya < 0) != (yb < 0)
        t = (ya[cut] / (ya[cut] - yb[cut]))[:, None]
        points.append(vertices[faces[cut, a]] * (1 - t) + vertices[faces[cut, b]] * t)
    return np.vstack(points)[:, [0, 2]]


def girth(vertices: np.ndarray, torso_faces: np.ndarray, height: float) -> float:
    """Tape-measure girth: the convex outline of a slice through the torso without the arms."""
    return float(ConvexHull(slice_points(vertices, torso_faces, height)).area)


def measure(vertices: np.ndarray, levels: dict[str, float]) -> dict[str, float]:
    bases = load_bases()
    shoulders = {side: vertices[i] for side, i in bases.shoulder_ids.items()}
    arm = [np.linalg.norm(vertices[bases.wrist_ids[side]].mean(axis=0) - shoulders[side]) for side in (1, -1)]
    result = {
        "height_cm": float(np.ptp(vertices[:, 1])),
        "shoulder_width_cm": float(shoulders[1][0] - shoulders[-1][0]),
        "arm_length_cm": float(np.mean(arm)),
    }
    for name, level in GIRTHS.items():
        result[name] = girth(vertices, bases.torso_faces, levels[level])
    return {name: result[name] for name in BODY_FIELDS}


def _blend(weights: dict[str, float]) -> tuple[np.ndarray, dict[str, float]]:
    bases = load_bases()
    total = sum(weights.values())
    vertices = sum(bases.vertices[name] * (w / total) for name, w in weights.items())
    parameters = {
        key: float(sum(bases.yaml[name][key] * (w / total) for name, w in weights.items()))
        for key in bases.yaml["mean_all"]
    }
    return np.asarray(vertices), parameters


def _scaled_base(
    weights: dict[str, float], height: float
) -> tuple[np.ndarray, dict[str, float], dict[str, float]]:
    vertices, parameters = _blend(weights)
    vertices[:, 1] -= vertices[:, 1].min()
    scale = height / float(vertices[:, 1].max())
    angles = {"arm_pose_angle", "hip_inclination", "shoulder_incl"}
    parameters = {k: v if k in angles else v * scale for k, v in parameters.items()}
    neck = parameters["height"] - parameters["head_l"]
    levels = {
        "neck": neck,
        "chest": neck - parameters["vert_bust_line"],
        "waist": neck - parameters["waist_line"],
        "hips": neck - parameters["waist_line"] - parameters["hips_line"],
    }
    vertices = vertices * scale
    levels["shoulder"] = float(np.mean([vertices[i][1] for i in load_bases().shoulder_ids.values()]))
    return vertices, parameters, levels


def _deform(
    vertices: np.ndarray, levels: dict[str, float], arm_angle: float, f: dict[str, float]
) -> np.ndarray:
    """Scale the torso smoothly by height; carry the arms along and stretch them along their axis."""
    bases = load_bases()
    heights = [0.28 * float(vertices[:, 1].max())] + [
        levels[k] for k in ("hips", "waist", "chest", "shoulder", "neck")
    ]
    chest_depth = 1 + 0.5 * (f["chest"] - 1)
    x_scale = PchipInterpolator(heights, [1, f["hips"], f["waist"], f["chest"], f["shoulder"], 1])
    z_scale = PchipInterpolator(heights, [1, f["hips"], f["waist"], f["chest"], chest_depth, 1])
    centres = []
    for name in ("hips", "waist", "chest"):
        z = slice_points(vertices, bases.torso_faces, levels[name])[:, 1]
        centres.append((z.min() + z.max()) / 2)
    z_centre = PchipInterpolator(heights[1:4], centres)

    y = np.clip(vertices[:, 1], heights[0], heights[-1])
    move = np.zeros_like(vertices)
    move[:, 0] = (x_scale(y) - 1) * vertices[:, 0]
    move[:, 2] = (z_scale(y) - 1) * (vertices[:, 2] - z_centre(np.clip(y, heights[1], heights[3])))
    for side, ids in bases.arms.items():
        joint = vertices[bases.shoulder_ids[side]]
        axis = _arm_axis(side, arm_angle)
        along = (vertices[ids] - joint) @ axis
        wrist = float(((vertices[bases.wrist_ids[side]] - joint) @ axis).mean())
        rigid = move[bases.shoulder_ids[side]]
        stretch = (f["arm"] - 1) * np.clip(along, 0, wrist)[:, None] * axis
        weight = bases.arm_weight[ids][:, None]
        move[ids] = (1 - weight) * move[ids] + weight * (rigid + stretch)
    return vertices + move


def build_body(preset_id: str, requested: dict[str, float]) -> Body:
    """Fit the mannequin to the requested measurements or raise `body_unreachable`."""
    base, parameters, levels = _scaled_base(get_preset(preset_id)["blend"], requested["height_cm"])
    start = measure(base, levels)
    controls = {
        "chest": "chest_circ_cm",
        "waist": "waist_circ_cm",
        "hips": "hips_circ_cm",
        "shoulder": "shoulder_width_cm",
        "arm": "arm_length_cm",
    }
    factors = {key: requested[name] / start[name] for key, name in controls.items()}
    vertices, achieved = base, start
    for _ in range(MAX_ITERATIONS):
        factors = {k: float(np.clip(v, *FACTOR_LIMITS)) for k, v in factors.items()}
        vertices = _deform(base, levels, parameters["arm_pose_angle"], factors)
        achieved = measure(vertices, levels)
        if max(abs(achieved[n] - requested[n]) for n in controls.values()) < TARGET_CM:
            break
        for key, name in controls.items():
            factors[key] *= requested[name] / achieved[name]

    missed = [n for n in BODY_FIELDS if abs(achieved[n] - requested[n]) > TOLERANCE_CM]
    if missed:
        raise InvalidInput(
            "body_unreachable", "The mannequin cannot reach this body shape", {"fields": missed}
        )
    _update_parameters(parameters, start, achieved)
    return Body(
        vertices_cm=vertices,
        faces=load_bases().faces,
        parameters=parameters,
        levels=levels,
        requested={n: float(requested[n]) for n in BODY_FIELDS},
        achieved={n: round(v, 2) for n, v in achieved.items()},
    )


def _update_parameters(p: dict[str, float], start: dict[str, float], achieved: dict[str, float]) -> None:
    ratio: dict[str, Any] = {n: achieved[n] / start[n] for n in BODY_FIELDS}
    p["height"] = achieved["height_cm"]
    groups = {
        "chest_circ_cm": ("bust", "underbust", "back_width", "bust_points"),
        "waist_circ_cm": ("waist", "waist_back_width"),
        "hips_circ_cm": ("hips", "hip_back_width", "bum_points", "leg_circ"),
        "shoulder_width_cm": ("shoulder_w",),
        "arm_length_cm": ("arm_length",),
    }
    for name, keys in groups.items():
        for key in keys:
            p[key] *= ratio[name]
    for key in p:
        p[key] = float(p[key])
