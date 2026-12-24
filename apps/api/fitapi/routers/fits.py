from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Response

from fitapi.db import Body, Fit, Job, Listing
from fitapi.deps import FitsDep, JobsDep, SessionDep, StorageDep, rate_limit
from fitapi.errors import ApiError, not_found
from fitapi.routers.listings import fabric_of
from fitapi.schemas import FitIn, FitOut, JobOut
from fitapi.services import FitService, get_or_404, to_measurements
from fitcore.ease import compute_ease
from fitcore.garments import get_garment
from fitcore.jobs import DRAPE_FILES

router = APIRouter(prefix="/v1", tags=["fits"])


def present(fit: Fit, fits: FitService) -> dict[str, Any]:
    job = fits.session.get(Job, fit.job_id) if fit.job_id else None
    if job is not None:
        fits.jobs.sync(job)
    return {
        **{column.key: getattr(fit, column.key) for column in Fit.__table__.columns},
        "job": job,
        "drape": fits.drape_result(fit, job),
    }


@router.post("/fits", status_code=201, response_model=FitOut, dependencies=[Depends(rate_limit)])
def create_fit(body: FitIn, session: SessionDep, fits: FitsDep) -> Any:
    """Return the ease at once and start a drape. The ease stays valid if the drape fails."""
    listing: Listing = get_or_404(session, Listing, body.listing_id, "listing")
    wearer: Body = get_or_404(session, Body, body.body_id, "body")
    if listing.status != "confirmed":
        raise ApiError(409, "listing_not_confirmed", "Confirm the listing's measurements first")
    if body.size not in listing.sizes:
        raise ApiError(422, "unknown_size", "The listing has no such size", {"sizes": list(listing.sizes)})
    garment_type = listing.garment_type or ""
    garment = get_garment(garment_type).complete(to_measurements(listing.sizes[body.size]))
    fabric = fabric_of(listing)
    ease = compute_ease(garment_type, garment, to_measurements(wearer.measurements), fabric.stretch_percent)
    job = fits.start_drape(garment_type, garment, wearer, fabric.model_dump())
    fit = Fit(listing_id=listing.id, body_id=wearer.id, size=body.size, ease=ease, job_id=job.id)
    session.add(fit)
    session.commit()
    return present(fit, fits)


@router.get("/fits/{fit_id}", response_model=FitOut)
def read_fit(fit_id: str, session: SessionDep, fits: FitsDep) -> Any:
    return present(get_or_404(session, Fit, fit_id, "fit"), fits)


@router.get("/fits/{fit_id}/files/{name}")
def read_fit_file(fit_id: str, name: str, session: SessionDep, storage: StorageDep) -> Response:
    """Meshes and per-vertex data of a finished drape."""
    fit: Fit = get_or_404(session, Fit, fit_id, "fit")
    job = session.get(Job, fit.job_id) if fit.job_id else None
    if name not in DRAPE_FILES or job is None or job.status != "succeeded":
        raise not_found("file")
    data = storage.get(f"{job.prefix}/{name}")
    if data is None:
        raise not_found("file")
    return Response(data, media_type=DRAPE_FILES[name], headers={"Cache-Control": "private, max-age=3600"})


@router.delete("/fits/{fit_id}", status_code=204)
def delete_fit(fit_id: str, session: SessionDep, fits: FitsDep) -> None:
    fits.delete(get_or_404(session, Fit, fit_id, "fit"))
    session.commit()


@router.get("/jobs/{job_id}", response_model=JobOut, tags=["jobs"])
def read_job(job_id: str, session: SessionDep, jobs: JobsDep) -> Any:
    return jobs.sync(get_or_404(session, Job, job_id, "job"))
