"""LLM gateway tests. No test here may reach a real provider."""
from __future__ import annotations

import pytest
from pydantic import BaseModel

from src import llm as llm_module
from src.config import settings


class Tiny(BaseModel):
    value: int


def _use(monkeypatch, provider: str, key_attr: str | None) -> None:
    monkeypatch.setattr(settings, "llm_provider", provider)
    monkeypatch.setattr(settings, "llm_model", "test-model")
    for attr in ("anthropic_api_key", "openai_api_key", "google_api_key"):
        monkeypatch.setattr(settings, attr, "k" if attr == key_attr else "")
    for env in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(env, raising=False)


@pytest.mark.parametrize(
    "provider,key_attr,fn",
    [
        ("anthropic", "anthropic_api_key", "_call_anthropic"),
        ("openai", "openai_api_key", "_call_openai"),
        ("gemini", "google_api_key", "_call_gemini"),
    ],
)
def test_dispatch_routes_to_provider(monkeypatch, provider, key_attr, fn):
    """Each provider name reaches its own call function and nobody else's."""
    called: list[str] = []

    for name in ("_call_anthropic", "_call_openai", "_call_gemini"):
        monkeypatch.setattr(
            llm_module,
            name,
            lambda p, m, k, _n=name: (called.append(_n), '{"value": 7}')[1],
        )

    _use(monkeypatch, provider, key_attr)
    out = llm_module.complete_json(f"prompt for {provider}", Tiny)

    assert out.value == 7
    assert called == [fn]


def test_gemini_missing_key_raises(monkeypatch):
    _use(monkeypatch, "gemini", None)
    with pytest.raises(RuntimeError, match="GOOGLE_API_KEY"):
        llm_module.complete_json("no key", Tiny)


def test_unknown_provider_raises(monkeypatch):
    _use(monkeypatch, "nope", None)
    with pytest.raises(RuntimeError, match="Unknown LLM_PROVIDER"):
        llm_module.complete_json("bad provider", Tiny)


def test_cache_hit_does_not_call_provider(monkeypatch):
    """A second identical call must perform ZERO provider calls.

    Without this the cache can silently do nothing and every run pays again.
    """
    calls: list[int] = []

    def fake(prompt, model, key):
        calls.append(1)
        return '{"value": 42}'

    monkeypatch.setattr(llm_module, "_call_gemini", fake)
    _use(monkeypatch, "gemini", "google_api_key")

    first = llm_module.complete_json("cache me", Tiny)
    second = llm_module.complete_json("cache me", Tiny)

    assert first.value == second.value == 42
    assert len(calls) == 1


def test_gemini_json_mode_requested(monkeypatch):
    """_call_gemini must ask the SDK for JSON, not hope for it in prose."""
    seen: dict = {}

    class FakeModels:
        def generate_content(self, *, model, contents, config):
            seen["model"] = model
            seen["mime"] = config.response_mime_type
            return type("R", (), {"text": '{"value": 1}'})()

    class FakeClient:
        def __init__(self, api_key):
            seen["api_key"] = api_key
            self.models = FakeModels()

    import google.genai as genai

    monkeypatch.setattr(genai, "Client", FakeClient)

    out = llm_module._call_gemini("p", "gemini-2.5-flash", "secret")

    assert out == '{"value": 1}'
    assert seen["model"] == "gemini-2.5-flash"
    assert seen["api_key"] == "secret"
    assert seen["mime"] == "application/json"
