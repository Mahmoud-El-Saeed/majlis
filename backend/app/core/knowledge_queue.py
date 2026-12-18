"""Knowledge queue seam (ticket 03): the API enqueues, tests record.

Mirrors `transcription_queue`: Celery's ``delay`` is synchronous, so it runs
in a thread and never blocks the event loop.
"""

import asyncio
from typing import Protocol


class KnowledgeQueue(Protocol):
    async def enqueue_mapping(self, lesson_id: str, job_id: str) -> None: ...

    async def enqueue_indexing(self, lesson_id: str, job_id: str) -> None: ...

    async def enqueue_generation(self, generation_id: str, job_id: str) -> None: ...


class CeleryKnowledgeQueue:
    async def enqueue_mapping(self, lesson_id: str, job_id: str) -> None:
        from app.worker.tasks.knowledge import map_book_passages

        await asyncio.to_thread(map_book_passages.delay, lesson_id, job_id)

    async def enqueue_indexing(self, lesson_id: str, job_id: str) -> None:
        from app.worker.tasks.knowledge import index_lesson

        await asyncio.to_thread(index_lesson.delay, lesson_id, job_id)

    async def enqueue_generation(self, generation_id: str, job_id: str) -> None:
        from app.worker.tasks.exams import generate_exam

        await asyncio.to_thread(generate_exam.delay, generation_id, job_id)
