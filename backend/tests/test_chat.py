"""Ticket 04: Chat surface — quota, cache, burst bucket, versioned gate.

Fakes sit at the Knowledge core seam (keyword embedder + structured
generator from test_knowledge_answer) and at the chat-cache seam
(FakeChatCache). The burst bucket uses the rate-limit primitive, which
the conftest flush isolates per test.
"""

import json
import uuid

from sqlalchemy import select, update

from app.api import dependencies as deps
from app.core.llm.providers import ProviderOp, ProviderResult
from app.core.vector_store import VectorPoint
from app.models.course import Course
from app.models.enrollment import Enrollment, EnrollmentStatus
from app.models.knowledge import RagGateStatus, RagQualityGate
from app.models.llm_key import LlmApiKey, LlmCallOutcome
from app.models.user import Role
from app.schemas.knowledge import CitationOut
from app.services.chat import normalize_chat_question
from app.services.knowledge import (
    PROMPT_VERSION,
    _AnswerOut,
    answer_course_question,
    pipeline_version_for,
    serving_pipeline_version,
)
from tests.fakes import FailingChatCache, FakeProviderClient
from tests.helpers import create_user_in_db, enroll_approved, login, open_db_session
from tests.test_knowledge_answer import (
    _embedder,
    _generator,
    _index_with_keyword_embedder,
    _indexed_course,
    _install_clients,
    _pass_gate,
    _record_run,
)

QUESTION = "ما التوحيد؟"


async def _student(client, teacher_h, course_id, email, *, status="approved"):
    user_id = await create_user_in_db(email, "password123")
    tokens = await login(client, email, "password123")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    await enroll_approved(client, teacher_h, course_id, headers)
    if status != "approved":
        async with open_db_session() as db:
            await db.execute(
                update(Enrollment)
                .where(Enrollment.user_id == uuid.UUID(user_id))
                .values(status=EnrollmentStatus(status))
            )
            await db.commit()
    return headers


async def _ask(client, course_id, headers, question=QUESTION, session_id=None):
    payload: dict = {"question": question}
    if session_id is not None:
        payload["session_id"] = session_id
    return await client.post(
        f"/api/v1/courses/{course_id}/knowledge/ask",
        json=payload,
        headers=headers,
    )


async def _status(client, course_id, headers):
    r = await client.get(
        f"/api/v1/courses/{course_id}/knowledge/chat-status", headers=headers
    )
    assert r.status_code == 200, r.text
    return r.json()


async def _set_gate(client, course_id, *, status=None, pipeline_version=None):
    async with open_db_session() as db:
        values = {}
        if status is not None:
            values["status"] = status
        if pipeline_version is not None:
            values["pipeline_version"] = pipeline_version
        await db.execute(
            update(RagQualityGate)
            .where(RagQualityGate.course_id == uuid.UUID(course_id))
            .values(**values)
        )
        await db.commit()


async def _course_version(course_id):
    async with open_db_session() as db:
        course = (
            await db.execute(select(Course).where(Course.id == uuid.UUID(course_id)))
        ).scalars().first()
        assert course is not None
        return course.knowledge_version


async def _ready_course(client):
    """Indexed course + passed gate + fake clients installed."""
    teacher_h, course_id, lesson_id = await _indexed_course(client)
    await _pass_gate(client, course_id)
    embedder, generator = _embedder(), _generator()
    _install_clients(client, embedder, generator)
    return teacher_h, course_id, lesson_id, embedder, generator


def test_normalize_chat_question_table() -> None:
    assert normalize_chat_question("  ما   التوحيد؟  ") == "ما التوحيد؟"
    # Diacritics + tatweel stripped.
    assert normalize_chat_question("مَا التَّوْحِيــد؟") == "ما التوحيد؟"
    # Alef forms, ى→ي, ة→ه.
    assert normalize_chat_question("أينَ تُشرَح الصَّلاةُ؟") == "اين تشرح الصلاه؟"
    assert normalize_chat_question("إلَى") == "الي"
    assert normalize_chat_question("ABC Def") == "abc def"


def test_citation_chunk_index_defaults_for_legacy_snapshots() -> None:
    legacy = {
        "lesson_id": "L1",
        "lesson_title": "درس",
        "source_type": "voice",
        "link": "/lessons/L1?t=3",
    }
    assert CitationOut(**legacy).chunk_index is None
    assert CitationOut(**legacy, chunk_index=4).chunk_index == 4


async def test_approved_student_asks_and_quota_counts(client) -> None:
    teacher_h, course_id, _lesson_id, _e, _g = await _ready_course(client)
    student_h = await _student(client, teacher_h, course_id, "s-count@example.com")

    r = await _ask(client, course_id, student_h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["refused"] is False
    assert body["answer"] == "التوحيد هو إفراد الله بالعبادة."
    citation = CitationOut(**body["citations"][0])
    assert isinstance(citation.chunk_index, int)
    assert "RAW" not in r.text
    assert "correct_index" not in r.text and "correct_answer" not in r.text

    status = await _status(client, course_id, student_h)
    assert status["chat_enabled"] is True
    assert status["quota_applies"] is True
    assert (status["used_today"], status["remaining_today"]) == (1, 29)

    r = await _ask(client, course_id, student_h, "ما أنواع التوحيد؟")
    assert r.status_code == 200, r.text
    status = await _status(client, course_id, student_h)
    assert status["used_today"] == 2


async def test_pending_rejected_blocked_outsider_forbidden(client) -> None:
    teacher_h, course_id, _lesson_id, _e, _g = await _ready_course(client)
    for status_name in ("pending", "rejected", "blocked"):
        h = await _student(
            client,
            teacher_h,
            course_id,
            f"s-{status_name}@example.com",
            status=status_name,
        )
        assert (await _ask(client, course_id, h)).status_code == 403
        r = await client.get(
            f"/api/v1/courses/{course_id}/knowledge/chat-status", headers=h
        )
        assert r.status_code == 403

    await create_user_in_db("s-outsider@example.com", "password123")
    tokens = await login(client, "s-outsider@example.com", "password123")
    outsider_h = {"Authorization": f"Bearer {tokens['access_token']}"}
    assert (await _ask(client, course_id, outsider_h)).status_code == 403


async def test_writer_preview_bypasses_quota_but_not_gate(client, monkeypatch) -> None:
    teacher_h, course_id, _lesson_id, _e, _g = await _ready_course(client)
    # Gate applies to writers too (flip the passed gate off again).
    await _set_gate(client, course_id, status=RagGateStatus.failed)
    assert (await _ask(client, course_id, teacher_h)).status_code == 409

    await _set_gate(client, course_id, status=RagGateStatus.passed)
    monkeypatch.setenv("CHAT_DAILY_QUOTA_PER_STUDENT", "1")
    assert (await _ask(client, course_id, teacher_h, "سؤال أول؟")).status_code == 200
    assert (await _ask(client, course_id, teacher_h, "سؤال ثانٍ مختلف؟")).status_code == 200

    status = await _status(client, course_id, teacher_h)
    assert status["quota_applies"] is False
    assert status["remaining_today"] is None
    assert status["used_today"] == 0

    # Admin preview likewise: no enrollment, still 200.
    tokens = await login(client, "gate-admin@example.com", "password123")
    admin_h = {"Authorization": f"Bearer {tokens['access_token']}"}
    assert (await _ask(client, course_id, admin_h, "سؤال الإداري؟")).status_code == 200


async def test_gate_closed_serves_no_primed_cache(client, fake_chat_cache) -> None:
    teacher_h, course_id, _lesson_id, _e, _g = await _ready_course(client)
    student_h = await _student(client, teacher_h, course_id, "s-gate@example.com")
    assert (await _ask(client, course_id, student_h)).status_code == 200
    assert fake_chat_cache.data  # primed

    await _set_gate(client, course_id, status=RagGateStatus.failed)
    assert (await _ask(client, course_id, student_h)).status_code == 409
    assert (await _status(client, course_id, student_h))["chat_enabled"] is False


async def test_legacy_version_pass_stays_closed(client) -> None:
    _teacher_h, course_id, _lesson_id, _e, _g = await _ready_course(client)
    # The latest-eval read is admin-only; mint an admin directly.
    await create_user_in_db("legacy-admin@example.com", "password123", role=Role.admin)
    tokens = await login(client, "legacy-admin@example.com", "password123")
    admin_h = {"Authorization": f"Bearer {tokens['access_token']}"}

    for stale_version in (
        "legacy-one-shot",
        pipeline_version_for("oneshot", 0, PROMPT_VERSION),
    ):
        await _set_gate(
            client,
            course_id,
            status=RagGateStatus.passed,
            pipeline_version=stale_version,
        )
        r = await client.get(
            f"/api/v1/courses/{course_id}/knowledge/eval/latest", headers=admin_h
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["effective_status"] == "stale"
        assert body["stored_pipeline_version"] == stale_version
        assert body["serving_pipeline_version"] == serving_pipeline_version()
        assert body["gate_status"] == str(RagGateStatus.passed)

    student_h = await _student(client, _teacher_h, course_id, "s-legacy@example.com")
    assert (await _ask(client, course_id, student_h)).status_code == 409
    assert (await _status(client, course_id, student_h))["chat_enabled"] is False


async def test_quota_limit_and_student_independence(client, monkeypatch) -> None:
    monkeypatch.setenv("CHAT_DAILY_QUOTA_PER_STUDENT", "2")
    teacher_h, course_id, _lesson_id, _e, _g = await _ready_course(client)
    a_h = await _student(client, teacher_h, course_id, "s-qa@example.com")
    assert (await _ask(client, course_id, a_h, "سؤال أ؟")).status_code == 200
    assert (await _ask(client, course_id, a_h, "سؤال ب؟")).status_code == 200
    r = await _ask(client, course_id, a_h, "سؤال ج؟")
    assert r.status_code == 429, r.text
    assert "Daily chat quota exceeded." in r.text
    assert (await _status(client, course_id, a_h))["used_today"] == 2

    b_h = await _student(client, teacher_h, course_id, "s-qb@example.com")
    assert (await _ask(client, course_id, b_h, "سؤال د؟")).status_code == 200
    assert (await _status(client, course_id, b_h))["used_today"] == 1


async def test_cache_hit_free_and_normalized(client, monkeypatch) -> None:
    monkeypatch.setenv("CHAT_DAILY_QUOTA_PER_STUDENT", "1")
    teacher_h, course_id, _lesson_id, embedder, generator = await _ready_course(client)
    student_h = await _student(client, teacher_h, course_id, "s-cache@example.com")

    assert (await _ask(client, course_id, student_h)).status_code == 200
    ops_after_first = (len(embedder.ops), len(generator.ops))
    assert ops_after_first[0] >= 1 and ops_after_first[1] >= 1

    # Exact repeat and diacritic/whitespace variant: cache hits, no
    # provider ops, no quota spent (limit was 1).
    assert (await _ask(client, course_id, student_h)).status_code == 200
    assert (await _ask(client, course_id, student_h, "  مَا   التَّوْحِيد؟  ")).status_code == 200
    assert (len(embedder.ops), len(generator.ops)) == ops_after_first
    assert (await _status(client, course_id, student_h))["used_today"] == 1

    assert (await _ask(client, course_id, student_h, "سؤال جديد؟")).status_code == 429


async def test_corrupt_and_down_cache_degrade_to_miss(client, fake_chat_cache) -> None:
    teacher_h, course_id, _lesson_id, _e, _g = await _ready_course(client)
    student_h = await _student(client, teacher_h, course_id, "s-corrupt@example.com")
    assert (await _ask(client, course_id, student_h)).status_code == 200
    for key in list(fake_chat_cache.data):
        fake_chat_cache.data[key] = "not-json{{{"
    r = await _ask(client, course_id, student_h)
    assert r.status_code == 200, r.text
    assert r.json()["refused"] is False

    app = client._transport.app  # type: ignore[union-attr]
    app.dependency_overrides[deps.get_chat_cache] = lambda: FailingChatCache()
    try:
        r = await _ask(client, course_id, student_h, "سؤال بعد تعطّل الذاكرة؟")
        assert r.status_code == 200, r.text
    finally:
        app.dependency_overrides[deps.get_chat_cache] = lambda: fake_chat_cache


async def test_semantically_corrupt_cache_entry_is_a_miss(client, fake_chat_cache) -> None:
    """Review finding: valid JSON with citations that are not CitationOut
    dicts must degrade to a miss, never reach the endpoint DTO (500)."""
    _teacher_h, course_id, _lesson_id, embedder, generator = await _ready_course(client)
    student_h = await _student(client, _teacher_h, course_id, "s-semcorrupt@example.com")
    assert (await _ask(client, course_id, student_h)).status_code == 200
    ops_before = (len(embedder.ops), len(generator.ops))

    for key in list(fake_chat_cache.data):
        fake_chat_cache.data[key] = json.dumps(
            {"refused": False, "answer": "جواب مختلق", "citations": [{"bogus": 1}]},
            ensure_ascii=False,
        )
    r = await _ask(client, course_id, student_h)
    assert r.status_code == 200, r.text
    assert r.json()["answer"] == "التوحيد هو إفراد الله بالعبادة."
    assert (len(embedder.ops), len(generator.ops)) != ops_before


async def test_busy_failure_refunds_quota(client) -> None:
    teacher_h, course_id, _lesson_id, embedder, _g = await _ready_course(client)
    student_h = await _student(client, teacher_h, course_id, "s-busy@example.com")

    failing = FakeProviderClient(default=LlmCallOutcome.rate_limited)
    _install_clients(client, embedder, failing)
    assert (await _ask(client, course_id, student_h)).status_code == 503
    assert (await _status(client, course_id, student_h))["used_today"] == 0

    # Clear the groq key's cooldown (the vault's own doing), then retry.
    async with open_db_session() as db:
        await db.execute(update(LlmApiKey).values(cooldown_until=None))
        await db.commit()
    _install_clients(client, embedder, _generator())
    assert (await _ask(client, course_id, student_h)).status_code == 200
    assert (await _status(client, course_id, student_h))["used_today"] == 1


async def test_burst_bucket_limits_without_burning_quota(client, monkeypatch) -> None:
    monkeypatch.setenv("CHAT_ASK_RATE_PER_MIN", "2")
    teacher_h, course_id, _lesson_id, _e, _g = await _ready_course(client)
    student_h = await _student(client, teacher_h, course_id, "s-burst@example.com")
    assert (await _ask(client, course_id, student_h, "سؤال ١؟")).status_code == 200
    assert (await _ask(client, course_id, student_h, "سؤال ٢؟")).status_code == 200
    r = await _ask(client, course_id, student_h, "سؤال ٣؟")
    assert r.status_code == 429, r.text
    assert "Too many requests. Try again in a minute." in r.text
    assert (await _status(client, course_id, student_h))["used_today"] == 2


async def test_refused_miss_counts_and_fabricated_ref_refused(client) -> None:
    teacher_h, course_id, _lesson_id, embedder, _g = await _ready_course(client)
    student_h = await _student(client, teacher_h, course_id, "s-refuse@example.com")
    r = await _ask(client, course_id, student_h, "سؤال خارجي عن الطب؟")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["refused"] is True
    assert body["answer"] is None
    assert body["citations"] == []
    assert (await _status(client, course_id, student_h))["used_today"] == 1

    def fabricator(op: ProviderOp, _key: str) -> ProviderResult:
        assert op.schema is _AnswerOut
        return ProviderResult(
            structured=_AnswerOut(
                refused=False, answer="جواب مختلق", source_refs=["S99"]
            )
        )

    _install_clients(client, embedder, FakeProviderClient(handler=fabricator))
    r = await _ask(client, course_id, student_h, "ما التوحيد؟")
    assert r.status_code == 200, r.text
    assert r.json()["refused"] is True
    assert r.json()["answer"] is None


async def test_reindex_and_delete_bump_knowledge_version(client) -> None:
    teacher_h, course_id, lesson_id, embedder, _g = await _ready_course(client)
    student_h = await _student(client, teacher_h, course_id, "s-epoch@example.com")
    assert (await _ask(client, course_id, student_h)).status_code == 200
    version_before = await _course_version(course_id)
    assert version_before >= 1  # bumped by the initial indexing

    vectors = client._transport.app.state.test_vector_store  # type: ignore[union-attr]
    await _index_with_keyword_embedder(lesson_id, vectors)
    version_after_reindex = await _course_version(course_id)
    assert version_after_reindex > version_before

    ops_before = len(embedder.ops)
    assert (await _ask(client, course_id, student_h)).status_code == 200
    assert len(embedder.ops) > ops_before  # old cache key unreachable: a miss

    r = await client.delete(f"/api/v1/lessons/{lesson_id}", headers=teacher_h)
    assert r.status_code == 204, r.text
    assert await _course_version(course_id) > version_after_reindex


async def test_expansion_finds_continuation_chunk(client, monkeypatch) -> None:
    monkeypatch.setenv("RAG_TOP_K", "1")
    monkeypatch.setenv("RAG_MIN_SCORE", "0")
    _teacher_h, course_id, lesson_id, _e, _g = await _ready_course(client)
    vectors = client._transport.app.state.test_vector_store  # type: ignore[union-attr]
    # Query direction, distinct from the seeded keyword-embedder axis
    # (e0): manual points aligned with it outrank the seeded points, so
    # TOP_K=1 anchors on chunk 40 and only expansion can reach 41.
    dim = 768
    axis = tuple([0.999, (1 - 0.999**2) ** 0.5] + [0.0] * (dim - 2))
    course_uuid = uuid.UUID(course_id)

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
        course_uuid,
        [
            point("t04-anchor", 40, "مقدمة الشرح"),
            point("t04-continuation", 41, "عبارة التتمة المطلوبة"),
            point("t04-tail", 42, "خاتمة الشرح"),
        ],
    )

    def embed_handler(op: ProviderOp, _key: str) -> ProviderResult:
        return ProviderResult(embedding=axis)

    def generator_handler(op: ProviderOp, _key: str) -> ProviderResult:
        assert op.schema is _AnswerOut
        for block in op.text.split("\n\n"):
            if "عبارة التتمة المطلوبة" in block:
                ref = block[1 : block.index("]")]
                return ProviderResult(
                    structured=_AnswerOut(
                        refused=False,
                        answer="التتمة مذكورة في المصدر.",
                        source_refs=[ref],
                    )
                )
        return ProviderResult(
            structured=_AnswerOut(refused=True, answer="", source_refs=[])
        )

    clients = {
        "gemini": FakeProviderClient(handler=embed_handler),
        "groq": FakeProviderClient(handler=generator_handler),
    }
    async with open_db_session() as db:
        grounded = await answer_course_question(
            db,
            course_id=course_id,
            question="أكمل الشرح",
            clients=clients,
            vectors=vectors,
            enforce_gate=False,
            expand_radius=1,
        )
        assert grounded.refused is False
        assert grounded.citations[0]["chunk_index"] == 41

        degraded = await answer_course_question(
            db,
            course_id=course_id,
            question="أكمل الشرح",
            clients=clients,
            vectors=vectors,
            enforce_gate=False,
            expand_radius=0,
        )
        assert degraded.refused is True


async def test_fetch_by_chunk_range_scopes_and_orders(client) -> None:
    vectors = client._transport.app.state.test_vector_store  # type: ignore[union-attr]
    course_id = uuid.UUID(int=777)
    lesson_a, lesson_b = uuid.uuid4(), uuid.uuid4()

    def point(name: str, lesson_id, source: str, index: int) -> VectorPoint:
        return VectorPoint(
            id=str(uuid.uuid5(uuid.NAMESPACE_DNS, name)),
            vector=(1.0, 0.0, 0.0, 0.0),
            payload={
                "lesson_id": str(lesson_id),
                "source_type": source,
                "chunk_index": index,
                "text": name,
            },
        )

    await vectors.upsert(
        course_id,
        [
            point("b0", lesson_b, "voice", 0),
            point("a2", lesson_a, "voice", 2),
            point("a0", lesson_a, "voice", 0),
            point("a1", lesson_a, "voice", 1),
            point("ab0", lesson_a, "book", 0),
        ],
    )
    hits = await vectors.fetch_by_chunk_range(course_id, lesson_a, "voice", 0, 2)
    assert [h.payload["text"] for h in hits] == ["a0", "a1", "a2"]
    hits = await vectors.fetch_by_chunk_range(course_id, lesson_a, "voice", 1, 1)
    assert [h.payload["text"] for h in hits] == ["a1"]
    hits = await vectors.fetch_by_chunk_range(course_id, lesson_b, "voice", 0, 9)
    assert [h.payload["text"] for h in hits] == ["b0"]
    # The fake scroll matches the real store's index bookkeeping.
    from app.core.vector_store import collection_name

    assert "chunk_index" in vectors.payload_indexes[collection_name(course_id)]


async def _pass_gate_for(client, course_id, admin_email):
    """Pass a course's gate without _pass_gate's fixed admin email."""
    from app.models.user import User
    from tests import test_knowledge_answer as tka

    await create_user_in_db(admin_email, "password123", role=Role.admin)
    tokens = await login(client, admin_email, "password123")
    admin_h = {"Authorization": f"Bearer {tokens['access_token']}"}
    async with open_db_session() as db:
        admin = (
            await db.execute(select(User).where(User.email == admin_email))
        ).scalars().first()
        run = await _record_run(db, course_id, admin, 20)
    r = await client.put(
        f"/api/v1/courses/{course_id}/knowledge/eval/{run.id}/grades",
        json={
            "grades": [
                {"result_id": str(row.id), "verdict": "passed"}
                for row in tka.run_results
            ]
        },
        headers=admin_h,
    )
    assert r.status_code == 200, r.text
    assert r.json()["gate_status"] == "passed"
    return admin_h


async def test_indexed_payloads_carry_story_order(client) -> None:
    from app.core.vector_store import collection_name

    _h, course_id, _lesson_id, _e, _g = await _ready_course(client)
    vectors = client._transport.app.state.test_vector_store  # type: ignore[union-attr]
    bucket = vectors.collections[collection_name(uuid.UUID(course_id))]
    by_source: dict[str, list[dict]] = {}
    for payload in bucket.values():
        by_source.setdefault(payload[1]["source_type"], []).append(payload[1])
    assert by_source["voice"] and by_source["book"]
    for payloads in by_source.values():
        ordered = sorted(payloads, key=lambda p: p["chunk_index"])
        assert [p["chunk_index"] for p in ordered] == list(range(len(ordered)))
        positions = [p["source_position"] for p in ordered]
        assert positions == sorted(positions)
    # Book windows ascend within each passage, chunk_index global.
    windows_by_passage: dict[str, list[dict]] = {}
    for payload in by_source["book"]:
        windows_by_passage.setdefault(str(payload["passage_id"]), []).append(payload)
    for windows in windows_by_passage.values():
        ordered = sorted(windows, key=lambda p: p["chunk_index"])
        idx = [p["window_index"] for p in ordered]
        assert idx == sorted(idx)


async def test_ensure_indexes_on_preexisting_collection(client) -> None:
    from app.core.vector_store import collection_name

    _h, course_id, _lesson_id, _e, _g = await _ready_course(client)
    vectors = client._transport.app.state.test_vector_store  # type: ignore[union-attr]
    name = collection_name(uuid.UUID(course_id))
    assert "chunk_index" in vectors.payload_indexes[name]
    # Simulate a collection created before ticket 04 (no new indexes):
    # ensure_collection's already-exists branch must plant them.
    del vectors.payload_indexes[name]
    await vectors.ensure_collection(uuid.UUID(course_id), 768)
    assert {"lesson_id", "source_type", "chunk_index"} <= vectors.payload_indexes[name]


async def test_radius_change_closes_passed_gate(client, monkeypatch) -> None:
    teacher_h, course_id, _lesson_id, _e, _g = await _ready_course(client)
    student_h = await _student(client, teacher_h, course_id, "s-radius@example.com")
    assert (await _ask(client, course_id, student_h)).status_code == 200

    # The serving version is derived from config: radius 0 is a
    # different pipeline than the one that was graded.
    monkeypatch.setenv("CHAT_EXPAND_RADIUS", "0")
    assert (await _ask(client, course_id, student_h)).status_code == 409
    assert (await _status(client, course_id, student_h))["chat_enabled"] is False


async def test_quota_independent_across_courses(client) -> None:
    teacher_h, course1, _lesson_id, _e, _g = await _ready_course(client)
    r = await client.post(
        "/api/v1/courses", json={"title": "سلسلة ثانية"}, headers=teacher_h
    )
    assert r.status_code == 201, r.text
    course2 = r.json()["id"]
    await _pass_gate_for(client, course2, "gate-admin2@example.com")

    student_h = await _student(client, teacher_h, course1, "s-two@example.com")
    await enroll_approved(client, teacher_h, course2, student_h)

    assert (await _ask(client, course1, student_h)).status_code == 200
    r = await _ask(client, course2, student_h)
    assert r.status_code == 200, r.text
    assert r.json()["refused"] is True  # no lessons indexed in course 2
    assert (await _status(client, course2, student_h))["used_today"] == 1
    assert (await _status(client, course1, student_h))["used_today"] == 1


async def test_validation_never_counts(client) -> None:
    teacher_h, course_id, _lesson_id, _e, _g = await _ready_course(client)
    student_h = await _student(client, teacher_h, course_id, "s-valid@example.com")
    for bad in ("", "x" * 2001):
        r = await client.post(
            f"/api/v1/courses/{course_id}/knowledge/ask",
            json={"question": bad},
            headers=student_h,
        )
        assert r.status_code == 422, r.text
    assert (await _status(client, course_id, student_h))["used_today"] == 0
