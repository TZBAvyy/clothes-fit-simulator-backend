from __future__ import annotations

from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from fitapi.db import Body, Fit, Job, Listing, now
from fitapi.errors import ApiError, not_found
from fitapi.queue import JobQueue, QueueUnavailable
from fitcore.garments import GARMENTS, get_garment
from fitcore.jobs import (
    DRAPE_FILES,
    DRAPE_FUNCTION,
    DRAPE_QUEUE,
    ERROR_FILE,
    EXTRACT_FUNCTION,
    EXTRACT_QUEUE,
    REQUEST_FILE,
    RESULT_FILE,
    JobMessage,
    drape_cache_key,
    drape_request,
)
from fitcore.measurements import Measurement, Measurements
from fitcore.storage import Storage, get_json, put_json

ACTIVE = ("queued", "running")
QUEUES = {"extract": EXTRACT_QUEUE, "drape": DRAPE_QUEUE}
FUNCTIONS = {"extract": EXTRACT_FUNCTION, "drape": DRAPE_FUNCTION}


def to_measurements(data: dict[str, Any]) -> Measurements:
    return {name: Measurement.from_dict(item) for name, item in data.items()}


def to_dicts(data: Measurements) -> dict[str, Any]:
    return {name: item.to_dict() for name, item in data.items()}


def listing_folder(listing_id: str) -> str:
    return f"listings/{listing_id}"


def drape_folder(cache_key: str) -> str:
    return f"drapes/{cache_key}"


class JobService:
    def __init__(self, session: Session, storage: Storage, queue: JobQueue):
        self.session, self.storage, self.queue = session, storage, queue

    def start(self, kind: str, prefix: str, request: dict[str, Any], timeout: int) -> Job:
        """Write the input, record the job, then enqueue it. A dead queue gives a failed job."""
        job = Job(kind=kind, prefix=prefix, status="queued")
        put_json(self.storage, f"{prefix}/{REQUEST_FILE}", request)
        self.storage.delete(f"{prefix}/{ERROR_FILE}")
        self.session.add(job)
        # Commit first: a fast worker may finish before this function returns.
        self.session.commit()
        try:
            self.queue.enqueue(QUEUES[kind], FUNCTIONS[kind], JobMessage(job.id, prefix), timeout)
        except QueueUnavailable:
            self._finish(job, "failed", "queue_unavailable", "The job queue is not reachable")
            self.session.commit()
        return job

    def _finish(self, job: Job, status: str, code: str = "", message: str = "") -> None:
        job.status = status
        job.stage = None
        job.finished_at = now()
        job.error = {"code": code, "message": message, "details": {}} if code else None

    def sync(self, job: Job) -> Job:
        """Bring the record up to date with the worker's files, then with RQ."""
        if job.status not in ACTIVE:
            return job
        if self.storage.exists(f"{job.prefix}/{RESULT_FILE}"):
            self._finish(job, "succeeded")
            self._on_success(job)
        elif error := get_json(self.storage, f"{job.prefix}/{ERROR_FILE}"):
            self._finish(job, "failed")
            job.error = error
            self._on_failure(job)
        else:
            try:
                state = self.queue.state(QUEUES[job.kind], job.id)
            except QueueUnavailable:
                return job  # unknown for now; keep the last state
            if state.status in ("queued", "running"):
                job.status, job.stage = state.status, state.stage
            elif not self.storage.exists(f"{job.prefix}/{RESULT_FILE}"):
                self._finish(job, "failed", "worker_failed", "The worker stopped before finishing this job")
                self._on_failure(job)
            else:  # it finished between the two checks
                self._finish(job, "succeeded")
                self._on_success(job)
        self.session.commit()
        return job

    def _on_success(self, job: Job) -> None:
        if job.kind == "extract":
            listing = self.session.scalar(select(Listing).where(Listing.job_id == job.id))
            result = get_json(self.storage, f"{job.prefix}/{RESULT_FILE}")
            if listing is not None and listing.status == "extracting":
                for name in ("status", "garment_type", "title", "sizes", "fabric", "tables"):
                    setattr(listing, name, result[name])
            return
        result = get_json(self.storage, f"{job.prefix}/{RESULT_FILE}")
        if result.get("is_simulated") and result.get("body"):
            bodies = select(Fit.body_id).where(Fit.job_id == job.id)
            self.session.execute(
                update(Body).where(Body.id.in_(bodies)).values(achieved=result["body"]["achieved"])
            )

    def _on_failure(self, job: Job) -> None:
        if job.kind == "extract":
            listing = self.session.scalar(select(Listing).where(Listing.job_id == job.id))
            if listing is not None and listing.status == "extracting":
                listing.status = "failed"

    def discard(self, job: Job) -> None:
        if job.status in ACTIVE:
            self.queue.cancel(job.id)
        self.storage.delete_prefix(job.prefix)
        self.session.delete(job)


class FitService:
    def __init__(self, session: Session, jobs: JobService, simulator: str, drape_timeout: int):
        self.session, self.jobs = session, jobs
        self.simulator, self.drape_timeout = simulator, drape_timeout

    def start_drape(
        self, garment_type: str, garment: Measurements, body: Body, fabric: dict[str, Any]
    ) -> Job:
        request = drape_request(
            garment_type, garment, body.preset_id, to_measurements(body.measurements), fabric, self.simulator
        )
        prefix = drape_folder(drape_cache_key(request))
        existing = self.session.scalars(
            select(Job).where(Job.prefix == prefix).order_by(Job.created_at.desc())
        ).first()
        if existing is not None:
            self.jobs.sync(existing)
            if existing.status in ACTIVE:
                return existing
            if existing.status == "succeeded" and self.jobs.storage.exists(f"{prefix}/{RESULT_FILE}"):
                if body.achieved is None:
                    result = get_json(self.jobs.storage, f"{prefix}/{RESULT_FILE}")
                    if result.get("is_simulated") and result.get("body"):
                        body.achieved = result["body"]["achieved"]
                return existing
        return self.jobs.start("drape", prefix, request, self.drape_timeout)

    def drape_result(self, fit: Fit, job: Job | None) -> dict[str, Any] | None:
        if job is None or job.status != "succeeded":
            return None
        result = get_json(self.jobs.storage, f"{job.prefix}/{RESULT_FILE}")
        if result is None:
            return None
        urls = {name: f"/v1/fits/{fit.id}/files/{name}" for name in DRAPE_FILES}
        return {**result, "urls": urls}

    def delete(self, fit: Fit) -> None:
        """Delete a fit, and its drape files unless another fit shares them."""
        job_id = fit.job_id
        prefix = None
        if job_id and (job := self.session.get(Job, job_id)):
            prefix = job.prefix
        self.session.delete(fit)
        self.session.flush()
        if prefix is None:
            return
        jobs = self.session.scalars(select(Job).where(Job.prefix == prefix)).all()
        users = self.session.scalar(
            select(func.count()).select_from(Fit).where(Fit.job_id.in_([j.id for j in jobs]))
        )
        if not users:
            for job in jobs:
                self.jobs.discard(job)


def missing_and_flags(listing: Listing) -> tuple[dict[str, list[str]], list[dict[str, Any]]]:
    if listing.garment_type not in GARMENTS:
        return {}, []
    schema = get_garment(listing.garment_type)
    missing: dict[str, list[str]] = {}
    flags: list[dict[str, Any]] = []
    for size, items in listing.sizes.items():
        measurements = to_measurements(items)
        if absent := schema.missing(measurements):
            missing[size] = absent
        flags += [{"size": size, **flag} for flag in schema.flags(measurements)]
    return missing, flags


def get_or_404(session: Session, model: type[Any], item_id: str, what: str) -> Any:
    item = session.get(model, item_id)
    if item is None:
        raise not_found(what)
    return item


def require_confirmable(listing: Listing) -> None:
    get_garment(listing.garment_type or "")
    missing, _ = missing_and_flags(listing)
    if not listing.sizes or len(missing) == len(listing.sizes):
        raise ApiError(
            422,
            "missing_measurements",
            "No size has all the required measurements",
            {"missing": missing, "required": get_garment(listing.garment_type or "").required},
        )
