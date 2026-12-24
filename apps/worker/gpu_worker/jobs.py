"""RQ entry point. The API enqueues it by name; see fitcore.jobs.DRAPE_FUNCTION."""

from __future__ import annotations

import logging
import os
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Any

from rq import get_current_job

from fitcore.errors import FitError
from fitcore.jobs import (
    DRAPE_FILES,
    ERROR_FILE,
    REQUEST_FILE,
    RESULT_FILE,
    JobMessage,
)
from fitcore.storage import Storage, get_json, put_json, storage_from_env
from gpu_worker.simulator import Simulator, simulator_from_env

log = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _dependencies() -> tuple[Storage, Simulator]:
    return storage_from_env(), simulator_from_env(os.environ)


def _report_stage(stage: str) -> None:
    job = get_current_job()
    if job is not None:
        job.meta["stage"] = stage
        job.save_meta()


def run_drape(message: dict[str, Any]) -> None:
    storage, simulator = _dependencies()
    drape(JobMessage.from_dict(message), storage, simulator)


def drape(message: JobMessage, storage: Storage, simulator: Simulator) -> None:
    """Safe to run twice: a finished job is skipped and an unfinished one starts again.

    A FitError is written to error.json and not retried. Any other exception reaches RQ, which
    retries it.
    """
    prefix = message.prefix
    if storage.exists(f"{prefix}/{RESULT_FILE}"):
        return
    storage.delete(f"{prefix}/{ERROR_FILE}")
    request = get_json(storage, f"{prefix}/{REQUEST_FILE}")
    if request is None:
        log.info("Job %s was deleted before it started", message.job_id)
        return
    try:
        if request["simulator"] != simulator.name:
            raise FitError(
                "simulator_mismatch",
                "The API and this worker are set to different simulators. Set SIMULATOR alike in both.",
                {"api": request["simulator"], "worker": simulator.name},
            )
        with tempfile.TemporaryDirectory(prefix="drape-out-") as folder:
            out_dir = Path(folder)
            result = simulator.drape(request, out_dir, _report_stage)
            if not storage.exists(f"{prefix}/{REQUEST_FILE}"):
                log.info("Job %s was deleted while it ran", message.job_id)
                return
            for name, content_type in DRAPE_FILES.items():
                if name != RESULT_FILE:
                    storage.put(f"{prefix}/{name}", (out_dir / name).read_bytes(), content_type)
        put_json(storage, f"{prefix}/{RESULT_FILE}", result)  # last: it marks the job as complete
    except FitError as error:
        log.warning("Job %s failed: %s", message.job_id, error.code)
        put_json(storage, f"{prefix}/{ERROR_FILE}", error.as_dict())
