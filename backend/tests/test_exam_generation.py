"""Ticket 05: AI exam generation at the Assessment authoring seam.

The structured-output model is faked through FakeProviderClient (no network);
worker processing is invoked directly with a claimed generation job. Postgres
is isolated per test by the standard client fixture.
"""

import uuid

from sqlalchemy import select, update

from app.core.llm.providers import ProviderOp, ProviderResult
from app.models.exam import Exam
from app.models.knowledge import BookPassage, ExplanationLink
from app.models.lesson import CaptionSegment, Lesson
from app.models.llm_key import (
    LlmKeyDailyUsage,
    LlmProvider,
    LlmPurpose,
    LlmUsageLog,
)
from app.models.user import Role
from app.services.exam_generation import (
    GeneratedQuestionBatch,
    GeneratedQuestionCandidate,
    process_exam_generation,
)
from tests.fakes import FakeProviderClient
from tests.helpers import (
    create_llm_key,
    create_user_in_db,
    enroll_approved,
    login,
    open_db_session,
    seed_captions_in_db,
    teacher_with_course,
)

SECRET = "gsk_exam-generation-secret-1234"


def _payload(**over):
    base = {
        "scope": "lesson",
        "lesson_ids": [],
        "specs": [{"type": "mcq", "count": 1, "score": 2}],
        "difficulty": "medium",
        "language": "ar",
    }
    base.update(over)
    return base


async def _lesson(client, headers, course_id, title="Lesson"):
    r = await client.post(
        f"/api/v1/courses/{course_id}/lessons",
        json={"title": title},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _seed_sources(
    client,
    headers,
    course_id,
    *,
    title="Lesson",
    voice=("قال الشيخ: التوحيد إفراد الله بالعبادة.",),
    book="باب التوحيد: إفراد الله بالعبادة.",
    raw_marker="RAW-SECRET-MARKER",
):
    lesson_id = await _lesson(client, headers, course_id, title=title)
    segments = []
    for index, text in enumerate(voice):
        segments.append((index * 2000, index * 2000 + 1500, text))
    await seed_captions_in_db(lesson_id, segments)
    async with open_db_session() as db:
        await db.execute(
            update(Lesson)
            .where(Lesson.id == uuid.UUID(lesson_id))
            .values(transcript_raw=raw_marker, transcript_voice=" ".join(voice))
        )
        await db.commit()
    async with open_db_session() as db:
        caption = (
            await db.execute(
                select(CaptionSegment)
                .where(CaptionSegment.lesson_id == uuid.UUID(lesson_id))
                .order_by(CaptionSegment.position)
            )
        ).scalars().first()
        passage = BookPassage(
            lesson_id=uuid.UUID(lesson_id),
            position=0,
            text=book,
            page_from=90,
            page_to=91,
        )
        db.add(passage)
        await db.flush()
        if caption is not None:
            db.add(
                ExplanationLink(
                    passage_id=passage.id,
                    caption_segment_id=caption.id,
                )
            )
        await db.commit()
    return lesson_id


def _batch(*questions: dict) -> GeneratedQuestionBatch:
    return GeneratedQuestionBatch(
        questions=[GeneratedQuestionCandidate(**question) for question in questions]
    )


def _provider(batch: GeneratedQuestionBatch | None, *, seen: list[ProviderOp] | None = None):
    def handler(op: ProviderOp, _key: str) -> ProviderResult:
        if seen is not None:
            seen.append(op)
        return ProviderResult(
            structured=batch, tokens_in=12, tokens_out=20, text=op.text
        )

    return FakeProviderClient(handler=handler)


async def _start(client, headers, course_id, **over):
    r = await client.post(
        f"/api/v1/courses/{course_id}/exams/generate",
        json=_payload(**over),
        headers=headers,
    )
    return r


async def _run(client, headers, course_id, provider: FakeProviderClient, **over):
    started = await _start(client, headers, course_id, **over)
    assert started.status_code == 202, started.text
    body = started.json()
    gen_id = body["id"]
    queue = client._transport.app.state.test_knowledge_queue  # type: ignore[union-attr]
    job_id = next(job for gid, job in queue.generation_jobs if gid == gen_id)
    await create_llm_key(secret=SECRET, provider=LlmProvider.groq)
    async with open_db_session() as db:
        await process_exam_generation(
            db,
            generation_id=gen_id,
            job_id=job_id,
            clients={"groq": provider},
        )
    status = await client.get(
        f"/api/v1/courses/{course_id}/exams/generations/{gen_id}", headers=headers
    )
    return gen_id, status


async def test_generate_validates_scope_config_and_permissions(
    client, fake_knowledge_queue
) -> None:
    _, th, cid = await teacher_with_course(client, "gen_validate@x.com")
    _, other_h, _ = await teacher_with_course(client, "gen_other@x.com")
    lesson_id = await _seed_sources(client, th, cid)
    other_course = (
        await client.post("/api/v1/courses", json={"title": "Other"}, headers=th)
    ).json()
    other_lesson = await _seed_sources(client, th, other_course["id"], title="Other")

    assert (
        await client.post(
            f"/api/v1/courses/{cid}/exams/generate",
            json=_payload(scope="lesson", lesson_ids=[lesson_id]),
        )
    ).status_code in (401, 403)
    assert (
        await _start(client, other_h, cid, scope="lesson", lesson_ids=[lesson_id])
    ).status_code == 403

    bad_scope = await _start(client, th, cid, scope="lesson", lesson_ids=[])
    assert bad_scope.status_code == 400
    assert bad_scope.json()["detail"] == "Select exactly one lesson for lesson scope."
    bad_lessons = await _start(client, th, cid, scope="lessons", lesson_ids=[])
    assert bad_lessons.status_code == 400
    bad_course = await _start(
        client, th, cid, scope="course", lesson_ids=[lesson_id]
    )
    assert bad_course.status_code == 400
    cross = await _start(client, th, cid, scope="lesson", lesson_ids=[other_lesson])
    assert cross.status_code == 400

    dup = await _start(
        client,
        th,
        cid,
        scope="lesson",
        lesson_ids=[lesson_id],
        specs=[
            {"type": "mcq", "count": 1, "score": 1},
            {"type": "mcq", "count": 1, "score": 1},
        ],
    )
    assert dup.status_code == 400
    assert dup.json()["detail"] == "Each question type may appear only once."
    none = await _start(
        client,
        th,
        cid,
        scope="lesson",
        lesson_ids=[lesson_id],
        specs=[{"type": "mcq", "count": 0, "score": 1}],
    )
    assert none.status_code == 400

    ok = await _start(
        client,
        th,
        cid,
        scope="lesson",
        lesson_ids=[lesson_id],
        specs=[
            {"type": "mcq", "count": 2, "score": 2},
            {"type": "tf", "count": 1, "score": 1},
            {"type": "essay", "count": 1, "score": 5},
        ],
        difficulty="hard",
        example_questions="اسأل عن معنى التوحيد.",
        language="en",
    )
    assert ok.status_code == 202, ok.text
    gen = ok.json()
    assert gen["status"] == "processing"
    assert gen["exam_id"] is None
    assert len(fake_knowledge_queue.generation_jobs) == 1
    status = await client.get(
        f"/api/v1/courses/{cid}/exams/generations/{gen['id']}", headers=th
    )
    assert status.status_code == 200
    assert status.json()["status"] == "processing"
    assert (
        await client.get(
            f"/api/v1/courses/{cid}/exams/generations/{gen['id']}", headers=other_h
        )
    ).status_code == 403
    assert (
        await client.get(
            f"/api/v1/courses/{cid}/exams/generations/{uuid.uuid4()}", headers=th
        )
    ).status_code == 404


async def test_generation_persists_validated_draft_and_logs_usage(client) -> None:
    _, th, cid = await teacher_with_course(client, "gen_ok@x.com")
    lesson_id = await _seed_sources(client, th, cid)
    seen: list[ProviderOp] = []
    provider = _provider(
        _batch(
            {
                "type": "mcq",
                "prompt": "ما معنى التوحيد؟",
                "options": ["إفراد الله بالعبادة", "الصلاة", "الزكاة"],
                "correct_index": 0,
                "source_refs": ["S1"],
            },
            {
                "type": "tf",
                "prompt": "التوحيد يشمل الاعتقاد والعمل.",
                "correct_answer": True,
                "source_refs": ["S1"],
            },
            {
                "type": "essay",
                "prompt": "اشرح معنى التوحيد.",
                "source_refs": ["S1"],
            },
        ),
        seen=seen,
    )
    _gen_id, status = await _run(
        client,
        th,
        cid,
        provider,
        scope="lesson",
        lesson_ids=[lesson_id],
        specs=[
            {"type": "mcq", "count": 1, "score": 2},
            {"type": "tf", "count": 1, "score": 1},
            {"type": "essay", "count": 1, "score": 5},
        ],
        difficulty="hard",
        example_questions="مثال على صياغة السؤال",
        language="ar",
    )
    assert status.status_code == 200, status.text
    body = status.json()
    assert body["status"] == "ready", body
    assert body["exam_id"]

    detail = await client.get(f"/api/v1/exams/{body['exam_id']}", headers=th)
    assert detail.status_code == 200, detail.text
    exam = detail.json()
    assert exam["status"] == "draft"
    assert exam["lesson_id"] == lesson_id
    assert [q["type"] for q in exam["questions"]] == ["mcq", "tf", "essay"]
    assert [q["max_score"] for q in exam["questions"]] == [2, 1, 5]
    assert [q["position"] for q in exam["questions"]] == [0, 1, 2]
    assert exam["questions"][0]["correct_index"] == 0
    assert exam["questions"][1]["correct_answer"] is True

    assert len(seen) == 1
    op = seen[0]
    assert op.schema is GeneratedQuestionBatch
    assert op.model == "test-groq-strong"
    assert "التوحيد إفراد الله بالعبادة" in op.text
    assert "باب التوحيد" in op.text
    assert "RAW-SECRET-MARKER" not in op.text
    assert "hard" in op.text
    assert "مثال على صياغة السؤال" in op.text

    async with open_db_session() as db:
        logs = (await db.execute(select(LlmUsageLog))).scalars().all()
        assert any(
            row.purpose == LlmPurpose.generation and row.outcome.value == "success"
            for row in logs
        )
    listed = await client.get(f"/api/v1/courses/{cid}/exams", headers=th)
    assert listed.status_code == 200
    assert any(e["id"] == body["exam_id"] and e["status"] == "draft" for e in listed.json())


async def test_generation_prompt_respects_scope_and_excludes_other_content(client) -> None:
    _, th, cid = await teacher_with_course(client, "gen_scope@x.com")
    lesson_a = await _seed_sources(
        client,
        th,
        cid,
        title="Lesson A",
        voice=("VOICE-MARKER-A",),
        book="BOOK-MARKER-A",
        raw_marker="RAW-A",
    )
    lesson_b = await _seed_sources(
        client,
        th,
        cid,
        title="Lesson B",
        voice=("VOICE-MARKER-B",),
        book="BOOK-MARKER-B",
        raw_marker="RAW-B",
    )
    _, other_th, other_cid = await teacher_with_course(client, "gen_scope_other@x.com")
    await _seed_sources(
        client,
        other_th,
        other_cid,
        title="Other course",
        voice=("VOICE-MARKER-OTHER",),
        book="BOOK-MARKER-OTHER",
        raw_marker="RAW-OTHER",
    )
    valid = _batch(
        {
            "type": "mcq",
            "prompt": "س",
            "options": ["أ", "ب"],
            "correct_index": 0,
            "source_refs": ["S1"],
        }
    )
    seen: list[ProviderOp] = []

    def handler(op: ProviderOp, _key: str) -> ProviderResult:
        seen.append(op)
        return ProviderResult(structured=valid, tokens_in=2, tokens_out=2)

    provider = FakeProviderClient(handler=handler)

    _gen_id, status = await _run(
        client,
        th,
        cid,
        provider,
        scope="lesson",
        lesson_ids=[lesson_a],
    )
    assert status.status_code == 200
    prompt = seen[-1].text
    assert "VOICE-MARKER-A" in prompt and "BOOK-MARKER-A" in prompt
    assert "VOICE-MARKER-B" not in prompt and "BOOK-MARKER-B" not in prompt
    assert "VOICE-MARKER-OTHER" not in prompt and "BOOK-MARKER-OTHER" not in prompt
    assert "RAW-A" not in prompt

    _gen_id, status = await _run(
        client,
        th,
        cid,
        provider,
        scope="lessons",
        lesson_ids=[lesson_a, lesson_b],
    )
    assert status.status_code == 200
    prompt = seen[-1].text
    assert "VOICE-MARKER-A" in prompt and "VOICE-MARKER-B" in prompt
    assert "VOICE-MARKER-OTHER" not in prompt

    _gen_id, status = await _run(
        client,
        th,
        cid,
        provider,
        scope="course",
        lesson_ids=[],
    )
    assert status.status_code == 200
    prompt = seen[-1].text
    assert "VOICE-MARKER-A" in prompt and "VOICE-MARKER-B" in prompt
    assert "VOICE-MARKER-OTHER" not in prompt


async def test_malformed_questions_are_dropped_individually(client) -> None:
    _, th, cid = await teacher_with_course(client, "gen_drop@x.com")
    lesson_id = await _seed_sources(client, th, cid)
    provider = _provider(
        _batch(
            {
                "type": "mcq",
                "prompt": "Valid MCQ",
                "options": ["a", "b"],
                "correct_index": 0,
                "source_refs": ["S1"],
            },
            {
                "type": "mcq",
                "prompt": "Too few options",
                "options": ["only-one"],
                "correct_index": 0,
                "source_refs": ["S1"],
            },
            {
                "type": "mcq",
                "prompt": "Bad index",
                "options": ["a", "b"],
                "correct_index": 5,
                "source_refs": ["S1"],
            },
            {
                "type": "mcq",
                "prompt": "Excess MCQ",
                "options": ["a", "b"],
                "correct_index": 0,
                "source_refs": ["S1"],
            },
            {
                "type": "tf",
                "prompt": "TF with options",
                "options": ["a", "b"],
                "correct_answer": True,
                "source_refs": ["S1"],
            },
            {
                "type": "tf",
                "prompt": "Valid TF",
                "correct_answer": False,
                "source_refs": ["S1"],
            },
            {
                "type": "essay",
                "prompt": "Valid essay",
                "source_refs": ["S1"],
            },
            {
                "type": "mcq",
                "prompt": "Unknown ref",
                "options": ["a", "b"],
                "correct_index": 0,
                "source_refs": ["S99"],
            },
            {
                "type": "mcq",
                "prompt": "   ",
                "options": ["a", "b"],
                "correct_index": 0,
                "source_refs": ["S1"],
            },
        )
    )
    _gen_id, status = await _run(
        client,
        th,
        cid,
        provider,
        scope="lesson",
        lesson_ids=[lesson_id],
        specs=[
            {"type": "mcq", "count": 1, "score": 2},
            {"type": "tf", "count": 1, "score": 1},
            {"type": "essay", "count": 1, "score": 5},
        ],
    )
    assert status.status_code == 200, status.text
    body = status.json()
    assert body["status"] == "ready", body
    detail = (await client.get(f"/api/v1/exams/{body['exam_id']}", headers=th)).json()
    assert [q["type"] for q in detail["questions"]] == ["mcq", "tf", "essay"]
    assert [q["prompt"] for q in detail["questions"]] == [
        "Valid MCQ",
        "Valid TF",
        "Valid essay",
    ]


async def test_all_malformed_or_unstructured_output_fails_without_draft(client) -> None:
    _, th, cid = await teacher_with_course(client, "gen_bad@x.com")
    lesson_id = await _seed_sources(client, th, cid)
    bad = _provider(
        _batch(
            {
                "type": "mcq",
                "prompt": "bad",
                "options": ["one"],
                "correct_index": 0,
                "source_refs": ["S1"],
            }
        )
    )
    _gen_id, status = await _run(
        client,
        th,
        cid,
        bad,
        scope="lesson",
        lesson_ids=[lesson_id],
        specs=[{"type": "mcq", "count": 1, "score": 2}],
    )
    assert status.json()["status"] == "failed"
    assert status.json()["error"] == "generation_failed"
    assert status.json()["exam_id"] is None
    async with open_db_session() as db:
        assert (await db.execute(select(Exam))).scalars().all() == []

    unstructured = FakeProviderClient()  # structured=None for schema ops
    _gen_id, status = await _run(
        client,
        th,
        cid,
        unstructured,
        scope="lesson",
        lesson_ids=[lesson_id],
        specs=[{"type": "mcq", "count": 1, "score": 2}],
    )
    assert status.json()["status"] == "failed"
    assert status.json()["error"] == "generation_failed"

    # Structured output that parses as the wrong schema is also rejected
    # before persistence.
    wrong_schema = FakeProviderClient(
        handler=lambda op, _key: ProviderResult(
            structured=GeneratedQuestionCandidate(type="mcq", prompt="q"),
            text=op.text,
        )
    )
    _gen_id, status = await _run(
        client,
        th,
        cid,
        wrong_schema,
        scope="lesson",
        lesson_ids=[lesson_id],
        specs=[{"type": "mcq", "count": 1, "score": 2}],
    )
    assert status.json()["status"] == "failed"
    assert status.json()["error"] == "generation_failed"
    async with open_db_session() as db:
        assert (await db.execute(select(Exam))).scalars().all() == []


async def test_exhausted_keys_produce_quota_error_and_usage_log(client) -> None:
    _, th, cid = await teacher_with_course(client, "gen_quota@x.com")
    lesson_id = await _seed_sources(client, th, cid)
    # No usable key: every candidate is skipped as quota-exhausted.
    from datetime import UTC, datetime

    key_id = await create_llm_key(secret=SECRET, provider=LlmProvider.groq, quota=1)
    async with open_db_session() as db:
        db.add(
            LlmKeyDailyUsage(
                key_id=uuid.UUID(key_id),
                day=datetime.now(UTC).date(),
                attempted=1,
            )
        )
        await db.commit()
    r = await _start(
        client,
        th,
        cid,
        scope="lesson",
        lesson_ids=[lesson_id],
        specs=[{"type": "mcq", "count": 1, "score": 2}],
    )
    assert r.status_code == 202, r.text
    gen_id = r.json()["id"]
    queue = client._transport.app.state.test_knowledge_queue  # type: ignore[union-attr]
    job_id = next(job for gid, job in queue.generation_jobs if gid == gen_id)
    async with open_db_session() as db:
        await process_exam_generation(
            db,
            generation_id=gen_id,
            job_id=job_id,
            clients={"groq": FakeProviderClient()},
        )
    status = (
        await client.get(
            f"/api/v1/courses/{cid}/exams/generations/{gen_id}", headers=th
        )
    ).json()
    assert status["status"] == "failed"
    assert status["error"] == "generation_quota_exceeded"
    async with open_db_session() as db:
        logs = (await db.execute(select(LlmUsageLog))).scalars().all()
        assert any(
            row.outcome.value == "skipped_quota"
            and row.purpose == LlmPurpose.generation
            for row in logs
        )


async def test_missing_content_fails_without_creating_draft(client) -> None:
    _, th, cid = await teacher_with_course(client, "gen_empty@x.com")
    empty_lesson = await _lesson(client, th, cid, title="Empty")
    provider = _provider(
        _batch(
            {
                "type": "mcq",
                "prompt": "q",
                "options": ["a", "b"],
                "correct_index": 0,
                "source_refs": ["S1"],
            }
        )
    )
    _gen_id, status = await _run(
        client,
        th,
        cid,
        provider,
        scope="lesson",
        lesson_ids=[empty_lesson],
        specs=[{"type": "mcq", "count": 1, "score": 2}],
    )
    assert status.json()["status"] == "failed"
    assert status.json()["error"] == "generation_no_content"
    async with open_db_session() as db:
        assert (await db.execute(select(Exam))).scalars().all() == []


async def test_draft_review_edit_publish_and_student_visibility(client) -> None:
    _, th, cid = await teacher_with_course(client, "gen_publish@x.com")
    lesson_id = await _seed_sources(client, th, cid)
    await create_user_in_db("gen_student@x.com", "password123", role=Role.student)
    student_tokens = await login(client, "gen_student@x.com", "password123")
    sh = {"Authorization": f"Bearer {student_tokens['access_token']}"}
    await enroll_approved(client, th, cid, sh)

    provider = _provider(
        _batch(
            {
                "type": "mcq",
                "prompt": "Original prompt",
                "options": ["a", "b"],
                "correct_index": 1,
                "source_refs": ["S1"],
            }
        )
    )
    _gen_id, status = await _run(
        client,
        th,
        cid,
        provider,
        scope="lesson",
        lesson_ids=[lesson_id],
        specs=[{"type": "mcq", "count": 1, "score": 2}],
    )
    exam_id = status.json()["exam_id"]

    # Draft is invisible to the approved student but writer can preview/edit.
    listed = await client.get(f"/api/v1/courses/{cid}/student-exams", headers=sh)
    assert listed.status_code == 200
    assert listed.json() == []
    assert (
        await client.get(f"/api/v1/exams/{exam_id}/student-exam", headers=sh)
    ).status_code == 404
    assert (
        await client.post(f"/api/v1/exams/{exam_id}/attempts", headers=sh)
    ).status_code == 404

    detail = (await client.get(f"/api/v1/exams/{exam_id}", headers=th)).json()
    qid = detail["questions"][0]["id"]
    edited = await client.put(
        f"/api/v1/questions/{qid}",
        json={"prompt": "Teacher edited prompt"},
        headers=th,
    )
    assert edited.status_code == 200, edited.text
    added = await client.post(
        f"/api/v1/exams/{exam_id}/questions",
        json={"type": "tf", "prompt": "Added TF", "correct_answer": True},
        headers=th,
    )
    assert added.status_code == 201, added.text
    assert (
        await client.delete(f"/api/v1/questions/{added.json()['id']}", headers=th)
    ).status_code == 204
    assert (
        await client.put(
            f"/api/v1/questions/{qid}",
            json={"prompt": "Changed after add"},
            headers=th,
        )
    ).json()["prompt"] == "Changed after add"

    published = await client.post(f"/api/v1/exams/{exam_id}/draft/publish", headers=th)
    assert published.status_code == 200, published.text
    assert published.json()["status"] == "published"
    again = await client.post(f"/api/v1/exams/{exam_id}/draft/publish", headers=th)
    assert again.status_code == 409
    assert again.json()["detail"] == "Exam is already published."

    listed = await client.get(f"/api/v1/courses/{cid}/student-exams", headers=sh)
    assert listed.status_code == 200
    rows = listed.json()
    assert [row["id"] for row in rows] == [exam_id]
    assert "status" not in rows[0]
    assert "AI" not in rows[0]["title"] and "AI" not in (rows[0]["description"] or "")
    single = await client.get(f"/api/v1/exams/{exam_id}/student-exam", headers=sh)
    assert single.status_code == 200, single.text
    assert "status" not in single.json()

    started = await client.post(f"/api/v1/exams/{exam_id}/attempts", headers=sh)
    assert started.status_code == 201, started.text
    attempt = started.json()
    submitted = await client.post(
        f"/api/v1/attempts/{attempt['id']}/submit",
        json={"answers": [{"question_id": qid, "selected_index": 1}]},
        headers=sh,
    )
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["status"] == "submitted"
    assert submitted.json()["score"] == 2


async def test_regeneration_creates_new_draft_and_preserves_edits(client) -> None:
    _, th, cid = await teacher_with_course(client, "gen_regen@x.com")
    lesson_id = await _seed_sources(client, th, cid)
    first_provider = _provider(
        _batch(
            {
                "type": "mcq",
                "prompt": "First question",
                "options": ["a", "b"],
                "correct_index": 0,
                "source_refs": ["S1"],
            }
        )
    )
    _g1, status1 = await _run(
        client,
        th,
        cid,
        first_provider,
        scope="lesson",
        lesson_ids=[lesson_id],
        specs=[{"type": "mcq", "count": 1, "score": 2}],
    )
    exam1 = status1.json()["exam_id"]
    q1 = (await client.get(f"/api/v1/exams/{exam1}", headers=th)).json()["questions"][0]
    assert (
        await client.put(
            f"/api/v1/questions/{q1['id']}",
            json={"prompt": "Teacher edit kept"},
            headers=th,
        )
    ).status_code == 200

    second_provider = _provider(
        _batch(
            {
                "type": "tf",
                "prompt": "Second question",
                "correct_answer": True,
                "source_refs": ["S1"],
            }
        )
    )
    _g2, status2 = await _run(
        client,
        th,
        cid,
        second_provider,
        scope="lesson",
        lesson_ids=[lesson_id],
        specs=[{"type": "tf", "count": 1, "score": 1}],
    )
    exam2 = status2.json()["exam_id"]
    assert exam2 and exam2 != exam1
    kept = (await client.get(f"/api/v1/exams/{exam1}", headers=th)).json()
    assert kept["status"] == "draft"
    assert kept["questions"][0]["prompt"] == "Teacher edit kept"
    fresh = (await client.get(f"/api/v1/exams/{exam2}", headers=th)).json()
    assert fresh["status"] == "draft"
    assert fresh["questions"][0]["prompt"] == "Second question"
    assert {exam1, exam2} <= {
        exam["id"]
        for exam in (await client.get(f"/api/v1/courses/{cid}/exams", headers=th)).json()
    }


async def test_manual_exam_starts_draft_and_requires_explicit_publish(client) -> None:
    _, th, cid = await teacher_with_course(client, "gen_manual@x.com")
    await create_user_in_db("manual_student@x.com", "password123", role=Role.student)
    tokens = await login(client, "manual_student@x.com", "password123")
    sh = {"Authorization": f"Bearer {tokens['access_token']}"}
    await enroll_approved(client, th, cid, sh)

    r = await client.post(
        f"/api/v1/courses/{cid}/exams",
        json={"title": "Manual draft"},
        headers=th,
    )
    assert r.status_code == 201, r.text
    manual = r.json()
    assert manual["status"] == "draft"
    exam_id = manual["id"]
    q = await client.post(
        f"/api/v1/exams/{exam_id}/questions",
        json={"type": "tf", "prompt": "Q?", "correct_answer": True},
        headers=th,
    )
    assert q.status_code == 201, q.text

    assert (await client.get(f"/api/v1/courses/{cid}/student-exams", headers=sh)).json() == []
    assert (
        await client.get(f"/api/v1/exams/{exam_id}/student-exam", headers=sh)
    ).status_code == 404
    assert (
        await client.post(f"/api/v1/exams/{exam_id}/attempts", headers=sh)
    ).status_code == 404

    pub = await client.post(f"/api/v1/exams/{exam_id}/draft/publish", headers=th)
    assert pub.status_code == 200, pub.text
    assert pub.json()["status"] == "published"
    listed = await client.get(f"/api/v1/courses/{cid}/student-exams", headers=sh)
    assert [row["id"] for row in listed.json()] == [exam_id]
    assert "status" not in listed.json()[0]
    assert (
        await client.post(f"/api/v1/exams/{exam_id}/attempts", headers=sh)
    ).status_code == 201


async def test_generation_stale_job_is_ignored(client) -> None:
    _, th, cid = await teacher_with_course(client, "gen_stale@x.com")
    lesson_id = await _seed_sources(client, th, cid)
    provider = _provider(
        _batch(
            {
                "type": "mcq",
                "prompt": "q",
                "options": ["a", "b"],
                "correct_index": 0,
                "source_refs": ["S1"],
            }
        )
    )
    started = await _start(
        client,
        th,
        cid,
        scope="lesson",
        lesson_ids=[lesson_id],
        specs=[{"type": "mcq", "count": 1, "score": 2}],
    )
    gen_id = started.json()["id"]
    await create_llm_key(secret=SECRET, provider=LlmProvider.groq)
    async with open_db_session() as db:
        await process_exam_generation(
            db,
            generation_id=gen_id,
            job_id=str(uuid.uuid4()),
            clients={"groq": provider},
        )
    status = (
        await client.get(
            f"/api/v1/courses/{cid}/exams/generations/{gen_id}", headers=th
        )
    ).json()
    assert status["status"] == "processing"
    assert len(provider.ops) == 0
