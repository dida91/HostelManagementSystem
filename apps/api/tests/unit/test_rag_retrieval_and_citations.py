from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.ai.providers.base import StructuredResult, TokenUsage, ToolCall, ToolTurnResult
from app.ai.schemas.assistant import Citation, GroundedAnswer
from app.ai.services.chat import AssistantService
from app.ai.services.rag import RagService
from app.ai.services.retrieval import (
    RetrievedChunk,
    _is_heading_only_chunk,
    build_lexical_tsquery,
)
from app.ai.tools.registry import Principal, registry
from app.models.enums import UserRole


def test_build_lexical_tsquery_strips_fillers_and_preserves_nepali() -> None:
    expr = build_lexical_tsquery("What are the rules and policies of hostel?")
    assert expr is not None
    parts = set(expr.split(" | "))
    assert {"rules", "rule", "policies", "policy", "hostel"}.issubset(parts)
    assert "what" not in parts
    assert "the" not in parts

    nepali_expr = build_lexical_tsquery("खाना कति बजे पाइन्छ?")
    assert nepali_expr == "खाना | बजे | पाइन्छ"

    assert build_lexical_tsquery("??? !!!") is None


def test_heading_only_chunk_detection() -> None:
    assert _is_heading_only_chunk("## 3. Quiet Hours and Discipline") is True
    assert (
        _is_heading_only_chunk("# [SAMPLE] Fee Policy\n\n> **SAMPLE / SYNTHETIC TEST DOCUMENT**")
        is True
    )
    assert (
        _is_heading_only_chunk(
            "## 1. Entry and Exit Timings\n\n1.1 Residents must return by 7:30 PM."
        )
        is False
    )


class _DummySession:
    def add(self, _obj: Any) -> None:
        return None

    async def flush(self) -> None:
        return None


class _DummyEmbeddings:
    async def embed_query(self, **_kwargs: Any) -> list[float]:
        return [0.1] * 768


class _DummyRetrieval:
    def __init__(self, chunks: list[RetrievedChunk]) -> None:
        self._chunks = chunks

    async def retrieve(self, **_kwargs: Any) -> list[RetrievedChunk]:
        return self._chunks


@pytest.mark.asyncio
async def test_rag_service_falls_back_to_inline_or_referenced_citations() -> None:
    chunk = RetrievedChunk(
        chunk_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        document_title="[SAMPLE] Hostel Rules and General Guidelines",
        text="1.1 On weekdays, all residents must return by 7:30 PM.",
        page_number=1,
        section_path="1. Entry and Exit Timings",
        dense_rank=1,
        lexical_rank=1,
        score=0.032,
    )

    class _ProviderOmittedCitations:
        async def generate_structured(self, **_kwargs: Any) -> StructuredResult[GroundedAnswer]:
            return StructuredResult(
                data=GroundedAnswer(
                    answer="From the sample rules, return by 7:30 PM on weekdays [S1].",
                    grounded=True,
                    citations=[],
                ),
                model="qwen2.5:3b",
                raw={},
                usage=TokenUsage(100, 20),
            )

    rag = RagService(
        provider=_ProviderOmittedCitations(),  # type: ignore[arg-type]
        embeddings=_DummyEmbeddings(),  # type: ignore[arg-type]
        retrieval=_DummyRetrieval([chunk]),  # type: ignore[arg-type]
    )
    ans = await rag.answer(
        session=_DummySession(),  # type: ignore[arg-type]
        question="What are the rules and policies of hostel?",
    )
    assert ans.grounded is True
    assert len(ans.citations) == 1
    assert ans.citations[0]["chunk_id"] == str(chunk.chunk_id)
    assert ans.citations[0]["tag"] == "[S1]"

    class _ProviderAbstain:
        async def generate_structured(self, **_kwargs: Any) -> StructuredResult[GroundedAnswer]:
            return StructuredResult(
                data=GroundedAnswer(
                    answer="The hostel documents do not cover pets.",
                    grounded=False,
                    citations=[Citation(source_tag="[S1]", quote="ignored")],
                ),
                model="qwen2.5:3b",
                raw={},
                usage=TokenUsage(50, 10),
            )

    rag_abstain = RagService(
        provider=_ProviderAbstain(),  # type: ignore[arg-type]
        embeddings=_DummyEmbeddings(),  # type: ignore[arg-type]
        retrieval=_DummyRetrieval([chunk]),  # type: ignore[arg-type]
    )
    abstained = await rag_abstain.answer(
        session=_DummySession(),  # type: ignore[arg-type]
        question="Are pets allowed?",
    )
    assert abstained.grounded is False
    assert abstained.citations == []


@pytest.mark.asyncio
async def test_assistant_service_collects_citations_from_document_search(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    doc_id = str(uuid.uuid4())
    chunk_id = str(uuid.uuid4())

    async def fake_execute(*, name: str, arguments: dict[str, Any], ctx: Any) -> dict[str, Any]:
        assert name == "search_hostel_documents"
        return {
            "found": True,
            "passages": [
                {
                    "tag": "[S1]",
                    "source": "[SAMPLE] Hostel Rules — p.1 — 1. Entry and Exit Timings",
                    "document_id": doc_id,
                    "document_title": "[SAMPLE] Hostel Rules and General Guidelines",
                    "page_number": 1,
                    "section": "1. Entry and Exit Timings",
                    "chunk_id": chunk_id,
                    "text": "1.1 Residents must return by 7:30 PM on weekdays.",
                }
            ],
        }

    monkeypatch.setattr(registry, "execute", fake_execute)

    class _ToolCallingProvider:
        def __init__(self) -> None:
            self.calls = 0

        async def generate_with_tools(self, **_kwargs: Any) -> ToolTurnResult:
            self.calls += 1
            if self.calls == 1:
                return ToolTurnResult(
                    text=None,
                    tool_calls=[
                        ToolCall(
                            name="search_hostel_documents",
                            arguments={"query": "rules and policies of hostel"},
                        )
                    ],
                    model="qwen2.5:3b",
                    usage=TokenUsage(50, 10),
                    raw_content={"role": "assistant", "tool_calls": []},
                )
            return ToolTurnResult(
                text=(
                    "Based on the sample [SAMPLE] Hostel Rules and General Guidelines [S1], "
                    "residents must return by 7:30 PM on weekdays."
                ),
                tool_calls=[],
                model="qwen2.5:3b",
                usage=TokenUsage(90, 25),
                raw_content={"role": "assistant", "content": "ok"},
            )

    principal = Principal(user_id=uuid.uuid4(), role=UserRole.STUDENT, student_id=uuid.uuid4())
    turn = await AssistantService(provider=_ToolCallingProvider()).respond(  # type: ignore[arg-type]
        session=_DummySession(),  # type: ignore[arg-type]
        principal=principal,
        message="What are the rules and policies of hostel?",
    )
    assert len(turn.citations) == 1
    assert turn.citations[0]["document_id"] == doc_id
    assert turn.citations[0]["chunk_id"] == chunk_id
    assert turn.citations[0]["tag"] == "[S1]"


def test_citation_matches_text_handles_unnumbered_section_heading() -> None:
    from app.ai.services.retrieval import citation_matches_text

    cit = {
        "tag": "[S2]",
        "document_title": "[SAMPLE] Hostel Rules and General Guidelines",
        "section_path": "1. Entry and Exit Timings",
    }
    assert citation_matches_text(cit, "entry and exit timings require return by 7:30 pm.") is True
