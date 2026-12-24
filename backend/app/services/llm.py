"""Groq LLM client — JSON-mode completions for spec generation."""
import json
import os

from groq import APIConnectionError, APITimeoutError, Groq, RateLimitError

MODEL = os.environ.get("SPEC2RUN_MODEL", "openai/gpt-oss-120b")
# One fallback model for a primary timeout or rate limit (v2 item 8).
# No default: the repo names no second Groq model, and inventing one
# that may not exist on the account would turn a clear primary error
# into a confusing fallback error. Unset (or equal to MODEL) means no
# fallback attempt; set SPEC2RUN_FALLBACK_MODEL to enable it.
FALLBACK_MODEL = os.environ.get("SPEC2RUN_FALLBACK_MODEL") or None


def _timeout_from_env(raw: str | None) -> float:
    """Spec-stage timeout in seconds; a bad value keeps the default
    instead of crashing import or disabling the bound."""
    try:
        value = float(raw) if raw else 0.0
    except ValueError:
        return 60.0
    return value if value > 0 else 60.0


# Per-stage timeout for the spec model call (v2 item 8). The Groq SDK
# default is also 60s; naming it here makes the bound ours to tune via
# SPEC2RUN_MODEL_TIMEOUT_SECONDS without a code change.
MODEL_TIMEOUT_SECONDS = _timeout_from_env(
    os.environ.get("SPEC2RUN_MODEL_TIMEOUT_SECONDS"))


class ModelUnavailableError(RuntimeError):
    """The model could not answer (timeout, rate limit, connection).

    A RuntimeError subclass on purpose: every spec endpoint already
    maps RuntimeError to a clear 503, so a surviving model failure
    reaches the user as "try again" instead of a raw 500. The Groq
    error that caused it stays chained as __cause__ for the logs.
    """


def _client() -> Groq:
    key = os.environ.get("SPEC2RUN_GROQ_API_KEY")
    if not key:
        raise RuntimeError("SPEC2RUN_GROQ_API_KEY is not set")
    return Groq(api_key=key)


def _complete_json(client: Groq, model: str, system: str, user: str) -> dict:
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        response_format={"type": "json_object"},
        temperature=0.2,
        timeout=MODEL_TIMEOUT_SECONDS,
    )
    if not resp.choices:
        raise ValueError("model returned no completion")
    content = resp.choices[0].message.content or "{}"
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        raise ValueError("model returned invalid JSON")


def _unavailable(error: Exception) -> ModelUnavailableError:
    if isinstance(error, APITimeoutError):
        detail = "the model timed out"
    elif isinstance(error, RateLimitError):
        detail = "the model is rate limited"
    else:
        detail = "the model could not be reached"
    return ModelUnavailableError(
        f"spec generation unavailable: {detail}; try again in a moment")


def complete_json(system: str, user: str) -> dict:
    """complete_json_with_model without the model name."""
    return complete_json_with_model(system, user)[0]


def complete_json_with_model(system: str, user: str) -> tuple[dict, str]:
    """Ask the model for a single JSON object; raises on invalid JSON.

    Returns (document, model) so callers that record provenance (the
    eval harness, v2 item 8) can note which model actually answered,
    primary or fallback.

    A broken model reply is a ValueError, so the spec router maps it to a
    422 with a plain message: invalid JSON used to surface the raw parser
    error, and an empty choices list crashed with an uncaught IndexError.

    A primary timeout or rate limit gets exactly one attempt on
    FALLBACK_MODEL when one is configured and differs from MODEL. Only
    those two failures fall back: a broken reply (ValueError) surfaces
    at once, so the 422 behaviour is unchanged. A timeout, rate limit,
    or connection failure that survives (no fallback, or the fallback
    fails the same way) becomes ModelUnavailableError, which the
    routers map to a clear 503; the primary Groq error stays chained
    as the cause, not the fallback's. A broken fallback reply is still
    the plain ValueError (422), since the fallback did answer.
    """
    client = _client()
    try:
        return _complete_json(client, MODEL, system, user), MODEL
    except (APITimeoutError, RateLimitError) as primary_error:
        if not FALLBACK_MODEL or FALLBACK_MODEL == MODEL:
            raise _unavailable(primary_error) from primary_error
        try:
            return (_complete_json(client, FALLBACK_MODEL, system, user),
                    FALLBACK_MODEL)
        except (APITimeoutError, RateLimitError, APIConnectionError):
            raise _unavailable(primary_error) from primary_error
    except APIConnectionError as error:
        raise _unavailable(error) from error
