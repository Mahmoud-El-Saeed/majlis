"""Celery entrypoints for book mapping and indexing (ticket 03).

Same discipline as transcription: each task builds and disposes its own
async engine inside its own event loop.
"""

import asyncio
import logging

from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import get_settings
from app.core.database import build_engine
from app.core.llm.providers import build_provider_clients
from app.core.vector_store import build_vector_store
from app.services.book_mapping import process_book_mapping
from app.services.knowledge import process_index_lesson
from app.worker.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="knowledge.map_book_passages", bind=True, max_retries=0)
def map_book_passages(self, lesson_id: str, job_id: str) -> None:
    asyncio.run(_run_mapping(lesson_id, job_id))


@celery_app.task(name="knowledge.index_lesson", bind=True, max_retries=0)
def index_lesson(self, lesson_id: str, job_id: str) -> None:
    asyncio.run(_run_indexing(lesson_id, job_id))


async def _run_mapping(lesson_id: str, job_id: str) -> None:
    engine = build_engine()
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as db:
            await process_book_mapping(
                db,
                lesson_id=lesson_id,
                job_id=job_id,
                clients=build_provider_clients(),
            )
    finally:
        await engine.dispose()


async def _run_indexing(lesson_id: str, job_id: str) -> None:
    settings = get_settings()
    engine = build_engine()
    factory = async_sessionmaker(engine, expire_on_commit=False)
    vectors = build_vector_store(settings.QDRANT_URL, settings.QDRANT_API_KEY)
    try:
        async with factory() as db:
            await process_index_lesson(
                db,
                lesson_id=lesson_id,
                job_id=job_id,
                clients=build_provider_clients(),
                vectors=vectors,
            )
    finally:
        await vectors.close()
        await engine.dispose()
