from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from fitapi.db import Base
from fitapi.main import create_app
from fitapi.queue import QueueState, QueueUnavailable
from fitapi.settings import Settings
from fitcore.storage import LocalStorage

SHIRT = {"pit_to_pit_cm": 50, "length_cm": 72, "shoulder_width_cm": 44, "sleeve_length_cm": 21}


class NoQueue:
    """Redis is down."""

    def enqueue(self, *args):
        raise QueueUnavailable

    def state(self, *args):
        raise QueueUnavailable

    def cancel(self, job_id):
        pass

    def ping(self):
        raise QueueUnavailable


class MemoryQueue(NoQueue):
    """Records jobs. A test runs them itself, or sets their state."""

    def __init__(self):
        self.messages = []
        self.states = {}
        self.cancelled = []

    def enqueue(self, queue, function, message, timeout):
        self.messages.append(message)

    def state(self, queue, job_id):
        return self.states.get(job_id, QueueState("queued"))

    def cancel(self, job_id):
        self.cancelled.append(job_id)

    def ping(self):
        pass


def make_client(tmp_path, queue, **settings):
    values = {"database_url": f"sqlite:///{tmp_path}/fit.db", "rate_limit_per_minute": 1000, **settings}
    app = create_app(Settings(**values), LocalStorage(str(tmp_path / "storage")), queue)
    Base.metadata.create_all(app.state.engine)
    client = TestClient(app, raise_server_exceptions=False)
    client.queue, client.storage = queue, app.state.storage
    return client


@pytest.fixture
def offline(tmp_path):
    return make_client(tmp_path, NoQueue())


@pytest.fixture
def client(tmp_path):
    return make_client(tmp_path, MemoryQueue())


def add_listing(client, size="M", **changes):
    response = client.post(
        "/v1/listings/manual", json={"garment_type": "tshirt", "sizes": {size: {**SHIRT, **changes}}}
    )
    assert response.status_code == 201, response.text
    return response.json()


def add_body(client, **measurements):
    response = client.post("/v1/bodies", json={"preset_id": "neutral_average", **measurements})
    assert response.status_code == 201, response.text
    return response.json()


def add_fit(client, listing, body, size="M"):
    response = client.post(
        "/v1/fits", json={"listing_id": listing["id"], "body_id": body["id"], "size": size}
    )
    assert response.status_code == 201, response.text
    return response.json()
