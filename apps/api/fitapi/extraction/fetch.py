"""Fetches public web pages without letting a user reach our own network (SSRF)."""

from __future__ import annotations

import gzip
import ipaddress
import socket
import ssl
import time
import zlib
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import certifi
import httpcore

USER_AGENT = "GarmentFitBot/1.0 (university research project)"
ROBOTS_NAME = "GarmentFitBot"
HTML_TYPES = ("text/html", "application/xhtml+xml")
IMAGE_TYPES = ("image/png", "image/jpeg", "image/webp")
# Ranges that Python counts as global but that can lead back to a private IPv4 address.
TUNNELS = [ipaddress.ip_network(n) for n in ("64:ff9b::/96", "64:ff9b:1::/48", "2002::/16", "2001::/32")]

Resolver = Callable[[str, int], list[str]]


class FetchError(Exception):
    """`code` is unsafe_url, blocked, not_found, too_large, wrong_type or unreachable."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Page:
    url: str
    content_type: str
    body: bytes


def resolve(host: str, port: int) -> list[str]:
    try:
        found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        raise FetchError("unreachable") from None
    return [str(item[4][0]) for item in found]


def is_public(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        elif any(ip in network for network in TUNNELS):
            return False
    return ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_unspecified)


class SafeBackend(httpcore.NetworkBackend):
    """Resolves the name, checks every address, then connects to the checked address itself.

    Checking at connection time leaves no gap in which DNS could change its answer.
    """

    def __init__(self, resolver: Resolver, allowed: Callable[[str], bool]):
        self.resolver, self.allowed = resolver, allowed
        self.backend = httpcore.SyncBackend()

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.NetworkStream:
        addresses = self.resolver(host, port)
        if not addresses or not all(self.allowed(a) for a in addresses):
            raise FetchError("unsafe_url")
        return self.backend.connect_tcp(addresses[0], port, timeout, local_address, socket_options)

    def connect_unix_socket(self, *args: Any, **kwargs: Any) -> httpcore.NetworkStream:
        raise FetchError("unsafe_url")


class SafeFetcher:
    def __init__(
        self,
        max_bytes: int = 5_000_000,
        total_seconds: float = 20.0,
        max_redirects: int = 5,
        resolver: Resolver = resolve,
        allowed: Callable[[str], bool] = is_public,
        ports: tuple[int, ...] = (80, 443),
    ):
        self.max_bytes, self.total_seconds, self.max_redirects = max_bytes, total_seconds, max_redirects
        self.ports = ports
        self.pool = httpcore.ConnectionPool(
            ssl_context=ssl.create_default_context(cafile=certifi.where()),
            network_backend=SafeBackend(resolver, allowed),
            max_keepalive_connections=0,
        )
        self.robots: dict[str, RobotFileParser] = {}

    def check_url(self, url: str) -> None:
        try:
            parts = urlsplit(url)
            port = parts.port or (443 if parts.scheme == "https" else 80)
        except ValueError:
            raise FetchError("unsafe_url") from None
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
            raise FetchError("unsafe_url")
        if port not in self.ports:
            raise FetchError("unsafe_url")

    def fetch(self, url: str, content_types: tuple[str, ...], respect_robots: bool = True) -> Page:
        deadline = time.monotonic() + self.total_seconds
        for _ in range(self.max_redirects + 1):
            self.check_url(url)
            if respect_robots and not self._robots_allow(url, deadline):
                raise FetchError("blocked")
            status, headers, body = self._request(url, content_types, deadline)
            if status in (301, 302, 303, 307, 308) and headers.get("location"):
                url = urljoin(url, headers["location"])
                continue
            if status in (404, 410):
                raise FetchError("not_found")
            if status >= 400:
                raise FetchError("blocked" if status in (401, 403, 429, 503) else "unreachable")
            return Page(url, headers.get("content-type", ""), body)
        raise FetchError("unreachable")

    def _request(
        self, url: str, content_types: tuple[str, ...], deadline: float
    ) -> tuple[int, dict[str, str], bytes]:
        left = deadline - time.monotonic()
        if left <= 0:
            raise FetchError("unreachable")
        step = min(left, 8.0)
        timeouts = {"connect": step, "read": step, "write": step, "pool": step}
        request_headers = {
            "User-Agent": USER_AGENT,
            "Accept": ", ".join(content_types),
            "Accept-Encoding": "identity",
            "Host": urlsplit(url).netloc,
        }
        try:
            with self.pool.stream(
                "GET", url, headers=request_headers, extensions={"timeout": timeouts}
            ) as response:
                headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in response.headers}
                if response.status != 200:
                    return response.status, headers, b""
                kind = headers.get("content-type", "").split(";")[0].strip().lower()
                if kind not in content_types:
                    raise FetchError("wrong_type")
                body = bytearray()
                for chunk in response.iter_stream():
                    body += chunk
                    if len(body) > self.max_bytes:
                        raise FetchError("too_large")
                    if time.monotonic() > deadline:
                        raise FetchError("unreachable")
                return response.status, headers, self._decode(bytes(body), headers)
        except (httpcore.NetworkError, httpcore.TimeoutException, httpcore.ProtocolError, OSError):
            raise FetchError("unreachable") from None
        except (ValueError, TypeError, httpcore.UnsupportedProtocol):
            raise FetchError("unsafe_url") from None

    def _decode(self, body: bytes, headers: dict[str, str]) -> bytes:
        """We ask for plain bytes, but some servers compress anyway."""
        encoding = headers.get("content-encoding", "identity").lower()
        if encoding == "identity":
            return body
        if encoding not in ("gzip", "x-gzip"):
            raise FetchError("wrong_type")
        try:
            plain = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(body, self.max_bytes + 1)
        except (zlib.error, gzip.BadGzipFile):
            raise FetchError("unreachable") from None
        if len(plain) > self.max_bytes:
            raise FetchError("too_large")
        return plain

    def _robots_allow(self, url: str, deadline: float) -> bool:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self.robots:
            rules = RobotFileParser()
            target = f"{origin}/robots.txt"
            try:
                for _ in range(3):
                    self.check_url(target)
                    status, headers, body = self._request(target, ("text/plain",), deadline)
                    if status in (301, 302, 303, 307, 308) and headers.get("location"):
                        target = urljoin(target, headers["location"])
                        continue
                    break
                if status == 200:
                    rules.parse(body.decode("utf-8", "replace").splitlines())
                elif status in (401, 403, 429) or status >= 500:
                    rules.disallow_all = True
                else:
                    rules.allow_all = True
            except FetchError as error:
                if error.code == "unsafe_url":
                    raise
                # A web page in place of robots.txt means there is none. If the host cannot be
                # reached, the page request will fail in the same way.
                rules.allow_all = True
            self.robots[origin] = rules
        return self.robots[origin].can_fetch(ROBOTS_NAME, url)
