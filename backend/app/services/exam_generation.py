"""AI exam generation (ticket 05): a LangGraph workflow that drafts an Exam
from a scoped course's own Book passages, Explanation links and corrected
Transcript (voice), validated against a strict schema before persistence.

The workflow is deliberately explicit (`StateGraph` with real branching on
"has source content" and "has valid questions") and stays behind the existing
Assessment authoring seam. Provider calls go through the vault; the durable job
row is claimed by `job_id` and only a successful run creates the draft Exam.
"""

import logging
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, TypeGuard

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from typing_extensions import TypedDict

from app.core.config import get_settings
from app.core.knowledge_queue import KnowledgeQueue
from app.core.llm.providers import ProviderClient, UnsupportedOperation
from app.models.course import Course
from app.models.exam import Exam, ExamStatus, ShowResultMode
from app.models.exam_generation import (
    ExamDifficulty,
    ExamGeneration,
    ExamGenerationErrorCode,
    ExamGenerationScope,
    ExamGenerationStatus,
)
from app.models.knowledge import BookPassage, ExplanationLink
from app.models.lesson import CaptionSegment, Lesson
from app.models.llm_key import LlmProvider
from app.models.question import Question, QuestionType
from app.models.user import User
from app.repositories.course_repository import course_repository
from app.schemas.exams import ExamGenerationIn
from app.services.course_service import can_write
from app.services.exam_service import (
    ExamError,
    ExamForbidden,
    ExamNotFound,
)
from app.services.llm_key_service import (
    LlmCallFailed,
    LlmKeyError,
    LlmUnavailable,
    model_for,
)

logger = logging.getLogger(__name__)


class ExamGenerationError(ExamError):
    pass


class ExamGenerationNotFound(ExamGenerationError):
    pass


class ExamGenerationUnavailable(ExamGenerationError):
    pass


class GenerationOutputError(Exception):
    pass


class GeneratedQuestionCandidate(BaseModel):
    """Provider-facing item shape: fields stay optional so one malformed
    question is dropped individually instead of failing the whole batch."""

    type: str | None = None
    prompt: str | None = None
    options: list[str] | None = None
    correct_index: int | None = None
    correct_answer: bool | None = None
    source_refs: list[str] | None = None


class GeneratedQuestionBatch(BaseModel):
    """Structured-output envelope; each item is strictly validated after parse."""

    questions: list[GeneratedQuestionCandidate] = []


class ValidatedGeneratedQuestion(BaseModel):
    type: Literal["mcq", "tf", "essay"]
    prompt: str
    options: list[str] | None = None
    correct_index: int | None = None
    correct_answer: bool | None = None
    max_score: int
    source_refs: list[str] = []
    position: int = 0


@dataclass(frozen=True)
class QuestionSpec:
    type: str
    count: int
    score: int


@dataclass(frozen=True)
class GenerationConfig:
    scope: ExamGenerationScope
    lesson_ids: list[uuid.UUID]
    specs: list[QuestionSpec]
    difficulty: str
    example_questions: str | None
    language: str
    title: str | None


@dataclass(frozen=True)
class SourceBlock:
    ref: str
    lesson_id: uuid.UUID
    lesson_title: str
    source_type: str
    text: str
    page_from: int | None = None
    page_to: int | None = None


class GenerationState(TypedDict, total=False):
    sources: list[SourceBlock]
    raw_batch: GeneratedQuestionBatch | None
    questions: list[ValidatedGeneratedQuestion]
    error_code: ExamGenerationErrorCode | None


_SYSTEM_INSTRUCTIONS = (
    "أنت معلّم يكتب أسئلة اختبار من محتوى درس. استخدم المصادر المرقمة أدناه حصريًا، "
    "ولا تستند إلى أي معرفة خارجها. لكل سؤال اذكر في source_refs معرّفات المصادر "
    "(مثل S1) التي بُني عليها السؤال. أعد الأسئلة وفق المخطط المطلوب فقط. "
    "لا تكرر الأسئلة، ووزّعها على الأنواع المطلوبة بالأعداد والدرجات المحددة."
)


def _uid(value: object) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return None


def _normalize_specs(specs: list[dict]) -> list[QuestionSpec]:
    result: list[QuestionSpec] = []
    seen: set[str] = set()
    for raw in specs:
        qtype = str(raw.get("type", ""))
        if qtype in seen:
            raise ExamGenerationError("Each question type may appear only once.")
        seen.add(qtype)
        count = int(raw.get("count", 0))
        if count > 0:
            result.append(QuestionSpec(type=qtype, count=count, score=int(raw.get("score", 1))))
    if not result:
        raise ExamGenerationError("Choose at least one question type with a positive count.")
    return result


def _claimed_by(row: ExamGeneration | None, job_id: str) -> TypeGuard[ExamGeneration]:
    return (
        row is not None
        and row.status == ExamGenerationStatus.processing
        and str(row.job_id) == job_id
    )


def _config_from_generation(generation: ExamGeneration) -> GenerationConfig:
    return GenerationConfig(
        scope=generation.scope,
        lesson_ids=[uid for raw in (generation.lesson_ids or []) if (uid := _uid(raw))],
        specs=_normalize_specs(list(generation.specs or [])),
        difficulty=str(generation.difficulty),
        example_questions=generation.example_questions,
        language=generation.language,
        title=generation.title,
    )


async def _lessons_by_ids(
    db: AsyncSession, ids: list[uuid.UUID]
) -> list[Lesson]:
    if not ids:
        return []
    rows = list(
        (await db.execute(select(Lesson).where(Lesson.id.in_(ids)))).scalars().all()
    )
    by_id = {lesson.id: lesson for lesson in rows}
    return [by_id[i] for i in ids if i in by_id]


async def _scoped_lessons(
    db: AsyncSession, generation: ExamGeneration, config: GenerationConfig
) -> list[Lesson]:
    if config.scope == ExamGenerationScope.course:
        return list(
            (
                await db.execute(
                    select(Lesson)
                    .where(Lesson.course_id == generation.course_id)
                    .order_by(Lesson.created_at, Lesson.id)
                )
            )
            .scalars()
            .all()
        )
    return await _lessons_by_ids(db, config.lesson_ids)


async def _collect_lesson_blocks(
    db: AsyncSession, lesson: Lesson
) -> list[tuple[str, str, str, int | None, int | None, str]]:
    """Gather one lesson's sources as (lesson_id, lesson_title, source_type,
    page_from, page_to, text). Only corrected voice + stored book content."""
    blocks: list[tuple[str, str, str, int | None, int | None, str]] = []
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
    segments_by_id = {seg.id: seg for seg in segments}
    voice_text = (
        " ".join(seg.text.strip() for seg in segments if seg.text.strip())
        if segments
        else ""
    )
    if not voice_text and lesson.transcript_voice.strip():
        voice_text = lesson.transcript_voice.strip()
    if voice_text:
        blocks.append(
            (
                str(lesson.id),
                lesson.title,
                "voice",
                None,
                None,
                voice_text,
            )
        )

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
    if passages:
        links = list(
            (
                await db.execute(
                    select(ExplanationLink)
                    .join(
                        CaptionSegment,
                        ExplanationLink.caption_segment_id == CaptionSegment.id,
                    )
                    .where(ExplanationLink.passage_id.in_([p.id for p in passages]))
                    .order_by(CaptionSegment.position)
                )
            )
            .scalars()
            .all()
        )
        links_by_passage: dict[uuid.UUID, list[ExplanationLink]] = {}
        for link in links:
            links_by_passage.setdefault(link.passage_id, []).append(link)
        for passage in passages:
            text = passage.text.strip()
            if not text:
                continue
            linked_texts: list[str] = []
            for link in links_by_passage.get(passage.id, []):
                seg = segments_by_id.get(link.caption_segment_id)
                if seg is not None and seg.text.strip():
                    linked_texts.append(seg.text.strip())
            if linked_texts:
                text = f"{text}\n[شرح صوتي مرتبط: {' '.join(linked_texts)}]"
            blocks.append(
                (
                    str(lesson.id),
                    lesson.title,
                    "book",
                    passage.page_from,
                    passage.page_to,
                    text,
                )
            )
    return blocks


def _select_source_blocks(
    raw_blocks: list[tuple[str, str, str, int | None, int | None, str]],
    max_chars: int,
) -> list[SourceBlock]:
    """Bound the prompt deterministically while giving every lesson a chance."""
    by_lesson: dict[str, list[tuple[str, str, str, int | None, int | None, str]]] = {}
    lesson_order: list[str] = []
    for block in raw_blocks:
        lesson_id = block[0]
        if lesson_id not in by_lesson:
            by_lesson[lesson_id] = []
            lesson_order.append(lesson_id)
        by_lesson[lesson_id].append(block)

    selected: list[tuple[str, str, str, int | None, int | None, str]] = []
    remaining = max(1, max_chars)
    index = 0
    while remaining > 0:
        added_any = False
        for lesson_id in lesson_order:
            blocks = by_lesson[lesson_id]
            if index >= len(blocks):
                continue
            block = blocks[index]
            text = block[5]
            if len(text) > remaining:
                text = text[:remaining].rstrip()
            if text:
                selected.append((block[0], block[1], block[2], block[3], block[4], text))
                remaining -= len(text)
                added_any = True
            if remaining <= 0:
                break
        if not added_any:
            break
        index += 1
    result: list[SourceBlock] = []
    for position, block in enumerate(selected, start=1):
        lesson_uid = _uid(block[0]) or uuid.uuid4()
        result.append(
            SourceBlock(
                ref=f"S{position}",
                lesson_id=lesson_uid,
                lesson_title=block[1],
                source_type=block[2],
                text=block[5],
                page_from=block[3],
                page_to=block[4],
            )
        )
    return result


def _render_sources(sources: list[SourceBlock]) -> str:
    lines: list[str] = []
    for block in sources:
        meta = [f"lesson={block.lesson_title}", f"source={block.source_type}"]
        if block.page_from is not None or block.page_to is not None:
            meta.append(f"pages={block.page_from}-{block.page_to}")
        lines.append(f"[{block.ref}] {' | '.join(meta)}\n{block.text}")
    return "\n\n".join(lines)


def _build_prompt(config: GenerationConfig, sources: list[SourceBlock]) -> str:
    spec_lines = "\n".join(
        f"- {spec.type}: count={spec.count}, score={spec.score}" for spec in config.specs
    )
    example = (
        f"\nأمثلة على أسلوب الأسئلة المطلوبة:\n{config.example_questions.strip()}"
        if config.example_questions and config.example_questions.strip()
        else ""
    )
    return (
        f"{_SYSTEM_INSTRUCTIONS}\n\n"
        f"لغة الأسئلة: {config.language}\n"
        f"الصعوبة: {config.difficulty}\n"
        f"الأنواع والأعداد والدرجات:\n{spec_lines}{example}\n\n"
        "المصادر:\n"
        f"{_render_sources(sources)}"
    )


async def _mark_failed(
    db: AsyncSession, generation_id: uuid.UUID, job_id: str, code: ExamGenerationErrorCode
) -> None:
    try:
        await db.rollback()
        row = (
            await db.execute(
                select(ExamGeneration)
                .where(ExamGeneration.id == generation_id)
                .with_for_update()
            )
        ).scalars().first()
        if not _claimed_by(row, job_id):
            return
        row.status = ExamGenerationStatus.failed
        row.error = code
        row.completed_at = datetime.now(UTC)
        await db.commit()
    except Exception:
        logger.exception("Could not persist exam generation failure for %s", generation_id)


def _fallback_title(course: Course, lessons: list[Lesson]) -> str:
    if len(lessons) == 1 and lessons[0].title.strip():
        return f"اختبار: {lessons[0].title.strip()}"[:200]
    if course.title.strip():
        return f"اختبار: {course.title.strip()}"[:200]
    return "اختبار"


async def process_exam_generation(
    db: AsyncSession,
    *,
    generation_id: str,
    job_id: str,
    clients: Mapping[str, ProviderClient],
) -> None:
    """Run one claimed generation job. Expected failures are persisted, never raised."""
    settings = get_settings()
    gen_uid = _uid(generation_id)
    if gen_uid is None:
        return
    generation = (
        await db.execute(select(ExamGeneration).where(ExamGeneration.id == gen_uid))
    ).scalars().first()
    if not _claimed_by(generation, job_id):
        return

    try:
        config = _config_from_generation(generation)
        lessons = await _scoped_lessons(db, generation, config)
        course = (
            await db.execute(select(Course).where(Course.id == generation.course_id))
        ).scalars().first()
        if course is None:
            raise GenerationOutputError("Course not found.")
        raw_blocks: list[tuple[str, str, str, int | None, int | None, str]] = []
        for lesson in lessons:
            raw_blocks.extend(await _collect_lesson_blocks(db, lesson))
        sources = _select_source_blocks(raw_blocks, settings.EXAM_GENERATION_MAX_SOURCE_CHARS)
        provider = LlmProvider(settings.EXAM_GENERATION_PROVIDER)
        model_name = model_for(provider, "strong") if sources else ""
        from app.services.exam_generation_graph import build_generation_graph

        graph = build_generation_graph(
            db=db,
            clients=clients,
            provider=provider,
            model_name=model_name,
            config=config,
            sources=sources,
            settings=settings,
        )
        state = await graph.ainvoke({"sources": sources})
        error_code = state.get("error_code")
        if error_code is not None:
            await _mark_failed(db, gen_uid, job_id, error_code)
            return
        validated = state.get("questions") or []
        if not validated:
            await _mark_failed(
                db, gen_uid, job_id, ExamGenerationErrorCode.generation_failed
            )
            return

        locked = (
            await db.execute(
                select(ExamGeneration)
                .where(ExamGeneration.id == gen_uid)
                .with_for_update()
            )
        ).scalars().first()
        if locked is None or not _claimed_by(locked, job_id):
            return
        lesson_ids = config.lesson_ids
        single_lesson_id = (
            lesson_ids[0] if len(lesson_ids) == 1 else None
        )
        title = (config.title or "").strip() or _fallback_title(course, lessons)
        exam = Exam(
            course_id=locked.course_id,
            lesson_id=single_lesson_id,
            title=title[:200],
            description=None,
            attempts_limit=1,
            duration_minutes=None,
            open_at=None,
            close_at=None,
            pass_score=50,
            show_result=ShowResultMode.immediate,
            status=ExamStatus.draft,
            created_by=locked.created_by,
        )
        db.add(exam)
        await db.flush()
        for position, item in enumerate(validated):
            db.add(
                Question(
                    exam_id=exam.id,
                    type=QuestionType(item.type),
                    prompt=item.prompt,
                    options=item.options,
                    correct_index=item.correct_index,
                    correct_answer=item.correct_answer,
                    max_score=item.max_score,
                    position=position,
                )
            )
        locked.status = ExamGenerationStatus.ready
        locked.error = None
        locked.exam_id = exam.id
        locked.completed_at = datetime.now(UTC)
        await db.commit()
    except LlmUnavailable:
        logger.exception("No exam-generation key is available for %s", gen_uid)
        await _mark_failed(
            db, gen_uid, job_id, ExamGenerationErrorCode.generation_quota_exceeded
        )
    except (LlmCallFailed, LlmKeyError, UnsupportedOperation, GenerationOutputError):
        logger.exception("Exam generation failed for %s", gen_uid)
        await _mark_failed(db, gen_uid, job_id, ExamGenerationErrorCode.generation_failed)
    except Exception:
        logger.exception("Unexpected exam generation failure for %s", gen_uid)
        await _mark_failed(db, gen_uid, job_id, ExamGenerationErrorCode.generation_failed)


# --- API service -------------------------------------------------------------


async def start_exam_generation(
    db: AsyncSession,
    actor: User,
    course_id: str,
    data: ExamGenerationIn,
    queue: KnowledgeQueue,
) -> ExamGeneration:
    settings = get_settings()
    course = await course_repository.get_by_id(db, course_id)
    if course is None:
        raise ExamNotFound("Course not found.")
    if not can_write(actor, course):
        raise ExamForbidden("Not authorized.")

    lesson_ids = list(dict.fromkeys(data.lesson_ids))
    if data.scope == "lesson" and len(lesson_ids) != 1:
        raise ExamGenerationError("Select exactly one lesson for lesson scope.")
    if data.scope == "lessons" and len(lesson_ids) < 1:
        raise ExamGenerationError("Select at least one lesson for lessons scope.")
    if data.scope == "course" and lesson_ids:
        raise ExamGenerationError("Course scope must not include lesson ids.")

    specs = _normalize_specs([spec.model_dump() for spec in data.specs])
    if sum(spec.count for spec in specs) > settings.EXAM_GENERATION_MAX_QUESTIONS:
        raise ExamGenerationError("Requested question count exceeds the maximum.")
    active_specs = [
        {"type": spec.type, "count": spec.count, "score": spec.score}
        for spec in specs
    ]

    if lesson_ids:
        lessons = await _lessons_by_ids(db, lesson_ids)
        by_id = {lesson.id: lesson for lesson in lessons}
        for lesson_id in lesson_ids:
            lesson = by_id.get(lesson_id)
            if lesson is None:
                raise ExamNotFound("Lesson not found.")
            if lesson.course_id != course.id:
                raise ExamGenerationError("Lesson does not belong to this course.")

    title = (data.title or "").strip() or None
    examples = (data.example_questions or "").strip() or None
    generation = ExamGeneration(
        course_id=course.id,
        created_by=actor.id,
        title=title[:200] if title else None,
        scope=ExamGenerationScope(data.scope),
        lesson_ids=[str(lesson_id) for lesson_id in lesson_ids],
        specs=active_specs,
        difficulty=ExamDifficulty(data.difficulty),
        example_questions=examples,
        language=(data.language.strip() or "ar")[:16],
        status=ExamGenerationStatus.processing,
        job_id=uuid.uuid4(),
    )
    db.add(generation)
    await db.commit()
    await db.refresh(generation)
    try:
        await queue.enqueue_generation(str(generation.id), str(generation.job_id))
    except Exception:
        logger.exception("Could not enqueue exam generation for %s", generation.id)
        generation.status = ExamGenerationStatus.failed
        generation.error = ExamGenerationErrorCode.generation_failed
        generation.completed_at = datetime.now(UTC)
        await db.commit()
        raise ExamGenerationUnavailable("Could not queue exam generation.") from None
    return generation


async def get_exam_generation(
    db: AsyncSession, actor: User, course_id: str, generation_id: str
) -> ExamGeneration:
    course = await course_repository.get_by_id(db, course_id)
    if course is None:
        raise ExamNotFound("Course not found.")
    if not can_write(actor, course):
        raise ExamForbidden("Not authorized.")
    gen_uid = _uid(generation_id)
    if gen_uid is None:
        raise ExamGenerationNotFound("Exam generation not found.")
    row = (
        await db.execute(
            select(ExamGeneration).where(
                ExamGeneration.id == gen_uid,
                ExamGeneration.course_id == course.id,
            )
        )
    ).scalars().first()
    if row is None:
        raise ExamGenerationNotFound("Exam generation not found.")
    return row
