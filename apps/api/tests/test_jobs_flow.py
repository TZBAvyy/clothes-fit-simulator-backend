"""Phase 3: the full flow with a real Redis, a real worker process and the fake simulator."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from rq.registry import StartedJobRegistry
from rq.serializers import JSONSerializer

from fitapi import queue as queue_module
from fitapi.queue import QueueState, RqJobQueue
from fitcore.jobs import DRAPE_QUEUE, RESULT_FILE
from fitcore.storage import put_json

from .conftest import add_body, add_fit, add_listing, make_client

ROOT = Path(__file__).parents[3]


@pytest.fixture(scope="module")
def redis_url(tmp_path_factory):
    program = shutil.which("redis-server")
    if program is None:
        pytest.skip("redis-server is not installed")
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    folder = tmp_path_factory.mktemp("redis")
    process = subprocess.Popen(
        [program, "--port", str(port), "--bind", "127.0.0.1", "--save", "", "--dir", str(folder)],
        stdout=subprocess.DEVNULL,
    )
    url = f"redis://127.0.0.1:{port}/0"
    wait_for(lambda: reachable(url))
    yield url
    process.terminate()
    process.wait()


def reachable(url):
    try:
        RqJobQueue(url).ping()
        return True
    except Exception:
        return False


@pytest.fixture
def app(tmp_path, redis_url):
    queue = RqJobQueue(redis_url)
    queue.redis.flushall()
    return make_client(tmp_path, queue)


@pytest.fixture
def start_worker(tmp_path, redis_url):
    running = []

    def start(**env):
        path = os.pathsep.join([str(ROOT / "packages/fitcore"), str(ROOT / "apps/worker")])
        process = subprocess.Popen(
            [sys.executable, "-m", "gpu_worker.main"],
            env={
                **os.environ,
                "PYTHONPATH": path,
                "REDIS_URL": redis_url,
                "STORAGE_DIR": str(tmp_path / "storage"),
                "SIMULATOR": "fake",
                "FAKE_STAGE_SECONDS": "0.05",
                **env,
            },
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        running.append(process)
        return process

    yield start
    for process in running:
        kill(process)


def kill(process):
    """Kill the worker and its child, like a power cut. RQ puts the child in its own process group."""
    subprocess.run(["pkill", "-KILL", "-s", str(process.pid)], check=False)
    process.wait()


def wait_for(check, seconds=20.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if value := check():
            return value
        time.sleep(0.05)
    raise AssertionError("Timed out")


def wait_status(app, job_id, *statuses):
    def check():
        job = app.get(f"/v1/jobs/{job_id}").json()
        return job if job["status"] in statuses else None

    return wait_for(check)


def expire_heartbeat(app):
    """RQ gives up on a silent worker after 90 seconds. Pretend that they have passed."""
    registry = StartedJobRegistry(DRAPE_QUEUE, connection=app.queue.redis, serializer=JSONSerializer)
    for entry in app.queue.redis.zrange(registry.key, 0, -1):
        app.queue.redis.zadd(registry.key, {entry: 1})


def new_fit(app, **measurements):
    return add_fit(app, add_listing(app), add_body(app, **measurements))


def test_full_flow(app, start_worker):
    fit = new_fit(app, chest_circ_cm=93.7)
    assert fit["job"]["status"] == "queued"
    assert fit["ease"]["regions"]["chest"]["label"]
    stored = b"".join(app.queue.redis.dump(key) or b"" for key in app.queue.redis.scan_iter())
    assert b"93.7" not in stored  # personal data stays out of Redis
    start_worker(FAKE_STAGE_SECONDS="0.4")
    running = wait_for(lambda: (j := app.get(f"/v1/jobs/{fit['job']['id']}").json())["stage"] and j)
    assert running["status"] == "running"
    assert running["stage"] in ("pattern", "body", "simulation", "analysis")
    assert wait_status(app, fit["job"]["id"], "succeeded", "failed")["status"] == "succeeded"

    drape = app.get(f"/v1/fits/{fit['id']}").json()["drape"]
    assert drape["is_simulated"] is False
    garment = app.get(drape["urls"]["garment.glb"])
    assert garment.headers["content-type"] == "model/gltf-binary"
    assert garment.content[:4] == b"glTF"
    data = app.get(drape["urls"]["vertex_data.bin"]).content
    assert len(data) == drape["vertex_data"]["vertex_count"] * 4 * len(drape["vertex_data"]["fields"])
    assert app.get(f"/v1/fits/{fit['id']}/files/request.json").status_code == 404


def test_same_input_uses_the_cached_drape(app, start_worker):
    first = new_fit(app)
    start_worker()
    wait_status(app, first["job"]["id"], "succeeded")
    second = new_fit(app)
    assert second["job"]["id"] == first["job"]["id"]
    assert second["drape"] is not None
    assert app.delete(f"/v1/fits/{first['id']}").status_code == 204
    assert app.get(second["drape"]["urls"]["garment.glb"]).status_code == 200  # still in use
    assert app.delete(f"/v1/fits/{second['id']}").status_code == 204
    assert not list((app.storage.root / "drapes").glob("*"))


def test_a_failed_job_keeps_the_ease(app, start_worker):
    fit = new_fit(app)
    start_worker(SIMULATOR="warp", SIM_ALLOW_CPU="0", GARMENTCODE_DIR="/nowhere")
    # Without the 3D packages this worker crashes on every attempt; RQ retries twice, then stops.
    job = wait_status(app, fit["job"]["id"], "failed")
    assert job["error"]["code"] in ("worker_failed", "simulator_mismatch")
    after = app.get(f"/v1/fits/{fit['id']}").json()
    assert after["ease"] == fit["ease"]
    assert after["drape"] is None
    again = add_fit(app, {"id": fit["listing_id"]}, {"id": fit["body_id"]})
    assert again["job"]["id"] != fit["job"]["id"]  # a failure is not cached


def test_a_killed_worker_is_retried_then_fails(app, start_worker):
    fit = new_fit(app)
    job_id = fit["job"]["id"]
    for _ in range(3):  # the first run and two retries
        worker = start_worker(FAKE_STAGE_SECONDS="30")
        wait_status(app, job_id, "running")
        kill(worker)
        assert app.get(f"/v1/jobs/{job_id}").json()["status"] == "running"
        expire_heartbeat(app)
    job = app.get(f"/v1/jobs/{job_id}").json()
    assert job["status"] == "failed"
    assert job["error"]["code"] == "worker_failed"
    assert app.get(f"/v1/fits/{fit['id']}").json()["ease"] == fit["ease"]


def test_another_worker_finishes_a_killed_workers_job(app, start_worker):
    fit = new_fit(app)
    worker = start_worker(FAKE_STAGE_SECONDS="30")
    wait_status(app, fit["job"]["id"], "running")
    kill(worker)
    expire_heartbeat(app)
    assert app.get(f"/v1/jobs/{fit['job']['id']}").json()["status"] == "queued"
    start_worker()
    wait_status(app, fit["job"]["id"], "succeeded")


def test_a_job_whose_only_worker_never_returns_fails(app, start_worker, monkeypatch):
    fit = new_fit(app)
    worker = start_worker(FAKE_STAGE_SECONDS="30")
    wait_status(app, fit["job"]["id"], "running")
    kill(worker)
    expire_heartbeat(app)
    assert app.get(f"/v1/jobs/{fit['job']['id']}").json()["status"] == "queued"
    for key in app.queue.redis.scan_iter("rq:worker:*"):
        app.queue.redis.delete(key)  # RQ lets these expire after a few minutes
    monkeypatch.setattr(queue_module, "ABANDONED_SECONDS", 0)
    assert app.get(f"/v1/jobs/{fit['job']['id']}").json()["status"] == "failed"


def test_deleting_a_running_fit_stops_its_job(app, start_worker):
    fit = new_fit(app)
    start_worker(FAKE_STAGE_SECONDS="30")
    wait_status(app, fit["job"]["id"], "running")
    assert app.delete(f"/v1/fits/{fit['id']}").status_code == 204
    assert not list((app.storage.root / "drapes").glob("*"))
    other = new_fit(app, chest_circ_cm=95)
    wait_status(app, other["job"]["id"], "running")  # the worker is free again


def test_a_result_wins_over_a_lost_queue_entry(client):
    """Redis was wiped after the worker had finished."""
    fit = add_fit(client, add_listing(client), add_body(client))
    message = client.queue.messages[0]
    client.queue.states[message.job_id] = QueueState("missing")
    result = {
        "is_simulated": False, "simulator": "fake", "warnings": [], "regions": {},
        "thresholds_status": "provisional", "body": None, "garment": None, "timing": None,
        "vertex_data": {"file": "vertex_data.bin", "vertex_count": 1, "fields": ["score"],
                        "dtype": "float32", "byte_order": "little", "layout": "x"},
    }  # fmt: skip
    put_json(client.storage, f"{message.prefix}/{RESULT_FILE}", result)
    assert client.get(f"/v1/fits/{fit['id']}").json()["job"]["status"] == "succeeded"
