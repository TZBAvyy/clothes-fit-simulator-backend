from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from redis import Redis
from redis.exceptions import RedisError
from rq import Queue, Retry, Worker
from rq.command import send_stop_job_command
from rq.exceptions import InvalidJobOperation, NoSuchJobError
from rq.job import Job as RqJob
from rq.registry import StartedJobRegistry
from rq.serializers import JSONSerializer

from fitcore.jobs import MAX_RETRIES, JobMessage

log = logging.getLogger(__name__)
KEEP_SECONDS = 24 * 3600
ABANDONED_SECONDS = 600


class QueueUnavailable(Exception):
    pass


@dataclass(frozen=True)
class QueueState:
    status: str  # queued | running | finished | failed | missing
    stage: str | None = None


class JobQueue(Protocol):
    def enqueue(self, queue: str, function: str, message: JobMessage, timeout: int) -> None: ...

    def state(self, queue: str, job_id: str) -> QueueState: ...

    def cancel(self, job_id: str) -> None: ...

    def ping(self) -> None: ...


class RqJobQueue:
    def __init__(self, redis_url: str):
        self.redis = Redis.from_url(redis_url, socket_connect_timeout=2, socket_timeout=5)

    def _queue(self, name: str) -> Queue:
        return Queue(name, connection=self.redis, serializer=JSONSerializer)

    def enqueue(self, queue: str, function: str, message: JobMessage, timeout: int) -> None:
        try:
            self._queue(queue).enqueue(
                function,
                message.to_dict(),
                job_id=message.job_id,
                job_timeout=timeout,
                retry=Retry(max=MAX_RETRIES),
                result_ttl=KEEP_SECONDS,
                failure_ttl=KEEP_SECONDS,
                description=f"{queue} {message.job_id}",
            )
        except RedisError as error:
            raise QueueUnavailable from error

    def state(self, queue: str, job_id: str) -> QueueState:
        try:
            self._recover_lost_jobs(queue)
            job = RqJob.fetch(job_id, connection=self.redis, serializer=JSONSerializer)
            status = job.get_status(refresh=False).value
            stage: Any = job.get_meta(refresh=False).get("stage")
            if status == "queued" and self._abandoned(queue, job):
                job.delete()
                return QueueState("failed")
        except (NoSuchJobError, InvalidJobOperation):
            return QueueState("missing")
        except RedisError as error:
            raise QueueUnavailable from error
        known = {
            "started": "running",
            "finished": "finished",
            "failed": "failed",
            "stopped": "failed",
            "canceled": "failed",
        }
        mapped = known.get(status, "queued")
        return QueueState(mapped, stage if mapped == "running" else None)

    def _recover_lost_jobs(self, name: str) -> None:
        """RQ's workers retry the jobs of dead workers, or fail them after the last retry.

        Do the same here, because the dead worker may have been the only one. The lock stops a
        worker from doing it at the same moment, which would use up two retries.
        """
        queue = self._queue(name)
        if queue.acquire_maintenance_lock():
            try:
                StartedJobRegistry(queue=queue).cleanup()
            finally:
                queue.release_maintenance_lock()

    def _abandoned(self, queue: str, job: RqJob) -> bool:
        """The job lost its worker, waits for a retry, and no worker has come back for it."""
        if job.retries_left in (None, MAX_RETRIES) or job.enqueued_at is None:
            return False
        waited = (datetime.now(UTC) - job.enqueued_at.replace(tzinfo=UTC)).total_seconds()
        return waited > ABANDONED_SECONDS and not Worker.all(queue=self._queue(queue))

    def cancel(self, job_id: str) -> None:
        """Best effort: the data is deleted even if the queue is down."""
        try:
            job = RqJob.fetch(job_id, connection=self.redis, serializer=JSONSerializer)
            if job.get_status() == "started":
                send_stop_job_command(self.redis, job_id, serializer=JSONSerializer)
            else:
                job.delete()
        except (NoSuchJobError, InvalidJobOperation):
            pass
        except RedisError:
            log.warning("Could not cancel job %s", job_id)

    def ping(self) -> None:
        self.redis.ping()
