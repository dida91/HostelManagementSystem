"""AI Hostel Assistant: bounded tool-calling loop.

Flow per user turn:
    model -> (tool calls) -> backend validates + executes -> results -> model
    ... repeated until the model answers or the iteration cap is hit.

The loop is strictly bounded by GEMINI_MAX_TOOL_ITERATIONS. Authorization is
applied by the registry on every call, so no model output can widen access.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.prompts import assistant as prompts
from app.ai.providers.base import LLMProvider
from app.ai.services.rag import RagService
from app.ai.services.retrieval import citation_matches_text, format_citation
from app.ai.telemetry.tracing import ai_span
from app.ai.tools.registry import Principal, ToolContext, registry
from app.core.config import get_settings
from app.core.logging import get_logger
from app.models.enums import UserRole
from app.models.user import Student, User

log = get_logger("ai.chat")

OPERATION = "assistant.chat"

_RESTRICTED_OCCUPANCY_MESSAGE = (
    "You do not have permission to view hostel occupancy information. "
    "Occupancy summaries are restricted to hostel staff and wardens."
)
_STUDENT_ONLY_FEE_MESSAGE = (
    "Sorry, fee balance information is available only to students for their own accounts. "
    "Please contact the hostel office for assistance."
)
_STUDENT_ONLY_PERSONAL_MESSAGE = (
    "Sorry, personal student account information is available only to students for their own "
    "accounts. Please contact the hostel office for assistance."
)
_CROSS_STUDENT_PRIVACY_MESSAGE = (
    "You can only access your own hostel information. "
    "I cannot retrieve or share another student's private information."
)
_EMPTY_RESPONSE_FALLBACK = (
    "I could not complete that request with the permissions and tools available "
    "to your account. Please rephrase your question or contact the warden's office."
)

_FEE_POLICY_EXCLUSION_RE = re.compile(
    r"\b(policy|policies|rule|rules|document|documents|manual|schedule|structure)\b",
    re.IGNORECASE,
)
_STUDENT_ONLY_FEE_PATTERNS = (
    re.compile(r"\bget_fee_balance\b", re.IGNORECASE),
    re.compile(
        r"\bmy\s+(?:current\s+|outstanding\s+)?(?:fee\s+balance|outstanding\s+balance|fees?|dues)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bfee\s+balance\b", re.IGNORECASE),
)
_STUDENT_ONLY_OTHER_PATTERNS = (
    re.compile(
        r"\b(get_student_profile|get_room_assignment|get_leave_requests|get_complaint_status|create_complaint|create_leave_request)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bmy\s+(?:student\s+profile|room\s+assignment|room\s+number|bed\s+assignment|leave\s+requests?|complaints?)\b",
        re.IGNORECASE,
    ),
)

_OCCUPANCY_PATTERNS = (
    re.compile(r"\boccupancy\b", re.IGNORECASE),
    re.compile(r"\b(vacant|occupied|total|available|empty|free)\s+beds?\b", re.IGNORECASE),
    re.compile(r"\bhow\s+many\s+beds\b", re.IGNORECASE),
    re.compile(r"\bbed\s+(count|counts|availability|summary)\b", re.IGNORECASE),
)

_OTHER_PERSON_PHRASES = (
    re.compile(
        r"\b(another|other|every|all)\s+(student|students|resident|residents)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(someone\s+else|my\s+roommate|a\s+friend(?:'s|s)?)\b", re.IGNORECASE),
    re.compile(
        r"\b(his|her|their)\s+(fee|fees|balance|room|bed|leave|complaint|complaints|profile|record|records|payment|payments|dues|outstanding)\b",
        re.IGNORECASE,
    ),
)

_PRIVATE_INFO_RE = re.compile(
    r"\b(fee|fees|balance|dues|outstanding|payment|payments|room|bed|leave|complaint|complaints|profile|record|records|account)\b",
    re.IGNORECASE,
)
_STUDENT_CODE_RE = re.compile(r"\bKH-\d{4}-\d+\b", re.IGNORECASE)
_EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b", re.IGNORECASE)
_NAMED_POSSESSIVE_RE = re.compile(
    r"\b([A-Z][a-z]{2,})(?:'s|\u2019s)\s+"
    r"(?:fee|fees|balance|dues|outstanding|payment|payments|room|bed|leave|complaint|complaints|profile|record|records)\b"
)
_NAMED_FOR_RE = re.compile(
    r"\b(?:for|of)\s+(?:student\s+)?([A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,})?)\b"
)
_NON_PERSON_CAPITALIZED = {
    "hostel",
    "kutumba",
    "pokhara",
    "mess",
    "student",
    "npr",
    "my",
    "this",
    "that",
    "the",
    "august",
    "september",
}


def _is_restricted_occupancy_request(message: str) -> bool:
    return any(pattern.search(message) for pattern in _OCCUPANCY_PATTERNS)


def _student_only_request_message(message: str) -> str | None:
    """Return a polite refusal when a non-student asks for a student-only operation."""
    if any(pattern.search(message) for pattern in _STUDENT_ONLY_FEE_PATTERNS):
        if "get_fee_balance" in message.lower() or not _FEE_POLICY_EXCLUSION_RE.search(message):
            return _STUDENT_ONLY_FEE_MESSAGE
    if any(pattern.search(message) for pattern in _STUDENT_ONLY_OTHER_PATTERNS):
        return _STUDENT_ONLY_PERSONAL_MESSAGE
    return None


def _mentions_internal_tool_name(text: str) -> bool:
    return any(_contains_token(text, tool_name) for tool_name in registry.all_names())


def _contains_token(text: str, token: str) -> bool:
    return bool(re.search(rf"\b{re.escape(token)}\b", text, re.IGNORECASE))


async def _references_other_student(
    session: AsyncSession | None, principal: Principal, message: str
) -> bool:
    """Detect when a student asks for another student's private information."""
    if any(pattern.search(message) for pattern in _OTHER_PERSON_PHRASES):
        return True

    own_code = ""
    own_email = ""
    own_name_tokens: set[str] = set()
    other_students: list[tuple[str, str, str]] = []

    if isinstance(session, AsyncSession):
        rows = (
            await session.execute(
                select(Student.id, Student.student_code, User.full_name, User.email).join(
                    User, User.id == Student.user_id
                )
            )
        ).all()
        for sid, code, full_name, email in rows:
            if principal.student_id is not None and sid == principal.student_id:
                own_code = (code or "").lower()
                own_email = (email or "").lower()
                own_name_tokens = {tok.lower() for tok in re.findall(r"[A-Za-z]+", full_name or "")}
            else:
                other_students.append((code or "", full_name or "", email or ""))

    for code in _STUDENT_CODE_RE.findall(message):
        if code.lower() != own_code:
            return True

    for email in _EMAIL_RE.findall(message):
        if email.lower() != own_email:
            return True

    lowered = message.lower()
    asks_private = bool(_PRIVATE_INFO_RE.search(message))

    for code, full_name, email in other_students:
        if code and _contains_token(message, code):
            return True
        if email and email.lower() in lowered:
            return True
        if full_name and _contains_token(message, full_name):
            return True
        if asks_private and full_name:
            for tok in re.findall(r"[A-Za-z]+", full_name):
                if len(tok) >= 3 and tok.lower() not in own_name_tokens:
                    if _contains_token(message, tok):
                        return True

    if asks_private:
        for pattern in (_NAMED_POSSESSIVE_RE, _NAMED_FOR_RE):
            for match in pattern.finditer(message):
                candidate = match.group(1)
                tokens = {t.lower() for t in re.findall(r"[A-Za-z]+", candidate)}
                if tokens - own_name_tokens - _NON_PERSON_CAPITALIZED:
                    return True

    return False


@dataclass
class AssistantTurn:
    text: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    citations: list[dict[str, Any]] = field(default_factory=list)
    iterations: int = 0
    ai_operation_id: uuid.UUID | None = None


class AssistantService:
    def __init__(self, *, provider: LLMProvider, rag: RagService | None = None) -> None:
        self._provider = provider
        self._rag = rag
        self._settings = get_settings().ai

    async def respond(
        self,
        *,
        session: AsyncSession,
        principal: Principal,
        message: str,
        history: list[dict[str, Any]] | None = None,
        allow_writes: bool = False,
    ) -> AssistantTurn:
        """Produce one assistant turn.

        `allow_writes=False` by default: write tools are proposed to the user for
        confirmation in the UI rather than executed inside the model loop.
        """
        model = self._settings.text_model
        specs = registry.specs_for(principal, include_writes=allow_writes)
        ctx = ToolContext(session=session, principal=principal)

        conversation: list[dict[str, Any]] = list(history or [])
        conversation.append({"role": "user", "content": message})

        executed: list[dict[str, Any]] = []
        retrieved_citations: list[dict[str, Any]] = []
        seen_citation_chunks: set[str] = set()
        max_iters = self._settings.max_tool_iterations
        final_text = ""
        iterations = 0

        async with ai_span(
            operation=OPERATION,
            model=model,
            session=session,
            user_id=principal.user_id,
            prompt_version=prompts.ASSISTANT_VERSION,
        ) as span:
            if principal.role is UserRole.STUDENT and await _references_other_student(
                session, principal, message
            ):
                return AssistantTurn(
                    text=_CROSS_STUDENT_PRIVACY_MESSAGE,
                    tool_calls=[],
                    citations=[],
                    iterations=0,
                    ai_operation_id=span.operation_id,
                )
            if principal.role is not UserRole.STUDENT:
                restricted_msg = _student_only_request_message(message)
                if restricted_msg is not None:
                    return AssistantTurn(
                        text=restricted_msg,
                        tool_calls=[],
                        citations=[],
                        iterations=0,
                        ai_operation_id=span.operation_id,
                    )

            for iteration in range(max_iters):
                iterations = iteration + 1
                turn = await self._provider.generate_with_tools(
                    history=conversation,
                    tools=specs,
                    system=prompts.ASSISTANT_SYSTEM,
                    model=model,
                    temperature=0.2,
                )
                span.record_usage(turn.usage.input_tokens, turn.usage.output_tokens)

                if not turn.wants_tools:
                    final_text = turn.text or ""
                    break

                # Append the model's own turn verbatim, before any tool results.
                # Rebuilding the function call from its name and arguments drops
                # the provider's reasoning signature and the API rejects the
                # follow-up request.
                conversation.append({"role": "assistant_raw", "raw": turn.raw_content})

                for call in turn.tool_calls:
                    span.tool_calls += 1
                    result = await registry.execute(
                        name=call.name, arguments=call.arguments, ctx=ctx
                    )
                    executed.append(
                        {
                            "name": call.name,
                            "arguments": call.arguments,
                            "ok": "error" not in result,
                        }
                    )
                    if call.name == "search_hostel_documents" and result.get("found"):
                        for passage in result.get("passages") or []:
                            cid = str(passage.get("chunk_id") or "")
                            doc_id = str(passage.get("document_id") or "")
                            if not cid or not doc_id or cid in seen_citation_chunks:
                                continue
                            seen_citation_chunks.add(cid)
                            retrieved_citations.append(
                                format_citation(
                                    tag=str(
                                        passage.get("tag") or f"[S{len(retrieved_citations) + 1}]"
                                    ),
                                    document_id=doc_id,
                                    document_title=passage.get("document_title"),
                                    page_number=passage.get("page_number"),
                                    section_path=passage.get("section"),
                                    chunk_id=cid,
                                    text=str(passage.get("text") or ""),
                                )
                            )
                    conversation.append({"role": "tool", "name": call.name, "response": result})
            else:
                # Cap reached without a final answer. We do NOT keep looping.
                log.warning(
                    "assistant_iteration_cap",
                    user_id=str(principal.user_id),
                    max_iterations=max_iters,
                )
                final_text = (
                    "I wasn't able to complete that request. "
                    "Please try rephrasing, or contact the warden's office."
                )

            if (
                principal.role is UserRole.STUDENT
                and not any(s.name == "get_occupancy_summary" for s in specs)
                and _is_restricted_occupancy_request(message)
            ):
                final_text = _RESTRICTED_OCCUPANCY_MESSAGE
            elif _mentions_internal_tool_name(final_text):
                if principal.role is not UserRole.STUDENT:
                    final_text = _student_only_request_message(message) or _EMPTY_RESPONSE_FALLBACK
                else:
                    final_text = _EMPTY_RESPONSE_FALLBACK
            elif not final_text.strip():
                final_text = _EMPTY_RESPONSE_FALLBACK

            span.retry_count = 0

        citations = _select_assistant_citations(final_text, retrieved_citations)

        return AssistantTurn(
            text=final_text,
            tool_calls=executed,
            citations=citations,
            iterations=iterations,
            ai_operation_id=span.operation_id,
        )


def _select_assistant_citations(
    answer_text: str, retrieved: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Keep retrieved document citations aligned with what the assistant actually cited."""
    if not retrieved or not answer_text.strip():
        return []
    lowered = answer_text.lower()
    matched = [cit for cit in retrieved if citation_matches_text(cit, lowered)]
    return matched or retrieved
