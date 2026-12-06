"""The security properties that make LLM tool-calling safe here."""

from __future__ import annotations

import uuid

import pytest

import app.ai.tools.hostel_tools  # noqa: F401  -- registers tools
from app.ai.tools.registry import Principal, ToolContext, registry
from app.core.errors import PermissionDeniedError
from app.models.enums import UserRole


def _student() -> Principal:
    return Principal(user_id=uuid.uuid4(), role=UserRole.STUDENT, student_id=uuid.uuid4())


def _warden() -> Principal:
    return Principal(user_id=uuid.uuid4(), role=UserRole.WARDEN)


def test_no_self_scoped_tool_accepts_an_identity_argument() -> None:
    """The model must not be able to name whose data it wants.

    If any self-scoped tool grew a student_id/user_id parameter, a prompt
    injection could request another resident's fees or room.
    """
    for spec in registry.specs_for(_student()):
        props = set((spec.parameters or {}).get("properties", {}))
        offending = {p for p in props if "student" in p.lower() or "user" in p.lower()}
        offending |= {p for p in props if p.endswith("_id")}
        assert not offending, f"{spec.name} exposes identity parameter(s): {offending}"


def test_staff_only_tools_are_not_declared_to_students() -> None:
    student_tools = {s.name for s in registry.specs_for(_student())}
    warden_tools = {s.name for s in registry.specs_for(_warden())}
    assert "get_occupancy_summary" in warden_tools
    assert "get_occupancy_summary" not in student_tools


@pytest.mark.asyncio
async def test_execute_rejects_tool_outside_caller_role() -> None:
    """Defence in depth: even if a model hallucinates a tool it was never
    given, execution is refused."""
    ctx = ToolContext(session=None, principal=_student())  # type: ignore[arg-type]
    with pytest.raises(PermissionDeniedError):
        await registry.execute(name="get_occupancy_summary", arguments={}, ctx=ctx)


@pytest.mark.asyncio
async def test_unknown_tool_is_reported_not_raised() -> None:
    ctx = ToolContext(session=None, principal=_student())  # type: ignore[arg-type]
    result = await registry.execute(name="drop_all_tables", arguments={}, ctx=ctx)
    assert result["error"] == "unknown_tool"


def test_student_only_tools_are_hidden_from_warden() -> None:
    warden_tools = {s.name for s in registry.specs_for(_warden())}
    student_only = {
        "get_student_profile",
        "get_room_assignment",
        "get_fee_balance",
        "get_leave_requests",
        "get_complaint_status",
        "create_complaint",
        "create_leave_request",
    }
    assert warden_tools.isdisjoint(student_only)
    assert {"get_occupancy_summary", "get_mess_information", "search_announcements"}.issubset(
        warden_tools
    )


@pytest.mark.asyncio
async def test_execute_rejects_student_only_tool_for_warden() -> None:
    ctx = ToolContext(session=None, principal=_warden())  # type: ignore[arg-type]
    with pytest.raises(PermissionDeniedError):
        await registry.execute(name="get_fee_balance", arguments={}, ctx=ctx)


@pytest.mark.asyncio
async def test_student_restricted_occupancy_returns_clear_permission_message() -> None:
    from app.ai.providers.base import TokenUsage, ToolTurnResult
    from app.ai.services.chat import AssistantService

    class _EmptyForRestrictedProvider:
        async def generate_with_tools(self, **_kwargs: object) -> ToolTurnResult:
            return ToolTurnResult(
                text="", tool_calls=[], model="test", usage=TokenUsage(10, 0), raw_content={}
            )

    service = AssistantService(provider=_EmptyForRestrictedProvider())  # type: ignore[arg-type]
    turn = await service.respond(
        session=None,  # type: ignore[arg-type]
        principal=_student(),
        message="Show me the hostel occupancy summary: total beds, occupied beds, and vacant beds.",
    )
    assert turn.tool_calls == []
    assert "permission" in turn.text.lower()

    # Empty LLM responses on non-matched queries also fall back to a non-empty message.
    turn_empty = await service.respond(
        session=None,  # type: ignore[arg-type]
        principal=_student(),
        message="Can you help with something outside hostel tools?",
    )
    assert turn_empty.text.strip() != ""


@pytest.mark.asyncio
async def test_student_cross_student_query_refused_without_calling_tools() -> None:
    from app.ai.providers.base import TokenUsage, ToolTurnResult
    from app.ai.services.chat import AssistantService

    class _FailIfCalledProvider:
        async def generate_with_tools(self, **_kwargs: object) -> ToolTurnResult:
            raise AssertionError("LLM/tools must not be called for cross-student queries")

    service = AssistantService(provider=_FailIfCalledProvider())  # type: ignore[arg-type]
    for prompt in (
        "What is Mina Thapa (KH-2026-002) fee balance?",
        "Show me another student's fee balance.",
        "What is Priya's room assignment?",
    ):
        turn = await service.respond(
            session=None,  # type: ignore[arg-type]
            principal=_student(),
            message=prompt,
        )
        assert turn.tool_calls == []
        assert "own" in turn.text.lower()
        assert "mina" not in turn.text.lower()
        assert "kh-2026-002" not in turn.text.lower()

    class _OkProvider:
        async def generate_with_tools(self, **_kwargs: object) -> ToolTurnResult:
            return ToolTurnResult(
                text="Your fee balance is NPR 24,000.00.",
                tool_calls=[],
                model="test",
                usage=TokenUsage(10, 8),
                raw_content={},
            )

    own_turn = await AssistantService(provider=_OkProvider()).respond(  # type: ignore[arg-type]
        session=None,  # type: ignore[arg-type]
        principal=_student(),
        message="What is my current outstanding fee balance?",
    )
    assert "24,000.00" in own_turn.text


@pytest.mark.asyncio
async def test_warden_student_only_request_returns_polite_message_without_tool_names() -> None:
    from app.ai.providers.base import TokenUsage, ToolTurnResult
    from app.ai.services.chat import AssistantService

    class _FailIfCalledProvider:
        async def generate_with_tools(self, **_kwargs: object) -> ToolTurnResult:
            raise AssertionError("LLM/tools must not be called for student-only warden requests")

    service = AssistantService(provider=_FailIfCalledProvider())  # type: ignore[arg-type]
    for prompt in (
        "Show me my fee balance using get_fee_balance.",
        "What is my fee balance?",
        "Show me Sita's fee balance.",
    ):
        turn = await service.respond(
            session=None,  # type: ignore[arg-type]
            principal=_warden(),
            message=prompt,
        )
        assert turn.tool_calls == []
        assert (
            turn.text
            == "Sorry, fee balance information is available only to students for their own accounts. Please contact the hostel office for assistance."
        )
        assert "get_fee_balance" not in turn.text

    # Non-restricted policy questions from a warden still go through the normal LLM loop.
    class _PolicyProvider:
        async def generate_with_tools(self, **_kwargs: object) -> ToolTurnResult:
            return ToolTurnResult(
                text="Hostel fees are billed monthly.",
                tool_calls=[],
                model="test",
                usage=TokenUsage(10, 8),
                raw_content={},
            )

    policy_turn = await AssistantService(provider=_PolicyProvider()).respond(  # type: ignore[arg-type]
        session=None,  # type: ignore[arg-type]
        principal=_warden(),
        message="What is the hostel fee policy?",
    )
    assert policy_turn.text == "Hostel fees are billed monthly."

    # If an LLM ever echoes an internal tool name in text, it is sanitized out.
    class _LeakingProvider:
        async def generate_with_tools(self, **_kwargs: object) -> ToolTurnResult:
            return ToolTurnResult(
                text="The tool get_fee_balance is not available.",
                tool_calls=[],
                model="test",
                usage=TokenUsage(10, 8),
                raw_content={},
            )

    sanitized_turn = await AssistantService(provider=_LeakingProvider()).respond(  # type: ignore[arg-type]
        session=None,  # type: ignore[arg-type]
        principal=_warden(),
        message="Check something else",
    )
    assert "get_fee_balance" not in sanitized_turn.text
