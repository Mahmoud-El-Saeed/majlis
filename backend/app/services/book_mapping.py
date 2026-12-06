"""Book passages + Explanation links (ticket 03): deterministic verbatim
split of the pasted book text, then a Pydantic-structured LLM pass that only
assigns page references and candidate caption segments per passage.

The worker boundary mirrors transcription: claim by job id, work, finalize
under the row lock, persist failures. Proposed links never reach retrieval:
book chunks are indexed only after the teacher saves reviewed links
(`passages_reviewed_at`), which also enqueues a per-lesson reindex.
"""

import logging
import re
import uuid
from collections.abc import Mapping

from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.knowledge_errors import MappingOutputError
from app.core.knowledge_queue import KnowledgeQueue
from app.core.llm.providers import ProviderClient, ProviderOp, UnsupportedOperation
from app.models.knowledge import (
    BookPassage,
    ExplanationLink,
    ExplanationLinkSource,
)
from app.models.lesson import (
    CaptionSegment,
    KnowledgeErrorCode,
    Lesson,
    PassageStatus,
    TranscriptionStatus,
)
from app.models.llm_key import LlmProvider, LlmPurpose
from app.models.user import User
from app.schemas.knowledge import (
    BookPassageOut,
    BookPassagesOut,
    ExplanationLinkIn,
    ExplanationLinkOut,
    to_knowledge_status,
)
from app.services.knowledge import mark_passages_stale, queue_lesson_index
from app.services.llm_key_service import (
    LlmCallFailed,
    LlmKeyError,
    LlmUnavailable,
    call_with_key,
    model_for,
)
from app.services.storage import load_authorized

logger = logging.getLogger(__name__)

_LINK_INSTRUCTIONS = (
    "أنت مساعد يربط نص الكتاب بشرائح التفريغ الصوتي المرقمة. أمامك مقاطع من الكتاب "
    "ومقاطع تفريغ (لكلٍّ معرّف ووقت). لكل مقطع كتاب حدّد: رقم الصفحة إن ظهر في النص "
    "وإلا اتركه فارغًا، ومعرّفات مقاطع التفريغ التي شرح فيها الشيخ هذا المقطع "
    "بالفعل (واحد أو أكثر إن تكرر الشرح). لا تخترع معرّفات غير موجودة."
)


class BookMappingError(Exception):
    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


class BookMappingConflict(BookMappingError):
    pass


class BookMappingNotFound(BookMappingError):
    pass




class PassageAssignment(BaseModel):
    """One passage's structured assignment from the linking model."""

    passage_index: int
    page_from: int | None = None
    page_to: int | None = None
    caption_segment_ids: list[str] = []


class PassageAssignments(BaseModel):
    assignments: list[PassageAssignment]


def split_book_text(text: str, max_chars: int) -> list[str]:
    """Verbatim split: paragraphs, then sentences, then hard word windows."""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    passages: list[str] = []
    for paragraph in paragraphs:
        if len(paragraph) <= max_chars:
            passages.append(paragraph)
            continue
        sentences = [s.strip() for s in re.split(r"(?<=[.!؟?])\s+", paragraph) if s.strip()]
        buffer = ""
        for sentence in sentences:
            while len(sentence) > max_chars:
                if buffer:
                    passages.append(buffer)
                    buffer = ""
                cut = sentence.rfind(" ", 0, max_chars)
                cut = cut if cut > 0 else max_chars
                passages.append(sentence[:cut].strip())
                sentence = sentence[cut:].strip()
            if buffer and len(buffer) + 1 + len(sentence) > max_chars:
                passages.append(buffer)
                buffer = sentence
            else:
                buffer = f"{buffer} {sentence}".strip()
        if buffer:
            passages.append(buffer)
    return [p for p in passages if p]


def _mmss(ms: int) -> str:
    total = max(0, ms) // 1000
    return f"{total // 60:02d}:{total % 60:02d}"


def _link_prompt(
    batch: list[tuple[int, str]],
    segments: list[CaptionSegment],
    lesson: Lesson,
) -> str:
    segment_lines = "\n".join(
        f"{seg.id} | #{seg.position} | {_mmss(seg.start_ms)} | {seg.text[:240]}"
        for seg in segments
    )
    passage_lines = "\n".join(f"[{index}] {text}" for index, text in batch)
    pages = (
        f"نطاق صفحات الدرس: {lesson.pages_from} - {lesson.pages_to}"
        if lesson.pages_from is not None or lesson.pages_to is not None
        else "نطاق صفحات الدرس: غير محدد"
    )
    return (
        f"{_LINK_INSTRUCTIONS}\n\n{pages}\n\n"
        f"مقاطع التفريغ:\n{segment_lines}\n\nمقاطع الكتاب:\n{passage_lines}"
    )


def _uid(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return None


async def _claim(db: AsyncSession, lesson_id: uuid.UUID, job_id: str) -> Lesson | None:
    lesson = (
        await db.execute(select(Lesson).where(Lesson.id == lesson_id))
    ).scalars().first()
    if lesson is None:
        return None
    if lesson.passage_status != PassageStatus.processing:
        return None
    if lesson.passage_job_id is None or str(lesson.passage_job_id) != job_id:
        return None
    return lesson


async def _mark_failed(
    db: AsyncSession, lesson_id: uuid.UUID, job_id: str, code: KnowledgeErrorCode
) -> None:
    try:
        await db.rollback()
        lesson = (
            await db.execute(
                select(Lesson).where(Lesson.id == lesson_id).with_for_update()
            )
        ).scalars().first()
        if lesson is None:
            return
        if (
            lesson.passage_status != PassageStatus.processing
            or str(lesson.passage_job_id) != job_id
        ):
            return
        lesson.passage_status = PassageStatus.failed
        lesson.passage_error = code
        await db.commit()
    except Exception:
        logger.exception("Could not persist mapping failure for lesson %s", lesson_id)


def _clamp_pages(
    lesson: Lesson, page_from: int | None, page_to: int | None
) -> tuple[int | None, int | None]:
    lo, hi = lesson.pages_from, lesson.pages_to
    if lo is None and hi is None:
        if page_from is not None and page_to is not None and page_from > page_to:
            return page_from, page_from
        return page_from, page_to
    start = page_from if page_from is not None else lo
    end = page_to if page_to is not None else hi
    if lo is not None:
        start = max(start or lo, lo)
    if hi is not None:
        end = min(end or hi, hi)
    if start is not None and end is not None and start > end:
        return lo, hi
    return start, end


async def process_book_mapping(
    db: AsyncSession,
    *,
    lesson_id: str,
    job_id: str,
    clients: Mapping[str, ProviderClient],
) -> None:
    """Run one claimed mapping job. Expected failures are persisted, never raised."""
    settings = get_settings()
    lesson_uid = _uid(lesson_id)
    if lesson_uid is None:
        return
    lesson = await _claim(db, lesson_uid, job_id)
    if lesson is None:
        return

    failure: KnowledgeErrorCode | None = None
    try:
        if not lesson.transcript_book.strip():
            raise MappingOutputError("lesson has no book text")
        segments = list(
            (
                await db.execute(
                    select(CaptionSegment)
                    .where(CaptionSegment.lesson_id == lesson.id)
                    .order_by(CaptionSegment.position)
                )
            )
            .scalars()
            .all()
        )
        if not segments:
            raise MappingOutputError("lesson has no caption segments")
        texts = split_book_text(lesson.transcript_book, settings.PASSAGE_MAX_CHARS)
        if not texts:
            raise MappingOutputError("book text produced no passages")

        segment_ids = {str(seg.id) for seg in segments}
        assignments: dict[int, PassageAssignment] = {}
        batch_size = max(1, settings.PASSAGE_LINK_BATCH_SIZE)
        for start in range(0, len(texts), batch_size):
            batch = list(enumerate(texts))[start : start + batch_size]
            prompt = _link_prompt(batch, segments, lesson)
            model_name = model_for(LlmProvider.groq, "fast")
            call = await call_with_key(
                db,
                LlmProvider.groq,
                clients,
                purpose=LlmPurpose.generation,
                build_op=lambda key, prompt=prompt, model_name=model_name: ProviderOp(
                    kind="chat",
                    model=model_name,
                    text=prompt,
                    max_tokens=settings.CORRECTION_MAX_TOKENS,
                    timeout_sec=settings.RAG_ANSWER_HTTP_TIMEOUT_SEC,
                    temperature=0.0,
                    schema=PassageAssignments,
                ),
            )
            structured = call.result.structured
            if not isinstance(structured, PassageAssignments):
                raise MappingOutputError("linking output is not structured")
            for assignment in structured.assignments:
                assignments.setdefault(assignment.passage_index, assignment)

        locked = (
            await db.execute(
                select(Lesson).where(Lesson.id == lesson.id).with_for_update()
            )
        ).scalars().first()
        if (
            locked is None
            or locked.passage_status != PassageStatus.processing
            or str(locked.passage_job_id) != job_id
        ):
            return
        await db.execute(
            delete(BookPassage).where(BookPassage.lesson_id == locked.id)
        )
        await db.flush()
        for position, text in enumerate(texts):
            assignment = assignments.get(position)
            page_from, page_to = _clamp_pages(
                locked,
                assignment.page_from if assignment else None,
                assignment.page_to if assignment else None,
            )
            passage = BookPassage(
                lesson_id=locked.id,
                position=position,
                text=text,
                page_from=page_from,
                page_to=page_to,
            )
            db.add(passage)
            await db.flush()
            seen: set[str] = set()
            for raw_id in assignment.caption_segment_ids if assignment else []:
                if raw_id in seen or raw_id not in segment_ids:
                    continue
                seen.add(raw_id)
                db.add(
                    ExplanationLink(
                        passage_id=passage.id,
                        caption_segment_id=uuid.UUID(raw_id),
                        source=ExplanationLinkSource.ai_proposed,
                    )
                )
        locked.passage_status = PassageStatus.ready
        locked.passage_error = None
        mark_passages_stale(locked)
        await db.commit()
    except LlmUnavailable:
        logger.exception("No mapping key is available for lesson %s", lesson_uid)
        failure = KnowledgeErrorCode.mapping_quota_exceeded
    except (LlmCallFailed, LlmKeyError, UnsupportedOperation, MappingOutputError):
        logger.exception("Book mapping failed for lesson %s", lesson_uid)
        failure = KnowledgeErrorCode.mapping_failed
    except Exception:
        logger.exception("Unexpected book mapping failure for lesson %s", lesson_uid)
        failure = KnowledgeErrorCode.mapping_failed

    if failure is not None:
        await _mark_failed(db, lesson_uid, job_id, failure)


async def start_mapping(
    db: AsyncSession,
    actor: User,
    lesson_id: str,
    queue: KnowledgeQueue,
) -> Lesson:
    """Enqueue exactly one mapping job (writer only, row-locked claim)."""
    lesson, _course = await load_authorized(db, actor, lesson_id, need_write=True, lock=True)
    if not lesson.transcript_book.strip():
        raise BookMappingConflict("Lesson has no book text to map.")
    if lesson.transcription_status != TranscriptionStatus.ready:
        raise BookMappingConflict("Captions are not ready to map book passages.")
    if lesson.passage_status == PassageStatus.processing:
        raise BookMappingConflict("Book passage mapping is already running.")
    job_id = uuid.uuid4()
    lesson.passage_job_id = job_id
    lesson.passage_status = PassageStatus.processing
    lesson.passage_error = None
    await db.commit()
    await db.refresh(lesson)
    try:
        await queue.enqueue_mapping(str(lesson.id), str(job_id))
    except Exception:
        logger.exception("Could not enqueue book mapping for lesson %s", lesson.id)
        lesson.passage_status = PassageStatus.failed
        lesson.passage_error = KnowledgeErrorCode.mapping_failed
        await db.commit()
        await db.refresh(lesson)
    return lesson


async def _passages_out(db: AsyncSession, lesson: Lesson) -> BookPassagesOut:
    passages = list(
        (
            await db.execute(
                select(BookPassage)
                .where(BookPassage.lesson_id == lesson.id)
                .order_by(BookPassage.position)
            )
        )
        .scalars()
        .all()
    )
    links_by_passage: dict[uuid.UUID, list[ExplanationLink]] = {}
    if passages:
        links = list(
            (
                await db.execute(
                    select(ExplanationLink).where(
                        ExplanationLink.passage_id.in_([p.id for p in passages])
                    )
                )
            )
            .scalars()
            .all()
        )
        for link in links:
            links_by_passage.setdefault(link.passage_id, []).append(link)
    segments_by_id: dict[uuid.UUID, CaptionSegment] = {}
    segment_ids = {link.caption_segment_id for ls in links_by_passage.values() for link in ls}
    if segment_ids:
        rows = list(
            (
                await db.execute(
                    select(CaptionSegment).where(CaptionSegment.id.in_(segment_ids))
                )
            )
            .scalars()
            .all()
        )
        segments_by_id = {row.id: row for row in rows}

    out_passages: list[BookPassageOut] = []
    for passage in passages:
        link_outs: list[ExplanationLinkOut] = []
        for link in links_by_passage.get(passage.id, []):
            seg = segments_by_id.get(link.caption_segment_id)
            if seg is None:
                continue
            link_outs.append(
                ExplanationLinkOut(
                    segment_id=str(seg.id),
                    source=str(link.source),
                    position=seg.position,
                    start_ms=seg.start_ms,
                    end_ms=seg.end_ms,
                    text=seg.text,
                )
            )
        link_outs.sort(key=lambda item: item.position)
        out_passages.append(
            BookPassageOut(
                id=str(passage.id),
                position=passage.position,
                text=passage.text,
                page_from=passage.page_from,
                page_to=passage.page_to,
                links=link_outs,
            )
        )
    status = to_knowledge_status(lesson)
    return BookPassagesOut(**status.model_dump(), passages=out_passages)


async def get_passages(db: AsyncSession, actor: User, lesson_id: str) -> BookPassagesOut:
    lesson, _course = await load_authorized(db, actor, lesson_id, need_write=True)
    return await _passages_out(db, lesson)


async def replace_explanation_links(
    db: AsyncSession,
    actor: User,
    lesson_id: str,
    links: list[ExplanationLinkIn],
    queue: KnowledgeQueue,
) -> BookPassagesOut:
    """Replace-all reviewed link set (caption-edit semantics). Saving marks
    the passages reviewed and enqueues a per-lesson reindex."""
    from datetime import UTC, datetime

    lesson, _course = await load_authorized(db, actor, lesson_id, need_write=True, lock=True)
    passages = list(
        (
            await db.execute(
                select(BookPassage).where(BookPassage.lesson_id == lesson.id)
            )
        )
        .scalars()
        .all()
    )
    passage_ids = {p.id for p in passages}
    segment_rows = list(
        (
            await db.execute(
                select(CaptionSegment).where(CaptionSegment.lesson_id == lesson.id)
            )
        )
        .scalars()
        .all()
    )
    segment_ids = {s.id for s in segment_rows}

    wanted: list[tuple[uuid.UUID, uuid.UUID]] = []
    seen: set[tuple[uuid.UUID, uuid.UUID]] = set()
    for link in links:
        pid = _uid(link.passage_id)
        if pid is None or pid not in passage_ids:
            raise BookMappingNotFound("Book passage not found.")
        sid = _uid(link.segment_id)
        if sid is None or sid not in segment_ids:
            raise BookMappingNotFound("Caption segment not found.")
        pair = (pid, sid)
        if pair not in seen:
            seen.add(pair)
            wanted.append(pair)

    existing: list[ExplanationLink] = []
    if passage_ids:
        existing = list(
            (
                await db.execute(
                    select(ExplanationLink).where(
                        ExplanationLink.passage_id.in_(passage_ids)
                    )
                )
            )
            .scalars()
            .all()
        )
    origin = {(item.passage_id, item.caption_segment_id): item.source for item in existing}

    if passage_ids:
        await db.execute(
            delete(ExplanationLink).where(
                ExplanationLink.passage_id.in_(passage_ids)
            )
        )
    for pid, sid in wanted:
        db.add(
            ExplanationLink(
                passage_id=pid,
                caption_segment_id=sid,
                source=origin.get((pid, sid), ExplanationLinkSource.teacher),
            )
        )
    lesson.passages_reviewed_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(lesson)
    await queue_lesson_index(db, lesson, queue)
    return await _passages_out(db, lesson)
