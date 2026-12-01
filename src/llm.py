"""Single LLM gateway. No other module may call an LLM SDK directly.

Exports:
    complete_json(prompt, schema) -> BaseModel
       Caches responses on disk keyed by (provider, model, prompt, schema name).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from src.config import settings

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


def _cache_key(provider: str, model: str, prompt: str, schema_name: str) -> str:
    h = hashlib.sha256()
    h.update(provider.encode())
    h.update(b"\x00")
    h.update(model.encode())
    h.update(b"\x00")
    h.update(prompt.encode())
    h.update(b"\x00")
    h.update(schema_name.encode())
    return h.hexdigest()


def _cache_get(key: str) -> dict | None:
    path = settings.llm_cache_dir / f"{key}.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("llm cache read failed for %s: %s", key, exc)
        return None


def _cache_put(key: str, payload: dict) -> None:
    settings.llm_cache_dir.mkdir(parents=True, exist_ok=True)
    path = settings.llm_cache_dir / f"{key}.json"
    try:
        path.write_text(json.dumps(payload, indent=2))
    except OSError as exc:
        logger.warning("llm cache write failed for %s: %s", key, exc)


def _extract_json(text: str) -> dict:
    """Pull the first {...} JSON object out of raw LLM text."""
    text = text.strip()
    # Strip markdown fences
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else text[3:]
        if text.endswith("```"):
            text = text[:-3]
        text = text.strip()
        if text.startswith("json"):
            text = text[4:].strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("No JSON object found in LLM response")
    return json.loads(text[start : end + 1])


def _call_anthropic(prompt: str, model: str, api_key: str) -> str:
    try:
        import anthropic  # type: ignore
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("anthropic package not installed") from exc
    client = anthropic.Anthropic(api_key=api_key)
    resp = client.messages.create(
        model=model,
        max_tokens=4096,
        messages=[{"role": "user", "content": prompt}],
    )
    parts: list[str] = []
    for block in resp.content:
        if getattr(block, "type", None) == "text":
            parts.append(block.text)
    return "".join(parts)


def _call_openai(prompt: str, model: str, api_key: str) -> str:
    try:
        from openai import OpenAI  # type: ignore
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("openai package not installed") from exc
    client = OpenAI(api_key=api_key)
    resp = client.chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": prompt}],
        response_format={"type": "json_object"},
    )
    return resp.choices[0].message.content or ""


def _call_gemini(prompt: str, model: str, api_key: str) -> str:
    try:
        from google import genai  # type: ignore
        from google.genai import types  # type: ignore
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("google-genai package not installed") from exc
    client = genai.Client(api_key=api_key)
    resp = client.models.generate_content(
        model=model,
        contents=prompt,
        config=types.GenerateContentConfig(response_mime_type="application/json"),
    )
    return resp.text or ""


def complete_json(prompt: str, schema: type[T]) -> T:
    """Call the configured LLM and parse the response into `schema`.

    Response is cached on disk keyed by the prompt + schema.
    Raises RuntimeError if the provider is unknown or no API key is configured.
    Raises ValidationError if the response cannot be coerced into `schema`.
    """
    provider = settings.llm_provider.lower()
    model = settings.llm_model
    schema_name = schema.__name__

    # Augment the prompt so every provider returns JSON matching the schema.
    schema_json = json.dumps(schema.model_json_schema(), indent=2)
    full_prompt = (
        f"{prompt}\n\n"
        "Respond with ONLY a JSON object that matches this JSON schema. "
        "Do not include any prose, markdown, or explanation outside the JSON.\n\n"
        f"Schema:\n{schema_json}"
    )

    key = _cache_key(provider, model, full_prompt, schema_name)
    cached = _cache_get(key)
    if cached is not None:
        logger.debug("llm cache hit %s", key[:8])
        try:
            return schema.model_validate(cached)
        except ValidationError:
            logger.warning("cached payload no longer matches schema; refreshing")

    if provider == "anthropic":
        api_key = settings.anthropic_api_key or os.environ.get("ANTHROPIC_API_KEY", "")
        if not api_key:
            raise RuntimeError("ANTHROPIC_API_KEY is not set")
        raw = _call_anthropic(full_prompt, model, api_key)
    elif provider == "openai":
        api_key = settings.openai_api_key or os.environ.get("OPENAI_API_KEY", "")
        if not api_key:
            raise RuntimeError("OPENAI_API_KEY is not set")
        raw = _call_openai(full_prompt, model, api_key)
    elif provider == "gemini":
        api_key = settings.google_api_key or os.environ.get("GOOGLE_API_KEY", "")
        if not api_key:
            raise RuntimeError("GOOGLE_API_KEY is not set")
        raw = _call_gemini(full_prompt, model, api_key)
    else:
        raise RuntimeError(f"Unknown LLM_PROVIDER: {provider!r}")

    payload = _extract_json(raw)
    obj = schema.model_validate(payload)
    _cache_put(key, payload)
    return obj
