"""Feedback loop (Spec2Run v2 item 2): the opt-in control on a generated
service result, backend side.

A tester reports worked / broke / wrong output with the prompt, the
stage reached, and a failure note. No personal data is accepted: the
request model forbids extra fields, so an email or name is a 422, not
a stored field. Consented failures convert to eval fixtures.
"""

import json

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import feedback as feedback_svc
from tests.test_slots import BOOKSTORE

client = TestClient(app)


TOKEN = "test-feedback-token"
AUTH = {"X-Feedback-Token": TOKEN}


@pytest.fixture(autouse=True)
def _feedback_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("SPEC2RUN_FEEDBACK_DIR", str(tmp_path / "feedback"))
    monkeypatch.setenv("SPEC2RUN_FEEDBACK_TOKEN", TOKEN)


def _post(**overrides):
    body = {"outcome": "worked", "prompt": "a bookstore api"}
    body.update(overrides)
    return client.post("/feedback", json=body)


def test_worked_feedback_is_stored(tmp_path):
    r = _post()
    assert r.status_code == 201
    record_id = r.json()["id"]
    lines = (tmp_path / "feedback" / "feedback.jsonl").read_text().splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record["id"] == record_id
    assert record["outcome"] == "worked"
    assert record["prompt"] == "a bookstore api"
    assert record["created_at"]


def test_broke_without_a_stage_is_rejected():
    # A failure with no stage says nothing about where the tester got
    # stuck, so the report would be useless: require the stage.
    r = _post(outcome="broke", failure_note="it 500d on boot")
    assert r.status_code == 422


def test_broke_with_stage_and_note_is_stored():
    r = _post(outcome="broke", stage="boot", failure_note="it 500d on boot")
    assert r.status_code == 201
    records = feedback_svc.load_feedback()
    assert len(records) == 1
    assert records[0]["stage"] == "boot"
    assert records[0]["failure_note"] == "it 500d on boot"


def test_personal_data_is_refused_not_stored():
    # Extra fields are forbidden: an email in the payload is a 422 and
    # nothing is written.
    r = _post(email="tester@example.com")
    assert r.status_code == 422
    records = feedback_svc.load_feedback()
    assert records == []


def test_oversized_prompt_is_rejected():
    r = _post(prompt="x" * 4001)
    assert r.status_code == 422


def test_report_counts_outcomes_and_names_stuck_points():
    _post(outcome="broke", stage="boot", failure_note="500 on boot",
          prompt="bookstore")
    _post(outcome="broke", stage="boot", failure_note="health check hung",
          prompt="todo list")
    _post(outcome="wrong_output", stage="smoke",
          failure_note="POST returned 201 but GET lost the row",
          prompt="library")
    _post(outcome="worked", prompt="pet store")
    r = client.get("/feedback/report", headers=AUTH)
    assert r.status_code == 200
    report = r.json()
    assert report["total"] == 4
    assert report["by_outcome"] == {"worked": 1, "broke": 2, "wrong_output": 1}
    assert report["by_stage"] == {"boot": 2, "smoke": 1}
    stuck = [(s["prompt"], s["stage"]) for s in report["stuck"]]
    assert stuck == [("bookstore", "boot"), ("todo list", "boot"),
                     ("library", "smoke")]


def test_report_on_empty_store():
    r = client.get("/feedback/report", headers=AUTH)
    assert r.status_code == 200
    assert r.json() == {"total": 0, "by_outcome": {}, "by_stage": {},
                        "stuck": []}


def test_report_without_token_header_is_401():
    _post(outcome="broke", stage="boot", prompt="secret prompt")
    r = client.get("/feedback/report")
    assert r.status_code == 401
    assert "secret prompt" not in r.text


def test_report_with_wrong_token_is_401():
    r = client.get("/feedback/report",
                   headers={"X-Feedback-Token": "wrong"})
    assert r.status_code == 401


def test_report_fails_closed_when_token_env_unset(monkeypatch):
    monkeypatch.delenv("SPEC2RUN_FEEDBACK_TOKEN")
    r = client.get("/feedback/report", headers=AUTH)
    assert r.status_code == 401


def test_report_not_in_public_openapi():
    paths = client.get("/openapi.json").json()["paths"]
    assert "/feedback/report" not in paths


def test_corrupt_line_is_skipped_not_fatal(tmp_path):
    path = tmp_path / "feedback" / "feedback.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text("{not json\n" + json.dumps(
        {"id": "x1", "created_at": "2026-11-30T00:00:00Z",
         "outcome": "worked", "prompt": "p", "stage": None,
         "failure_note": None, "consent_fixture": False, "spec": None}) + "\n")
    assert len(feedback_svc.load_feedback()) == 1


def test_consented_failure_converts_to_eval_fixture():
    record = feedback_svc.record_feedback(
        {"outcome": "broke", "prompt": "a bookstore api", "stage": "boot",
         "failure_note": "500 on boot", "consent_fixture": True,
         "spec": BOOKSTORE})
    fixture = feedback_svc.to_eval_fixture(record)
    assert fixture["prompt"] == "a bookstore api"
    assert fixture["spec"] == BOOKSTORE
    assert fixture["failure"]["stage"] == "boot"
    assert fixture["failure"]["note"] == "500 on boot"


def test_fixture_conversion_needs_consent_and_spec():
    record = feedback_svc.record_feedback(
        {"outcome": "broke", "prompt": "p", "stage": "boot",
         "failure_note": "n", "consent_fixture": False, "spec": BOOKSTORE})
    with pytest.raises(ValueError, match="consent"):
        feedback_svc.to_eval_fixture(record)
    record2 = feedback_svc.record_feedback(
        {"outcome": "broke", "prompt": "p", "stage": "boot",
         "failure_note": "n", "consent_fixture": True, "spec": None})
    with pytest.raises(ValueError, match="spec"):
        feedback_svc.to_eval_fixture(record2)
