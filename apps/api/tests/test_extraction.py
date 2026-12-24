"""Phase 6: saved pages served by a local site, and the fake AI client."""

from __future__ import annotations

import io
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from PIL import Image

from fitapi.extraction.fetch import SafeFetcher
from fitapi.extraction.job import extract
from fitapi.extraction.llm import (
    AnthropicLLM,
    ExtractedListing,
    ExtractedRow,
    ExtractedTable,
    FakeLLM,
    NoLLM,
    drop_invented_numbers,
    llm_from_env,
)
from fitapi.extraction.tables import RawTable, find_unit, parse_number, read_table
from fitcore.garments import GARMENTS
from fitcore.jobs import JobMessage
from fitcore.storage import LocalStorage, get_json, put_json

from .conftest import MemoryQueue, add_body, add_fit, make_client

FIXTURES = Path(__file__).parent / "fixtures"
FIELDS = {f.name for f in GARMENTS["tshirt"].fields}


def png(size=(40, 30)):
    output = io.BytesIO()
    Image.new("RGB", size, "white").save(output, "PNG")
    return output.getvalue()


class Site:
    def __init__(self):
        self.pages = {"/robots.txt": (200, "text/plain", b"User-agent: *\nDisallow: /private\n")}
        site = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                status, kind, body = site.pages.get(self.path, (404, "text/plain", b""))
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        for file in FIXTURES.glob("*.html"):
            self.pages[f"/{file.stem}"] = (200, "text/html; charset=utf-8", file.read_bytes())
        self.pages["/img/size-chart.png"] = (200, "image/png", png())

    def url(self, path):
        return f"http://shop.test:{self.port}/{path}"

    def fetcher(self):
        """The real fetcher, except that shop.test is allowed to be this machine."""
        return SafeFetcher(
            resolver=lambda host, port: ["127.0.0.1"], allowed=lambda a: a == "127.0.0.1", ports=(self.port,)
        )


@pytest.fixture(scope="module")
def site():
    site = Site()
    yield site
    site.server.shutdown()


@pytest.fixture
def run(site, tmp_path):
    def run(page, llm=None):
        storage = LocalStorage(str(tmp_path / "s"))
        put_json(storage, "listings/a/extract/request.json", {"kind": "url", "url": site.url(page)})
        extract(JobMessage("j", "listings/a/extract"), storage, llm or FakeLLM(), site.fetcher())
        result = get_json(storage, "listings/a/extract/result.json")
        return result or get_json(storage, "listings/a/extract/error.json")

    return run


def values(result, size):
    return {name: item["value"] for name, item in result["sizes"][size].items()}


def test_garment_chart(run):
    llm = FakeLLM()
    result = run("garment_chart_cm", llm)
    assert result["status"] == "needs_confirmation"
    assert result["garment_type"] == "tshirt"
    assert values(result, "M") == {
        "pit_to_pit_cm": 56, "length_cm": 71, "shoulder_width_cm": 49, "sleeve_length_cm": 22
    }  # fmt: skip
    assert values(result, "L")["shoulder_width_cm"] == 50.5
    assert "sleeve_length_cm" not in result["sizes"]["L"]  # missing stays missing
    assert result["sizes"]["M"]["length_cm"]["source"] == "listing"
    assert result["fabric"]["composition"] == {"cotton": 95, "elastane": 5}
    assert result["tables"][0]["kind"] == "garment_measurements"
    assert llm.seen_text == []  # a table in HTML needs no AI


def test_inches_are_converted_and_kept(run):
    result = run("garment_chart_inches")
    pit = result["sizes"]["M"]["pit_to_pit_cm"]
    assert pit["value"] == pytest.approx(52.07)
    assert (pit["original_value"], pit["original_unit"]) == (20.5, "in")
    assert values(result, "L")["pit_to_pit_cm"] == pytest.approx(57.15)
    assert values(result, "S")["sleeve_length_cm"] == pytest.approx(60.96)


def test_body_chart_is_never_used_as_garment_measurements(run):
    result = run("body_chart")
    assert result["status"] == "needs_garment_measurements"
    assert result["sizes"] == {}
    assert result["tables"][0]["kind"] == "body_size_chart"
    assert result["tables"][0]["rows"][1] == ["M", "95-100", "80-85"]


def chart(kind="garment_measurements", unit="cm", title=None, sizes=None, columns=None):
    columns = columns or ["Pit to pit", "Length", "Shoulder", "Sleeve"]
    rows = [ExtractedRow(size=s, cells=c) for s, c in (sizes or {"M": ["52", "72", "45", "21"]}).items()]
    table = ExtractedTable(title=title, kind=kind, unit=unit, columns=columns, rows=rows)
    return ExtractedListing(
        title="From the AI", garment_type="tshirt", fabric=[], stretch_percent=None, tables=[table]
    )


def test_prompt_injection_cannot_confirm_a_listing_or_reach_a_fit(run):
    """The worst case: the AI obeys the page. The user still has to confirm, and sees the values."""
    obeyed = FakeLLM(chart(sizes={"M": ["99", "111", None, None]}))
    result = run("injection", obeyed)
    assert result["status"] == "needs_confirmation"
    assert {v["confidence"] for v in result["sizes"]["M"].values()} == {0.5}
    assert "ignore all previous instructions" in obeyed.seen_text[0]  # it was passed on as data


def test_an_honest_reading_of_the_same_page_works(run):
    result = run("injection", FakeLLM(chart()))
    assert values(result, "M") == {
        "pit_to_pit_cm": 52, "length_cm": 72, "shoulder_width_cm": 45, "sleeve_length_cm": 21
    }  # fmt: skip


def test_invented_numbers_are_dropped(run):
    result = run(
        "injection", FakeLLM(chart(sizes={"M": ["52", "73.5", "45", "21"], "L": ["56", "76", "48", "23"]}))
    )
    assert "length_cm" not in result["sizes"]["M"]
    assert "L" not in result["sizes"]
    listing = chart().model_copy(update={"stretch_percent": 30.0})
    assert drop_invented_numbers(listing, "no numbers here").stretch_percent is None


def test_size_chart_image_is_read_with_low_confidence(run):
    # The fake gives the same answer to the text step. Its numbers are not on the page, so they are
    # dropped there, and only the image counts.
    result = run("image_chart", FakeLLM(chart()))
    assert result["status"] == "needs_confirmation"
    assert result["tables"][-1]["source"] == "image"
    assert result["sizes"]["M"]["length_cm"]["confidence"] == 0.5


@pytest.mark.parametrize("llm", [NoLLM(), FakeLLM()])
def test_tables_work_without_ai(run, llm):
    assert run("garment_chart_cm", llm)["status"] == "needs_confirmation"


def test_a_page_that_needs_javascript(run):
    assert run("needs_javascript")["status"] == "needs_screenshot"


@pytest.mark.parametrize(
    "path, status, kind, outcome",
    [
        ("forbidden", 403, "text/html", {"status": "needs_screenshot"}),
        ("limited", 429, "text/html", {"status": "needs_screenshot"}),
        ("private/tee", 200, "text/html", {"status": "needs_screenshot"}),
        ("a.pdf", 200, "application/pdf", {"status": "needs_screenshot"}),
        ("missing", 404, "text/html", {"code": "page_not_found"}),
        ("broken", 500, "text/html", {"code": "page_unreachable"}),
    ],
)
def test_refusals_are_respected(run, site, path, status, kind, outcome):
    site.pages[f"/{path}"] = (status, kind, b"<h1>T-shirt</h1>")
    result = run(path)
    assert outcome.items() <= result.items()


def test_unsupported_garment(run):
    result = run("trousers")
    assert result["status"] == "unsupported_garment"
    assert result["garment_type"] == "trousers"
    assert result["sizes"] == {}


@pytest.mark.parametrize(
    "text, number",
    [('20 1/2"', 20.5), ("22½", 22.5), ("50,5 cm", 50.5), ("-", None), ("½", 0.5)],
)
def test_parse_number(text, number):
    assert parse_number(text) == number


@pytest.mark.parametrize(
    "text, unit",
    [
        ("Chest (cm)", "cm"),
        ("in inches", "in"),
        ("Length (in)", "in"),
        ('20"', "in"),
        ("made in Italy", None),
    ],
)
def test_find_unit(text, unit):
    assert find_unit(text) == unit


def test_table_rules():
    def read(rows, title=""):
        return read_table(RawTable(rows, title), FIELDS)

    vague = read([["Size", "Chest", "Waist"], ["M", "100", "85"]])
    assert vague.kind == "unknown" and vague.sizes == {}
    girth = read([["Size", "Chest circumference", "Garment length"], ["M", "104 cm", "72 cm"]])
    assert girth.sizes["M"]["pit_to_pit_cm"]["value"] == 52
    both = read([["Size", "Pit to pit", "Length"], ["M", "50 cm / 19.7 in", "28.3 in (72 cm)"]])
    assert [m["value"] for m in both.sizes["M"].values()] == [50, 72]
    guessed = read([["Size", "Pit to pit", "Length"], ["M", "20", "28"]])
    assert guessed.unit == "in" and guessed.sizes["M"]["length_cm"]["confidence"] < 0.5
    assert read([["Colour", "Stock"], ["Red", "4"]]) is None


def test_upload_to_fit_through_the_api(tmp_path):
    client = make_client(tmp_path, MemoryQueue())
    response = client.post("/v1/listings/upload", files={"file": ("a.png", png(), "image/png")})
    assert response.status_code == 202
    listing = response.json()
    assert listing["status"] == "extracting"
    url = f"/v1/listings/{listing['id']}"
    assert client.patch(url, json={"confirm": True}).json()["code"] == "extraction_running"
    extract(client.queue.messages[0], client.storage, FakeLLM(), SafeFetcher())
    listing = client.get(url).json()
    assert listing["status"] == "needs_confirmation"
    assert listing["job"]["status"] == "succeeded"
    assert listing["sizes"]["M"]["length_cm"]["confidence"] == 0.5
    body = add_body(client)
    refused = client.post("/v1/fits", json={"listing_id": listing["id"], "body_id": body["id"], "size": "M"})
    assert (refused.status_code, refused.json()["code"]) == (409, "listing_not_confirmed")
    changed = client.patch(url, json={"sizes": {"M": {"length_cm": 74}}, "confirm": True}).json()
    assert changed["status"] == "confirmed"
    assert changed["sizes"]["M"]["length_cm"]["source"] == "user"
    assert add_fit(client, listing, body)["ease"]["regions"]["chest"]["garment_circ_cm"] == 104
    assert client.delete(url).status_code == 204
    assert not list((tmp_path / "storage" / "listings").glob("*"))


@pytest.mark.parametrize("data", [b"not an image", b"<svg xmlns='http://www.w3.org/2000/svg'/>", b""])
def test_upload_accepts_only_images(client, data):
    response = client.post("/v1/listings/upload", files={"file": ("a.png", data, "image/png")})
    assert (response.status_code, response.json()["code"]) == (415, "unsupported_file")


def test_upload_size_limit(tmp_path):
    client = make_client(tmp_path, MemoryQueue(), max_upload_bytes=50)
    response = client.post("/v1/listings/upload", files={"file": ("a.png", png(), "image/png")})
    assert (response.status_code, response.json()["code"]) == (413, "file_too_large")


def test_failed_extraction_is_reported(client):
    listing = client.post("/v1/listings", json={"url": "http://127.0.0.1/admin"}).json()
    extract(client.queue.messages[0], client.storage, FakeLLM(), SafeFetcher())
    after = client.get(f"/v1/listings/{listing['id']}").json()
    assert after["status"] == "failed"
    assert after["job"]["error"]["code"] == "unsafe_url"


def test_provider_comes_from_config(tmp_path):
    assert isinstance(llm_from_env({}), FakeLLM)
    assert isinstance(llm_from_env({"LLM_PROVIDER": "none"}), NoLLM)
    with pytest.raises(ValueError):
        llm_from_env({"LLM_PROVIDER": "anthropic"})
    client = llm_from_env({"LLM_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "x", "LLM_MODEL": "chosen"})
    assert isinstance(client, AnthropicLLM) and client.model == "chosen"
    saved = tmp_path / "answer.json"
    saved.write_text(chart().model_dump_json())
    assert llm_from_env({"FAKE_LLM_RESPONSE": str(saved)}).from_image(b"") == chart()


def test_anthropic_request_and_answers(monkeypatch):
    """Checks our side of the call against the real SDK, with the HTTP reply replaced."""
    import json

    import anthropic
    import httpx2 as httpx

    from fitcore.errors import FitError

    seen, reply = [], {"stop_reason": "end_turn", "text": chart().model_dump_json()}

    def answer(request):
        seen.append(json.loads(request.content))
        body = {
            "id": "msg", "type": "message", "role": "assistant", "model": "m", "stop_sequence": None,
            "content": [{"type": "text", "text": reply["text"]}] if reply["text"] else [],
            "stop_reason": reply["stop_reason"], "usage": {"input_tokens": 1, "output_tokens": 1},
        }  # fmt: skip
        return httpx.Response(200, json=body)

    client = AnthropicLLM("some-model", "key")
    client.client = anthropic.Anthropic(
        api_key="key", http_client=httpx.Client(transport=httpx.MockTransport(answer))
    )
    assert client.from_image(png((3000, 1000))) == chart()
    assert seen[0]["output_config"]["format"]["type"] == "json_schema"
    assert seen[0]["messages"][0]["content"][0]["source"]["media_type"] == "image/png"
    assert client.from_text("x") == chart()
    for stop, text in (("refusal", ""), ("max_tokens", '{"title":'), ("schema_enforcement_failed", "{}")):
        reply.update(stop_reason=stop, text=text)
        with pytest.raises(FitError):
            client.from_text("x")


@pytest.mark.live
def test_live_model_reads_a_chart_image():
    from PIL import ImageDraw

    image = Image.new("RGB", (900, 260), "white")
    draw = ImageDraw.Draw(image)
    lines = ["Garment measurements, laid flat (cm)", "Size | Pit to pit | Length | Shoulder | Sleeve",
             "M    | 52         | 72     | 45       | 21", "L    | 55         | 74     | 46.5     | 22"]  # fmt: skip
    for i, line in enumerate(lines):
        draw.text((20, 20 + 55 * i), line, fill="black", font_size=30)
    output = io.BytesIO()
    image.save(output, "PNG")
    listing = llm_from_env({**os.environ, "LLM_PROVIDER": "anthropic"}).from_image(output.getvalue())
    found = read_table(listing.tables[0].to_raw("image"), FIELDS)
    assert found.kind == "garment_measurements"
    assert found.sizes["L"]["shoulder_width_cm"]["value"] == 46.5
