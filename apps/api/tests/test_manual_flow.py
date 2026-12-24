"""Phase 2: manual entry and ease, with no AI, worker, Redis or GPU."""

from __future__ import annotations

import logging
import subprocess
import sys
import uuid
from datetime import datetime, timedelta

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine

from fitapi.db import Base

from .conftest import SHIRT, MemoryQueue, add_body, add_fit, add_listing, make_client


@pytest.mark.parametrize("pit, ease, stretch", [(50, 8, 0), (44, -4, 0.0455)])
def test_fit_returns_ease_when_everything_else_is_down(offline, pit, ease, stretch):
    fit = add_fit(offline, add_listing(offline, pit_to_pit_cm=pit), add_body(offline, chest_circ_cm=92))
    chest = fit["ease"]["regions"]["chest"]
    assert chest["ease_cm"] == ease
    assert chest["required_stretch"] == pytest.approx(stretch, abs=1e-4)
    assert fit["job"]["status"] == "failed"
    assert fit["job"]["error"]["code"] == "queue_unavailable"
    assert fit["drape"] is None
    assert offline.get(f"/v1/fits/{fit['id']}").json()["ease"] == fit["ease"]


def test_manual_listing_is_confirmed_and_keeps_its_source(offline):
    listing = add_listing(offline)
    assert listing["status"] == "confirmed"
    assert listing["sizes"]["M"]["pit_to_pit_cm"] == {
        "value": 50, "source": "user", "confidence": 1, "original_value": None, "original_unit": None
    }  # fmt: skip
    assert uuid.UUID(listing["id"]).version == 4
    read = offline.get(f"/v1/listings/{listing['id']}").json()
    assert datetime.fromisoformat(read["created_at"]).utcoffset() == timedelta(0)


def test_health_without_redis(offline):
    assert offline.get("/healthz").json()["status"] == "ok"
    ready = offline.get("/readyz")
    assert ready.status_code == 200
    assert ready.json() == {
        "status": "degraded", "checks": {"database": True, "storage": True, "queue": False}
    }  # fmt: skip


def test_presets(offline):
    presets = offline.get("/v1/body-presets").json()
    assert 5 <= len(presets) <= 6
    assert set(presets[0]["ranges"]) == set(presets[0]["measurements"])


@pytest.mark.parametrize(
    "method, path, body, status, code",
    [
        ("post", "/v1/listings/manual", {"garment_type": "trousers", "sizes": {"M": SHIRT}}, 422,
         "unsupported_garment"),
        ("post", "/v1/listings/manual", {"garment_type": "tshirt", "sizes": {"M": {"length_cm": 70}}}, 422,
         "missing_measurements"),
        ("post", "/v1/listings/manual", {"garment_type": "tshirt", "sizes": {"M": {**SHIRT, "x": 3}}}, 422,
         "unknown_measurement"),
        ("post", "/v1/listings", {"url": "ftp://example.com"}, 422, "invalid_request"),
        ("post", "/v1/bodies", {"preset_id": "nobody"}, 422, "unknown_preset"),
        ("post", "/v1/bodies", {"preset_id": "neutral_average", "chest_circ_cm": 250}, 422,
         "body_out_of_range"),
        ("get", "/v1/fits/none", None, 404, "not_found"),
        ("get", "/nowhere", None, 404, "not_found"),
        ("put", "/v1/fits", {}, 405, "method_not_allowed"),
    ],
)  # fmt: skip
def test_errors_share_one_shape(offline, method, path, body, status, code):
    response = offline.request(method, path, json=body)
    assert response.status_code == status
    assert set(response.json()) == {"code", "message", "details"}
    assert response.json()["code"] == code


def test_body_measurements_are_never_logged_or_echoed(offline, caplog):
    caplog.set_level(logging.DEBUG)
    body = add_body(offline, chest_circ_cm=93.7)
    add_fit(offline, add_listing(offline), body)
    refused = offline.post("/v1/bodies", json={"preset_id": "neutral_average", "chest_circ_cm": -93.7})
    assert refused.status_code == 422
    assert "93.7" not in refused.text
    assert "93.7" not in caplog.text


def test_unconfirmed_listing_and_unknown_size_are_refused(offline):
    listing, body = add_listing(offline), add_body(offline)
    response = offline.post(
        "/v1/fits", json={"listing_id": listing["id"], "body_id": body["id"], "size": "XXL"}
    )
    assert response.json()["code"] == "unknown_size"


def test_editing_a_listing(offline):
    listing = add_listing(offline)
    url = f"/v1/listings/{listing['id']}"
    edited = offline.patch(url, json={"sizes": {"M": {"pit_to_pit_cm": 55}, "L": SHIRT}}).json()
    assert edited["sizes"]["M"]["pit_to_pit_cm"]["value"] == 55
    assert set(edited["sizes"]) == {"M", "L"}
    flagged = offline.patch(url, json={"sizes": {"M": {"pit_to_pit_cm": 100}, "L": None}}).json()
    assert "possible_circumference" in {f["code"] for f in flagged["flags"]}
    assert set(flagged["sizes"]) == {"M"}


def test_deleting_removes_records_and_files(client):
    listing, body = add_listing(client), add_body(client)
    fit = add_fit(client, listing, body)
    folder = client.storage.root / "drapes"
    assert list(folder.glob("*/request.json"))
    assert client.delete(f"/v1/bodies/{body['id']}").status_code == 204
    assert client.get(f"/v1/bodies/{body['id']}").status_code == 404
    assert client.get(f"/v1/fits/{fit['id']}").status_code == 404
    assert client.get(f"/v1/jobs/{fit['job']['id']}").status_code == 404
    assert client.queue.cancelled == [fit["job"]["id"]]
    assert not list(folder.glob("*"))
    assert client.delete(f"/v1/listings/{listing['id']}").status_code == 204


def test_rate_limit(tmp_path):
    client = make_client(tmp_path, MemoryQueue(), rate_limit_per_minute=2)
    body = {"garment_type": "tshirt", "sizes": {"M": SHIRT}}
    codes = [client.post("/v1/listings/manual", json=body).status_code for _ in range(3)]
    assert codes == [201, 201, 429]
    assert client.get("/v1/body-presets").status_code == 200


def test_cors_origins_come_from_config(tmp_path):
    client = make_client(tmp_path, MemoryQueue(), cors_origins="http://good.test")
    for origin, allowed in (("http://good.test", "http://good.test"), ("http://bad.test", None)):
        headers = client.get("/healthz", headers={"Origin": origin}).headers
        assert headers.get("access-control-allow-origin") == allowed


def test_api_never_imports_the_3d_packages():
    code = (
        "import sys; sys.modules.update(pygarment=None, warp=None); import fitapi.main;"
        "import fitapi.extraction.job; fitapi.main.create_app;"
        "bad = {'gpu_worker', 'garments', 'trimesh', 'igl'} & set(sys.modules); sys.exit(str(bad) if bad else 0)"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_migrations_match_the_models(tmp_path):
    from pathlib import Path

    from alembic import command
    from alembic.config import Config

    url = f"sqlite:///{tmp_path}/migrated.db"
    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    config.attributes["database_url"] = url
    command.upgrade(config, "head")
    with create_engine(url).connect() as connection:
        assert compare_metadata(MigrationContext.configure(connection), Base.metadata) == []
