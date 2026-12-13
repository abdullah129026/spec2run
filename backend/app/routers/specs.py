import json
import time
from typing import Annotated, Literal, Optional

import httpx
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.routers.generate import MAX_SPEC_BYTES
from app.services.importer import import_openapi
from app.services.codegen import render_service
from app.services.specgen import patch_spec, prompt_to_spec
from app.services.validate import validate_openapi

router = APIRouter(prefix="/specs", tags=["specs"])


class GenerateRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=4000)
    auth: bool = False
    database: Literal["postgres"] = "postgres"
    language: Literal["python"] = "python"


class RefineRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=4000)
    # Field(max_length=10) alone caps the list length, not the items: a
    # single megabyte answer would still reach the LLM prompt builder.
    # Cap each item too; the handler truncates the joined answers to
    # 2000 chars anyway, so nothing legitimate is lost.
    questions: list[Annotated[str, Field(max_length=1000)]] = Field(
        default_factory=list, max_length=10
    )
    answers: list[Annotated[str, Field(max_length=1000)]] = Field(
        default_factory=list, max_length=10
    )
    auth: bool = False


def _run(prompt: str, options: dict) -> dict:
    """One error policy for every spec endpoint: missing key -> 503,
    broken draft -> 422. Clarification payloads pass through with 200."""
    try:
        return prompt_to_spec(prompt, options)
    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/generate")
def generate_spec(req: GenerateRequest):
    """Turn a natural-language prompt into an OpenAPI 3.0 document.

    Returns the spec, or {"needs_clarification": true, "questions": [...]}
    when the prompt is too vague to build from."""
    return _run(req.prompt, {"auth": req.auth, "database": req.database,
                             "language": req.language})


class ImportRequest(BaseModel):
    url: Optional[str] = Field(default=None, max_length=2048)
    content: Optional[str] = Field(default=None, max_length=2 * 1024 * 1024)


@router.post("/import")
def import_spec(req: ImportRequest):
    """Import an existing OpenAPI document from a URL or pasted JSON/YAML.

    No LLM involved. Public http(s) URLs only; documents must validate
    as usable OpenAPI 3.0."""
    try:
        return import_openapi(url=req.url, content=req.content)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"fetch failed: {e}")


@router.post("/refine")
def refine_spec(req: RefineRequest):
    """Answer the guardrail's clarifying questions and regenerate the spec."""
    clarifications = "\n".join(
        f"- {q.strip()}: {a.strip()}"
        for q, a in zip(req.questions, req.answers)
        if q.strip() and a.strip()
    )[:2000]
    enriched = req.prompt
    if clarifications:
        enriched += "\n\nThe user answered these clarifying questions:\n" + clarifications
    return _run(enriched, {"auth": req.auth})


class PatchRequest(BaseModel):
    spec: dict = Field(min_length=1)
    prompt: str = Field(min_length=1, max_length=4000)
    auth: bool = False


@router.post("/patch")
def patch_existing_spec(req: PatchRequest):
    """Apply a natural-language change to an existing spec ("add reviews to books").

    Returns the updated, re-validated spec — or the clarification payload when
    the change is too vague to apply. The old spec must itself be valid."""
    # Same 2 MB ceiling as the other spec-taking endpoints; without it a
    # huge spec would reach the LLM call unchecked.
    if len(json.dumps(req.spec)) > MAX_SPEC_BYTES:
        raise HTTPException(status_code=413, detail="spec exceeds 2 MB")
    problems = validate_openapi(req.spec)
    if problems:
        raise HTTPException(
            status_code=422,
            detail="existing spec invalid: " + "; ".join(problems),
        )
    try:
        return patch_spec(req.spec, req.prompt, {"auth": req.auth})
    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


def _sse(event: str, payload: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(payload)}\n\n"


@router.post("/generate/events")
def generate_spec_events(req: GenerateRequest):
    """Staged generation as a server-sent event stream (v2 item 4).

    Emits a `stage` event as each stage starts and settles (spec,
    validate, render), then one `result` event carrying the spec and
    the rendered files, or the clarification payload. A failed stage
    emits `stage` with status "failed" and the backend error, and the
    stream closes; there is no result event after a failure. Boot and
    smoke stages join when sandbox boot streams through here too.
    """

    def stream():
        def stage(name, status, **extra):
            return _sse("stage", {
                "stage": name, "status": status,
                "at": round(time.time(), 3), **extra,
            })

        yield stage("spec", "started")
        try:
            result = prompt_to_spec(
                req.prompt,
                {"auth": req.auth, "database": req.database,
                 "language": req.language},
            )
        except RuntimeError as e:
            yield stage("spec", "failed", error=str(e), http_status=503)
            return
        except ValueError as e:
            yield stage("spec", "failed", error=str(e), http_status=422)
            return
        yield stage("spec", "done")
        if result.get("needs_clarification"):
            yield _sse("result", result)
            return

        yield stage("validate", "started")
        problems = validate_openapi(result)
        if problems:
            yield stage("validate", "failed",
                        error="invalid spec: " + "; ".join(problems),
                        http_status=422)
            return
        yield stage("validate", "done")

        yield stage("render", "started")
        try:
            rendered = render_service(result, {"auth": req.auth})
        except ValueError as e:
            yield stage("render", "failed", error=str(e), http_status=422)
            return
        except RuntimeError as e:
            yield stage("render", "failed", error=str(e), http_status=500)
            return
        yield stage("render", "done")
        yield _sse("result", {"spec": result, "files": rendered["files"],
                              "entities": rendered.get("entities"),
                              "auth": rendered.get("auth")})

    return StreamingResponse(
        stream(), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
