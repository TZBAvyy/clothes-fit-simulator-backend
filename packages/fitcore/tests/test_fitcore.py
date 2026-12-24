from __future__ import annotations

import json

import pytest

from fitcore.bodies import load_presets, resolve_body
from fitcore.ease import compute_ease, ease_cm, load_thresholds, required_stretch
from fitcore.errors import InvalidInput
from fitcore.garments import get_garment
from fitcore.jobs import JobMessage, drape_cache_key, drape_request
from fitcore.measurements import Measurement
from fitcore.storage import LocalStorage, S3Storage
from fitcore.units import circ_to_flat, flat_to_circ, to_cm


def shirt(pit=50.0, length=72.0, shoulder=44.0, sleeve=21.0, **extra):
    values = {
        "pit_to_pit_cm": pit,
        "length_cm": length,
        "shoulder_width_cm": shoulder,
        "sleeve_length_cm": sleeve,
        **extra,
    }
    return {name: Measurement(value, "listing", 0.9) for name, value in values.items()}


def body(**overrides):
    return resolve_body("neutral_average", overrides)


def test_units():
    assert flat_to_circ(50) == 100
    assert circ_to_flat(100) == 50
    assert to_cm(20, "in") == pytest.approx(50.8)
    assert to_cm(500, "mm") == pytest.approx(50)


def test_ease_examples_from_the_brief():
    assert ease_cm(100, 92) == 8
    assert required_stretch(100, 92) == 0
    assert ease_cm(88, 92) == -4
    assert required_stretch(88, 92) == pytest.approx(0.0455, abs=1e-4)


@pytest.mark.parametrize("pit, ease, stretch", [(50, 8, 0), (44, -4, 0.0455)])
def test_chest_ease_doubles_the_flat_width(pit, ease, stretch):
    chest = compute_ease("tshirt", shirt(pit=pit), body(chest_circ_cm=92), 0)["regions"]["chest"]
    assert chest["ease_cm"] == ease
    assert chest["required_stretch"] == pytest.approx(stretch, abs=1e-4)


def test_labels_run_from_too_tight_to_loose_in_order():
    order = ["too_tight", "tight", "fitted", "relaxed", "loose"]
    seen = [
        order.index(
            compute_ease("tshirt", shirt(pit=p), body(chest_circ_cm=100), 0)["regions"]["chest"]["label"]
        )
        for p in range(40, 71)
    ]
    assert seen == sorted(seen)
    assert set(seen) == set(range(5))


def test_stretchy_fabric_makes_a_small_shirt_wearable():
    def label(stretch):
        return compute_ease("tshirt", shirt(pit=44), body(chest_circ_cm=92), stretch)["regions"]["chest"][
            "label"
        ]

    assert label(0) == "too_tight"
    assert label(30) != "too_tight"


def test_template_defaults_are_marked_and_less_certain():
    regions = compute_ease("tshirt", shirt(length=78), body())["regions"]
    assert regions["chest"]["uses_template_default"] is True  # the body comes from the preset
    known = compute_ease("tshirt", shirt(length=78, hem_width_cm=50.0), body(waist_circ_cm=85.0))["regions"]
    guessed = compute_ease("tshirt", shirt(length=78), body(waist_circ_cm=85.0))["regions"]
    assert not known["waist"]["uses_template_default"]
    assert guessed["waist"]["uses_template_default"]
    assert guessed["waist"]["confidence"] < known["waist"]["confidence"]


def test_regions_the_garment_does_not_reach_have_no_data():
    regions = compute_ease("tshirt", shirt(length=45), body())["regions"]
    assert regions["hips"]["label"] == "no_data"
    assert regions["hips"]["ease_cm"] is None
    assert regions["sleeve"]["reason"] == "short_sleeve"


def test_thresholds_are_provisional():
    assert load_thresholds()["status"] == "provisional"


def test_missing_and_impossible_garments_are_rejected():
    schema = get_garment("tshirt")
    with pytest.raises(InvalidInput, match="missing") as missing:
        schema.complete({"length_cm": Measurement(70, "user", 1)})
    assert "pit_to_pit_cm" in missing.value.details["fields"]
    with pytest.raises(InvalidInput):
        schema.complete(shirt(neck_width_cm=34.0, shoulder=36.0))
    with pytest.raises(InvalidInput) as unsupported:
        get_garment("trousers")
    assert unsupported.value.code == "unsupported_garment"


def test_flags_a_circumference_entered_as_a_flat_width():
    codes = {f["code"] for f in get_garment("tshirt").flags(shirt(pit=104))}
    assert "possible_circumference" in codes
    assert get_garment("tshirt").flags(shirt()) == []


def test_every_preset_is_inside_its_own_ranges():
    presets = load_presets()["presets"]
    assert 5 <= len(presets) <= 6
    for preset in presets:
        for name, value in preset["measurements"].items():
            low, high = preset["ranges"][name]
            assert low <= value <= high


def test_out_of_range_body_is_rejected_without_repeating_the_value():
    with pytest.raises(InvalidInput) as error:
        body(chest_circ_cm=299.0)
    assert "299" not in str(error.value) + json.dumps(error.value.details)


def request(garment=None, fabric=None, **body_values):
    garment = get_garment("tshirt").complete(garment or shirt())
    return drape_request("tshirt", garment, "neutral_average", body(**body_values), fabric or {}, "fake")


def test_cache_key_depends_on_every_input_and_nothing_else():
    key = drape_cache_key(request())
    assert key == drape_cache_key(request())
    others = [
        request(garment=shirt(pit=51)),
        request(chest_circ_cm=101.0),
        request(fabric={"stretch_percent": 5}),
        {**request(), "pipeline_version": "other"},
        {**request(), "simulator": "warp"},
    ]
    assert len({key, *map(drape_cache_key, others)}) == 6


def test_job_message_round_trip_and_version_check():
    message = JobMessage("id", "drapes/abc")
    assert JobMessage.from_dict(json.loads(json.dumps(message.to_dict()))) == message
    with pytest.raises(ValueError):
        JobMessage.from_dict({**message.to_dict(), "schema_version": 2})


@pytest.fixture(params=["local", "s3"])
def storage(request, tmp_path, monkeypatch):
    if request.param == "local":
        yield LocalStorage(str(tmp_path))
        return
    moto = pytest.importorskip("moto")
    boto3 = pytest.importorskip("boto3")
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(name, "test")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with moto.mock_aws():
        boto3.client("s3").create_bucket(Bucket="test")
        yield S3Storage("test", prefix="fit")


def test_storage(storage):
    storage.ping()
    assert storage.get("a/b.json") is None
    storage.put("a/b.json", b"one")
    storage.put("a/b.json", b"two")
    storage.put("ab/c", b"other")
    assert storage.get("a/b.json") == b"two"
    assert storage.exists("a/b.json")
    storage.delete_prefix("a")
    storage.delete("never/there")
    assert not storage.exists("a/b.json")
    assert storage.exists("ab/c")


@pytest.mark.parametrize("key", ["../x", "a/../../x", "/etc/passwd", "a//b", "", ".hidden", "a\\b"])
def test_storage_rejects_paths_that_escape(tmp_path, key):
    with pytest.raises(ValueError):
        LocalStorage(str(tmp_path)).get(key)
