"""Compares extracted listings with hand-made labels. Writes extraction.csv."""

from __future__ import annotations

import argparse
import csv
import json
import os
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from fitapi.extraction.fetch import FetchError, Page
from fitapi.extraction.job import extract
from fitapi.extraction.llm import FakeLLM, NoLLM, llm_from_env
from fitcore.jobs import JobMessage
from fitcore.storage import LocalStorage, get_json, put_json

TOLERANCE_CM = 0.25
COLUMNS = ["listing", "input", "provider", "result", "status_ok", "garment_type_ok", "fabric_ok",
           "labelled", "correct", "wrong", "missing", "invented"]  # fmt: skip


class SavedPages:
    """Stands in for the network: serves the files of one listing folder."""

    def __init__(self, folder: Path):
        self.folder = folder

    def fetch(self, url: str, content_types: tuple[str, ...]) -> Page:
        name = Path(urlsplit(url).path).name
        file = self.folder / name
        if not name or not file.is_file():
            raise FetchError("not_found")
        return Page(url, content_types[0], file.read_bytes())


def run_listing(folder: Path, provider: str) -> dict[str, object]:
    expected = json.loads((folder / "expected.json").read_text(encoding="utf-8"))
    image = next((p for p in sorted(folder.glob("image.*"))), None)
    is_page = (folder / "page.html").exists()
    row: dict[str, object] = {
        "listing": folder.name,
        "input": "page" if is_page else "image",
        "provider": provider,
    }
    llm = llm_from_env()
    if not is_page and isinstance(llm, (FakeLLM, NoLLM)):
        return {**row, "result": "not run"}
    with tempfile.TemporaryDirectory() as temporary:
        storage = LocalStorage(temporary)
        if is_page:
            request = {"kind": "url", "url": "http://saved.example/page.html"}
            # The fake client's sample data must not count as a reading of a page's images.
            llm = NoLLM() if isinstance(llm, FakeLLM) else llm
        else:
            assert image is not None
            storage.put("x/image", image.read_bytes())
            request = {"kind": "image", "image_key": "x/image"}
        put_json(storage, "x/request.json", request)
        extract(JobMessage("evaluation", "x"), storage, llm, SavedPages(folder))  # type: ignore[arg-type]
        result = get_json(storage, "x/result.json")
        if result is None:
            return {**row, "result": f"failed: {get_json(storage, 'x/error.json')['code']}"}

    labels = {(size, name): v for size, items in expected["sizes"].items() for name, v in items.items()}
    found = {(size, name): v["value"] for size, items in result["sizes"].items() for name, v in items.items()}
    correct = sum(k in found and abs(found[k] - v) <= TOLERANCE_CM for k, v in labels.items())
    return {
        **row,
        "result": "run",
        "status_ok": result["status"] == expected["status"],
        "garment_type_ok": result["garment_type"] == expected["garment_type"],
        "fabric_ok": (result["fabric"].get("composition") or {}) == expected["fabric"],
        "labelled": len(labels),
        "correct": correct,
        "wrong": sum(k in found for k in labels) - correct,
        "missing": sum(k not in found for k in labels),
        "invented": sum(k not in labels for k in found),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--listings", type=Path, default=Path("eval/listings"))
    parser.add_argument("--out", type=Path, default=Path("docs/evaluation"))
    options = parser.parse_args()
    provider = os.environ.get("LLM_PROVIDER") or "fake"
    rows = [run_listing(f.parent, provider) for f in sorted(options.listings.glob("*/expected.json"))]
    options.out.mkdir(parents=True, exist_ok=True)
    with open(options.out / "extraction.csv", "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, COLUMNS, restval="")
        writer.writeheader()
        writer.writerows(rows)
    for row in rows:
        print(row)


if __name__ == "__main__":
    main()
