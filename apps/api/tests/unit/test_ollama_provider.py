from __future__ import annotations

import json
import math
from typing import Any

import httpx
import pytest

from app.ai.providers.base import DocumentUnderstandingProvider, ToolSpec
from app.ai.providers.ollama import (
    OllamaEmbeddingProvider,
    OllamaError,
    OllamaProvider,
    classify_ollama_error,
)
from app.ai.schemas.assistant import GroundedAnswer
from app.core.config import AISettings, ConfigurationError
from app.models.enums import AIErrorCategory


def _ollama_settings(**overrides: Any) -> AISettings:
    defaults: dict[str, Any] = {
        "AI_PROVIDER": "ollama",
        "OLLAMA_BASE_URL": "http://localhost:11434",
        "OLLAMA_TEXT_MODEL": "qwen2.5:3b",
        "OLLAMA_FAST_MODEL": "qwen2.5:3b",
        "OLLAMA_EMBEDDING_MODEL": "nomic-embed-text",
        "OLLAMA_EMBEDDING_DIM": 768,
        "OLLAMA_MAX_RETRIES": 1,
        "AI_REQUIRED": True,
        "GEMINI_API_KEY": None,
    }
    defaults.update(overrides)
    return AISettings(**defaults)


def test_ollama_settings_require_no_gemini_key() -> None:
    settings = _ollama_settings()
    assert settings.is_configured is True
    assert settings.text_model == "qwen2.5:3b"
    assert settings.embedding_model == "nomic-embed-text"
    assert settings.embedding_dim == 768
    settings.validate_for_startup("local")


def test_ollama_settings_reject_empty_model_when_required() -> None:
    settings = _ollama_settings(OLLAMA_TEXT_MODEL="  ")
    assert settings.is_configured is False
    with pytest.raises(ConfigurationError):
        settings.validate_for_startup("local")


def test_gemini_settings_still_require_api_key_when_selected() -> None:
    settings = AISettings(AI_PROVIDER="gemini", GEMINI_API_KEY=None, AI_REQUIRED=True)
    assert settings.is_configured is False
    with pytest.raises(ConfigurationError):
        settings.validate_for_startup("local")


def test_classify_ollama_error_categories() -> None:
    req = httpx.Request("POST", "http://localhost:11434/api/chat")

    err_timeout = classify_ollama_error(httpx.ReadTimeout("timed out", request=req))
    assert err_timeout.category is AIErrorCategory.TIMEOUT
    assert err_timeout.retryable is True

    err_connect = classify_ollama_error(httpx.ConnectError("refused", request=req))
    assert err_connect.category is AIErrorCategory.UNAVAILABLE
    assert err_connect.retryable is True

    resp_429 = httpx.Response(429, text="rate limited", request=req)
    err_429 = classify_ollama_error(httpx.HTTPStatusError("429", request=req, response=resp_429))
    assert err_429.category is AIErrorCategory.RATE_LIMITED
    assert err_429.retryable is True

    resp_404 = httpx.Response(404, text="model not found", request=req)
    err_404 = classify_ollama_error(httpx.HTTPStatusError("404", request=req, response=resp_404))
    assert err_404.category is AIErrorCategory.BAD_REQUEST
    assert err_404.retryable is False


@pytest.mark.asyncio
async def test_ollama_generate_text_and_protocol_surface(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = OllamaProvider(_ollama_settings())
    assert not isinstance(provider, DocumentUnderstandingProvider)

    captured: dict[str, Any] = {}

    async def fake_post(path: str, payload: dict[str, Any]) -> dict[str, Any]:
        captured["path"] = path
        captured["payload"] = payload
        return {
            "message": {"role": "assistant", "content": "Dinner is served 7:00 PM to 9:00 PM."},
            "prompt_eval_count": 42,
            "eval_count": 12,
        }

    monkeypatch.setattr(provider, "_post", fake_post)
    res = await provider.generate_text(
        prompt="What time is dinner?",
        system="Be concise.",
        max_output_tokens=200,
    )

    assert captured["path"] == "/api/chat"
    assert captured["payload"]["model"] == "qwen2.5:3b"
    assert captured["payload"]["options"]["num_predict"] == 200
    assert res.text == "Dinner is served 7:00 PM to 9:00 PM."
    assert res.usage.input_tokens == 42
    assert res.usage.output_tokens == 12


@pytest.mark.asyncio
async def test_ollama_generate_structured_repairs_once(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = OllamaProvider(_ollama_settings())
    calls = 0

    async def fake_post(_path: str, payload: dict[str, Any]) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        assert isinstance(payload["format"], dict)
        if calls == 1:
            return {"message": {"role": "assistant", "content": "{not valid json"}}
        valid = {
            "answer": "Dinner is served from 7:00 PM to 9:00 PM [S1].",
            "grounded": True,
            "citations": [{"source_tag": "[S1]", "quote": "Dinner: 7:00 PM to 9:00 PM"}],
        }
        return {
            "message": {"role": "assistant", "content": f"```json\n{json.dumps(valid)}\n```"},
            "prompt_eval_count": 30,
            "eval_count": 20,
        }

    monkeypatch.setattr(provider, "_post", fake_post)
    res = await provider.generate_structured(
        prompt="When is dinner?",
        schema=GroundedAnswer,
        system="Answer from context only.",
    )
    assert calls == 2
    assert res.data.grounded is True
    assert res.data.citations[0].source_tag == "[S1]"
    assert res.retry_count == 1


@pytest.mark.asyncio
async def test_ollama_generate_structured_fails_after_two_invalid_outputs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = OllamaProvider(_ollama_settings())

    async def fake_post(_path: str, _payload: dict[str, Any]) -> dict[str, Any]:
        return {"message": {"role": "assistant", "content": "not json"}}

    monkeypatch.setattr(provider, "_post", fake_post)
    with pytest.raises(OllamaError) as exc_info:
        await provider.generate_structured(prompt="Q?", schema=GroundedAnswer)
    assert exc_info.value.category is AIErrorCategory.SCHEMA_INVALID


@pytest.mark.asyncio
async def test_ollama_generate_with_tools_roundtrip(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = OllamaProvider(_ollama_settings())
    captured_payloads: list[dict[str, Any]] = []

    async def fake_post(_path: str, payload: dict[str, Any]) -> dict[str, Any]:
        captured_payloads.append(payload)
        if len(captured_payloads) == 1:
            return {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "function": {
                                "name": "get_mess_information",
                                "arguments": '{"day_of_week": 1}',
                            }
                        }
                    ],
                },
                "prompt_eval_count": 50,
                "eval_count": 15,
            }
        return {
            "message": {"role": "assistant", "content": "Dinner is dal, bhat, tarkari."},
            "prompt_eval_count": 80,
            "eval_count": 10,
        }

    monkeypatch.setattr(provider, "_post", fake_post)
    specs = [
        ToolSpec(
            name="get_mess_information",
            description="Get mess menu",
            parameters={"type": "object", "properties": {"day_of_week": {"type": "integer"}}},
        )
    ]

    turn1 = await provider.generate_with_tools(
        history=[{"role": "user", "content": "What's on Monday's menu?"}],
        tools=specs,
        system="Use tools.",
    )
    assert turn1.wants_tools is True
    assert turn1.tool_calls[0].name == "get_mess_information"
    assert turn1.tool_calls[0].arguments == {"day_of_week": 1}

    turn2 = await provider.generate_with_tools(
        history=[
            {"role": "user", "content": "What's on Monday's menu?"},
            {"role": "assistant_raw", "raw": turn1.raw_content},
            {"role": "tool", "name": "get_mess_information", "response": {"menu": []}},
        ],
        tools=specs,
        system="Use tools.",
    )
    assert turn2.wants_tools is False
    assert turn2.text == "Dinner is dal, bhat, tarkari."
    assert captured_payloads[1]["messages"][-1]["role"] == "tool"
    assert captured_payloads[1]["messages"][-1]["tool_name"] == "get_mess_information"


@pytest.mark.asyncio
async def test_ollama_embeddings_normalize_and_check_dimensions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = OllamaEmbeddingProvider(_ollama_settings(OLLAMA_EMBEDDING_DIM=4))

    async def fake_post(path: str, payload: dict[str, Any]) -> dict[str, Any]:
        assert path == "/api/embed"
        assert payload["model"] == "nomic-embed-text"
        return {"embeddings": [[3.0, 4.0, 0.0, 0.0]]}

    monkeypatch.setattr(provider, "_post", fake_post)
    emb = await provider.embed_query("curfew timing")
    assert emb.dim == 4
    assert math.isclose(math.sqrt(sum(v * v for v in emb.values)), 1.0, rel_tol=1e-6)
    assert math.isclose(emb.values[0], 0.6, rel_tol=1e-6)

    async def bad_dim_post(_path: str, _payload: dict[str, Any]) -> dict[str, Any]:
        return {"embeddings": [[1.0, 2.0]]}

    monkeypatch.setattr(provider, "_post", bad_dim_post)
    with pytest.raises(OllamaError) as exc_info:
        await provider.embed_documents(["bad dim"])
    assert exc_info.value.category is AIErrorCategory.BAD_REQUEST


def test_registry_selects_ollama_or_gemini(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.ai.providers import registry as reg
    from app.ai.providers.gemini import GeminiEmbeddingProvider, GeminiProvider

    reg.get_llm_provider.cache_clear()
    reg.get_embedding_provider.cache_clear()
    try:
        monkeypatch.setattr(
            reg, "get_settings", lambda: type("S", (), {"ai": _ollama_settings()})()
        )
        assert isinstance(reg.get_llm_provider(), OllamaProvider)
        assert isinstance(reg.get_embedding_provider(), OllamaEmbeddingProvider)
        assert reg.ai_is_available() is True

        reg.get_llm_provider.cache_clear()
        reg.get_embedding_provider.cache_clear()
        gemini_cfg = AISettings(
            AI_PROVIDER="gemini",
            GEMINI_API_KEY="test-key-not-real",
            AI_REQUIRED=True,
        )
        monkeypatch.setattr(reg, "get_settings", lambda: type("S", (), {"ai": gemini_cfg})())
        assert isinstance(reg.get_llm_provider(), GeminiProvider)
        assert isinstance(reg.get_embedding_provider(), GeminiEmbeddingProvider)
    finally:
        reg.get_llm_provider.cache_clear()
        reg.get_embedding_provider.cache_clear()


@pytest.mark.asyncio
async def test_assistant_service_with_ollama_enforces_student_rbac(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import uuid
    from unittest.mock import AsyncMock, MagicMock

    import app.ai.tools.hostel_tools  # noqa: F401
    from app.ai.services.chat import AssistantService
    from app.ai.tools.registry import Principal
    from app.models.enums import UserRole

    provider = OllamaProvider(_ollama_settings())
    turns = 0

    async def fake_post(_path: str, payload: dict[str, Any]) -> dict[str, Any]:
        nonlocal turns
        turns += 1
        declared_names = {t["function"]["name"] for t in payload.get("tools") or []}
        assert "get_occupancy_summary" not in declared_names
        assert "get_fee_balance" in declared_names
        if turns == 1:
            # Simulate a model attempting to call a staff-only tool anyway.
            return {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {"function": {"name": "get_occupancy_summary", "arguments": {}}}
                    ],
                }
            }
        return {"message": {"role": "assistant", "content": "Done."}}

    monkeypatch.setattr(provider, "_post", fake_post)
    session = MagicMock()
    session.add = MagicMock()
    session.flush = AsyncMock()

    principal = Principal(
        user_id=uuid.uuid4(),
        role=UserRole.STUDENT,
        student_id=uuid.uuid4(),
    )
    service = AssistantService(provider=provider)
    with pytest.raises(Exception) as exc_info:
        await service.respond(
            session=session,
            principal=principal,
            message="How many beds are free?",
        )
    assert "may not call get_occupancy_summary" in str(exc_info.value)
