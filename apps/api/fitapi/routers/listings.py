from __future__ import annotations

import io
import warnings
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, UploadFile
from PIL import Image
from sqlalchemy import select

from fitapi.db import Fit, Job, Listing
from fitapi.deps import FitsDep, JobsDep, SessionDep, SettingsDep, StorageDep, rate_limit
from fitapi.errors import ApiError
from fitapi.schemas import Fabric, ListingManualIn, ListingOut, ListingPatchIn, ListingUrlIn
from fitapi.services import (
    JobService,
    get_or_404,
    listing_folder,
    missing_and_flags,
    require_confirmable,
)
from fitcore.garments import get_garment
from fitcore.measurements import Measurement

router = APIRouter(prefix="/v1/listings", tags=["listings"])
IMAGE_TYPES = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}
MAX_PIXELS = 40_000_000


def present(listing: Listing, jobs: JobService) -> dict[str, Any]:
    job = jobs.session.get(Job, listing.job_id) if listing.job_id else None
    if job is not None:
        jobs.sync(job)
    missing, flags = missing_and_flags(listing)
    return {
        **{column.key: getattr(listing, column.key) for column in Listing.__table__.columns},
        "missing": missing,
        "flags": flags,
        "job": job,
    }


@router.post("", status_code=202, response_model=ListingOut, dependencies=[Depends(rate_limit)])
def submit_url(body: ListingUrlIn, session: SessionDep, jobs: JobsDep, settings: SettingsDep) -> Any:
    """Submit a listing URL. Poll the listing until its status is no longer `extracting`."""
    url = str(body.url)
    if len(url) > 2000:
        raise ApiError(422, "invalid_request", "The URL is too long")
    listing = Listing(origin="url", url=url, status="extracting")
    return _start(listing, {"kind": "url", "url": url}, session, jobs, settings.extract_timeout_seconds)


@router.post("/upload", status_code=202, response_model=ListingOut, dependencies=[Depends(rate_limit)])
def submit_screenshot(
    file: Annotated[UploadFile, File(description="PNG, JPEG or WebP of the size chart")],
    session: SessionDep,
    jobs: JobsDep,
    storage: StorageDep,
    settings: SettingsDep,
) -> Any:
    data = file.file.read(settings.max_upload_bytes + 1)
    if len(data) > settings.max_upload_bytes:
        raise ApiError(
            413, "file_too_large", "The image is too large", {"max_bytes": settings.max_upload_bytes}
        )
    media_type = _check_image(data)
    listing = Listing(origin="screenshot", status="extracting")
    session.add(listing)
    session.flush()
    key = f"{listing_folder(listing.id)}/screenshot"
    storage.put(key, data, media_type)
    request = {"kind": "image", "image_key": key, "media_type": media_type}
    return _start(listing, request, session, jobs, settings.extract_timeout_seconds)


def _check_image(data: bytes) -> str:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data), formats=list(IMAGE_TYPES)) as image:
                if image.width * image.height > MAX_PIXELS:
                    raise ApiError(413, "file_too_large", "The image has too many pixels")
                media_type = IMAGE_TYPES[str(image.format)]
                image.verify()
                return media_type
    except ApiError:
        raise
    except Exception:
        raise ApiError(415, "unsupported_file", "Upload a PNG, JPEG or WebP image") from None


def _start(listing: Listing, request: dict[str, Any], session: Any, jobs: JobService, timeout: int) -> Any:
    session.add(listing)
    session.flush()
    job = jobs.start("extract", f"{listing_folder(listing.id)}/extract", request, timeout)
    listing.job_id = job.id
    if job.status == "failed":
        listing.status = "failed"
    session.commit()
    return present(listing, jobs)


@router.post("/manual", status_code=201, response_model=ListingOut, dependencies=[Depends(rate_limit)])
def submit_manual(body: ListingManualIn, session: SessionDep, jobs: JobsDep) -> Any:
    """Enter garment measurements by hand. The listing is confirmed at once and needs no AI."""
    schema = get_garment(body.garment_type)
    sizes = {}
    for size, values in body.sizes.items():
        for name in values:
            schema.field(name)
        sizes[size] = {name: Measurement(value, "user", 1.0).to_dict() for name, value in values.items()}
    listing = Listing(
        origin="manual",
        status="confirmed",
        garment_type=body.garment_type,
        title=body.title,
        sizes=sizes,
        fabric=body.fabric.model_dump(),
    )
    require_confirmable(listing)
    session.add(listing)
    session.commit()
    return present(listing, jobs)


@router.get("/{listing_id}", response_model=ListingOut)
def read_listing(listing_id: str, session: SessionDep, jobs: JobsDep) -> Any:
    return present(get_or_404(session, Listing, listing_id, "listing"), jobs)


@router.patch("/{listing_id}", response_model=ListingOut)
def edit_listing(listing_id: str, body: ListingPatchIn, session: SessionDep, jobs: JobsDep) -> Any:
    """Edit measurements, confirm them, or both. Existing fits keep the values they were made with."""
    listing: Listing = get_or_404(session, Listing, listing_id, "listing")
    present(listing, jobs)  # pick up a finished extraction first
    if listing.status == "extracting":
        raise ApiError(409, "extraction_running", "Wait until the extraction has finished")
    changed = body.sizes is not None or body.garment_type is not None
    if body.garment_type is not None:
        get_garment(body.garment_type)
        listing.garment_type = body.garment_type
    if body.sizes is not None:
        schema = get_garment(listing.garment_type or "")
        sizes = {size: dict(items) for size, items in listing.sizes.items()}
        for size, values in body.sizes.items():
            if values is None:
                sizes.pop(size, None)
                continue
            target = sizes.setdefault(size, {})
            for name, value in values.items():
                schema.field(name)
                if value is None:
                    target.pop(name, None)
                else:
                    target[name] = Measurement(value, "user", 1.0).to_dict()
        listing.sizes = sizes
    if body.fabric is not None:
        listing.fabric = body.fabric.model_dump()
    if body.confirm or (changed and listing.status == "confirmed"):
        require_confirmable(listing)
        listing.status = "confirmed"
    elif changed:
        listing.status = "needs_confirmation"
    session.commit()
    return present(listing, jobs)


@router.delete("/{listing_id}", status_code=204)
def delete_listing(
    listing_id: str, session: SessionDep, jobs: JobsDep, fits: FitsDep, storage: StorageDep
) -> None:
    """Delete the listing, its files and every fit made from it."""
    listing: Listing = get_or_404(session, Listing, listing_id, "listing")
    for fit in session.scalars(select(Fit).where(Fit.listing_id == listing_id)).all():
        fits.delete(fit)
    job = session.get(Job, listing.job_id) if listing.job_id else None
    session.delete(listing)
    session.flush()
    if job is not None:
        jobs.discard(job)
    storage.delete_prefix(listing_folder(listing_id))
    session.commit()


def fabric_of(listing: Listing) -> Fabric:
    return Fabric.model_validate(listing.fabric or {})
