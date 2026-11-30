"""Opt-in feedback on a generated service result (Spec2Run v2 item 2)."""

import json
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.routers.generate import MAX_SPEC_BYTES
from app.services import feedback as feedback_svc

router = APIRouter(prefix="/feedback", tags=["feedback"])

STAGES = Literal["spec", "validate", "render", "boot", "smoke"]


class FeedbackRequest(BaseModel):
    # No personal data is collected: anything beyond these fields is a
    # 422, never a stored column.
    model_config = ConfigDict(extra="forbid")

    outcome: Literal["worked", "broke", "wrong_output"]
    prompt: str = Field(min_length=1, max_length=4000)
    stage: STAGES | None = None
    failure_note: str | None = Field(default=None, max_length=2000)
    consent_fixture: bool = False
    spec: dict | None = None

    @model_validator(mode="after")
    def _stage_required_unless_worked(self):
        if self.outcome != "worked" and self.stage is None:
            raise ValueError("stage is required unless the outcome is worked")
        return self


@router.post("", status_code=201)
def submit_feedback(req: FeedbackRequest):
    """Record one tester's verdict on a generated service."""
    if req.spec is not None and len(json.dumps(req.spec)) > MAX_SPEC_BYTES:
        raise HTTPException(status_code=413, detail="spec exceeds 2 MB")
    try:
        record = feedback_svc.record_feedback(req.model_dump())
    except OSError as e:
        raise HTTPException(
            status_code=503, detail=f"feedback store unavailable: {e}")
    return {"id": record["id"]}


@router.get("/report")
def feedback_report():
    """Where the testing session got stuck: counts plus every failure."""
    return feedback_svc.session_report(feedback_svc.load_feedback())
