from __future__ import annotations

import threading
import time
from collections import deque
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from fitapi.db import get_session
from fitapi.errors import ApiError
from fitapi.services import FitService, JobService
from fitapi.settings import Settings
from fitcore.storage import Storage


def get_app_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_storage(request: Request) -> Storage:
    storage: Storage = request.app.state.storage
    return storage


SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]
StorageDep = Annotated[Storage, Depends(get_storage)]


def get_jobs(request: Request, session: SessionDep, storage: StorageDep) -> JobService:
    return JobService(session, storage, request.app.state.queue)


JobsDep = Annotated[JobService, Depends(get_jobs)]


def get_fits(session: SessionDep, jobs: JobsDep, settings: SettingsDep) -> FitService:
    return FitService(session, jobs, settings.simulator, settings.drape_timeout_seconds)


FitsDep = Annotated[FitService, Depends(get_fits)]


class RateLimiter:
    """Requests per client in the last minute. Held in memory, so it covers one API process."""

    def __init__(self, per_minute: int):
        self.per_minute = per_minute
        self.seen: dict[str, deque[float]] = {}
        self.lock = threading.Lock()

    def check(self, client: str) -> None:
        now = time.monotonic()
        with self.lock:
            if len(self.seen) > 10_000:
                self.seen = {k: v for k, v in self.seen.items() if v and v[-1] > now - 60}
            times = self.seen.setdefault(client, deque())
            while times and times[0] <= now - 60:
                times.popleft()
            if len(times) >= self.per_minute:
                raise ApiError(
                    429,
                    "rate_limited",
                    "Too many requests. Try again shortly.",
                    {"retry_after_seconds": int(60 - (now - times[0])) + 1},
                )
            times.append(now)


def rate_limit(request: Request) -> None:
    request.app.state.rate_limiter.check(request.client.host if request.client else "unknown")
