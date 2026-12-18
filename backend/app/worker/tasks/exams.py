"""Celery entrypoint for one AI exam-generation job (ticket 05).

Same discipline as the knowledge tasks: each task owns its async engine and
provider clients inside its own event loop.
"""

import asyncio
import logging

from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.database import build_engine
from app.core.llm.providers import build_provider_clients
from app.services.exam_generation import process_exam_generation
from app.worker.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="exams.generate", bind=True, max_retries=0)
def generate_exam(self, generation_id: str, job_id: str) -> None:
    asyncio.run(_run_generation(generation_id, job_id))


async def _run_generation(generation_id: str, job_id: str) -> None:
    engine = build_engine()
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as db:
            await process_exam_generation(
                db,
                generation_id=generation_id,
                job_id=job_id,
                clients=build_provider_clients(),
            )
    finally:
        await engine.dispose()
