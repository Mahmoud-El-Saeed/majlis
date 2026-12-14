"""Ticket 04 Slice 4C: persistent server-side conversation history.

Fakes sit at the same seams as test_chat (Knowledge core generator +
chat cache). History is Majlis-owned Postgres state: create-on-first-ask,
owner-only reads/deletes, context never evidence.
"""

import uuid

from sqlalchemy import func, select, update

from app.core.llm.providers import ProviderOp, ProviderResult
from app.models.enrollment import Enrollment, EnrollmentStatus
from app.models.knowledge import ChatMessage, RagGateStatus
from app.models.llm_key import LlmApiKey, LlmCallOutcome
from app.models.user import Role, User
from app.services.knowledge import _AnswerOut
from tests.fakes import FakeProviderClient
from tests.helpers import create_user_in_db, enroll_approved, login, open_db_session
from tests.test_chat import (
    QUESTION,
    _ask,
    _pass_gate_for,
    _ready_course,
    _set_gate,
    _status,
    _student,
)
from tests.test_knowledge_answer import _install_clients


async def _sessions(client, course_id, headers):
    r = await client.get(
        f"/api/v1/courses/{course_id}/knowledge/chat-sessions", headers=headers
    )
    assert r.status_code == 200, r.text
    return r.json()


async def _session_detail(client, course_id, session_id, headers):
    return await client.get(
        f"/api/v1/courses/{course_id}/knowledge/chat-sessions/{session_id}",
        headers=headers,
    )


async def test_first_ask_creates_session_and_pair(client) -> None:
    _teacher_h, course_id, lesson_id, _e, _g = await _ready_course(client)
    student_h = await _student(client, _teacher_h, course_id, "hist-first@example.com")

    r = await _ask(client, course_id, student_h)
    assert r.status_code == 200, r.text
    body = r.json()
    session_id = body["session_id"]
    uuid.UUID(session_id)  # server-minted id

    sessions = await _sessions(client, course_id, student_h)
    assert len(sessions) == 1
    assert sessions[0]["id"] == session_id
    assert sessions[0]["title"] == QUESTION

    detail = await _session_detail(client, course_id, session_id, student_h)
    assert detail.status_code == 200, detail.text
    messages = detail.json()["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert messages[0]["text"] == QUESTION
    assert messages[0]["refused"] is False
    assert messages[0]["citations"] == []
    assert messages[1]["text"] == "التوحيد هو إفراد الله بالعبادة."
    assert messages[1]["refused"] is False
    assert messages[1]["citations"][0]["lesson_id"] == lesson_id
    # Citations only, never source text, in the stored history.
    assert "RAW" not in detail.text


def _capturing_generator(prompts: list[str]) -> FakeProviderClient:
    def handler(op: ProviderOp, _key: str) -> ProviderResult:
        assert op.schema is _AnswerOut
        prompts.append(op.text)
        return ProviderResult(
            structured=_AnswerOut(
                refused=False,
                answer="التوحيد هو إفراد الله بالعبادة.",
                source_refs=["S1"],
            )
        )

    return FakeProviderClient(handler=handler)


async def test_followup_prompt_carries_prior_turns(client) -> None:
    _teacher_h, course_id, _lesson_id, embedder, _g = await _ready_course(client)
    student_h = await _student(client, _teacher_h, course_id, "hist-ctx@example.com")
    prompts: list[str] = []
    _install_clients(client, embedder, _capturing_generator(prompts))

    first = await _ask(client, course_id, student_h, QUESTION)
    assert first.status_code == 200, first.text
    session_id = first.json()["session_id"]
    # No history yet: the first prompt carries no prior answer.
    assert "التوحيد هو إفراد الله بالعبادة." not in prompts[-1].split("السؤال:")[0]

    followup = await _ask(
        client, course_id, student_h, "وما أنواع التوحيد؟", session_id=session_id
    )
    assert followup.status_code == 200, followup.text
    assert followup.json()["session_id"] == session_id
    prompt = prompts[-1]
    assert QUESTION in prompt  # prior user turn reached the prompt
    assert "التوحيد هو إفراد الله بالعبادة." in prompt  # prior assistant turn too


async def test_history_window_is_bounded(client, monkeypatch) -> None:
    monkeypatch.setenv("CHAT_HISTORY_TURNS", "2")
    _teacher_h, course_id, _lesson_id, embedder, _g = await _ready_course(client)
    student_h = await _student(client, _teacher_h, course_id, "hist-win@example.com")
    prompts: list[str] = []
    _install_clients(client, embedder, _capturing_generator(prompts))

    first = await _ask(client, course_id, student_h, "ما التوحيد؟")
    session_id = first.json()["session_id"]
    assert (
        await _ask(
            client, course_id, student_h, "ما أنواع التوحيد؟", session_id=session_id
        )
    ).status_code == 200
    third = await _ask(
        client, course_id, student_h, "وما ثمرته؟", session_id=session_id
    )
    assert third.status_code == 200, third.text

    history_section = prompts[-1].split("السؤال:")[0]
    assert "ما أنواع التوحيد؟" in history_section  # last turn inside the window
    assert "ما التوحيد؟" not in history_section  # first turn fell out of it


async def test_same_question_with_history_misses_standalone_cache(client) -> None:
    _teacher_h, course_id, _lesson_id, embedder, generator = await _ready_course(client)
    student_h = await _student(client, _teacher_h, course_id, "hist-cache@example.com")

    # Standalone ask primes the standalone cache entry.
    assert (await _ask(client, course_id, student_h, QUESTION)).status_code == 200
    # A separate conversation with its own first turn.
    seeded = await _ask(client, course_id, student_h, "سؤال تمهيدي؟")
    assert seeded.status_code == 200, seeded.text
    session_id = seeded.json()["session_id"]

    ops_before = (len(embedder.ops), len(generator.ops))
    used_before = (await _status(client, course_id, student_h))["used_today"]
    r = await _ask(client, course_id, student_h, QUESTION, session_id=session_id)
    assert r.status_code == 200, r.text
    # History changes the cache key: a miss costs provider ops + quota.
    assert (len(embedder.ops), len(generator.ops)) != ops_before
    assert (await _status(client, course_id, student_h))["used_today"] == used_before + 1


async def test_invalid_or_foreign_session_404s_without_quota(client) -> None:
    teacher_h, course_id, _lesson_id, _e, _g = await _ready_course(client)
    student_h = await _student(client, teacher_h, course_id, "hist-inv@example.com")
    first = await _ask(client, course_id, student_h)
    session_id = first.json()["session_id"]
    assert (await _status(client, course_id, student_h))["used_today"] == 1

    # Unknown and malformed ids.
    for bogus in (str(uuid.uuid4()), "not-a-uuid"):
        r = await _ask(client, course_id, student_h, "سؤال؟", session_id=bogus)
        assert r.status_code == 404, r.text

    # Another approved student presenting someone else's session id.
    other_h = await _student(client, teacher_h, course_id, "hist-other@example.com")
    r = await _ask(client, course_id, other_h, "سؤال؟", session_id=session_id)
    assert r.status_code == 404, r.text
    assert (await _status(client, course_id, other_h))["used_today"] == 0

    # The same student's session id presented against a different course.
    r = await client.post(
        "/api/v1/courses", json={"title": "سلسلة أجنبية"}, headers=teacher_h
    )
    assert r.status_code == 201, r.text
    course2 = r.json()["id"]
    await _pass_gate_for(client, course2, "hist-gate-admin2@example.com")
    await enroll_approved(client, teacher_h, course2, student_h)
    r = await _ask(client, course2, student_h, "سؤال؟", session_id=session_id)
    assert r.status_code == 404, r.text

    # None of the rejected asks counted quota or touched the session.
    assert (await _status(client, course_id, student_h))["used_today"] == 1
    detail = await _session_detail(client, course_id, session_id, student_h)
    assert len(detail.json()["messages"]) == 2


async def test_busy_turn_persists_nothing_and_refunds(client) -> None:
    _teacher_h, course_id, _lesson_id, embedder, generator = await _ready_course(client)
    student_h = await _student(client, _teacher_h, course_id, "hist-busy@example.com")
    first = await _ask(client, course_id, student_h)
    session_id = first.json()["session_id"]

    failing = FakeProviderClient(default=LlmCallOutcome.rate_limited)
    _install_clients(client, embedder, failing)
    r = await _ask(
        client, course_id, student_h, "وما أنواعه؟", session_id=session_id
    )
    assert r.status_code == 503, r.text
    assert (await _status(client, course_id, student_h))["used_today"] == 1
    detail = await _session_detail(client, course_id, session_id, student_h)
    assert len(detail.json()["messages"]) == 2  # the busy turn stored nothing

    # Clear the groq key's cooldown (the vault's own doing), then retry.
    async with open_db_session() as db:
        await db.execute(update(LlmApiKey).values(cooldown_until=None))
        await db.commit()
    _install_clients(client, embedder, generator)
    r = await _ask(
        client, course_id, student_h, "وما أنواعه؟", session_id=session_id
    )
    assert r.status_code == 200, r.text
    detail = await _session_detail(client, course_id, session_id, student_h)
    assert len(detail.json()["messages"]) == 4


async def test_gate_closed_turn_persists_nothing(client) -> None:
    _teacher_h, course_id, _lesson_id, _e, _g = await _ready_course(client)
    student_h = await _student(client, _teacher_h, course_id, "hist-gate@example.com")
    first = await _ask(client, course_id, student_h)
    session_id = first.json()["session_id"]

    await _set_gate(client, course_id, status=RagGateStatus.failed)
    r = await _ask(
        client, course_id, student_h, "وما أنواعه؟", session_id=session_id
    )
    assert r.status_code == 409, r.text
    await _set_gate(client, course_id, status=RagGateStatus.passed)

    assert (await _status(client, course_id, student_h))["used_today"] == 1
    detail = await _session_detail(client, course_id, session_id, student_h)
    assert len(detail.json()["messages"]) == 2


async def _login_h(client, email: str):
    tokens = await login(client, email, "password123")
    return {"Authorization": f"Bearer {tokens['access_token']}"}


async def test_session_ownership_isolation_and_delete(client) -> None:
    teacher_h, course_id, _lesson_id, _e, _g = await _ready_course(client)
    owner_h = await _student(client, teacher_h, course_id, "hist-owner@example.com")
    first = await _ask(client, course_id, owner_h)
    session_id = first.json()["session_id"]

    # Another approved student: detail/delete read as missing (404),
    # and their own list does not contain the session.
    other_h = await _student(client, teacher_h, course_id, "hist-peer@example.com")
    assert (
        await _session_detail(client, course_id, session_id, other_h)
    ).status_code == 404
    r = await client.delete(
        f"/api/v1/courses/{course_id}/knowledge/chat-sessions/{session_id}",
        headers=other_h,
    )
    assert r.status_code == 404
    assert await _sessions(client, course_id, other_h) == []

    # An admin who is not the owner likewise gets 404, never the content.
    await create_user_in_db("hist-admin@example.com", "password123", role=Role.admin)
    admin_h = await _login_h(client, "hist-admin@example.com")
    assert (
        await _session_detail(client, course_id, session_id, admin_h)
    ).status_code == 404
    r = await client.delete(
        f"/api/v1/courses/{course_id}/knowledge/chat-sessions/{session_id}",
        headers=admin_h,
    )
    assert r.status_code == 404

    # A non-member never reaches ownership checks: 403 throughout.
    await create_user_in_db("hist-outsider@example.com", "password123")
    outsider_h = await _login_h(client, "hist-outsider@example.com")
    r = await client.get(
        f"/api/v1/courses/{course_id}/knowledge/chat-sessions", headers=outsider_h
    )
    assert r.status_code == 403
    assert (
        await _session_detail(client, course_id, session_id, outsider_h)
    ).status_code == 403

    # The owner's session survived every foreign attempt; deleting it
    # cascades to its messages and empties the owner's list.
    assert (
        await _session_detail(client, course_id, session_id, owner_h)
    ).status_code == 200
    r = await client.delete(
        f"/api/v1/courses/{course_id}/knowledge/chat-sessions/{session_id}",
        headers=owner_h,
    )
    assert r.status_code == 204, r.text
    assert (
        await _session_detail(client, course_id, session_id, owner_h)
    ).status_code == 404
    assert await _sessions(client, course_id, owner_h) == []
    async with open_db_session() as db:
        remaining = (
            await db.execute(
                select(func.count())
                .select_from(ChatMessage)
                .where(ChatMessage.session_id == uuid.UUID(session_id))
            )
        ).scalar_one()
        assert remaining == 0


async def test_enrollment_revocation_hides_sessions(client) -> None:
    teacher_h, course_id, _lesson_id, _e, _g = await _ready_course(client)
    student_h = await _student(client, teacher_h, course_id, "hist-revoked@example.com")
    first = await _ask(client, course_id, student_h)
    session_id = first.json()["session_id"]
    assert len(await _sessions(client, course_id, student_h)) == 1

    async with open_db_session() as db:
        user_id = (
            await db.execute(
                select(User.id).where(User.email == "hist-revoked@example.com")
            )
        ).scalar_one()
        await db.execute(
            update(Enrollment)
            .where(Enrollment.user_id == user_id)
            .values(status=EnrollmentStatus.blocked)
        )
        await db.commit()

    # can_view is rechecked on every read: membership gone → 403.
    r = await client.get(
        f"/api/v1/courses/{course_id}/knowledge/chat-sessions", headers=student_h
    )
    assert r.status_code == 403
    assert (
        await _session_detail(client, course_id, session_id, student_h)
    ).status_code == 403


async def test_gate_flip_mid_ask_refunds_reservation(client, monkeypatch) -> None:
    """Review finding: gate flips between the surface check and the
    Knowledge core check must not burn quota. The wrapper commits after
    reserve (as any mid-request commit would), so only the refund path
    can undo the reservation — rollback alone cannot."""
    from app.services import chat as chat_service

    _teacher_h, course_id, _lesson_id, _e, _g = await _ready_course(client)
    student_h = await _student(client, _teacher_h, course_id, "hist-race@example.com")

    real_reserve = chat_service.chat_repository.reserve

    async def reserve_then_close_gate(db, **kwargs):
        reserved = await real_reserve(db, **kwargs)
        await db.commit()
        await _set_gate(client, course_id, status=RagGateStatus.failed)
        return reserved

    monkeypatch.setattr(chat_service.chat_repository, "reserve", reserve_then_close_gate)
    r = await _ask(client, course_id, student_h)
    assert r.status_code == 409, r.text
    assert (await _status(client, course_id, student_h))["used_today"] == 0
    assert await _sessions(client, course_id, student_h) == []


async def test_sessions_list_limit_and_config_cap(client, monkeypatch) -> None:
    _teacher_h, course_id, _lesson_id, _e, _g = await _ready_course(client)
    student_h = await _student(client, _teacher_h, course_id, "hist-page@example.com")
    assert (await _ask(client, course_id, student_h, "سؤال أول؟")).status_code == 200
    assert (await _ask(client, course_id, student_h, "سؤال ثانٍ مختلف؟")).status_code == 200
    assert len(await _sessions(client, course_id, student_h)) == 2

    r = await client.get(
        f"/api/v1/courses/{course_id}/knowledge/chat-sessions?limit=1",
        headers=student_h,
    )
    assert r.status_code == 200, r.text
    assert len(r.json()) == 1

    # The configured cap clamps any client-supplied limit.
    monkeypatch.setenv("CHAT_SESSIONS_LIST_MAX", "1")
    r = await client.get(
        f"/api/v1/courses/{course_id}/knowledge/chat-sessions?limit=50",
        headers=student_h,
    )
    assert r.status_code == 200, r.text
    assert len(r.json()) == 1


async def test_refused_turn_persists_as_refused_assistant(client) -> None:
    _teacher_h, course_id, _lesson_id, _e, _g = await _ready_course(client)
    student_h = await _student(client, _teacher_h, course_id, "hist-ref@example.com")

    r = await _ask(client, course_id, student_h, "سؤال خارجي عن الطب؟")
    assert r.status_code == 200, r.text
    assert r.json()["refused"] is True
    session_id = r.json()["session_id"]

    detail = await _session_detail(client, course_id, session_id, student_h)
    messages = detail.json()["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert messages[1]["refused"] is True
    assert messages[1]["text"] == ""
    assert messages[1]["citations"] == []
    sessions = await _sessions(client, course_id, student_h)
    assert sessions[0]["title"] == "سؤال خارجي عن الطب؟"
