"""Shared server-sent-event framing for the staged endpoints (v2 item 4)."""

import json
import time


def sse(event: str, payload: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(payload)}\n\n"


def stage(name: str, status: str, **extra) -> str:
    return sse("stage", {
        "stage": name, "status": status,
        "at": round(time.time(), 3), **extra,
    })


SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
