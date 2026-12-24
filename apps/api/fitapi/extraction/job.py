"""RQ entry point for extraction. Runs in the API image as a separate worker."""

from __future__ import annotations

import logging
from typing import Any

from rq import get_current_job

from fitapi.extraction.fetch import HTML_TYPES, IMAGE_TYPES, FetchError, SafeFetcher
from fitapi.extraction.llm import ExtractedListing, LLMClient, drop_invented_numbers, llm_from_env
from fitapi.extraction.page import PageData, read_page
from fitapi.extraction.tables import Chart, RawTable, read_table
from fitcore.errors import FitError, InvalidInput
from fitcore.garments import GARMENTS
from fitcore.jobs import ERROR_FILE, REQUEST_FILE, RESULT_FILE, JobMessage
from fitcore.storage import Storage, get_json, put_json, storage_from_env

log = logging.getLogger(__name__)


def run_extraction(message: dict[str, Any]) -> None:
    extract(JobMessage.from_dict(message), storage_from_env(), llm_from_env(), SafeFetcher())


def _stage(name: str) -> None:
    job = get_current_job()
    if job is not None:
        job.meta["stage"] = name
        job.save_meta()


def extract(message: JobMessage, storage: Storage, llm: LLMClient, fetcher: SafeFetcher) -> None:
    """Safe to run twice. Expected failures go to error.json; other exceptions are retried by RQ."""
    prefix = message.prefix
    if storage.exists(f"{prefix}/{RESULT_FILE}"):
        return
    storage.delete(f"{prefix}/{ERROR_FILE}")
    request = get_json(storage, f"{prefix}/{REQUEST_FILE}")
    if request is None:
        return  # deleted before it started
    try:
        if request["kind"] == "url":
            result = extract_url(request["url"], llm, fetcher)
        else:
            image = storage.get(request["image_key"])
            if image is None:
                return
            _stage("reading")
            result = from_listing(llm.from_image(image), "image")
        if storage.exists(f"{prefix}/{REQUEST_FILE}"):
            put_json(storage, f"{prefix}/{RESULT_FILE}", result)
    except FitError as error:
        log.warning("Extraction %s failed: %s", message.job_id, error.code)
        put_json(storage, f"{prefix}/{ERROR_FILE}", error.as_dict())


def extract_url(url: str, llm: LLMClient, fetcher: SafeFetcher) -> dict[str, Any]:
    _stage("fetching")
    try:
        fetched = fetcher.fetch(url, HTML_TYPES)
    except FetchError as error:
        if error.code == "unsafe_url":
            raise InvalidInput("unsafe_url", "This address cannot be fetched") from None
        if error.code == "not_found":
            raise InvalidInput("page_not_found", "The page does not exist") from None
        if error.code == "unreachable":
            raise FitError("page_unreachable", "The site did not answer") from None
        return _result("needs_screenshot")  # blocked, wrong_type or too_large
    page = read_page(fetched.body, fetched.url)
    if page.needs_javascript:
        return _result("needs_screenshot", title=page.title)
    _stage("reading")
    charts = _read(page.tables, page.garment_type)
    garment_type, fabric = page.garment_type, page.fabric

    if _supported(garment_type) and not _has_sizes(charts):
        helped = _ask_about_text(page, llm)
        charts += _read([t.to_raw("text") for t in helped.tables], garment_type)
        garment_type = garment_type or helped.garment_type
        if not fabric["composition"]:
            fabric = _fabric(helped)
        if fabric["stretch_percent"] is None:
            fabric = {**fabric, "stretch_percent": helped.stretch_percent}
    if _supported(garment_type) and not _has_sizes(charts):
        for image_url in page.images:
            seen = _ask_about_image(image_url, llm, fetcher)
            charts += _read([t.to_raw("image") for t in seen.tables], garment_type)
            if _has_sizes(charts):
                break
    return build_result(garment_type, page.title, fabric, charts, nothing_found="needs_screenshot")


def _ask_about_text(page: PageData, llm: LLMClient) -> ExtractedListing:
    try:
        return drop_invented_numbers(llm.from_text(page.text), page.text)
    except FitError as error:
        log.warning("AI step skipped: %s", error.code)
        return ExtractedListing(title=None, garment_type=None, fabric=[], stretch_percent=None, tables=[])


def _ask_about_image(url: str, llm: LLMClient, fetcher: SafeFetcher) -> ExtractedListing:
    try:
        return llm.from_image(fetcher.fetch(url, IMAGE_TYPES).body)
    except (FetchError, FitError, OSError) as error:
        log.warning("Size chart image skipped: %s", type(error).__name__)
        return ExtractedListing(title=None, garment_type=None, fabric=[], stretch_percent=None, tables=[])


def from_listing(listing: ExtractedListing, source: Any) -> dict[str, Any]:
    charts = _read([table.to_raw(source) for table in listing.tables], listing.garment_type)
    return build_result(
        listing.garment_type, listing.title, _fabric(listing), charts, "needs_garment_measurements"
    )


def _fabric(listing: ExtractedListing) -> dict[str, Any]:
    stretch = listing.stretch_percent
    return {
        "composition": {f.fibre.lower()[:40]: f.percent for f in listing.fabric[:12] if 0 < f.percent <= 100},
        "stretch_percent": stretch if stretch is not None and 0 <= stretch <= 200 else None,
    }


def _supported(garment_type: str | None) -> bool:
    return garment_type is None or garment_type in GARMENTS


def _read(tables: list[RawTable], garment_type: str | None) -> list[Chart]:
    schemas = [GARMENTS[garment_type]] if garment_type in GARMENTS else list(GARMENTS.values())
    fields = {f.name for schema in schemas for f in schema.fields}
    return [chart for table in tables if (chart := read_table(table, fields)) is not None]


def _has_sizes(charts: list[Chart]) -> bool:
    return any(chart.sizes for chart in charts)


def build_result(
    garment_type: str | None,
    title: str | None,
    fabric: dict[str, Any],
    charts: list[Chart],
    nothing_found: str,
) -> dict[str, Any]:
    sizes: dict[str, dict[str, Any]] = {}
    for chart in charts:
        for size, values in chart.sizes.items():
            target = sizes.setdefault(size[:30], {})
            for name, value in values.items():
                target.setdefault(name, value)  # the first table wins, e.g. cm before inches
    if not _supported(garment_type):
        status, sizes = "unsupported_garment", {}
    elif sizes:
        status = "needs_confirmation"
    elif charts:
        status = "needs_garment_measurements"
    else:
        status = nothing_found
    return _result(status, garment_type, title, sizes, fabric, [chart.to_dict() for chart in charts])


def _result(
    status: str,
    garment_type: str | None = None,
    title: str | None = None,
    sizes: dict[str, Any] | None = None,
    fabric: dict[str, Any] | None = None,
    tables: list[Any] | None = None,
) -> dict[str, Any]:
    return {
        "status": status,
        "garment_type": garment_type,
        "title": title[:300] if title else None,
        "sizes": sizes or {},
        "fabric": fabric or {},
        "tables": tables or [],
    }
