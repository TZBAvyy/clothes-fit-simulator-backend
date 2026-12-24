"""Turns the CSV files into docs/evaluation.md. It only repeats what was measured."""

from __future__ import annotations

import argparse
import csv
from pathlib import Path
from statistics import mean

Row = dict[str, str]
NOT_RUN = "not run"


def read(path: Path) -> list[Row]:
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def table(headers: list[str], rows: list[list[str]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    return "\n".join(lines + ["| " + " | ".join(row) + " |" for row in rows])


def extraction(rows: list[Row]) -> str:
    if not rows:
        return NOT_RUN
    ran = [r for r in rows if r["result"] != NOT_RUN]
    counts = ["labelled", "correct", "wrong", "missing", "invented"]
    body = [
        [
            r["listing"],
            r["input"],
            r["result"],
            *(r[c] or "–" for c in ["status_ok", "garment_type_ok", *counts]),
        ]
        for r in rows
    ]
    text = table(
        ["Listing", "Input", "Result", "Status right", "Type right", *(c.capitalize() for c in counts)], body
    )
    total = {c: sum(int(r[c] or 0) for r in ran) for c in counts}
    share = f"{100 * total['correct'] / total['labelled']:.1f}%" if total["labelled"] else "none labelled"
    examples = sum(r["listing"].startswith("example-") for r in rows)
    note = f"\n\nCorrect values: {total['correct']} of {total['labelled']} ({share}), {total['invented']} invented, "
    note += f"over {len(ran)} listings that ran. AI provider: `{rows[0]['provider']}`."
    if examples:
        note += (
            f"\n\n> **{examples} of these {len(rows)} listings are made-up examples** that show the file format. "
            "They say nothing about accuracy on real shops."
        )
    return text + note


def errors(rows: list[Row], first: str) -> str:
    if not rows:
        return NOT_RUN
    names = list(dict.fromkeys(r["measurement"] for r in rows))
    body = []
    for name in names:
        values = [abs(float(r["error_cm"])) for r in rows if r["measurement"] == name and r["error_cm"]]
        body.append([f"`{name}`", str(len(values)), f"{mean(values):.3f}", f"{max(values):.3f}"])
    return table([first, "Cases", "Mean absolute error (cm)", "Largest error (cm)"], body)


def rejected(rows: list[Row]) -> str:
    cases = {(r["preset"], r["case"]): r["result"] for r in rows}
    refused = [f"{preset}, {case}" for (preset, case), result in cases.items() if result != "built"]
    text = f"\n\n{len(cases) - len(refused)} of {len(cases)} bodies were built."
    return text + (f" Rejected as unreachable: {'; '.join(refused)}." if refused else "")


def sweep(rows: list[Row]) -> str:
    if not rows:
        return NOT_RUN
    columns = {
        "pit_to_pit_cm": "Pit to pit (cm)",
        "chest_ease_cm": "Chest ease (cm)",
        "ease_label": "Ease label",
        "result": "Drape",
        "chest_strain": "Chest strain",
        "chest_gap_cm": "Chest gap (cm)",
        "waist_gap_cm": "Waist gap (cm)",
        "chest_score": "Chest score",
        "simulation_seconds": "Time (s)",
        "frames": "Frames",
        "warnings": "Warnings",
    }
    return table(list(columns.values()), [[r[c] or "–" for c in columns] for r in rows])


def speed(rows: list[Row], where: str) -> list[str]:
    ran = [r for r in rows if r["result"] != NOT_RUN]
    if not ran:
        return [where, NOT_RUN, NOT_RUN, NOT_RUN, NOT_RUN]
    times = [float(r["simulation_seconds"]) for r in ran if r["simulation_seconds"]]
    failed = sum(r["result"] != "run" for r in ran)
    unsettled = sum("static_equilibrium" in r["warnings"] for r in ran)
    timing = f"{mean(times):.1f} (from {min(times):.1f} to {max(times):.1f})" if times else "–"
    return [where, str(len(ran)), timing, f"{failed} of {len(ran)}", f"{unsettled} of {len(ran)}"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("docs/evaluation"))
    parser.add_argument("--out", type=Path, default=Path("docs/evaluation.md"))
    options = parser.parse_args()
    data = {
        name: read(options.data / f"{name}.csv")
        for name in ("extraction", "pattern", "mannequin", "sweep_gpu", "sweep_cpu")
    }
    cpu = data["sweep_cpu"]
    resolution = next((r["resolution"] for r in cpu if r["resolution"]), "")
    # The text below is Markdown for the report.
    text = f"""# Evaluation

Written by `make evaluate` from the CSV files in `docs/evaluation/`. Do not edit it by hand.
"Not run" means that nothing was measured.

## Listing extraction

{extraction(data["extraction"])}

## Pattern error

Requested garment measurements against the panels that were built, before simulation. The panels are drawn
from these numbers, so errors near zero are expected; this checks the drawing, not the fit.

{errors(data["pattern"], "Garment measurement")}

## Mannequin error

Requested body measurements against the fitted mannequin. Girths are measured on slices of the
mesh, with the same method that the fitting uses. This shows that the fitting converges. It does not show how well
the mannequin matches a real person.

{errors(data["mannequin"], "Body measurement")}{rejected(data["mannequin"])}

## One T-shirt from tight to loose

The same shirt on the same body (`neutral_average`, chest 99.8 cm), changing only its width. Strain is relative:
the simulated fabric is not calibrated to a real one. Score thresholds are provisional.

### On a GPU

{sweep(data["sweep_gpu"])}

### On a CPU

{sweep(cpu)}
"""
    if cpu:
        text += f"""
These are real simulations, run with a coarser mesh (`resolution_scale` {resolution}) and several at a time.
Use them for the trend. They do not show how fast a GPU is.
"""
    text += f"""
## Simulation time and failure rate

A drape that reached the frame limit before the cloth came to rest counts as "did not settle". It still gives a result.

{
        table(
            ["Device", "Drapes", "Mean time (s)", "Failed", "Did not settle"],
            [speed(data["sweep_gpu"], "GPU"), speed(cpu, "CPU")],
        )
    }
"""
    options.out.write_text(text, encoding="utf-8")
    print(f"Wrote {options.out}")


if __name__ == "__main__":
    main()
