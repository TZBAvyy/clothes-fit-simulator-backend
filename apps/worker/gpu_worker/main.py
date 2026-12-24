"""Starts the worker: python -m gpu_worker.main"""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
from pathlib import Path

from redis import Redis
from rq import Queue, Worker
from rq.serializers import JSONSerializer

from fitcore.jobs import DRAPE_QUEUE


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    # A killed job cannot clean up after itself. Only one job runs at a time, so at start nothing
    # in here is in use.
    if os.environ.get("CLEAN_TEMP_ON_START") == "1":
        for folder in Path(tempfile.gettempdir()).glob("drape-*"):
            shutil.rmtree(folder, ignore_errors=True)
    connection = Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/0"))
    queue = Queue(DRAPE_QUEUE, connection=connection, serializer=JSONSerializer)
    worker = Worker([queue], connection=connection, serializer=JSONSerializer)
    worker.log_result_lifespan = False
    worker.work()


if __name__ == "__main__":
    main()
