"""Ticket 03: indexing at the Knowledge core seam with fakes (no network).

Voice chunks come from the corrected captions, book chunks only after the
teacher reviewed links; raw transcript text never enters a payload.
"""

import uuid

from sqlalchemy import select, update

from app.core.llm.providers import ProviderOp, ProviderResult
from app.models.lesson import Lesson
from app.models.llm_key import LlmProvider, LlmPurpose, LlmUsageLog
from app.services.knowledge import process_index_lesson, queue_lesson_index
from tests.fakes import FakeProviderClient, FakeVectorStore
from tests.helpers import (
    create_llm_key,
    open_db_session,
)
from tests.test_book_passages import (
    _book_course,
    _lesson_with_captions,
    _mapping_provider,
    _run_mapping,
)


async def _prepare_reviewed(client, fake_knowledge_queue):
    headers, course_id = await _book_course(
        client, email="sheikh-index@example.com"
    )
    lesson_id = await _lesson_with_captions(client, headers, course_id)
    # A distinctive raw marker that must never be indexed.
    async with open_db_session() as db:
        await db.execute(
            update(Lesson)
            .where(Lesson.id == uuid.UUID(lesson_id))
            .values(transcript_raw="RAW-SECRET-MARKER")
        )
        await db.commit()
    await _run_mapping(lesson_id, {"groq": _mapping_provider()})
    body = (
        await client.get(
            f"/api/v1/lessons/{lesson_id}/book-passages", headers=headers
        )
    ).json()
    first = body["passages"][0]
    seg_id = first["links"][0]["segment_id"]
    await client.put(
        f"/api/v1/lessons/{lesson_id}/explanation-links",
        json={"links": [{"passage_id": first["id"], "segment_id": seg_id}]},
        headers=headers,
    )
    return headers, course_id, lesson_id


async def _claim_and_index(lesson_id, fake_vectors: FakeVectorStore):
    await create_llm_key(secret="AIza_index-secret-1234", provider=LlmProvider.gemini)
    embedder = FakeProviderClient()

    def embed_handler(op: ProviderOp, _key: str) -> ProviderResult:
        return ProviderResult(embedding=tuple([0.1] * (op.dimensions or 4)))

    embedder.handler = embed_handler
    async with open_db_session() as db:
        lesson = (
            await db.execute(select(Lesson).where(Lesson.id == uuid.UUID(lesson_id)))
        ).scalars().first()
        from tests.fakes import FakeKnowledgeQueue

        queue = FakeKnowledgeQueue()
        await queue_lesson_index(db, lesson, queue)
        job_id = queue.indexing_jobs[0][1]
    async with open_db_session() as db:
        await process_index_lesson(
            db,
            lesson_id=lesson_id,
            job_id=job_id,
            clients={"gemini": embedder},
            vectors=fake_vectors,
        )
    async with open_db_session() as db:
        return (
            await db.execute(select(Lesson).where(Lesson.id == uuid.UUID(lesson_id)))
        ).scalars().first()


async def test_indexing_stores_voice_and_reviewed_book_chunks(
    client, fake_knowledge_queue, fake_vector_store
) -> None:
    _headers, course_id, lesson_id = await _prepare_reviewed(
        client, fake_knowledge_queue
    )

    lesson = await _claim_and_index(lesson_id, fake_vector_store)

    assert lesson.index_status.value == "ready"
    assert lesson.index_error is None
    bucket = fake_vector_store.collections[f"course_{uuid.UUID(course_id).hex}"]
    payloads = [payload for _vec, payload in bucket.values()]
    sources = sorted(p["source_type"] for p in payloads)
    assert sources == ["book", "book", "voice"]
    book = [p for p in payloads if p["source_type"] == "book"][0]
    assert book["pages_from"] == 90
    assert book["passage_id"]
    assert book["start_ms"] == 0
    voice = [p for p in payloads if p["source_type"] == "voice"][0]
    assert voice["caption_segment_ids"]
    assert voice["start_ms"] == 0
    assert all("RAW-SECRET-MARKER" not in p["text"] for p in payloads)
    assert all(p["lesson_id"] == lesson_id for p in payloads)

    async with open_db_session() as db:
        rows = (
            (await db.execute(select(LlmUsageLog))).scalars().all()
        )
    assert any(r.purpose == LlmPurpose.embedding for r in rows)
    assert any(r.purpose == LlmPurpose.generation for r in rows)


async def test_unreviewed_book_passages_are_not_indexed(
    client, fake_knowledge_queue, fake_vector_store
) -> None:
    headers, course_id = await _book_course(
        client, email="sheikh-unreviewed@example.com"
    )
    lesson_id = await _lesson_with_captions(client, headers, course_id)
    await _run_mapping(lesson_id, {"groq": _mapping_provider()})
    # No review PUT: only voice may be indexed.
    async with open_db_session() as db:
        lesson = (
            await db.execute(select(Lesson).where(Lesson.id == uuid.UUID(lesson_id)))
        ).scalars().first()
        assert lesson.passages_reviewed_at is None

    await _claim_and_index(lesson_id, fake_vector_store)

    bucket = fake_vector_store.collections[f"course_{uuid.UUID(course_id).hex}"]
    sources = [p["source_type"] for _v, p in bucket.values()]
    assert sources == ["voice"]


async def test_caption_edit_enqueues_reindex_and_stales_review(
    client, fake_knowledge_queue
) -> None:
    headers, course_id, lesson_id = await _prepare_reviewed(
        client, fake_knowledge_queue
    )
    before = len(fake_knowledge_queue.indexing_jobs)

    r = await client.put(
        f"/api/v1/lessons/{lesson_id}/captions",
        json={
            "segments": [
                {"start_ms": 0, "end_ms": 1000, "text": "نص معدّل"},
            ]
        },
        headers=headers,
    )
    assert r.status_code == 200, r.text
    assert len(fake_knowledge_queue.indexing_jobs) == before + 1

    lesson_r = await client.get(f"/api/v1/lessons/{lesson_id}", headers=headers)
    assert lesson_r.json()["passages_reviewed_at"] is None
    passages = (
        await client.get(
            f"/api/v1/lessons/{lesson_id}/book-passages", headers=headers
        )
    ).json()
    assert all(p["links"] == [] for p in passages["passages"])


async def test_lesson_delete_removes_points(
    client, fake_knowledge_queue, fake_vector_store
) -> None:
    headers, course_id, lesson_id = await _prepare_reviewed(
        client, fake_knowledge_queue
    )
    await _claim_and_index(lesson_id, fake_vector_store)
    name = f"course_{uuid.UUID(course_id).hex}"
    assert fake_vector_store.collections[name]

    r = await client.delete(f"/api/v1/lessons/{lesson_id}", headers=headers)
    assert r.status_code == 204
    assert fake_vector_store.collections[name] == {}


async def test_indexing_without_any_content_is_ready_empty(
    client, fake_vector_store
) -> None:
    headers, course_id = await _book_course(
        client, email="sheikh-empty@example.com"
    )
    r = await client.post(
        f"/api/v1/courses/{course_id}/lessons",
        json={"title": "فارغ"},
        headers=headers,
    )
    lesson_id = r.json()["id"]
    lesson = await _claim_and_index(lesson_id, fake_vector_store)
    assert lesson.index_status.value == "ready"
    name = f"course_{uuid.UUID(course_id).hex}"
    assert fake_vector_store.collections.get(name, {}) == {}
