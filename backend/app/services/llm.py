"""Groq LLM client — JSON-mode completions for spec generation."""
import json
import os

from groq import APITimeoutError, Groq, RateLimitError

MODEL = os.environ.get("SPEC2RUN_MODEL", "openai/gpt-oss-120b")
# One fallback model for a primary timeout or rate limit (v2 item 8).
# No default: the repo names no second Groq model, and inventing one
# that may not exist on the account would turn a clear primary error
# into a confusing fallback error. Unset (or equal to MODEL) means no
# fallback attempt; set SPEC2RUN_FALLBACK_MODEL to enable it.
FALLBACK_MODEL = os.environ.get("SPEC2RUN_FALLBACK_MODEL") or None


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
    )
    if not resp.choices:
        raise ValueError("model returned no completion")
    content = resp.choices[0].message.content or "{}"
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        raise ValueError("model returned invalid JSON")


def complete_json(system: str, user: str) -> dict:
    """Ask the model for a single JSON object; raises on invalid JSON.

    A broken model reply is a ValueError, so the spec router maps it to a
    422 with a plain message: invalid JSON used to surface the raw parser
    error, and an empty choices list crashed with an uncaught IndexError.

    A primary timeout or rate limit gets exactly one attempt on
    FALLBACK_MODEL when one is configured and differs from MODEL. Only
    those two failures fall back: a broken reply (ValueError) or any
    other error surfaces at once, so the 422 behaviour is unchanged.
    If the fallback also times out or is rate limited, the primary
    error surfaces, not the fallback's. A broken fallback reply is
    still the plain ValueError (422), since the fallback did answer.
    """
    client = _client()
    try:
        return _complete_json(client, MODEL, system, user)
    except (APITimeoutError, RateLimitError) as primary_error:
        if not FALLBACK_MODEL or FALLBACK_MODEL == MODEL:
            raise
        try:
            return _complete_json(client, FALLBACK_MODEL, system, user)
        except (APITimeoutError, RateLimitError):
            raise primary_error
