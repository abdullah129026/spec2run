"""Tester feedback for generated services (Spec2Run v2 item 2).

The studio's opt-in control posts here after a generation: worked,
broke, or wrong output, with the prompt, the stage reached, and a
failure note. No personal data is collected: the request model forbids
extra fields, so a name or email is refused, never stored.

Records append to one JSONL file under SPEC2RUN_FEEDBACK_DIR (default
backend/data/feedback). A testing session's report counts outcomes and
stages and names every stuck point. A consented failure converts to an
eval fixture payload (prompt + spec + failure); the fixture file itself
is added to backend/eval/fixtures by hand after review, the deployed
backend never writes into the repo.
"""

import json
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path

# The eval runner measures these stages; feedback reuses the same names
# so a report and an eval run talk about the same pipeline.
STAGES = ("spec", "validate", "render", "boot", "smoke")
OUTCOMES = ("worked", "broke", "wrong_output")


def feedback_dir() -> Path:
    return Path(os.environ.get(
        "SPEC2RUN_FEEDBACK_DIR",
        str(Path(__file__).resolve().parent.parent / "data" / "feedback")))


def _path() -> Path:
    return feedback_dir() / "feedback.jsonl"


def record_feedback(payload: dict) -> dict:
    """Append one feedback record; returns it with id and timestamp."""
    record = {
        "id": uuid.uuid4().hex[:12],
        "created_at": datetime.now(UTC).isoformat(),
        "outcome": payload["outcome"],
        "prompt": payload["prompt"],
        "stage": payload.get("stage"),
        "failure_note": payload.get("failure_note"),
        "consent_fixture": bool(payload.get("consent_fixture", False)),
        "spec": payload.get("spec"),
    }
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as f:
        f.write(json.dumps(record) + "\n")
    return record


def load_feedback() -> list[dict]:
    """All stored records; corrupt lines are skipped, not fatal."""
    path = _path()
    if not path.exists():
        return []
    records = []
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                data = json.loads(line)
            except ValueError:
                continue
            if isinstance(data, dict):
                records.append(data)
    return records


def session_report(records: list[dict]) -> dict:
    """Where a testing session got stuck: counts plus every failure."""
    by_outcome: dict[str, int] = {}
    by_stage: dict[str, int] = {}
    stuck = []
    for r in records:
        by_outcome[r["outcome"]] = by_outcome.get(r["outcome"], 0) + 1
        if r["outcome"] != "worked" and r.get("stage"):
            by_stage[r["stage"]] = by_stage.get(r["stage"], 0) + 1
            stuck.append({"prompt": r["prompt"], "stage": r["stage"],
                          "note": r.get("failure_note")})
    return {"total": len(records), "by_outcome": by_outcome,
            "by_stage": by_stage, "stuck": stuck}


def to_eval_fixture(record: dict) -> dict:
    """A consented failure as an eval fixture payload.

    The fixture file (backend/eval/fixtures/<id>.json) and its
    prompts.jsonl entry are added by hand after review; this builds the
    payload the reviewer drops in, it never writes into the repo.
    """
    if not record.get("consent_fixture"):
        raise ValueError("no consent to turn this feedback into a fixture")
    if not record.get("spec"):
        raise ValueError("no spec stored with this feedback")
    return {"id": f"feedback-{record['id']}",
            "prompt": record["prompt"], "spec": record["spec"],
            "failure": {"stage": record.get("stage"),
                        "note": record.get("failure_note")}}
