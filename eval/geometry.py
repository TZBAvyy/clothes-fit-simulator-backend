"""Measures the worker: pattern error, mannequin error and the tight-to-loose sweep.

The sweep needs the Warp fork and a GPU; without them its rows say "not run". With --cpu it runs on
the CPU and goes to a file of its own, so that CPU results never pass for GPU results.
"""

from __future__ import annotations

import argparse
import csv
import importlib.util
import itertools
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Optional

from fitcore.bodies import load_presets, resolve_body
from fitcore.ease import compute_ease
from fitcore.errors import FitError
from fitcore.garments import get_garment
from fitcore.measurements import Measurement
from garments import PATTERNS
from garments.placement import DEFAULT_PLACEMENT
from gpu_worker.body import build_body
from gpu_worker.smoke import tshirt_request
from gpu_worker.warp_simulator import WarpSimulator

SWEEP_PIT_CM = (46, 49, 52, 56, 60, 64)


def write(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, list(rows[0]), restval="")
        writer.writeheader()
        writer.writerows(rows)
    print(f"{path}: {len(rows)} rows")


def pattern_rows() -> list[dict[str, Any]]:
    """Every combination of small, middle and large values that can describe a shirt."""
    grid = {
        "pit_to_pit_cm": (42, 52, 66),
        "length_cm": (58, 72, 84),
        "shoulder_width_cm": (38, 46, 58),
        "sleeve_length_cm": (12, 22, 62),
    }
    rows = []
    for number, values in enumerate(itertools.product(*grid.values()), start=1):
        given = {n: Measurement(float(v), "user", 1.0) for n, v in zip(grid, values)}
        try:
            wanted = {n: m.value for n, m in get_garment("tshirt").complete(given).items()}
        except FitError:
            continue  # these four values cannot belong to one shirt
        built = PATTERNS["tshirt"]("shirt", wanted, DEFAULT_PLACEMENT).measure()
        for name, value in wanted.items():
            rows.append(
                {
                    "shirt": number,
                    "measurement": name,
                    "requested_cm": round(value, 3),
                    "built_cm": round(built[name], 3),
                    "error_cm": round(built[name] - value, 3),
                }
            )
    return rows


def mannequin_rows() -> list[dict[str, Any]]:
    """Each preset as it is, and with each measurement moved towards the ends of its range."""
    rows = []
    for preset in load_presets()["presets"]:
        base = preset["measurements"]
        cases: list[tuple[str, dict[str, float]]] = [("preset", {})]
        for name, (low, high) in preset["ranges"].items():
            cases.append((f"{name} low", {name: round((base[name] + low) / 2, 1)}))
            cases.append((f"{name} high", {name: round((base[name] + high) / 2, 1)}))
        for case, overrides in cases:
            wanted = {n: m.value for n, m in resolve_body(preset["id"], overrides).items()}
            try:
                achieved: dict[str, float] = build_body(preset["id"], wanted).achieved
                result = "built"
            except FitError as error:
                achieved, result = {}, error.code
            for name, value in wanted.items():
                got = achieved.get(name)
                rows.append(
                    {
                        "preset": preset["id"],
                        "case": case,
                        "result": result,
                        "measurement": name,
                        "requested_cm": value,
                        "achieved_cm": "" if got is None else got,
                        "error_cm": "" if got is None else round(got - value, 3),
                    }
                )
    return rows


def sweep_row(pit: float, simulator: Optional[WarpSimulator]) -> dict[str, Any]:
    request = tshirt_request(pit)
    garment = {n: Measurement(v, "user", 1.0) for n, v in request["garment"].items()}
    ease = compute_ease("tshirt", garment, resolve_body("neutral_average", {}))
    chest = ease["regions"]["chest"]
    row: dict[str, Any] = {
        "pit_to_pit_cm": pit,
        "chest_ease_cm": chest["ease_cm"],
        "ease_label": chest["label"],
        "result": "not run",
    }
    names = ["device", "resolution", "chest_strain", "chest_gap_cm", "chest_score", "waist_gap_cm",
             "simulation_seconds", "frames", "warnings"]  # fmt: skip
    row.update(dict.fromkeys(names, ""))
    if simulator is None:
        return row
    try:
        with tempfile.TemporaryDirectory() as folder:
            result = simulator.drape(request, Path(folder), lambda stage: None)
    except FitError as error:
        return {**row, "result": "not run" if error.code == "gpu_unavailable" else f"failed: {error.code}"}
    except RuntimeError:
        return {**row, "result": "failed: crash"}
    regions = result["regions"]
    row.update(
        result="run",
        device=result["device"],
        resolution=simulator.resolution,
        chest_strain=regions["chest"]["strain"]["mean"],
        chest_gap_cm=regions["chest"]["gap_cm"]["mean"],
        chest_score=regions["chest"]["score"]["mean"],
        waist_gap_cm=regions["waist"]["gap_cm"]["mean"] if regions["waist"]["gap_cm"] else "",
        simulation_seconds=result["timing"]["simulation_seconds"],
        frames=result["timing"]["frames"],
        warnings=" ".join(result["warnings"]),
    )
    return row


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("docs/evaluation"))
    parser.add_argument("--cpu", action="store_true", help="run the sweep on the CPU; takes 10 to 60 minutes")
    parser.add_argument("--resolution", type=float, default=1.0)
    parser.add_argument(
        "--jobs", type=int, default=1, help="drapes at the same time; more than 1 only on CPU"
    )
    parser.add_argument("--only-sweep", action="store_true")
    options = parser.parse_args()
    if not options.only_sweep:
        write(options.out / "pattern.csv", pattern_rows())
        write(options.out / "mannequin.csv", mannequin_rows())
    simulator = None
    if importlib.util.find_spec("warp") is not None:
        simulator = WarpSimulator(timeout_seconds=3600, allow_cpu=options.cpu, resolution=options.resolution)
    with ThreadPoolExecutor(options.jobs) as pool:
        rows = list(pool.map(lambda pit: sweep_row(pit, simulator), SWEEP_PIT_CM))
    write(options.out / ("sweep_cpu.csv" if options.cpu else "sweep_gpu.csv"), rows)


if __name__ == "__main__":
    main()
