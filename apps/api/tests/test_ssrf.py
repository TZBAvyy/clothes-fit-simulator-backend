from __future__ import annotations

import socket
import threading
import time

import pytest

from fitapi.extraction.fetch import HTML_TYPES, FetchError, SafeFetcher, is_public

PUBLIC = "93.184.216.34"


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1", "127.8.8.8", "0.0.0.0", "10.0.0.5", "172.16.0.1", "192.168.1.1", "169.254.169.254",
        "100.64.0.1", "224.0.0.1", "255.255.255.255", "240.0.0.1", "::1", "::", "fe80::1", "fe80::1%eth0",
        "fc00::1", "fd00:ec2::254", "ff02::1", "::ffff:127.0.0.1", "::ffff:169.254.169.254",
        "64:ff9b::a9fe:a9fe", "2002:7f00:1::", "2001:0:7f00:1::", "nonsense",
    ],
)  # fmt: skip
def test_internal_addresses_are_not_public(address):
    assert not is_public(address)


@pytest.mark.parametrize("address", [PUBLIC, "8.8.8.8", "2606:4700:4700::1111", "::ffff:8.8.8.8"])
def test_public_addresses(address):
    assert is_public(address)


def code_of(fetcher, url):
    with pytest.raises(FetchError) as error:
        fetcher.fetch(url, HTML_TYPES)
    return error.value.code


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd", "ftp://example.com/", "gopher://example.com/", "http://127.0.0.1/",
        "http://localhost/", "http://[::1]/", "http://169.254.169.254/latest/meta-data/", "http://2130706433/",
        "http://0x7f000001/", "http://0177.0.0.1/", "http://127.1/", "http://user:pass@example.com/",
        "http://example.com:22/", "http://example.com:6379/", "http://example.com:99999/", "http:///x", "//x",
    ],
)  # fmt: skip
def test_unsafe_urls_are_refused(url):
    assert code_of(SafeFetcher(), url) == "unsafe_url"


def test_a_name_that_points_inside_is_refused():
    assert code_of(SafeFetcher(resolver=lambda h, p: ["10.1.2.3"]), "http://shop.test/") == "unsafe_url"
    # One bad address among good ones is enough.
    mixed = SafeFetcher(resolver=lambda h, p: [PUBLIC, "192.168.0.1"])
    assert code_of(mixed, "http://shop.test/") == "unsafe_url"


class RawServer:
    """Answers each connection with the bytes for its path."""

    def __init__(self, answers):
        self.answers, self.requests = answers, []
        self.socket = socket.create_server(("127.0.0.1", 0))
        self.port = self.socket.getsockname()[1]
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                connection, _ = self.socket.accept()
            except OSError:
                return
            threading.Thread(target=self.answer, args=(connection,), daemon=True).start()

    def answer(self, connection):
        with connection:
            path = connection.recv(4096).split(b" ")[1].decode()
            self.requests.append(path)
            try:
                for part in self.answers.get(path, [b"HTTP/1.1 404 No\r\ncontent-length: 0\r\n\r\n"]):
                    if isinstance(part, float):
                        time.sleep(part)
                    else:
                        connection.sendall(part)
            except OSError:
                pass


def redirect(target):
    return [f"HTTP/1.1 302 Found\r\nlocation: {target}\r\ncontent-length: 0\r\n\r\n".encode()]


def ok(body, *headers):
    lines = ["HTTP/1.1 200 OK", *(headers or ["content-type: text/html"]), "connection: close"]
    return ["\r\n".join(lines).encode() + b"\r\n\r\n", *body]


@pytest.fixture
def serve():
    servers = []

    def start(answers, **options):
        server = RawServer(answers)
        servers.append(server)
        names = {"shop.test": ["127.0.0.1"], "inside.test": ["10.0.0.9"], "meta.test": ["169.254.169.254"]}
        fetcher = SafeFetcher(
            resolver=lambda host, port: names.get(host, [host]),
            allowed=lambda address: address == "127.0.0.1",
            ports=(80, 443, server.port),
            **options,
        )
        return server, fetcher, f"http://shop.test:{server.port}"

    yield start
    for server in servers:
        server.socket.close()


@pytest.mark.parametrize(
    "target",
    ["http://inside.test/", "http://meta.test/latest/", "http://169.254.169.254/", "file:///etc/passwd",
     "http://shop.test:22/", "//10.0.0.9/"],
)  # fmt: skip
def test_every_redirect_is_checked_again(serve, target):
    _, fetcher, base = serve({"/a": redirect("/b"), "/b": redirect(target)})
    assert code_of(fetcher, base + "/a") == "unsafe_url"


def test_dns_that_changes_its_answer(serve):
    """The address is checked when connecting, so a second answer gets checked too."""
    server, _, _ = serve({"/": ok([b"<p>hi"])})
    answers = [["127.0.0.1"], ["10.0.0.9"]]
    fetcher = SafeFetcher(
        resolver=lambda h, p: answers.pop(0), allowed=lambda a: a == "127.0.0.1", ports=(server.port,)
    )
    assert code_of(fetcher, f"http://shop.test:{server.port}/") == "unsafe_url"
    assert server.requests == ["/robots.txt"]


def test_safe_redirects_work_but_loops_end(serve):
    _, fetcher, base = serve({"/a": redirect("/b"), "/b": ok([b"<p>hi"]), "/loop": redirect("/loop")})
    page = fetcher.fetch(base + "/a", HTML_TYPES)
    assert (page.url, page.body) == (base + "/b", b"<p>hi")
    assert code_of(fetcher, base + "/loop") == "unreachable"


def test_size_limit_ignores_what_the_server_claims(serve):
    _, fetcher, base = serve({"/big": ok([b"x" * 2000] * 10)}, max_bytes=5000)
    assert code_of(fetcher, base + "/big") == "too_large"


def test_compressed_bombs_are_limited(serve):
    import gzip

    bomb = gzip.compress(b"0" * 5_000_000)
    answers = {"/bomb": ok([bomb], "content-type: text/html", "content-encoding: gzip")}
    _, fetcher, base = serve(answers, max_bytes=100_000)
    assert len(bomb) < 100_000
    assert code_of(fetcher, base + "/bomb") == "too_large"


def test_content_type_is_checked(serve):
    _, fetcher, base = serve(
        {"/x": ok([b"%PDF"], "content-type: application/pdf"), "/y": ok([b"?"], "x-a: b")}
    )
    assert code_of(fetcher, base + "/x") == "wrong_type"
    assert code_of(fetcher, base + "/y") == "wrong_type"


def test_time_limit_covers_a_slow_drip(serve):
    _, fetcher, base = serve({"/slow": ok([b"x", 0.3] * 30)}, total_seconds=1.0)
    started = time.monotonic()
    assert code_of(fetcher, base + "/slow") == "unreachable"
    assert time.monotonic() - started < 3


def test_robots_txt_is_obeyed(serve):
    robots = ok([b"User-agent: *\nDisallow: /no"], "content-type: text/plain")
    server, fetcher, base = serve({"/robots.txt": robots, "/no": ok([b"x"]), "/yes": ok([b"x"])})
    assert code_of(fetcher, base + "/no") == "blocked"
    assert "/no" not in server.requests
    assert fetcher.fetch(base + "/yes", HTML_TYPES).body == b"x"
