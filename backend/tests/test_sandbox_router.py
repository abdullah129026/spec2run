"""Sandbox HTTP API, with the process layer faked (see test_sandbox.py
for the real boot machinery)."""
import json

import httpx
from fastapi.testclient import TestClient

from app.main import app
from app.services import sandbox as sandbox_svc
from app.services.sandbox import Sandbox
from tests.test_slots import BOOKSTORE

client = TestClient(app)


def _box(**kw):
    class Proc:
        def poll(self):
            return None  # still running

    kw.setdefault("id", "a" * 32)
    kw.setdefault("dir", "/tmp/x")
    kw.setdefault("port", 1)
    kw.setdefault("process", Proc())
    kw.setdefault("database", "sqlite")
    kw.setdefault("branch_id", None)
    kw.setdefault("expires_at", 0.0)
    return Sandbox(**kw)


def test_up_boots_rendered_files(monkeypatch):
    seen = {}

    def fake_boot(files, database="auto"):
        seen["files"] = files
        seen["database"] = database
        return _box()

    monkeypatch.setattr(sandbox_svc, "boot", fake_boot)
    r = client.post(
        "/sandbox/up", json={"spec": BOOKSTORE, "auth": True, "database": "sqlite"}
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["proxy_url"] == f"/sandbox/{'a' * 32}/proxy"
    assert body["database"] == "sqlite"
    assert "app.py" in seen["files"]  # rendered server-side, never trusted
    assert "bcrypt" in seen["files"]["app.py"]  # auth=true reached the template
    assert seen["database"] == "sqlite"


def test_up_rejects_bad_spec():
    r = client.post("/sandbox/up", json={"spec": {"openapi": "3.0.0"}})
    assert r.status_code == 422


def test_up_boot_failure_is_502(monkeypatch):
    def boom(files, database="auto"):
        raise sandbox_svc.SandboxError("service failed to boot: nope")

    monkeypatch.setattr(sandbox_svc, "boot", boom)
    r = client.post("/sandbox/up", json={"spec": BOOKSTORE})
    assert r.status_code == 502 and "nope" in r.json()["detail"]


def test_status_and_down(monkeypatch):
    box = _box()
    monkeypatch.setattr(sandbox_svc, "get", lambda sid: box if sid == box.id else None)
    assert client.get(f"/sandbox/{box.id}").status_code == 200
    assert client.get("/sandbox/" + "b" * 32).status_code == 404
    assert client.get("/sandbox/not-an-id").status_code == 404

    monkeypatch.setattr(sandbox_svc, "kill", lambda sid: sid == box.id)
    assert client.delete(f"/sandbox/{box.id}").status_code == 204
    assert client.delete("/sandbox/" + "b" * 32).status_code == 404


def test_logs(monkeypatch):
    box = _box()
    monkeypatch.setattr(sandbox_svc, "get", lambda sid: box)
    monkeypatch.setattr(
        sandbox_svc, "log_tail", lambda sb, n: ["l1", "l2"][:n]
    )
    r = client.get(f"/sandbox/{box.id}/logs", params={"tail": 1})
    assert r.json() == {"lines": ["l1"]}
    assert client.get(f"/sandbox/{box.id}/logs", params={"tail": 0}).status_code == 422


def test_proxy_forwards(monkeypatch):
    box = _box()
    monkeypatch.setattr(sandbox_svc, "get", lambda sid: box)
    seen = {}

    def fake_proxy(sb, method, path, query, headers, body):
        seen.update(method=method, path=path, query=query, body=body)
        return httpx.Response(201, json={"id": 1})

    monkeypatch.setattr(sandbox_svc, "proxy", fake_proxy)
    r = client.post(
        f"/sandbox/{box.id}/proxy/books?x=1", json={"title": "Dune"}
    )
    assert r.status_code == 201 and r.json() == {"id": 1}
    assert seen["method"] == "POST" and seen["path"] == "books"
    assert seen["query"] == "x=1" and b"Dune" in seen["body"]


def test_proxy_unknown_sandbox():
    assert client.get("/sandbox/" + "c" * 32 + "/proxy/health").status_code == 404


def test_proxy_rejects_oversized_body(monkeypatch):
    box = _box()
    monkeypatch.setattr(sandbox_svc, "get", lambda sid: box)
    called = []
    monkeypatch.setattr(
        sandbox_svc, "proxy", lambda *a, **k: called.append(True))
    r = client.post(
        f"/sandbox/{box.id}/proxy/books", content=b"x" * (10 * 1024 * 1024 + 1)
    )
    assert r.status_code == 413
    assert "10 MB" in r.json()["detail"]
    assert called == [], "oversized body must never reach the sandbox"


def test_request_body_cap_rejects_before_routing(monkeypatch):
    """Security pass 2026-12-08 (F1): the transport-level body cap
    rejects on Content-Length before any route reads the body. A
    10 MB+ import body is a 413 from the middleware, not a 422 from
    the importer's own 2 MB check after parsing."""
    big = "x" * (10 * 1024 * 1024 + 1)
    r = client.post("/specs/import", json={"content": big})
    assert r.status_code == 413
    assert "10 MB" in r.json()["detail"]


def test_proxy_sandbox_error_is_502(monkeypatch):
    box = _box()
    monkeypatch.setattr(sandbox_svc, "get", lambda sid: box)

    def boom(*args, **kwargs):
        raise sandbox_svc.SandboxError("connection refused")

    monkeypatch.setattr(sandbox_svc, "proxy", boom)
    r = client.post(f"/sandbox/{box.id}/proxy/books", json={"title": "Dune"})
    assert r.status_code == 502
    assert "connection refused" in r.json()["detail"]


def test_proxy_rewrites_child_loopback_location(monkeypatch):
    """Security pass 2026-12-13: the child's slash-redirect Location
    points at its loopback bind; verbatim it navigates the visitor's
    browser to their own machine. It must come back under the proxy."""
    box = _box(port=4321)
    monkeypatch.setattr(sandbox_svc, "get", lambda sid: box)
    monkeypatch.setattr(
        sandbox_svc, "proxy",
        lambda *a, **k: httpx.Response(
            307, headers={"location": "http://127.0.0.1:4321/books?x=1"}),
    )
    r = client.get(f"/sandbox/{box.id}/proxy/books/",
                   follow_redirects=False)
    assert r.status_code == 307
    assert r.headers["location"] == f"/sandbox/{box.id}/proxy/books?x=1"


def _events(text):
    out = []
    for block in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        out.append((lines["event"], json.loads(lines["data"])))
    return out


def test_up_events_streams_boot_and_smoke_stages(monkeypatch):
    monkeypatch.setattr(sandbox_svc, "boot", lambda files, database="auto": _box())
    monkeypatch.setattr(
        "app.routers.sandbox.smoke_test", lambda sb, spec, rendered: [])
    r = client.post("/sandbox/up/events",
                    json={"spec": BOOKSTORE, "database": "sqlite"})
    assert r.status_code == 200, r.text
    events = _events(r.text)
    stages = [(p["stage"], p["status"]) for e, p in events if e == "stage"]
    assert stages == [
        ("validate", "started"), ("validate", "done"),
        ("render", "started"), ("render", "done"),
        ("boot", "started"), ("boot", "done"),
        ("smoke", "started"), ("smoke", "done"),
    ]
    assert all("at" in p for e, p in events if e == "stage")
    result = events[-1]
    assert result[0] == "result"
    assert result[1]["proxy_url"] == f"/sandbox/{'a' * 32}/proxy"
    assert result[1]["smoke_failures"] == []


def test_up_events_boot_failure_names_stage_and_closes(monkeypatch):
    def boom(files, database="auto"):
        raise sandbox_svc.SandboxError("service failed to boot: nope")

    monkeypatch.setattr(sandbox_svc, "boot", boom)
    r = client.post("/sandbox/up/events", json={"spec": BOOKSTORE})
    events = _events(r.text)
    assert events[-1][0] == "stage"
    failed = events[-1][1]
    assert failed["stage"] == "boot" and failed["status"] == "failed"
    assert "nope" in failed["error"] and failed["http_status"] == 502
    assert not any(e == "result" for e, _ in events)


def test_up_events_smoke_failure_still_returns_sandbox(monkeypatch):
    monkeypatch.setattr(sandbox_svc, "boot", lambda files, database="auto": _box())
    monkeypatch.setattr(
        "app.routers.sandbox.smoke_test",
        lambda sb, spec, rendered: ["GET /books -> 500"])
    r = client.post("/sandbox/up/events", json={"spec": BOOKSTORE})
    events = _events(r.text)
    smoke = [p for e, p in events if e == "stage" and p["stage"] == "smoke"]
    assert smoke[-1]["status"] == "failed"
    assert "GET /books -> 500" in smoke[-1]["error"]
    assert events[-1][0] == "result"
    assert events[-1][1]["smoke_failures"] == ["GET /books -> 500"]


def test_up_events_bad_spec_fails_validate_stage():
    r = client.post("/sandbox/up/events", json={"spec": {"openapi": "3.0.0"}})
    events = _events(r.text)
    assert events[-1][1]["stage"] == "validate"
    assert events[-1][1]["status"] == "failed"
    assert events[-1][1]["http_status"] == 422
    assert not any(e == "result" for e, _ in events)
