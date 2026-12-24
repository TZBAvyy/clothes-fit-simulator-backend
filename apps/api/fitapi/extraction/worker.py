"""Starts the extraction worker: python -m fitapi.extraction.worker"""

from __future__ import annotations

import logging

from redis import Redis
from rq import Queue, Worker
from rq.serializers import JSONSerializer

from fitapi.extraction.llm import llm_from_env
from fitapi.settings import get_settings
from fitcore.jobs import EXTRACT_QUEUE


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    llm_from_env()  # fail now, not on the first job, if the AI settings are wrong
    connection = Redis.from_url(get_settings().redis_url)
    queue = Queue(EXTRACT_QUEUE, connection=connection, serializer=JSONSerializer)
    Worker([queue], connection=connection, serializer=JSONSerializer).work()


if __name__ == "__main__":
    main()
