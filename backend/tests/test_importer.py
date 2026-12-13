import httpx
import ipaddress
import json
import socket
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.routers import specs
from app.services import importer

client = TestClient(app)

GOOD = {
    "openapi": "3.0.0",
    "info": {"title": "Books", "version": "1.0.0"},
    "paths": {"/books": {"get": {"responses": {"200": {"description": "ok"}}}}},
    "components": {"schemas": {}},
}


def test_import_json_content():
    doc = importer.import_openapi(content=json.dumps(GOOD))
    assert doc["info"]["title"] == "Books"


def test_import_yaml_content():
    doc = importer.import_openapi(content="openapi: 3.0.0\ninfo:\n  title: Books\n  version: 1.0.0\npaths:\n  /books:\n    get:\n      responses:\n        '200':\n          description: ok\n")
    assert doc["openapi"] == "3.0.0"


def test_import_rejects_both_and_neither():
    with pytest.raises(ValueError, match="exactly one"):
        importer.import_openapi()
    with pytest.raises(ValueError, match="exactly one"):
        importer.import_openapi(url="http://example.com/x", content="{}")


def test_import_rejects_invalid_document():
    bad = dict(GOOD, info={"title": "", "version": "1"})
    with pytest.raises(ValueError, match="not usable OpenAPI"):
        importer.import_openapi(content=json.dumps(bad))


def test_import_rejects_garbage():
    with pytest.raises(ValueError, match="could not parse"):
        importer.import_openapi(content="{unclosed: [bracket")


def test_import_ssrf_guard_blocks_internal():
    for url in ("file:///etc/passwd", "http://169.254.169.254/latest",
                "http://localhost:8080/admin", "http://127.0.0.1/x"):
        with pytest.raises(ValueError, match="rejected"):
            importer.import_openapi(url=url)


def _fake_dns(monkeypatch):
    """This sandbox resolves example.com to a non-global IP; fake public DNS."""
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *a, **k: [(2, 1, 6, "", ("93.184.216.34", 0))],
    )


class _FakeStream:
    """Minimal httpx streaming-response stand-in for _fetch_guarded."""

    def __init__(self, status_code=200, headers=None, chunks=()):
        self.status_code = status_code
        self.headers = headers or {}
        self._chunks = list(chunks)
        self.read_bytes = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def iter_bytes(self):
        for chunk in self._chunks:
            self.read_bytes += len(chunk)
            yield chunk

    def raise_for_status(self):
        pass

    @property
    def request(self):
        return httpx.Request("GET", "https://example.com/swagger.json")


def test_import_url_fetch(monkeypatch):
    _fake_dns(monkeypatch)
    body = json.dumps(GOOD).encode()
    monkeypatch.setattr(
        httpx, "stream",
        lambda *a, **k: _FakeStream(chunks=[body]))
    doc = importer.import_openapi(url="https://example.com/swagger.json")
    assert doc["info"]["title"] == "Books"


def test_import_url_oversize(monkeypatch):
    """Security pass 2026-12-08 (F2): the 2 MB fetch cap is enforced
    while streaming, not after buffering: the read stops at the chunk
    that crosses the cap."""
    _fake_dns(monkeypatch)
    one_mb = b"x" * (1024 * 1024)
    big = _FakeStream(chunks=[one_mb] * 3)
    monkeypatch.setattr(httpx, "stream", lambda *a, **k: big)
    with pytest.raises(ValueError, match="too large"):
        importer.import_openapi(url="https://example.com/big.json")
    # The 3rd chunk crosses 2 MB, so it is the last one pulled.
    assert big.read_bytes == 3 * 1024 * 1024


def _redirect_resp(location):
    return _FakeStream(status_code=302, headers={"location": location})


def _fake_dns_loopback_aware(monkeypatch):
    """Fake public DNS, but IP literals still resolve to themselves."""
    def fake(host, *a, **k):
        try:
            addr = str(ipaddress.ip_address(host))
        except ValueError:
            addr = "93.184.216.34"
        return [(2, 1, 6, "", (addr, 0))]

    monkeypatch.setattr(socket, "getaddrinfo", fake)


def test_import_redirect_to_internal_blocked(monkeypatch):
    _fake_dns_loopback_aware(monkeypatch)
    calls = []

    def fake_stream(method, url, **kwargs):
        calls.append(url)
        assert kwargs.get("follow_redirects") is False
        return _redirect_resp("http://127.0.0.1/admin")

    monkeypatch.setattr(httpx, "stream", fake_stream)
    with pytest.raises(ValueError, match="rejected"):
        importer.import_openapi(url="https://example.com/swagger.json")
    assert calls == ["https://example.com/swagger.json"]


def test_import_redirect_to_public_followed(monkeypatch):
    _fake_dns(monkeypatch)
    seen = []

    def fake_stream(method, url, **kwargs):
        seen.append(url)
        if url == "https://example.com/swagger.json":
            return _redirect_resp("https://cdn.example.com/swagger.json")
        return _FakeStream(chunks=[json.dumps(GOOD).encode()])

    monkeypatch.setattr(httpx, "stream", fake_stream)
    doc = importer.import_openapi(url="https://example.com/swagger.json")
    assert doc["info"]["title"] == "Books"
    assert seen == ["https://example.com/swagger.json",
                    "https://cdn.example.com/swagger.json"]


def test_import_too_many_redirects(monkeypatch):
    _fake_dns(monkeypatch)

    def fake_stream(method, url, **kwargs):
        return _redirect_resp("https://example.com/loop")

    monkeypatch.setattr(httpx, "stream", fake_stream)
    with pytest.raises(ValueError, match="too many redirects"):
        importer.import_openapi(url="https://example.com/swagger.json")


def test_router_import_success(monkeypatch):
    monkeypatch.setattr(specs, "import_openapi", lambda url=None, content=None: GOOD)
    r = client.post("/specs/import", json={"content": "{}"})
    assert r.status_code == 200
    assert r.json() == GOOD


def test_router_import_invalid_is_422(monkeypatch):
    def boom(url=None, content=None):
        raise ValueError("not usable")

    monkeypatch.setattr(specs, "import_openapi", boom)
    r = client.post("/specs/import", json={"content": "{}"})
    assert r.status_code == 422


def test_router_import_network_error_is_502(monkeypatch):
    def boom(url=None, content=None):
        raise httpx.ConnectError("no route")

    monkeypatch.setattr(specs, "import_openapi", boom)
    r = client.post("/specs/import", json={"url": "https://example.com/x"})
    assert r.status_code == 502


def test_import_dns_failure(monkeypatch):
    """An unresolvable host is rejected by the SSRF guard, not passed to
    httpx."""
    def _boom(host, *a, **k):
        raise socket.gaierror("Name or service not known")

    monkeypatch.setattr(socket, "getaddrinfo", _boom)
    with pytest.raises(ValueError, match="cannot resolve host"):
        importer.import_openapi(url="https://example.com/swagger.json")


def test_fetch_redirect_without_location_returns_response(monkeypatch):
    """A redirect status with no location header ends the fetch: the
    response is returned as-is instead of looping."""
    _fake_dns(monkeypatch)
    monkeypatch.setattr(
        httpx, "stream",
        lambda *a, **k: _FakeStream(status_code=302))
    resp = importer._fetch_guarded("https://example.com/swagger.json")
    assert resp.status_code == 302
    assert resp.content == b""


def test_parse_rejects_non_object_document():
    """A valid JSON document that is not an object (here, a list) is not
    a usable OpenAPI document."""
    with pytest.raises(ValueError, match="must be a JSON/YAML object"):
        importer.import_openapi(content="[1, 2, 3]")


def test_import_oversize_content():
    """The 2 MB limit applies to pasted content, not just fetched URLs."""
    with pytest.raises(ValueError, match="too large"):
        importer.import_openapi(
            content="x" * (importer.MAX_IMPORT_BYTES + 1))


def test_import_ssrf_guard_blocks_nat64_and_special_ranges():
    """Security pass 2026-12-13: is_global is True for NAT64
    64:ff9b::/96 (embeds an IPv4 a translating egress would route
    to, loopback included), site-local, and multicast."""
    for url in ("http://[64:ff9b::7f00:1]/x",
                "http://[64:ff9b::a9fe:a9fe]/x",
                "http://[fec0::1]/x",
                "http://[ff02::1]/x"):
        with pytest.raises(ValueError, match="rejected"):
            importer.import_openapi(url=url)
