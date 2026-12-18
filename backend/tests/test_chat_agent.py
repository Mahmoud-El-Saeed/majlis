"""Ticket 07: bounded agentic retrieval graph (LangGraph StateGraph).

Fakes sit at the same seams as ticket 04: keyword embedder + structured
provider fake behave as both the grader (``ChatGradeOut``) and the
generator (``_AnswerOut``). ``FakeProviderClient.ops`` counts every
logical provider call, so budgets are asserted as call counts — never
wall-clock latency.
"""

import asyncio
import uuid
from collections.abc import Callable
from typing import Any

import pytest
from langgraph.graph import StateGraph
from sqlalchemy import select

from app.core.config import get_settings
from app.core.llm.providers import ProviderFailure, ProviderOp, ProviderResult
from app.core.vector_store import VectorPoint
from app.models.knowledge import BookPassage, ExplanationLink, RagGateStatus
from app.models.llm_key import LlmCallOutcome, LlmPurpose, LlmUsageLog
from app.services.chat_agent import (
    ChatGradeOut,
    _EvidenceRegistry,
    _expansion_radius,
    _live_lesson_titles,
    answer_with_agent,
    get_linked_explanation,
)
from app.services.knowledge import (
    PROMPT_VERSION,
    _AnswerOut,
    agent_pipeline_version,
    answer_course_question,
    pipeline_version_for,
    serving_pipeline_version,
)
from tests.fakes import FakeProviderClient
from tests.helpers import open_db_session
from tests.test_chat import (
    QUESTION,
    _ask,
    _ready_course,
    _set_gate,
    _status,
    _student,
)
from tests.test_knowledge_answer import _install_clients


def _agent_chat(
    grades: list[ChatGradeOut] | Callable[[int, ProviderOp], ChatGradeOut],
    *,
    answer_text: str = "التوحيد هو إفراد الله بالعبادة.",
    source_refs: list[str] | None = None,
    cite_marker: str | None = None,
    prompts: dict[str, list[str]] | None = None,
) -> FakeProviderClient:
    """Structured fake for both the grade (fast) and answer (strong) calls."""

    if isinstance(grades, list):
        sequence = list(grades)

        def grade_for(index: int, _op: ProviderOp) -> ChatGradeOut:
            assert index < len(sequence), f"unexpected grade call #{index + 1}"
            return sequence[index]
    else:
        grade_for = grades

    counter = {"n": 0}

    def handler(op: ProviderOp, _key: str) -> ProviderResult:
        if op.schema is ChatGradeOut:
            index = counter["n"]
            counter["n"] += 1
            if prompts is not None:
                prompts.setdefault("grade", []).append(op.text)
            return ProviderResult(structured=grade_for(index, op))
        if op.schema is _AnswerOut:
            if prompts is not None:
                prompts.setdefault("generate", []).append(op.text)
            refs = source_refs or ["S1"]
            if cite_marker is not None:
                for block in op.text.split("\n\n"):
                    if block.startswith("[") and cite_marker in block:
                        refs = [block[1 : block.index("]")]]
                        break
            return ProviderResult(
                structured=_AnswerOut(
                    refused=False, answer=answer_text, source_refs=refs
                )
            )
        raise AssertionError(f"unexpected op schema {op.schema!r}")

    return FakeProviderClient(handler=handler)


async def _run_agent(
    client,
    course_id: str,
    question: str,
    embedder: FakeProviderClient,
    chat: FakeProviderClient,
    *,
    history=None,
):
    vectors = client._transport.app.state.test_vector_store  # type: ignore[union-attr]
    async with open_db_session() as db:
        return await answer_with_agent(
            db,
            course_id=course_id,
            question=question,
            clients={"gemini": embedder, "groq": chat},
            vectors=vectors,
            enforce_gate=False,
            history=history,
        )


async def _usage_rows() -> list[LlmUsageLog]:
    async with open_db_session() as db:
        return list((await db.execute(select(LlmUsageLog))).scalars().all())


def test_chat_grade_out_contract() -> None:
    grade = ChatGradeOut(sufficient=True)
    assert grade.sufficient is True
    assert grade.needs_neighbors is False
    assert grade.neighbor_refs == []
    assert grade.rewritten_query is None
    assert grade.missing_aspect == ""


def test_pipeline_versions_agent_vs_oneshot(monkeypatch) -> None:
    settings = get_settings()
    radius = settings.CHAT_EXPAND_RADIUS
    oneshot = pipeline_version_for("oneshot", radius, PROMPT_VERSION)
    agent = pipeline_version_for("agent", radius, PROMPT_VERSION)
    assert agent == agent_pipeline_version()
    assert agent.startswith("agent-r")
    assert agent != oneshot

    monkeypatch.setenv("CHAT_AGENT_MODE", "shadow")
    assert serving_pipeline_version() == oneshot
    assert agent_pipeline_version() == agent
    monkeypatch.setenv("CHAT_AGENT_MODE", "off")
    assert serving_pipeline_version() == oneshot
    monkeypatch.setenv("CHAT_AGENT_MODE", "on")
    assert serving_pipeline_version() == agent


async def test_agent_grade_sufficient_first_round_three_calls(client) -> None:
    _teacher_h, course_id, lesson_id, embedder, _g = await _ready_course(client)
    chat = _agent_chat([ChatGradeOut(sufficient=True)])
    result = await _run_agent(client, course_id, QUESTION, embedder, chat)

    assert result.refused is False
    assert result.answer == "التوحيد هو إفراد الله بالعبادة."
    assert result.citations and result.citations[0]["lesson_id"] == lesson_id
    assert len(embedder.ops) == 1
    assert len(chat.ops) == 2
    assert len(embedder.ops) + len(chat.ops) == 3

    grade_op, generate_op = chat.ops
    assert grade_op.schema is ChatGradeOut
    assert grade_op.model == "test-groq-fast"
    assert grade_op.max_tokens == get_settings().CHAT_AGENT_GRADE_MAX_TOKENS
    assert grade_op.timeout_sec == get_settings().CHAT_AGENT_GRADE_HTTP_TIMEOUT_SEC
    assert grade_op.temperature == 0.0
    assert generate_op.schema is _AnswerOut
    assert generate_op.model == "test-groq-strong"
    assert generate_op.timeout_sec == get_settings().CHAT_AGENT_GENERATE_HTTP_TIMEOUT_SEC
    assert "تجاهل" in grade_op.text  # evidence-as-data guard
    assert "تجاهل" in generate_op.text

    rows = await _usage_rows()
    by_purpose = {row.purpose: row for row in rows}
    assert by_purpose[LlmPurpose.chat_grade].model == "test-groq-fast"
    assert by_purpose[LlmPurpose.chat_grade].purpose == LlmPurpose.chat_grade
    assert by_purpose[LlmPurpose.generation].model == "test-groq-strong"
    assert by_purpose[LlmPurpose.embedding].model == "test-gemini-embedding"
    assert all(row.outcome == LlmCallOutcome.success for row in rows)


async def test_explicit_eval_agent_mode_runs_agent_under_shadow(
    client, monkeypatch
) -> None:
    monkeypatch.setenv("CHAT_AGENT_MODE", "shadow")
    _teacher_h, course_id, _lesson_id, embedder, generator = await _ready_course(client)
    chat = _agent_chat([ChatGradeOut(sufficient=True)])
    vectors = client._transport.app.state.test_vector_store  # type: ignore[union-attr]
    async with open_db_session() as db:
        result = await answer_course_question(
            db,
            course_id=course_id,
            question=QUESTION,
            clients={"gemini": embedder, "groq": chat},
            vectors=vectors,
            enforce_gate=False,
            mode="agent",
        )
    assert result.refused is False
    assert [op.schema for op in chat.ops] == [ChatGradeOut, _AnswerOut]

    # Serving under shadow stays one-shot: no grade call.
    async with open_db_session() as db:
        result = await answer_course_question(
            db,
            course_id=course_id,
            question=QUESTION,
            clients={"gemini": embedder, "groq": generator},
            vectors=vectors,
            enforce_gate=False,
        )
    assert result.refused is False
    assert [op.schema for op in generator.ops] == [_AnswerOut]


async def test_agent_phrasing_miss_rewrites_then_grounds_at_budget(client) -> None:
    _teacher_h, course_id, _lesson_id, embedder, _g = await _ready_course(client)
    rewritten = "ما معنى التوحيد في الشرح؟"
    prompts: dict[str, list[str]] = {}
    chat = _agent_chat(
        [
            ChatGradeOut(
                sufficient=False,
                rewritten_query=rewritten,
                missing_aspect="الصياغة بعيدة عن ألفاظ الدرس",
            ),
            ChatGradeOut(sufficient=True),
        ],
        prompts=prompts,
    )
    result = await _run_agent(client, course_id, QUESTION, embedder, chat)

    assert result.refused is False
    assert len(embedder.ops) == 2
    assert len(chat.ops) == 3
    assert len(embedder.ops) + len(chat.ops) == 5
    assert len(embedder.ops) + len(chat.ops) == get_settings().CHAT_AGENT_MAX_PROVIDER_CALLS
    assert embedder.ops[0].text == QUESTION
    assert embedder.ops[1].text == rewritten
    assert [op.schema for op in chat.ops] == [ChatGradeOut, ChatGradeOut, _AnswerOut]
    # The grade prompt carries both the original question and the current query.
    assert QUESTION in prompts["grade"][1]
    assert rewritten in prompts["grade"][1]


async def test_agent_continuation_expands_without_second_embed(
    client, monkeypatch
) -> None:
    monkeypatch.setenv("RAG_TOP_K", "1")
    monkeypatch.setenv("RAG_MIN_SCORE", "0")
    monkeypatch.setenv("CHAT_EXPAND_RADIUS", "0")
    _teacher_h, course_id, lesson_id, _e, _g = await _ready_course(client)
    vectors = client._transport.app.state.test_vector_store  # type: ignore[union-attr]
    dim = 768
    axis = tuple([0.999, (1 - 0.999**2) ** 0.5] + [0.0] * (dim - 2))

    def point(name: str, chunk_index: int, text: str) -> VectorPoint:
        return VectorPoint(
            id=str(uuid.uuid5(uuid.NAMESPACE_DNS, name)),
            vector=axis,
            payload={
                "course_id": course_id,
                "lesson_id": lesson_id,
                "pages_from": 90,
                "pages_to": 91,
                "source_type": "voice",
                "passage_id": None,
                "caption_segment_ids": [],
                "start_ms": chunk_index * 1000,
                "chunk_index": chunk_index,
                "source_position": chunk_index,
                "window_index": 0,
                "text": text,
            },
        )

    await vectors.upsert(
        uuid.UUID(course_id),
        [
            point("t07-anchor", 40, "مقدمة الشرح"),
            point("t07-continuation", 41, "عبارة التتمة المطلوبة"),
            point("t07-tail", 42, "خاتمة الشرح"),
        ],
    )

    def embed_handler(op: ProviderOp, _key: str) -> ProviderResult:
        return ProviderResult(embedding=axis)

    embedder = FakeProviderClient(handler=embed_handler)
    chat = _agent_chat(
        [
            ChatGradeOut(
                sufficient=False, needs_neighbors=True, neighbor_refs=["S1"]
            ),
            ChatGradeOut(sufficient=True),
        ],
        cite_marker="عبارة التتمة المطلوبة",
        answer_text="التتمة في الشاهد المجاور.",
    )
    result = await _run_agent(client, course_id, QUESTION, embedder, chat)

    assert result.refused is False
    assert result.citations
    assert result.citations[0]["chunk_index"] == 41
    # Expansion is Qdrant/Postgres only: one embed for the whole turn.
    assert len(embedder.ops) == 1
    assert len(chat.ops) == 3  # grade, re-grade, generate


async def test_agent_budget_ceiling_on_mixed_path(client, monkeypatch) -> None:
    monkeypatch.setenv("CHAT_AGENT_MAX_SEARCHES", "10")
    monkeypatch.setenv("CHAT_AGENT_MAX_EXPANSIONS", "10")
    monkeypatch.setenv("CHAT_AGENT_MAX_PROVIDER_CALLS", "5")
    _teacher_h, course_id, _lesson_id, embedder, _g = await _ready_course(client)

    def alternating(index: int, _op: ProviderOp) -> ChatGradeOut:
        if index % 2 == 0:
            return ChatGradeOut(
                sufficient=False, needs_neighbors=True, neighbor_refs=["S1"]
            )
        return ChatGradeOut(
            sufficient=False,
            rewritten_query=f"صياغة بديلة رقم {index}",
            missing_aspect="ما زال ناقصًا",
        )

    chat = _agent_chat(alternating)
    result = await _run_agent(client, course_id, QUESTION, embedder, chat)
    assert result.refused is True
    assert result.answer is None
    assert result.citations == []
    total = len(embedder.ops) + len(chat.ops)
    assert total <= get_settings().CHAT_AGENT_MAX_PROVIDER_CALLS
    # Expansion charged the budget before the re-grade, and the second search
    # spent the last slot so generation was refused without a provider call.
    assert total == 4


async def test_agent_budget_exhaustion_blocks_generation(client, monkeypatch) -> None:
    monkeypatch.setenv("CHAT_AGENT_MAX_PROVIDER_CALLS", "2")
    _teacher_h, course_id, _lesson_id, embedder, _g = await _ready_course(client)
    chat = _agent_chat([ChatGradeOut(sufficient=True)])
    result = await _run_agent(client, course_id, QUESTION, embedder, chat)

    assert result.refused is True
    assert result.answer is None
    assert result.citations == []
    assert len(embedder.ops) == 1
    assert [op.schema for op in chat.ops] == [ChatGradeOut]


async def test_agent_invented_neighbor_ref_is_dropped(client) -> None:
    _teacher_h, course_id, _lesson_id, embedder, _g = await _ready_course(client)
    # First verdict references only invented refs: dropped, expansion adds
    # nothing, re-grade then succeeds cleanly.
    chat = _agent_chat(
        [
            ChatGradeOut(
                sufficient=False,
                needs_neighbors=True,
                neighbor_refs=["S999", " ", "not-a-ref"],
            ),
            ChatGradeOut(sufficient=True),
        ]
    )
    result = await _run_agent(client, course_id, QUESTION, embedder, chat)
    assert result.refused is False
    assert result.citations
    assert len(embedder.ops) == 1

    # Invented refs then an exhausted path still refuses cleanly.
    chat_refuse = _agent_chat(
        [
            ChatGradeOut(
                sufficient=False,
                needs_neighbors=True,
                neighbor_refs=["S404"],
            ),
            ChatGradeOut(sufficient=False, missing_aspect="لا يوجد"),
        ]
    )
    refused = await _run_agent(client, course_id, QUESTION, embedder, chat_refuse)
    assert refused.refused is True
    assert refused.answer is None
    assert refused.citations == []


async def test_agent_expansion_cap_refuses_instead_of_looping(client, monkeypatch) -> None:
    monkeypatch.setenv("CHAT_AGENT_MAX_EXPANSIONS", "1")
    monkeypatch.setenv("CHAT_AGENT_MAX_SEARCHES", "1")
    _teacher_h, course_id, _lesson_id, embedder, _g = await _ready_course(client)
    chat = _agent_chat(
        lambda _i, _op: ChatGradeOut(
            sufficient=False, needs_neighbors=True, neighbor_refs=["S1"]
        )
    )
    result = await _run_agent(client, course_id, QUESTION, embedder, chat)
    assert result.refused is True
    assert len(embedder.ops) == 1
    assert sum(1 for op in chat.ops if op.schema is ChatGradeOut) == 2


def test_expansion_radius_is_clamped_to_agent_max(monkeypatch) -> None:
    monkeypatch.setenv("CHAT_EXPAND_RADIUS", "9")
    monkeypatch.setenv("CHAT_AGENT_MAX_RADIUS", "2")
    assert _expansion_radius() == 2
    monkeypatch.setenv("CHAT_EXPAND_RADIUS", "1")
    assert _expansion_radius() == 1
    # Deterministic radius 0 still permits one explicit escape-hatch step.
    monkeypatch.setenv("CHAT_EXPAND_RADIUS", "0")
    assert _expansion_radius() == 1
    monkeypatch.setenv("CHAT_AGENT_MAX_RADIUS", "0")
    assert _expansion_radius() == 0


async def test_agent_explicit_radius_reaches_retrieval(client, monkeypatch) -> None:
    import app.services.chat_agent as chat_agent_module

    _teacher_h, course_id, _lesson_id, embedder, _g = await _ready_course(client)
    captured: dict[str, Any] = {}
    real_retrieve = chat_agent_module.retrieve_evidence

    async def spy_retrieve(*args, **kwargs):
        captured["radius"] = kwargs.get("expand_radius")
        return await real_retrieve(*args, **kwargs)

    monkeypatch.setattr(chat_agent_module, "retrieve_evidence", spy_retrieve)
    vectors = client._transport.app.state.test_vector_store  # type: ignore[union-attr]
    chat = _agent_chat([ChatGradeOut(sufficient=True)])
    async with open_db_session() as db:
        result = await answer_course_question(
            db,
            course_id=course_id,
            question=QUESTION,
            clients={"gemini": embedder, "groq": chat},
            vectors=vectors,
            enforce_gate=False,
            expand_radius=0,
            mode="agent",
        )
    assert result.refused is False
    assert captured["radius"] == 0


async def test_live_lesson_titles_are_scoped_to_the_course(client) -> None:
    teacher_h, course1, lesson1, _e, _g = await _ready_course(client)
    r = await client.post(
        "/api/v1/courses", json={"title": "سلسلة ثانية"}, headers=teacher_h
    )
    assert r.status_code == 201, r.text
    course2 = r.json()["id"]
    r = await client.post(
        f"/api/v1/courses/{course2}/lessons",
        json={"title": "درس ثانٍ"},
        headers=teacher_h,
    )
    assert r.status_code == 201, r.text
    lesson2 = r.json()["id"]
    async with open_db_session() as db:
        assert (
            await _live_lesson_titles(
                db, uuid.UUID(course1), {uuid.UUID(lesson2)}
            )
            == {}
        )
        titles = await _live_lesson_titles(
            db, uuid.UUID(course1), {uuid.UUID(lesson1)}
        )
        assert titles[uuid.UUID(lesson1)] == "درس التوحيد"


async def test_agent_graph_config_sets_explicit_recursion_limit(
    client, monkeypatch
) -> None:
    from langgraph.graph.state import CompiledStateGraph

    monkeypatch.setenv("CHAT_AGENT_RECURSION_LIMIT", "9")
    _teacher_h, course_id, _lesson_id, embedder, _g = await _ready_course(client)
    captured: dict[str, Any] = {}
    real_invoke = CompiledStateGraph.ainvoke

    async def spy_invoke(self, input, config=None, **kwargs):
        captured["config"] = config
        return await real_invoke(self, input, config=config, **kwargs)

    monkeypatch.setattr(CompiledStateGraph, "ainvoke", spy_invoke)
    chat = _agent_chat([ChatGradeOut(sufficient=True)])
    result = await _run_agent(client, course_id, QUESTION, embedder, chat)
    assert result.refused is False
    assert captured["config"] == {"recursion_limit": 9}


async def test_agent_busy_mid_loop_returns_503_and_refunds(client, monkeypatch) -> None:
    monkeypatch.setenv("CHAT_AGENT_MODE", "on")
    teacher_h, course_id, _lesson_id, embedder, _g = await _ready_course(client)
    student_h = await _student(client, teacher_h, course_id, "s-agent-busy@example.com")
    assert (await _status(client, course_id, student_h))["chat_enabled"] is True

    grade_calls = {"n": 0}

    def busy_handler(op: ProviderOp, _key: str) -> ProviderResult:
        if op.schema is ChatGradeOut:
            # First grade succeeds, second grade (mid-loop after rewrite) is busy.
            grade_calls["n"] += 1
            if grade_calls["n"] == 1:
                return ProviderResult(
                    structured=ChatGradeOut(
                        sufficient=False, rewritten_query="صياغة ثانية؟"
                    )
                )
            raise ProviderFailure(LlmCallOutcome.rate_limited, "busy mid-loop")
        return ProviderResult(
            structured=_AnswerOut(refused=False, answer="جواب", source_refs=["S1"])
        )

    _install_clients(client, embedder, FakeProviderClient(handler=busy_handler))
    r = await _ask(client, course_id, student_h)
    assert r.status_code == 503, r.text
    status = await _status(client, course_id, student_h)
    assert status["used_today"] == 0
    assert status["remaining_today"] == get_settings().CHAT_DAILY_QUOTA_PER_STUDENT


async def test_agent_cache_hit_costs_zero_provider_ops(client, monkeypatch) -> None:
    monkeypatch.setenv("CHAT_AGENT_MODE", "on")
    teacher_h, course_id, _lesson_id, embedder, _g = await _ready_course(client)
    student_h = await _student(client, teacher_h, course_id, "s-agent-cache@example.com")
    chat = _agent_chat([ChatGradeOut(sufficient=True)])
    _install_clients(client, embedder, chat)

    first = await _ask(client, course_id, student_h)
    assert first.status_code == 200, first.text
    assert first.json()["refused"] is False
    ops_after_first = (len(embedder.ops), len(chat.ops))
    assert ops_after_first == (1, 2)
    assert (await _status(client, course_id, student_h))["used_today"] == 1

    second = await _ask(client, course_id, student_h)
    assert second.status_code == 200, second.text
    assert (len(embedder.ops), len(chat.ops)) == ops_after_first
    assert (await _status(client, course_id, student_h))["used_today"] == 1


async def test_agent_history_reaches_grade_and_generate_prompts(
    client, monkeypatch
) -> None:
    monkeypatch.setenv("CHAT_AGENT_MODE", "on")
    teacher_h, course_id, _lesson_id, embedder, _g = await _ready_course(client)
    student_h = await _student(client, teacher_h, course_id, "s-agent-hist@example.com")
    prompts: dict[str, list[str]] = {}
    chat = _agent_chat(
        lambda _i, _op: ChatGradeOut(sufficient=True), prompts=prompts
    )
    _install_clients(client, embedder, chat)

    first = await _ask(client, course_id, student_h, QUESTION)
    assert first.status_code == 200, first.text
    session_id = first.json()["session_id"]
    followup = await _ask(
        client, course_id, student_h, "وما أنواع التوحيد؟", session_id=session_id
    )
    assert followup.status_code == 200, followup.text

    assert QUESTION in prompts["grade"][-1]
    assert "التوحيد هو إفراد الله بالعبادة." in prompts["grade"][-1]
    assert QUESTION in prompts["generate"][-1]
    assert "التوحيد هو إفراد الله بالعبادة." in prompts["generate"][-1]


async def test_agent_gate_requires_agent_version_when_on(client, monkeypatch) -> None:
    # Gate passed under the one-shot serving version.
    teacher_h, course_id, _lesson_id, embedder, _g = await _ready_course(client)
    student_h = await _student(client, teacher_h, course_id, "s-agent-gate@example.com")
    assert (await _ask(client, course_id, student_h)).status_code == 200

    monkeypatch.setenv("CHAT_AGENT_MODE", "on")
    # Old one-shot pass is stale under the agent version: 409 until re-passed.
    assert (await _status(client, course_id, student_h))["chat_enabled"] is False
    assert (await _ask(client, course_id, student_h, "سؤال ثانٍ؟")).status_code == 409

    await _set_gate(
        client,
        course_id,
        status=RagGateStatus.passed,
        pipeline_version=agent_pipeline_version(),
    )
    assert (await _status(client, course_id, student_h))["chat_enabled"] is True
    chat = _agent_chat([ChatGradeOut(sufficient=True)])
    _install_clients(client, embedder, chat)
    r = await _ask(client, course_id, student_h, "سؤال ثالث؟")
    assert r.status_code == 200, r.text
    assert r.json()["refused"] is False
    assert any(op.schema is ChatGradeOut for op in chat.ops)


async def test_linked_explanation_bridge_and_expansion(client, monkeypatch) -> None:
    monkeypatch.setenv("RAG_TOP_K", "1")
    monkeypatch.setenv("RAG_MIN_SCORE", "0")
    monkeypatch.setenv("CHAT_EXPAND_RADIUS", "0")
    _teacher_h, course_id, lesson_id, _e, _g = await _ready_course(client)
    vectors = client._transport.app.state.test_vector_store  # type: ignore[union-attr]

    async with open_db_session() as db:
        passage = (
            await db.execute(
                select(BookPassage)
                .where(BookPassage.lesson_id == uuid.UUID(lesson_id))
                .order_by(BookPassage.position)
            )
        ).scalars().first()
        assert passage is not None
        link = (
            await db.execute(
                select(ExplanationLink).where(ExplanationLink.passage_id == passage.id)
            )
        ).scalars().first()
        assert link is not None

    async with open_db_session() as db:
        book_entry = await _entry_for_payload(
            db,
            course_id=course_id,
            lesson_id=lesson_id,
            passage=passage,
        )
        linked = await get_linked_explanation(
            db, course_id=course_id, entry=book_entry
        )
    assert len(linked) == 1
    assert linked[0].source_type == "voice"
    assert linked[0].text == "بدأ الشيخ بشرح التوحيد"
    assert linked[0].start_ms == 0
    assert linked[0].chunk_index is None
    assert linked[0].lesson_title == "درس التوحيد"
    assert linked[0].ref == ""
    # Cap is total chars across linked entries.
    async with open_db_session() as db:
        capped = await get_linked_explanation(
            db, course_id=course_id, entry=book_entry, max_chars=4
        )
    assert len(capped) == 1 and len(capped[0].text) <= 4

    # End-to-end bridge during expand_neighbors: seed a book anchor point whose
    # passage links to the caption segment, then cite the linked entry.
    dim = 768
    axis = tuple([0.999, (1 - 0.999**2) ** 0.5] + [0.0] * (dim - 2))
    anchor_point = VectorPoint(
        id=str(uuid.uuid5(uuid.NAMESPACE_DNS, "t07-book-anchor")),
        vector=axis,
        payload={
            "course_id": course_id,
            "lesson_id": lesson_id,
            "pages_from": passage.page_from,
            "pages_to": passage.page_to,
            "source_type": "book",
            "passage_id": str(passage.id),
            "caption_segment_ids": [str(link.caption_segment_id)],
            "start_ms": 0,
            "chunk_index": 50,
            "source_position": passage.position,
            "window_index": 0,
            "text": passage.text,
        },
    )
    await vectors.upsert(uuid.UUID(course_id), [anchor_point])

    def embed_handler(op: ProviderOp, _key: str) -> ProviderResult:
        return ProviderResult(embedding=axis)

    embedder = FakeProviderClient(handler=embed_handler)
    chat = _agent_chat(
        [
            ChatGradeOut(
                sufficient=False, needs_neighbors=True, neighbor_refs=["S1"]
            ),
            ChatGradeOut(sufficient=True),
        ],
        cite_marker="بدأ الشيخ بشرح التوحيد",
        answer_text="شرح الشيخ في المقطع المرتبط.",
    )
    result = await _run_agent(client, course_id, QUESTION, embedder, chat)
    assert result.refused is False
    assert result.citations
    citation = result.citations[0]
    assert citation["source_type"] == "voice"
    assert citation["chunk_index"] is None
    assert citation["start_ms"] == 0
    assert citation["lesson_id"] == lesson_id
    assert len(embedder.ops) == 1


async def _entry_for_payload(
    db,
    *,
    course_id: str,
    lesson_id: str,
    passage: BookPassage,
):
    from app.services.knowledge import SourceEntry

    return SourceEntry(
        ref="S1",
        point_id="manual:book",
        lesson_id=uuid.UUID(lesson_id),
        lesson_title="درس التوحيد",
        source_type="book",
        chunk_index=0,
        page_from=passage.page_from,
        page_to=passage.page_to,
        start_ms=0,
        text=passage.text,
        passage_id=passage.id,
    )


async def test_agent_timeout_surfaces_as_provider_failure(client, monkeypatch) -> None:
    monkeypatch.setenv("CHAT_AGENT_TURN_TIMEOUT_SEC", "0.5")
    _teacher_h, course_id, _lesson_id, embedder, _g = await _ready_course(client)

    class SlowProvider(FakeProviderClient):
        async def call(self, op: ProviderOp, api_key: str) -> ProviderResult:
            self.ops.append(op)
            await asyncio.sleep(3.0)
            return ProviderResult(
                structured=ChatGradeOut(sufficient=True)
                if op.schema is ChatGradeOut
                else _AnswerOut(refused=False, answer="جواب", source_refs=["S1"])
            )

    with pytest.raises(ProviderFailure) as exc:
        await _run_agent(client, course_id, QUESTION, embedder, SlowProvider())
    assert exc.value.outcome == LlmCallOutcome.network_error


async def test_agent_graph_has_no_checkpointer(client, monkeypatch) -> None:
    _teacher_h, course_id, _lesson_id, embedder, _g = await _ready_course(client)
    chat = _agent_chat([ChatGradeOut(sufficient=True)])
    captured: dict[str, Any] = {}
    real_compile = StateGraph.compile

    def spy_compile(self, *args, **kwargs):
        captured.update(kwargs)
        return real_compile(self, *args, **kwargs)

    monkeypatch.setattr(StateGraph, "compile", spy_compile)
    result = await _run_agent(client, course_id, QUESTION, embedder, chat)
    assert result.refused is False
    assert captured.get("checkpointer") is None


def test_evidence_registry_dedupe_and_caps() -> None:
    from app.services.knowledge import SourceEntry

    def entry(point_id: str, text: str) -> SourceEntry:
        return SourceEntry(
            ref="",
            point_id=point_id,
            lesson_id=uuid.uuid4(),
            lesson_title="درس",
            source_type="voice",
            chunk_index=0,
            page_from=None,
            page_to=None,
            start_ms=0,
            text=text,
        )

    registry = _EvidenceRegistry(max_chunks=3, max_chars=5)
    added = registry.append(
        [entry("p1", "12345"), entry("p2", "67890"), entry("p1", "dup")]
    )
    assert [item.ref for item in added] == ["S1"]
    assert registry.has_point("p1") is True
    assert registry.by_ref("S1") is not None
    assert registry.by_ref("S2") is None
