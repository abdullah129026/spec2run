from fastapi.testclient import TestClient

from app.main import app
from app.routers import specs

client = TestClient(app)


def test_generate_returns_spec(monkeypatch):
    spec = {"openapi": "3.0.0", "info": {"title": "x", "version": "1"}}
    monkeypatch.setattr(specs, "prompt_to_spec", lambda p, o: spec)
    r = client.post("/specs/generate", json={"prompt": "A todo API"})
    assert r.status_code == 200
    assert r.json() == spec


def test_generate_passes_options(monkeypatch):
    seen = {}
    monkeypatch.setattr(specs, "prompt_to_spec", lambda p, o: seen.update({"p": p, "o": o}) or {})
    client.post("/specs/generate", json={"prompt": "x", "auth": True})
    assert seen == {"p": "x", "o": {"auth": True, "database": "postgres", "language": "python"}}


def test_generate_returns_clarification_payload(monkeypatch):
    payload = {"needs_clarification": True, "questions": ["What should it manage?"]}
    monkeypatch.setattr(specs, "prompt_to_spec", lambda p, o: payload)
    r = client.post("/specs/generate", json={"prompt": "Make me an API"})
    assert r.status_code == 200
    assert r.json() == payload


def test_generate_rejects_oversize_prompt():
    r = client.post("/specs/generate", json={"prompt": "x" * 4001})
    assert r.status_code == 422


def test_generate_missing_key_is_503(monkeypatch):
    def boom(prompt, options):
        raise RuntimeError("SPEC2RUN_GROQ_API_KEY is not set")

    monkeypatch.setattr(specs, "prompt_to_spec", boom)
    r = client.post("/specs/generate", json={"prompt": "x"})
    assert r.status_code == 503


def test_generate_invalid_draft_is_422(monkeypatch):
    def boom(prompt, options):
        raise ValueError("model produced invalid OpenAPI: bad")

    monkeypatch.setattr(specs, "prompt_to_spec", boom)
    r = client.post("/specs/generate", json={"prompt": "x"})
    assert r.status_code == 422


def test_refine_appends_answers(monkeypatch):
    seen = {}
    monkeypatch.setattr(specs, "prompt_to_spec", lambda p, o: seen.update({"p": p}) or {})
    client.post(
        "/specs/refine",
        json={
            "prompt": "Make me an API for my shop",
            "questions": ["What should it manage?"],
            "answers": ["book inventory"],
        },
    )
    assert "book inventory" in seen["p"]


def test_refine_rejects_oversize_answer():
    r = client.post(
        "/specs/refine",
        json={
            "prompt": "Make me an API for my shop",
            "questions": ["What should it manage?"],
            "answers": ["x" * 1001],
        },
    )
    assert r.status_code == 422


def test_patch_rejects_oversize_spec_before_llm(monkeypatch):
    from tests.test_validate import valid_spec

    called = []
    monkeypatch.setattr(
        specs, "patch_spec", lambda s, p, o: called.append(1) or {}
    )
    spec = valid_spec()
    spec["info"]["description"] = "x" * (2 * 1024 * 1024)
    r = client.post("/specs/patch", json={"spec": spec, "prompt": "rename it"})
    assert r.status_code == 413
    assert called == []


def _events(resp):
    import json as _json

    out = []
    for block in resp.text.strip().split("\n\n"):
        lines = dict(
            line.split(": ", 1) for line in block.splitlines() if ": " in line
        )
        out.append((lines["event"], _json.loads(lines["data"])))
    return out


def test_generate_events_streams_stages_then_result(monkeypatch):
    """V2 item 4: spec, validate, render stages in order, each started
    then done, then one result event with the spec and rendered files."""
    from tests.test_slots import BOOKSTORE

    monkeypatch.setattr(specs, "prompt_to_spec", lambda p, o: BOOKSTORE)
    r = client.post("/specs/generate/events", json={"prompt": "bookstore"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    events = _events(r)
    stages = [(d["stage"], d["status"]) for e, d in events if e == "stage"]
    assert stages == [
        ("spec", "started"), ("spec", "done"),
        ("validate", "started"), ("validate", "done"),
        ("render", "started"), ("render", "done"),
    ]
    assert all("at" in d for e, d in events if e == "stage")
    kind, result = events[-1]
    assert kind == "result"
    assert result["spec"] == BOOKSTORE
    assert "app.py" in result["files"]


def test_generate_events_failed_stage_is_named_and_closes(monkeypatch):
    def boom(prompt, options):
        raise ValueError("model produced invalid OpenAPI: bad")

    monkeypatch.setattr(specs, "prompt_to_spec", boom)
    r = client.post("/specs/generate/events", json={"prompt": "x"})
    events = _events(r)
    assert events[-1][0] == "stage"
    assert events[-1][1]["stage"] == "spec"
    assert events[-1][1]["status"] == "failed"
    assert "invalid OpenAPI" in events[-1][1]["error"]
    assert not any(e == "result" for e, _ in events)


def test_generate_events_clarification_skips_later_stages(monkeypatch):
    payload = {"needs_clarification": True, "questions": ["What?"]}
    monkeypatch.setattr(specs, "prompt_to_spec", lambda p, o: payload)
    r = client.post("/specs/generate/events", json={"prompt": "vague"})
    events = _events(r)
    assert [d["stage"] for e, d in events if e == "stage"] == ["spec", "spec"]
    assert events[-1] == ("result", payload)
