"""Spec2Run backend — prompt to live microservice."""
import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.routers import feedback, generate, sandbox, specs

app = FastAPI(title="Spec2Run API", version="0.1.0")

#: Transport-level request-body cap. Every route already caps its own
#: payload (2 MB specs, 10 MB proxy bodies), but those checks run after
#: the body is parsed or buffered; this rejects an over-limit body on
#: its Content-Length before any of it is read. A chunked body with no
#: Content-Length still reaches the route checks, which stay in place
#: as the backstop.
MAX_REQUEST_BYTES = 10 * 1024 * 1024


@app.middleware("http")
async def _limit_request_body(request, call_next):
    length = request.headers.get("content-length")
    if length is not None:
        try:
            if int(length) > MAX_REQUEST_BYTES:
                return JSONResponse(
                    status_code=413,
                    content={"detail": "request body exceeds 10 MB"},
                )
        except ValueError:
            pass
    return await call_next(request)


origins = [
    o.strip()
    for o in os.environ.get("SPEC2RUN_CORS_ORIGINS", "").split(",")
    if o.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins or ["http://localhost:3000"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(specs.router)
app.include_router(generate.router)
app.include_router(sandbox.router)
app.include_router(feedback.router)


@app.get("/health")
def health():
    return {"status": "ok", "service": "spec2run-api"}
