"""Local Ollama provider implementation (LLM + Embeddings).

Communicates with a local Ollama server over HTTP via httpx, keeping all
Ollama-specific request/response translation isolated inside this module.
"""

from __future__ import annotations

import asyncio
import json
import math
import random
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

from app.ai.providers.base import (
    Embedding,
    StructuredResult,
    TextResult,
    TokenUsage,
    ToolCall,
    ToolSpec,
    ToolTurnResult,
)
from app.core.config import AISettings, get_settings
from app.core.logging import get_logger
from app.models.enums import AIErrorCategory

log = get_logger("ai.ollama")


class OllamaError(Exception):
    """Internal: carries a classified category for telemetry and retry policy."""

    def __init__(self, message: str, category: AIErrorCategory, *, retryable: bool) -> None:
        super().__init__(message)
        self.category = category
        self.retryable = retryable


def classify_ollama_error(exc: Exception) -> OllamaError:
    """Map transport / HTTP exceptions to AIErrorCategory + retry decision."""
    if isinstance(exc, OllamaError):
        return exc
    if isinstance(exc, (httpx.TimeoutException, asyncio.TimeoutError)):
        return OllamaError(str(exc), AIErrorCategory.TIMEOUT, retryable=True)
    if isinstance(exc, httpx.ConnectError):
        return OllamaError(
            f"Cannot connect to local Ollama server: {exc}",
            AIErrorCategory.UNAVAILABLE,
            retryable=True,
        )
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        body = exc.response.text[:300]
        if status == 429:
            return OllamaError(body or str(exc), AIErrorCategory.RATE_LIMITED, retryable=True)
        if status in (500, 502, 503, 504):
            return OllamaError(body or str(exc), AIErrorCategory.UNAVAILABLE, retryable=True)
        if status in (401, 403):
            return OllamaError(body or str(exc), AIErrorCategory.AUTH, retryable=False)
        if status in (400, 404, 422):
            return OllamaError(body or str(exc), AIErrorCategory.BAD_REQUEST, retryable=False)
    return OllamaError(f"{type(exc).__name__}: {exc}", AIErrorCategory.UNKNOWN, retryable=False)


def _strip_json_fences(text: str) -> str:
    """Remove optional ```json ... ``` wrappers emitted by some local models."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    return cleaned


class _OllamaBase:
    def __init__(self, settings: AISettings | None = None) -> None:
        self._settings = settings or get_settings().ai
        self._base_url = self._settings.ollama_base_url.rstrip("/")
        self._timeout = httpx.Timeout(self._settings.ollama_timeout_seconds, connect=10.0)

    async def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        # Client is created per request so FastAPI tests and Celery workers never
        # share an async client across closed event loops.
        async with httpx.AsyncClient(base_url=self._base_url, timeout=self._timeout) as client:
            response = await client.post(path, json=payload)
            response.raise_for_status()
            data: dict[str, Any] = response.json()
            return data

    async def _with_retry[T](
        self, fn: Callable[[], Awaitable[T]], *, operation: str
    ) -> tuple[T, int]:
        from app.core.ratelimit import CircuitBreaker

        breaker = CircuitBreaker(name=f"ollama:{operation}")
        if await breaker.is_open():
            raise OllamaError(
                "Circuit open for local Ollama operation after repeated failures.",
                AIErrorCategory.UNAVAILABLE,
                retryable=False,
            )

        max_retries = self._settings.ollama_max_retries
        last: OllamaError | None = None

        for attempt in range(max_retries + 1):
            try:
                result = await fn()
                await breaker.record_success()
                return result, attempt
            except Exception as exc:  # noqa: BLE001 - classified immediately below
                err = classify_ollama_error(exc)
                last = err
                if err.retryable:
                    await breaker.record_failure()
                if not err.retryable or attempt >= max_retries:
                    break
                delay = random.uniform(0, min(4.0, 0.5 * math.pow(2, attempt)))  # noqa: S311
                log.warning(
                    "ollama_retry",
                    operation=operation,
                    attempt=attempt + 1,
                    max_retries=max_retries,
                    category=err.category.value,
                    delay_seconds=round(delay, 2),
                )
                await asyncio.sleep(delay)

        assert last is not None
        log.error(
            "ollama_failed", operation=operation, category=last.category.value, error=str(last)
        )
        raise last


class OllamaProvider(_OllamaBase):
    """LLMProvider implementation backed by local Ollama `/api/chat`."""

    @staticmethod
    def _usage(data: dict[str, Any]) -> TokenUsage:
        prompt_tokens = data.get("prompt_eval_count")
        output_tokens = data.get("eval_count")
        return TokenUsage(
            input_tokens=int(prompt_tokens) if prompt_tokens is not None else None,
            output_tokens=int(output_tokens) if output_tokens is not None else None,
        )

    async def generate_text(
        self,
        *,
        prompt: str,
        system: str | None = None,
        model: str | None = None,
        temperature: float = 0.2,
        max_output_tokens: int | None = None,
    ) -> TextResult:
        target = model or self._settings.ollama_text_model
        messages: list[dict[str, Any]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        options: dict[str, Any] = {"temperature": temperature}
        if max_output_tokens is not None:
            options["num_predict"] = max_output_tokens

        payload: dict[str, Any] = {
            "model": target,
            "messages": messages,
            "stream": False,
            "options": options,
        }

        async def _call() -> dict[str, Any]:
            return await self._post("/api/chat", payload)

        data, retries = await self._with_retry(_call, operation="generate_text")
        msg = data.get("message") or {}
        return TextResult(
            text=str(msg.get("content") or ""),
            model=target,
            usage=self._usage(data),
            retry_count=retries,
        )

    async def generate_structured[T: BaseModel](
        self,
        *,
        prompt: str,
        schema: type[T],
        system: str | None = None,
        model: str | None = None,
        temperature: float = 0.0,
    ) -> StructuredResult[T]:
        target = model or self._settings.ollama_text_model
        json_schema = schema.model_json_schema()

        async def _call(contents: str) -> tuple[dict[str, Any], int]:
            messages: list[dict[str, Any]] = []
            if system:
                messages.append({"role": "system", "content": system})
            messages.append({"role": "user", "content": contents})
            payload: dict[str, Any] = {
                "model": target,
                "messages": messages,
                "stream": False,
                "format": json_schema,
                "options": {"temperature": temperature},
            }

            async def _inner() -> dict[str, Any]:
                return await self._post("/api/chat", payload)

            return await self._with_retry(_inner, operation="generate_structured")

        data, retries = await _call(prompt)
        raw_text = _strip_json_fences(str((data.get("message") or {}).get("content") or ""))
        try:
            parsed = json.loads(raw_text)
            return StructuredResult(
                data=schema.model_validate(parsed),
                model=target,
                raw=parsed,
                usage=self._usage(data),
                retry_count=retries,
            )
        except (json.JSONDecodeError, ValidationError) as first_error:
            log.warning(
                "ollama_schema_invalid_retrying",
                model=target,
                schema=schema.__name__,
                error=str(first_error)[:500],
            )
            repair_prompt = (
                f"{prompt}\n\n"
                "Your previous response did not satisfy the required JSON schema.\n"
                f"Validation error: {first_error}\n"
                "Return ONLY valid JSON matching the schema exactly."
            )
            data2, retries2 = await _call(repair_prompt)
            raw_text2 = _strip_json_fences(str((data2.get("message") or {}).get("content") or ""))
            try:
                parsed2 = json.loads(raw_text2)
                return StructuredResult(
                    data=schema.model_validate(parsed2),
                    model=target,
                    raw=parsed2,
                    usage=self._usage(data2),
                    retry_count=retries + retries2 + 1,
                )
            except (json.JSONDecodeError, ValidationError) as second_error:
                log.error(
                    "ollama_schema_invalid_final",
                    model=target,
                    schema=schema.__name__,
                    error=str(second_error)[:500],
                )
                raise OllamaError(
                    f"Response failed schema validation twice: {second_error}",
                    AIErrorCategory.SCHEMA_INVALID,
                    retryable=False,
                ) from second_error

    async def generate_with_tools(
        self,
        *,
        history: list[dict[str, Any]],
        tools: list[ToolSpec],
        system: str | None = None,
        model: str | None = None,
        temperature: float = 0.2,
    ) -> ToolTurnResult:
        target = model or self._settings.ollama_text_model
        messages: list[dict[str, Any]] = []
        if system:
            messages.append({"role": "system", "content": system})
        for entry in history:
            messages.append(self._to_message(entry))

        ollama_tools = [
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.parameters,
                },
            }
            for t in tools
        ]

        payload: dict[str, Any] = {
            "model": target,
            "messages": messages,
            "stream": False,
            "options": {"temperature": temperature},
        }
        if ollama_tools:
            payload["tools"] = ollama_tools

        async def _call() -> dict[str, Any]:
            return await self._post("/api/chat", payload)

        data, _ = await self._with_retry(_call, operation="generate_with_tools")
        raw_message = data.get("message") or {}

        calls: list[ToolCall] = []
        for tc in raw_message.get("tool_calls") or []:
            fn = tc.get("function") or {}
            name = fn.get("name")
            if not name:
                continue
            raw_args = fn.get("arguments")
            if isinstance(raw_args, str):
                try:
                    parsed_args = json.loads(raw_args)
                    args = parsed_args if isinstance(parsed_args, dict) else {}
                except json.JSONDecodeError:
                    args = {}
            elif isinstance(raw_args, dict):
                args = dict(raw_args)
            else:
                args = {}
            calls.append(ToolCall(name=str(name), arguments=args))

        text: str | None = None
        if not calls:
            content = raw_message.get("content")
            text = str(content) if content is not None else None

        return ToolTurnResult(
            text=text,
            tool_calls=calls,
            model=target,
            usage=self._usage(data),
            raw_content=raw_message,
        )

    @staticmethod
    def _to_message(message: dict[str, Any]) -> dict[str, Any]:
        """Translate neutral conversation items into Ollama `/api/chat` messages."""
        role = message.get("role", "user")
        if role == "assistant_raw":
            raw = message.get("raw")
            if isinstance(raw, dict):
                return raw
        if role == "assistant_tool_call":
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "function": {
                            "name": message["name"],
                            "arguments": message.get("arguments") or {},
                        }
                    }
                ],
            }
        if role == "tool":
            response = message.get("response")
            return {
                "role": "tool",
                "tool_name": message["name"],
                "content": json.dumps(response if response is not None else {}, default=str),
            }
        return {
            "role": "assistant" if role == "assistant" else "user",
            "content": str(message.get("content") or ""),
        }

    async def count_tokens(self, *, text: str, model: str | None = None) -> int:
        from app.ai.services.chunking import _approx_tokens

        return _approx_tokens(text)


class OllamaEmbeddingProvider(_OllamaBase):
    """EmbeddingProvider implementation backed by local Ollama `/api/embed`."""

    BATCH_SIZE = 32

    @property
    def model_name(self) -> str:
        return self._settings.ollama_embedding_model

    @property
    def dimensions(self) -> int:
        return self._settings.ollama_embedding_dim

    @staticmethod
    def _normalize(values: list[float]) -> list[float]:
        norm = math.sqrt(sum(v * v for v in values))
        return values if norm == 0 else [v / norm for v in values]

    async def _embed(self, texts: list[str]) -> list[Embedding]:
        out: list[Embedding] = []
        for start in range(0, len(texts), self.BATCH_SIZE):
            batch = texts[start : start + self.BATCH_SIZE]
            payload = {"model": self.model_name, "input": batch}

            async def _call(p: dict[str, Any] = payload) -> dict[str, Any]:
                return await self._post("/api/embed", p)

            data, _ = await self._with_retry(_call, operation="embed")
            vectors = data.get("embeddings") or []
            if len(vectors) != len(batch):
                raise OllamaError(
                    f"Embedding count mismatch: got {len(vectors)}, expected {len(batch)}",
                    AIErrorCategory.BAD_REQUEST,
                    retryable=False,
                )
            for item in vectors:
                vals = [float(x) for x in item]
                if len(vals) != self.dimensions:
                    raise OllamaError(
                        f"Embedding dimension mismatch: got {len(vals)}, "
                        f"expected {self.dimensions}",
                        AIErrorCategory.BAD_REQUEST,
                        retryable=False,
                    )
                out.append(
                    Embedding(
                        values=self._normalize(vals),
                        model=self.model_name,
                        dim=self.dimensions,
                    )
                )
        return out

    async def embed_documents(self, texts: list[str]) -> list[Embedding]:
        if not texts:
            return []
        return await self._embed(texts)

    async def embed_query(self, text: str) -> Embedding:
        result = await self._embed([text])
        return result[0]
