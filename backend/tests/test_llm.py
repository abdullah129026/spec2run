import importlib
from types import SimpleNamespace

import httpx
import pytest
from groq import APITimeoutError, RateLimitError

from app.services import llm


def _fake_client(content, choices=None):
    """A Groq-shaped stub: create() returns one choice with `content`."""
    message = SimpleNamespace(content=content)
    if choices is None:
        choices = [SimpleNamespace(message=message)]
    resp = SimpleNamespace(choices=choices)
    completions = SimpleNamespace(create=lambda **kw: resp)
    return SimpleNamespace(chat=SimpleNamespace(completions=completions))


def test_missing_key_raises_clear_error(monkeypatch):
    monkeypatch.delenv("SPEC2RUN_GROQ_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="SPEC2RUN_GROQ_API_KEY"):
        llm._client()


def test_model_default_is_gpt_oss(monkeypatch):
    monkeypatch.delenv("SPEC2RUN_MODEL", raising=False)
    reloaded = importlib.reload(llm)
    try:
        assert reloaded.MODEL == "openai/gpt-oss-120b"
    finally:
        importlib.reload(llm)  # restore for the rest of the suite


def test_model_env_override(monkeypatch):
    monkeypatch.setenv("SPEC2RUN_MODEL", "custom/model")
    reloaded = importlib.reload(llm)
    try:
        assert reloaded.MODEL == "custom/model"
    finally:
        importlib.reload(llm)


def test_complete_json_returns_parsed_object(monkeypatch):
    monkeypatch.setattr(llm, "_client", lambda: _fake_client('{"a": 1}'))
    assert llm.complete_json("sys", "user") == {"a": 1}


def test_complete_json_invalid_json_is_a_clear_value_error(monkeypatch):
    # A raw JSONDecodeError would reach the user as a parser message
    # ("Expecting value: line 1..."); the router maps ValueError to 422,
    # so say plainly that the model output was unusable.
    monkeypatch.setattr(llm, "_client", lambda: _fake_client("not json"))
    with pytest.raises(ValueError, match="model returned invalid JSON"):
        llm.complete_json("sys", "user")


def test_complete_json_empty_choices_is_a_clear_value_error(monkeypatch):
    # No choices at all used to raise IndexError, which no router handler
    # catches: a 500 for a model hiccup. Treat it like any broken draft.
    monkeypatch.setattr(llm, "_client", lambda: _fake_client(None, choices=[]))
    with pytest.raises(ValueError, match="model returned no completion"):
        llm.complete_json("sys", "user")


def _timeout_error():
    request = httpx.Request(
        "POST", "https://api.groq.com/openai/v1/chat/completions")
    return APITimeoutError(request=request)


def _rate_limit_error():
    request = httpx.Request(
        "POST", "https://api.groq.com/openai/v1/chat/completions")
    response = httpx.Response(429, request=request)
    return RateLimitError("rate limited", response=response, body=None)


def _scripted_client(monkeypatch, outcomes):
    """Fake client whose create() plays `outcomes` by model name: an
    exception instance is raised, anything else is the reply content.
    Returns the list of models actually called, in order."""
    calls = []

    def create(**kw):
        calls.append(kw["model"])
        outcome = outcomes[kw["model"]]
        if isinstance(outcome, Exception):
            raise outcome
        message = SimpleNamespace(content=outcome)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(llm, "_client", lambda: client)
    monkeypatch.setattr(llm, "MODEL", "primary/model")
    monkeypatch.setattr(llm, "FALLBACK_MODEL", "fallback/model")
    return calls


def test_fallback_model_unset_by_default(monkeypatch):
    monkeypatch.delenv("SPEC2RUN_FALLBACK_MODEL", raising=False)
    reloaded = importlib.reload(llm)
    try:
        assert reloaded.FALLBACK_MODEL is None
    finally:
        importlib.reload(llm)


def test_fallback_model_env_override(monkeypatch):
    monkeypatch.setenv("SPEC2RUN_FALLBACK_MODEL", "fallback/model")
    reloaded = importlib.reload(llm)
    try:
        assert reloaded.FALLBACK_MODEL == "fallback/model"
    finally:
        monkeypatch.delenv("SPEC2RUN_FALLBACK_MODEL", raising=False)
        importlib.reload(llm)  # restore the unset default


def test_primary_timeout_completes_on_fallback(monkeypatch):
    calls = _scripted_client(monkeypatch, {
        "primary/model": _timeout_error(),
        "fallback/model": '{"a": 1}',
    })
    assert llm.complete_json("sys", "user") == {"a": 1}
    assert calls == ["primary/model", "fallback/model"]


def test_primary_rate_limit_completes_on_fallback(monkeypatch):
    calls = _scripted_client(monkeypatch, {
        "primary/model": _rate_limit_error(),
        "fallback/model": '{"a": 2}',
    })
    assert llm.complete_json("sys", "user") == {"a": 2}
    assert calls == ["primary/model", "fallback/model"]


def test_both_models_failing_surfaces_primary_error(monkeypatch):
    primary = _timeout_error()
    calls = _scripted_client(monkeypatch, {
        "primary/model": primary,
        "fallback/model": _rate_limit_error(),
    })
    with pytest.raises(APITimeoutError) as excinfo:
        llm.complete_json("sys", "user")
    assert excinfo.value is primary  # not the fallback's rate limit
    assert calls == ["primary/model", "fallback/model"]


def test_no_fallback_configured_surfaces_primary_error(monkeypatch):
    primary = _rate_limit_error()
    calls = _scripted_client(monkeypatch, {"primary/model": primary})
    monkeypatch.setattr(llm, "FALLBACK_MODEL", None)
    with pytest.raises(RateLimitError) as excinfo:
        llm.complete_json("sys", "user")
    assert excinfo.value is primary
    assert calls == ["primary/model"]


def test_fallback_equal_to_primary_is_not_retried(monkeypatch):
    calls = _scripted_client(monkeypatch, {
        "primary/model": _timeout_error(),
    })
    monkeypatch.setattr(llm, "FALLBACK_MODEL", "primary/model")
    with pytest.raises(APITimeoutError):
        llm.complete_json("sys", "user")
    assert calls == ["primary/model"]


def test_broken_primary_reply_does_not_fall_back(monkeypatch):
    # A broken reply stays the clear ValueError (router: 422), never a
    # fallback attempt and never a 500.
    calls = _scripted_client(monkeypatch, {
        "primary/model": "not json",
        "fallback/model": '{"a": 1}',
    })
    with pytest.raises(ValueError, match="model returned invalid JSON"):
        llm.complete_json("sys", "user")
    assert calls == ["primary/model"]


def test_broken_fallback_reply_is_a_clear_value_error(monkeypatch):
    calls = _scripted_client(monkeypatch, {
        "primary/model": _timeout_error(),
        "fallback/model": "not json",
    })
    with pytest.raises(ValueError, match="model returned invalid JSON"):
        llm.complete_json("sys", "user")
    assert calls == ["primary/model", "fallback/model"]
