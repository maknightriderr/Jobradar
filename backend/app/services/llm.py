"""Provider-agnostic structured LLM access.

Every agent asks for a Pydantic model back; providers are swappable (LLM_PROVIDERS order) without touching
agent code. OpenAI uses native Structured Outputs; Gemini and Groq use JSON mode + Pydantic validation.
Token usage and cost are written to llm_usage and rolled up onto the calling agent task.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass
from typing import Callable, Generic, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from app.core.config import get_settings

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


class LLMError(Exception):
    pass


@dataclass
class LLMResult(Generic[T]):
    data: T
    provider: str
    model: str
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0


def _prices() -> dict[str, tuple[float, float]]:
    out = {}
    for part in get_settings().llm_prices.split(";"):
        if "=" in part and "/" in part:
            model, p = part.split("=", 1)
            i, o = p.split("/", 1)
            out[model.strip()] = (float(i), float(o))
    return out


def cost_for(model: str, tokens_in: int, tokens_out: int) -> float:
    pin, pout = _prices().get(model, (0.0, 0.0))
    return round((tokens_in * pin + tokens_out * pout) / 1_000_000, 6)


class Provider:
    name = "base"

    def available(self) -> bool:
        raise NotImplementedError

    def model(self) -> str:
        raise NotImplementedError

    def structured(self, system: str, user: str, schema: type[T]) -> tuple[T, int, int]:
        raise NotImplementedError


class OpenAIProvider(Provider):
    name = "openai"

    def available(self) -> bool:
        return bool(get_settings().openai_api_key)

    def model(self) -> str:
        return get_settings().openai_model

    def structured(self, system, user, schema):
        from openai import OpenAI

        s = get_settings()
        client = OpenAI(api_key=s.openai_api_key, base_url=s.openai_base_url or None, timeout=s.llm_timeout_sec,
                        max_retries=2)
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        try:
            resp = client.beta.chat.completions.parse(model=s.openai_model, messages=messages, response_format=schema)
            parsed = resp.choices[0].message.parsed
            if parsed is None:
                raise LLMError(f"OpenAI refused or returned no structured output: {resp.choices[0].message.refusal}")
        except LLMError:
            raise
        except Exception as e:  # schema not accepted in strict mode, etc. -> JSON mode fallback
            if "schema" not in str(e).lower() and "response_format" not in str(e).lower():
                raise
            resp = client.chat.completions.create(
                model=s.openai_model, messages=messages + [{"role": "system", "content": _schema_hint(schema)}],
                response_format={"type": "json_object"})
            parsed = schema.model_validate_json(resp.choices[0].message.content or "{}")
        usage = resp.usage
        return parsed, getattr(usage, "prompt_tokens", 0) or 0, getattr(usage, "completion_tokens", 0) or 0


def _schema_hint(schema: type[BaseModel]) -> str:
    return "Respond ONLY with a JSON object matching this JSON Schema:\n" + json.dumps(schema.model_json_schema())


class GeminiProvider(Provider):
    name = "gemini"

    def available(self) -> bool:
        return bool(get_settings().gemini_api_key)

    def model(self) -> str:
        return get_settings().gemini_model

    def structured(self, system, user, schema):
        s = get_settings()
        r = httpx.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{s.gemini_model}:generateContent",
            headers={"x-goog-api-key": s.gemini_api_key},
            json={"systemInstruction": {"parts": [{"text": system + "\n\n" + _schema_hint(schema)}]},
                  "contents": [{"role": "user", "parts": [{"text": user}]}],
                  "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2}},
            timeout=s.llm_timeout_sec)
        r.raise_for_status()
        body = r.json()
        text = body["candidates"][0]["content"]["parts"][0]["text"]
        meta = body.get("usageMetadata", {})
        return schema.model_validate_json(text), meta.get("promptTokenCount", 0), meta.get("candidatesTokenCount", 0)


class GroqProvider(Provider):
    name = "groq"

    def available(self) -> bool:
        return bool(get_settings().groq_api_key)

    def model(self) -> str:
        return get_settings().groq_model

    def structured(self, system, user, schema):
        s = get_settings()
        r = httpx.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {s.groq_api_key}"},
            json={"model": s.groq_model, "temperature": 0.2, "response_format": {"type": "json_object"},
                  "messages": [{"role": "system", "content": system + "\n\n" + _schema_hint(schema)},
                               {"role": "user", "content": user}]},
            timeout=s.llm_timeout_sec)
        r.raise_for_status()
        body = r.json()
        usage = body.get("usage", {})
        return (schema.model_validate_json(body["choices"][0]["message"]["content"]),
                usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))


class FakeProvider(Provider):
    """Deterministic provider for tests: a function maps (schema, system, user) -> dict."""

    name = "fake"

    def __init__(self, responder: Callable[[type[BaseModel], str, str], dict]):
        self.responder = responder
        self.calls: list[tuple[str, str, str]] = []

    def available(self) -> bool:
        return True

    def model(self) -> str:
        return "fake-model"

    def structured(self, system, user, schema):
        self.calls.append((schema.__name__, system, user))
        return schema.model_validate(self.responder(schema, system, user)), len(user) // 4, 50


PROVIDERS = {"openai": OpenAIProvider, "gemini": GeminiProvider, "groq": GroqProvider}


class LLMClient:
    def __init__(self, providers: list[Provider] | None = None):
        if providers is None:
            order = [p.strip() for p in get_settings().llm_providers.split(",") if p.strip() in PROVIDERS]
            providers = [PROVIDERS[p]() for p in order]
        self.providers = providers

    def available(self) -> bool:
        return any(p.available() for p in self.providers)

    def describe(self) -> list[dict]:
        return [{"provider": p.name, "model": p.model(), "configured": p.available()} for p in self.providers]

    def structured(self, system: str, user: str, schema: type[T], *, purpose: str,
                   task_id: int | None = None) -> LLMResult[T]:
        errors = []
        for p in self.providers:
            if not p.available():
                continue
            start = time.monotonic()
            try:
                data, tin, tout = p.structured(system, user, schema)
            except (httpx.HTTPError, ValidationError, json.JSONDecodeError, KeyError, IndexError, LLMError) as e:
                errors.append(f"{p.name}: {type(e).__name__}: {str(e)[:200]}")
                _record_usage(task_id, p.name, p.model(), purpose, 0, 0, int((time.monotonic() - start) * 1000), False)
                continue
            except Exception as e:  # provider SDK errors (auth, rate limit) -> try the next provider
                errors.append(f"{p.name}: {type(e).__name__}: {str(e)[:200]}")
                _record_usage(task_id, p.name, p.model(), purpose, 0, 0, int((time.monotonic() - start) * 1000), False)
                continue
            latency = int((time.monotonic() - start) * 1000)
            result = LLMResult(data=data, provider=p.name, model=p.model(), tokens_in=tin, tokens_out=tout,
                               cost_usd=cost_for(p.model(), tin, tout), latency_ms=latency)
            _record_usage(task_id, p.name, p.model(), purpose, tin, tout, latency, True, result.cost_usd)
            _trace(purpose, p.model(), system, user, data, tin, tout)
            _accumulate(result)
            return result
        if not errors:
            raise LLMError("No AI provider is configured (set OPENAI_API_KEY)")
        raise LLMError("All AI providers failed: " + " | ".join(errors))


# Per-thread accumulator so the orchestrator can attribute tokens/cost to the agent task that ran.
_acc = threading.local()


def start_accounting() -> None:
    _acc.value = {"tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0, "model": None}


def take_accounting() -> dict:
    v = getattr(_acc, "value", None) or {"tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0, "model": None}
    _acc.value = None
    return v


def _accumulate(r: LLMResult) -> None:
    v = getattr(_acc, "value", None)
    if v is not None:
        v["tokens_in"] += r.tokens_in
        v["tokens_out"] += r.tokens_out
        v["cost_usd"] += r.cost_usd
        v["model"] = r.model


def _record_usage(task_id, provider, model, purpose, tin, tout, latency, ok, cost=0.0) -> None:
    try:
        from app.core.db import session_scope
        from app.models import LLMUsage

        with session_scope() as db:
            db.add(LLMUsage(task_id=task_id, provider=provider, model=model, purpose=purpose, tokens_in=tin,
                            tokens_out=tout, cost_usd=cost, latency_ms=latency, ok=ok))
    except Exception as e:  # accounting must never break the agent
        log.debug("llm usage not recorded: %s", e)


def _trace(purpose, model, system, user, data, tin, tout) -> None:
    """Optional Langfuse tracing (only metadata + truncated text; never secrets)."""
    s = get_settings()
    if not (s.langfuse_public_key and s.langfuse_secret_key):
        return
    try:
        import uuid
        from datetime import datetime, timezone

        now = datetime.now(timezone.utc).isoformat()
        trace_id = str(uuid.uuid4())
        httpx.post(f"{s.langfuse_host.rstrip('/')}/api/public/ingestion", auth=(s.langfuse_public_key,
                   s.langfuse_secret_key), timeout=5, json={"batch": [
            {"id": str(uuid.uuid4()), "type": "trace-create", "timestamp": now,
             "body": {"id": trace_id, "name": purpose}},
            {"id": str(uuid.uuid4()), "type": "generation-create", "timestamp": now,
             "body": {"traceId": trace_id, "name": purpose, "model": model, "input": user[:4000],
                      "output": data.model_dump_json()[:4000],
                      "usage": {"input": tin, "output": tout}}}]})
    except Exception as e:
        log.debug("langfuse trace failed: %s", e)


_client: LLMClient | None = None


def get_llm() -> LLMClient:
    global _client
    if _client is None:
        _client = LLMClient()
    return _client


def set_llm(client: LLMClient | None) -> None:
    """Tests inject a FakeProvider-backed client here."""
    global _client
    _client = client
