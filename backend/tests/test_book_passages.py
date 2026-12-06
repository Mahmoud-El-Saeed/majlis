"""Ticket 03: Book passages + Explanation links at the Knowledge core seam.

The mapping workflow is exercised through `process_book_mapping` with a fake
structured-output provider (no network); the review endpoints through the
API with the recording queue fake. Students never see passages at all.
"""

import re
import uuid

from sqlalchemy import select, update

from app.core.llm.providers import ProviderOp, ProviderResult
from app.models.lesson import Lesson
from app.models.user import Role
from app.services.book_mapping import (
    PassageAssignment,
    PassageAssignments,
    process_book_mapping,
    split_book_text,
)
from tests.fakes import FakeProviderClient
from tests.helpers import (
    create_llm_key,
    create_user_in_db,
    enroll_approved,
    login,
    open_db_session,
    seed_captions_in_db,
)

BOOK_TEXT = "الفقرة الأولى عن التوحيد.\n\nالفقرة الثانية عن الصلاة."


async def _book_course(client, email: str = "sheikh-passages@example.com"):
    await create_user_in_db(email, "password123", role=Role.teacher)
    tokens = await login(client, email, "password123")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    r = await client.post(
        "/api/v1/courses",
        json={"title": "شرح كتاب", "book_title": "كتاب التوحيد"},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    return headers, r.json()["id"]


async def _lesson_with_captions(client, headers, course_id, *, book_text=BOOK_TEXT):
    r = await client.post(
        f"/api/v1/courses/{course_id}/lessons",
        json={
            "title": "درس التوحيد",
            "transcript_book": book_text,
            "pages_from": 90,
            "pages_to": 100,
        },
        headers=headers,
    )
    assert r.status_code == 201, r.text
    lesson_id = r.json()["id"]
    await seed_captions_in_db(
        lesson_id,
        [(0, 1500, "بدأ الشيخ بشرح التوحيد"), (2000, 3500, "ثم انتقل إلى الصلاة")],
    )
    return lesson_id


def _mapping_provider(fake: FakeProviderClient | None = None) -> FakeProviderClient:
    """Structured fake: links passage 0 to the first segment id in the prompt,
    with pages deliberately out of range to prove clamping."""

    def handler(op: ProviderOp, _key: str) -> ProviderResult:
        assert op.schema is PassageAssignments
        found = re.search(r"[0-9a-f]{8}-[0-9a-f-]{27,}", op.text)
        seg_id = found.group(0) if found else ""
        return ProviderResult(
            structured=PassageAssignments(
                assignments=[
                    PassageAssignment(
                        passage_index=0,
                        page_from=999,
                        page_to=1000,
                        caption_segment_ids=[seg_id, "not-a-real-segment"],
                    )
                ]
            )
        )

    return fake or FakeProviderClient(handler=handler)


async def _run_mapping(lesson_id: str, clients: dict) -> None:
    await create_llm_key(secret="gsk_mapping-secret-1234")
    async with open_db_session() as db:
        lesson = (
            await db.execute(select(Lesson).where(Lesson.id == uuid.UUID(lesson_id)))
        ).scalars().first()
        job_id = uuid.uuid4()
        await db.execute(
            update(Lesson)
            .where(Lesson.id == lesson.id)
            .values(passage_status="processing", passage_job_id=job_id)
        )
        await db.commit()
    async with open_db_session() as db:
        await process_book_mapping(
            db, lesson_id=lesson_id, job_id=str(job_id), clients=clients
        )


def test_split_book_text_is_verbatim_paragraphs() -> None:
    passages = split_book_text(BOOK_TEXT, 1500)
    assert passages == [
        "الفقرة الأولى عن التوحيد.",
        "الفقرة الثانية عن الصلاة.",
    ]


async def test_mapping_creates_passages_links_and_clamps_pages(client) -> None:
    headers, course_id = await _book_course(client)
    lesson_id = await _lesson_with_captions(client, headers, course_id)

    await _run_mapping(lesson_id, {"groq": _mapping_provider()})

    r = await client.get(f"/api/v1/lessons/{lesson_id}/book-passages", headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["passage_status"] == "ready"
    assert body["passages_reviewed_at"] is None
    assert [p["text"] for p in body["passages"]] == [
        "الفقرة الأولى عن التوحيد.",
        "الفقرة الثانية عن الصلاة.",
    ]
    first, second = body["passages"]
    # Out-of-range pages (999-1000) clamp back to the lesson range.
    assert (first["page_from"], first["page_to"]) == (90, 100)
    assert len(first["links"]) == 1
    assert first["links"][0]["start_ms"] == 0
    assert second["links"] == []


async def test_mapping_failure_status_when_output_unstructured(client) -> None:
    headers, course_id = await _book_course(client)
    lesson_id = await _lesson_with_captions(client, headers, course_id)
    await _run_mapping(lesson_id, {"groq": FakeProviderClient()})

    r = await client.get(f"/api/v1/lessons/{lesson_id}/book-passages", headers=headers)
    assert r.json()["passage_status"] == "failed"
    assert r.json()["passage_error"] == "mapping_failed"
    assert r.json()["passages"] == []


async def test_generate_endpoint_enqueues_once_and_conflicts(client, fake_knowledge_queue) -> None:
    headers, course_id = await _book_course(client)
    lesson_id = await _lesson_with_captions(client, headers, course_id)

    r = await client.post(
        f"/api/v1/lessons/{lesson_id}/book-passages/generate", headers=headers
    )
    assert r.status_code == 200, r.text
    assert r.json()["passage_status"] == "processing"
    assert fake_knowledge_queue.mapping_jobs[0][0] == lesson_id

    again = await client.post(
        f"/api/v1/lessons/{lesson_id}/book-passages/generate", headers=headers
    )
    assert again.status_code == 409
    assert len(fake_knowledge_queue.mapping_jobs) == 1


async def test_generate_requires_book_text_and_ready_captions(client) -> None:
    headers, course_id = await _book_course(client)
    r = await client.post(
        f"/api/v1/courses/{course_id}/lessons",
        json={"title": "بلا كتاب"},
        headers=headers,
    )
    lesson_id = r.json()["id"]

    no_book = await client.post(
        f"/api/v1/lessons/{lesson_id}/book-passages/generate", headers=headers
    )
    assert no_book.status_code == 409

    await seed_captions_in_db(lesson_id, [(0, 1000, "نص")])
    async with open_db_session() as db:
        await db.execute(
            update(Lesson)
            .where(Lesson.id == uuid.UUID(lesson_id))
            .values(transcript_book=BOOK_TEXT, transcription_status="pending")
        )
        await db.commit()
    not_ready = await client.post(
        f"/api/v1/lessons/{lesson_id}/book-passages/generate", headers=headers
    )
    assert not_ready.status_code == 409


async def test_review_links_replaces_set_and_enqueues_index(
    client, fake_knowledge_queue
) -> None:
    headers, course_id = await _book_course(client)
    lesson_id = await _lesson_with_captions(client, headers, course_id)
    await _run_mapping(lesson_id, {"groq": _mapping_provider()})

    body = (
        await client.get(
            f"/api/v1/lessons/{lesson_id}/book-passages", headers=headers
        )
    ).json()
    second_passage = body["passages"][1]["id"]
    captions = (
        await client.get(f"/api/v1/lessons/{lesson_id}/captions", headers=headers)
    ).json()
    second_segment = captions["segments"][1]["id"]

    r = await client.put(
        f"/api/v1/lessons/{lesson_id}/explanation-links",
        json={
            "links": [
                {"passage_id": second_passage, "segment_id": second_segment}
            ]
        },
        headers=headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["passages_reviewed_at"] is not None
    assert r.json()["passages"][1]["links"][0]["source"] == "teacher"
    assert r.json()["passages"][0]["links"] == []
    assert fake_knowledge_queue.indexing_jobs[-1][0] == lesson_id

    bad = await client.put(
        f"/api/v1/lessons/{lesson_id}/explanation-links",
        json={
            "links": [
                {"passage_id": second_passage, "segment_id": str(uuid.uuid4())}
            ]
        },
        headers=headers,
    )
    assert bad.status_code == 404


async def test_book_edit_clears_review(client, fake_knowledge_queue) -> None:
    headers, course_id = await _book_course(client)
    lesson_id = await _lesson_with_captions(client, headers, course_id)
    await _run_mapping(lesson_id, {"groq": _mapping_provider()})
    body = (
        await client.get(
            f"/api/v1/lessons/{lesson_id}/book-passages", headers=headers
        )
    ).json()
    first = body["passages"][0]
    assert first["links"]
    seg_id = first["links"][0]["segment_id"]
    reviewed = await client.put(
        f"/api/v1/lessons/{lesson_id}/explanation-links",
        json={"links": [{"passage_id": first["id"], "segment_id": seg_id}]},
        headers=headers,
    )
    assert reviewed.json()["passages_reviewed_at"] is not None

    jobs_before = len(fake_knowledge_queue.indexing_jobs)
    edited = await client.put(
        f"/api/v1/lessons/{lesson_id}",
        json={"transcript_book": "نص كتاب معدّل بالكامل."},
        headers=headers,
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["passages_reviewed_at"] is None
    # Stale book chunks are purged by the reindex this edit enqueues.
    assert len(fake_knowledge_queue.indexing_jobs) == jobs_before + 1


async def test_students_cannot_read_passages(client) -> None:
    headers, course_id = await _book_course(client)
    lesson_id = await _lesson_with_captions(client, headers, course_id)
    await create_user_in_db(
        "student-passages@example.com", "password123", role=Role.student
    )
    tokens = await login(client, "student-passages@example.com", "password123")
    student_h = {"Authorization": f"Bearer {tokens['access_token']}"}
    await enroll_approved(client, headers, course_id, student_h)

    r = await client.get(
        f"/api/v1/lessons/{lesson_id}/book-passages", headers=student_h
    )
    assert r.status_code == 403
    lesson_view = await client.get(f"/api/v1/lessons/{lesson_id}", headers=student_h)
    assert lesson_view.json()["passage_status"] == "pending"
    assert lesson_view.json()["passages_reviewed_at"] is None
