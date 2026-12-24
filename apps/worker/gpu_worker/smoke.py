"""Drapes one T-shirt on the mean body and reports what happened: python -m gpu_worker.smoke

The neutral_average preset is GarmentCode's mean_all body without any adjustment.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Optional

from fitcore.bodies import resolve_body
from fitcore.errors import FitError
from fitcore.garments import get_garment
from fitcore.jobs import drape_request
from fitcore.measurements import Measurement
from gpu_worker.warp_simulator import WarpSimulator


def tshirt_request(pit: float, **others: float) -> dict[str, Any]:
    values = {"length_cm": 72.0, "shoulder_width_cm": 45.0, "sleeve_length_cm": 21.0, **others}
    values["pit_to_pit_cm"] = pit
    measured = {name: Measurement(value, "user", 1.0) for name, value in values.items()}
    garment = get_garment("tshirt").complete(measured)
    return drape_request(
        "tshirt", garment, "neutral_average", resolve_body("neutral_average", {}), {}, "warp"
    )


def show(name: str, result: dict[str, Any]) -> None:
    timing = result["timing"]
    print(f"\n{name}: ok on {result['device']}")
    print(f"  time      {timing['simulation_seconds']} s simulating, {timing['total_seconds']} s in total")
    print(f"  frames    {timing['frames']}")
    print(f"  vertices  {result['vertex_data']['vertex_count']}")
    print(f"  warnings  {', '.join(result['warnings']) or 'none'}")
    print(f"  touching  {result['collisions']}")
    for region, values in result["regions"].items():
        if values["score"]:
            print(
                f"  {region:<10}score {values['score']['mean']:+.2f}   gap {values['gap_cm']['mean']:5.2f} cm"
                f"   strain {100 * values['strain']['mean']:5.2f} %"
            )


def main(arguments: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cpu", action="store_true", help="allow the slow CPU device")
    parser.add_argument("--resolution", type=float, default=1.0, help="1 is normal, 2 is coarser and faster")
    parser.add_argument("--max-steps", type=int, default=None)
    parser.add_argument("--pit", type=float, default=52.0, help="flat chest width in cm")
    parser.add_argument("--out", type=Path, default=Path("smoke"))
    options = parser.parse_args(arguments)
    options.out.mkdir(parents=True, exist_ok=True)
    simulator = WarpSimulator(
        timeout_seconds=1800,
        allow_cpu=options.cpu,
        resolution=options.resolution,
        max_steps=options.max_steps,
    )
    try:
        result = simulator.drape(
            tshirt_request(options.pit), options.out, lambda stage: print(f"  {stage} ...", flush=True)
        )
    except FitError as error:
        print(f"FAILED: {error.code}: {error.message} {error.details or ''}")
        return 1
    (options.out / "result.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    show(f"T-shirt, {options.pit:g} cm pit to pit", result)
    print(f"\nFiles are in {options.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
