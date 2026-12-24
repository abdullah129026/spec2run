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
    with pytest.raises(llm.ModelUnavailableError, match="timed out") as excinfo:
        llm.complete_json("sys", "user")
    # The primary error stays chained as the cause, not the fallback's.
    assert excinfo.value.__cause__ is primary
    assert calls == ["primary/model", "fallback/model"]


def test_no_fallback_configured_surfaces_primary_error(monkeypatch):
    primary = _rate_limit_error()
    calls = _scripted_client(monkeypatch, {"primary/model": primary})
    monkeypatch.setattr(llm, "FALLBACK_MODEL", None)
    with pytest.raises(llm.ModelUnavailableError, match="rate limited") as excinfo:
        llm.complete_json("sys", "user")
    assert excinfo.value.__cause__ is primary
    assert calls == ["primary/model"]


def test_fallback_equal_to_primary_is_not_retried(monkeypatch):
    calls = _scripted_client(monkeypatch, {
        "primary/model": _timeout_error(),
    })
    monkeypatch.setattr(llm, "FALLBACK_MODEL", "primary/model")
    with pytest.raises(llm.ModelUnavailableError, match="timed out"):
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


def test_model_unavailable_is_a_runtime_error_for_the_503_mapping():
    # Every spec endpoint maps RuntimeError to 503; the subclass rides
    # that mapping instead of needing a handler per endpoint.
    assert issubclass(llm.ModelUnavailableError, RuntimeError)


def test_connection_failure_is_model_unavailable(monkeypatch):
    from groq import APIConnectionError

    request = httpx.Request(
        "POST", "https://api.groq.com/openai/v1/chat/completions")
    error = APIConnectionError(request=request)
    calls = _scripted_client(monkeypatch, {"primary/model": error})
    with pytest.raises(llm.ModelUnavailableError, match="could not be reached"):
        llm.complete_json("sys", "user")
    assert calls == ["primary/model"]  # connection failures do not fall back


def test_model_timeout_env_parsing():
    assert llm._timeout_from_env(None) == 60.0
    assert llm._timeout_from_env("15") == 15.0
    assert llm._timeout_from_env("2.5") == 2.5
    assert llm._timeout_from_env("soon") == 60.0
    assert llm._timeout_from_env("0") == 60.0
    assert llm._timeout_from_env("-5") == 60.0


def test_model_call_carries_the_configured_timeout(monkeypatch):
    seen = {}

    def create(**kw):
        seen.update(kw)
        message = SimpleNamespace(content='{"a": 1}')
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(llm, "_client", lambda: client)
    monkeypatch.setattr(llm, "MODEL_TIMEOUT_SECONDS", 12.5)
    assert llm.complete_json("sys", "user") == {"a": 1}
    assert seen["timeout"] == 12.5


def test_complete_json_with_model_names_the_answering_model(monkeypatch):
    # Primary answers: its name is recorded. Primary times out and the
    # fallback answers: the fallback's name is recorded, not the primary's.
    _scripted_client(monkeypatch, {"primary/model": '{"a": 1}'})
    assert llm.complete_json_with_model("sys", "user") == (
        {"a": 1}, "primary/model")
    _scripted_client(monkeypatch, {
        "primary/model": _timeout_error(),
        "fallback/model": '{"a": 2}',
    })
    assert llm.complete_json_with_model("sys", "user") == (
        {"a": 2}, "fallback/model")
