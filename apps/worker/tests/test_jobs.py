"""The drape job without a queue, and the fake simulator. Needs no 3D packages."""

from __future__ import annotations

import json
import struct

import pytest

from fitcore.bodies import resolve_body
from fitcore.errors import FitError
from fitcore.garments import get_garment
from fitcore.jobs import DRAPE_FILES, DRAPE_FUNCTION, JobMessage, drape_request
from fitcore.measurements import Measurement
from fitcore.storage import LocalStorage, get_json, put_json
from gpu_worker import jobs
from gpu_worker.fake import FakeSimulator

MESSAGE = JobMessage("job", "drapes/key")


@pytest.fixture
def storage(tmp_path):
    values = {"pit_to_pit_cm": 52, "length_cm": 72, "shoulder_width_cm": 45, "sleeve_length_cm": 21}
    garment = get_garment("tshirt").complete({k: Measurement(v, "user", 1) for k, v in values.items()})
    request = drape_request(
        "tshirt", garment, "neutral_average", resolve_body("neutral_average", {}), {}, "fake"
    )
    storage = LocalStorage(str(tmp_path / "storage"))
    put_json(storage, "drapes/key/request.json", request)
    return storage


class Counting(FakeSimulator):
    calls = 0

    def drape(self, *args):
        self.calls += 1
        return super().drape(*args)


def test_the_queue_name_points_at_the_job():
    assert f"{jobs.run_drape.__module__}.{jobs.run_drape.__name__}" == DRAPE_FUNCTION


def test_running_twice_simulates_once(storage):
    simulator = Counting()
    jobs.drape(MESSAGE, storage, simulator)
    jobs.drape(MESSAGE, storage, simulator)
    assert simulator.calls == 1
    assert all(storage.exists(f"drapes/key/{name}") for name in DRAPE_FILES)
    assert get_json(storage, "drapes/key/result.json")["is_simulated"] is False


def test_result_is_written_last(storage, monkeypatch):
    order = []
    original = storage.put
    monkeypatch.setattr(storage, "put", lambda key, *rest: (order.append(key), original(key, *rest)))
    jobs.drape(MESSAGE, storage, FakeSimulator())
    assert order[-1] == "drapes/key/result.json"


def test_a_run_that_crashed_half_way_starts_again(storage):
    storage.put("drapes/key/garment.glb", b"half")
    jobs.drape(MESSAGE, storage, FakeSimulator())
    assert storage.get("drapes/key/garment.glb") != b"half"


def test_invalid_input_is_recorded_and_not_retried(storage):
    class Failing(FakeSimulator):
        def drape(self, *args):
            raise FitError("simulation_failed", "It failed")

    jobs.drape(MESSAGE, storage, Failing())  # no exception, so RQ will not retry
    assert get_json(storage, "drapes/key/error.json")["code"] == "simulation_failed"
    assert not storage.exists("drapes/key/result.json")


def test_a_crash_reaches_the_queue(storage):
    class Crashing(FakeSimulator):
        def drape(self, *args):
            raise RuntimeError

    with pytest.raises(RuntimeError):
        jobs.drape(MESSAGE, storage, Crashing())
    assert not storage.exists("drapes/key/error.json")


def test_mismatched_simulators_are_reported(storage):
    simulator = FakeSimulator()
    simulator.name = "warp"
    jobs.drape(MESSAGE, storage, simulator)
    assert get_json(storage, "drapes/key/error.json")["code"] == "simulator_mismatch"


def test_data_deleted_during_the_run_is_not_written_back(storage):
    class Deleting(FakeSimulator):
        def drape(self, *args):
            storage.delete_prefix("drapes/key")
            return super().drape(*args)

    jobs.drape(MESSAGE, storage, Deleting())
    assert not storage.exists("drapes/key/result.json")
    jobs.drape(MESSAGE, storage, FakeSimulator())  # and a deleted request is skipped
    assert not storage.exists("drapes/key/result.json")


def test_fixture_data_matches_its_mesh(tmp_path):
    result = FakeSimulator().drape({}, tmp_path, lambda stage: None)
    glb = (tmp_path / "garment.glb").read_bytes()
    size = struct.unpack("<I", glb[12:16])[0]
    header = json.loads(glb[20 : 20 + size])
    position = header["meshes"][0]["primitives"][0]["attributes"]["POSITION"]
    count = header["accessors"][position]["count"]
    assert count == result["vertex_data"]["vertex_count"]
    assert (tmp_path / "vertex_data.bin").stat().st_size == count * 3 * 4
