"""Knowledge core (ticket 03): indexing corrected voice + reviewed Book
passages into Qdrant, retrieval + grounded answering, and the manual
quality gate. The only seam that builds the index or answers from it.

Indexing reads Postgres text only — never media files, never the raw
transcript. Every embedding/generation call goes through the vault, so
rotation, quota and the usage log apply unchanged.
"""

import logging
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.knowledge_queue import KnowledgeQueue
from app.core.llm.providers import (
    ProviderClient,
    ProviderFailure,
    ProviderOp,
    UnsupportedOperation,
)
from app.core.vector_store import (
    UNINDEXED_CHUNK_LAST,
    VectorHit,
    VectorPoint,
    VectorStore,
)
from app.models.course import Course
from app.models.knowledge import (
    BookPassage,
    EffectiveGateStatus,
    EvalVerdict,
    ExplanationLink,
    RagEvalResult,
    RagEvalRun,
    RagGateStatus,
    RagQualityGate,
)
from app.models.lesson import (
    CaptionSegment,
    IndexStatus,
    KnowledgeErrorCode,
    Lesson,
    TranscriptionStatus,
)
from app.models.llm_key import LlmProvider, LlmPurpose
from app.models.user import User
from app.repositories.course_repository import course_repository
from app.repositories.lesson_repository import lesson_repository
from app.services.course_service import can_view, can_write
from app.services.llm_key_service import (
    LlmCallFailed,
    LlmKeyError,
    LlmUnavailable,
    call_with_key,
    model_for,
)

logger = logging.getLogger(__name__)

_NAMESPACE = uuid.UUID("6f1f8b2a-3c4d-4e5f-9a0b-1c2d3e4f5a6b")

# Ticket 04: the answer prompt/schema generation. Bump in code (not env)
# whenever the source prompt or the structured-answer schema changes;
# every version string in the system is derived from it via
# pipeline_version_for, so a bump closes course gates until re-eval.
PROMPT_VERSION = "p1"


def pipeline_version_for(mode: str, expand_radius: int, prompt_version: str) -> str:
    """The one derivation for every pipeline-version string (ticket 04).

    Eval arms, the serving path and the chat cache key all call this, so
    a stored gate pass names exactly the pipeline that produced it —
    including the expansion radius actually in effect. A hand-kept
    constant would lie the first time config diverged from it.
    """
    return f"{mode}-r{expand_radius}-{prompt_version}"


def agent_pipeline_version() -> str:
    """The version of the bounded agent pipeline (ticket 07).

    Always derived from config so the eval arm C (``mode="agent"``) can
    never collide with a serving one-shot version, while a gate passed
    under the agent version opens serving chat only when
    ``CHAT_AGENT_MODE=on``.
    """
    return pipeline_version_for(
        "agent", get_settings().CHAT_EXPAND_RADIUS, PROMPT_VERSION
    )


def serving_pipeline_version() -> str:
    """The version of the pipeline serving chat right now."""
    settings = get_settings()
    if settings.CHAT_AGENT_MODE == "on":
        return agent_pipeline_version()
    return pipeline_version_for("oneshot", settings.CHAT_EXPAND_RADIUS, PROMPT_VERSION)


class ChatGradeOut(BaseModel):
    """Structured verdict of the agent graph's fused grade/rewrite call.

    The grader sees only server-labelled evidence refs; the query it
    returns is the only model-authored input to a later search, and the
    server still owns course/lesson scope and the evidence registry.
    """

    sufficient: bool
    needs_neighbors: bool = False
    neighbor_refs: list[str] = Field(default_factory=list)
    rewritten_query: str | None = None
    missing_aspect: str = ""


class KnowledgeError(Exception):
    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


class KnowledgeNotFound(KnowledgeError):
    pass


class KnowledgeForbidden(KnowledgeError):
    pass


class KnowledgeGateClosed(KnowledgeError):
    pass


@dataclass(frozen=True)
class _Chunk:
    key: str
    text: str
    payload: dict


SOURCE_VOICE = "voice"
SOURCE_BOOK = "book"


def mark_passages_stale(lesson: Lesson) -> None:
    """Invalidate reviewed passages (single writer for the stamp)."""
    lesson.passages_reviewed_at = None


async def _embed(
    db: AsyncSession,
    clients: Mapping[str, ProviderClient],
    text: str,
    *,
    task_type: Literal["RETRIEVAL_DOCUMENT", "RETRIEVAL_QUERY"],
) -> tuple[float, ...]:
    settings = get_settings()
    model_name = model_for(LlmProvider.gemini, "embedding")
    call = await call_with_key(
        db,
        LlmProvider.gemini,
        clients,
        purpose=LlmPurpose.embedding,
        build_op=lambda key: ProviderOp(
            kind="embed",
            model=model_name,
            text=text,
            timeout_sec=settings.EMBEDDING_HTTP_TIMEOUT_SEC,
            dimensions=settings.EMBEDDING_DIMENSIONS,
            task_type=task_type,
        ),
    )
    embedding = call.result.embedding
    if not embedding or len(embedding) != settings.EMBEDDING_DIMENSIONS:
        from app.models.llm_key import LlmCallOutcome

        raise ProviderFailure(
            LlmCallOutcome.provider_error, "Provider returned a malformed embedding."
        )
    return embedding


async def queue_lesson_index(
    db: AsyncSession, lesson: Lesson, queue: KnowledgeQueue
) -> None:
    """Claim + enqueue one indexing job. Enqueue failure marks the lesson
    failed (retryable via reindex) instead of failing the caller's request."""
    job_id = uuid.uuid4()
    lesson.index_job_id = job_id
    lesson.index_status = IndexStatus.processing
    lesson.index_error = None
    await db.commit()
    await db.refresh(lesson)
    try:
        await queue.enqueue_indexing(str(lesson.id), str(job_id))
    except Exception:
        logger.exception("Could not enqueue indexing for lesson %s", lesson.id)
        lesson.index_status = IndexStatus.failed
        lesson.index_error = KnowledgeErrorCode.indexing_failed
        await db.commit()
        await db.refresh(lesson)


def _voice_chunks(
    segments: list[CaptionSegment], lesson: Lesson, course_id: uuid.UUID
) -> list[_Chunk]:
    settings = get_settings()
    max_chars = settings.RAG_CHUNK_TOKENS * 4
    overlap_chars = settings.RAG_CHUNK_OVERLAP_TOKENS * 4
    chunks: list[_Chunk] = []
    buffer: list[CaptionSegment] = []
    buffer_chars = 0

    def flush() -> None:
        if not buffer:
            return
        text = " ".join(seg.text for seg in buffer)
        chunks.append(
            _Chunk(
                key=f"voice:{buffer[0].id}:{buffer[0].position}",
                text=text,
                payload={
                    "course_id": str(course_id),
                    "lesson_id": str(lesson.id),
                    "pages_from": lesson.pages_from,
                    "pages_to": lesson.pages_to,
                    "source_type": SOURCE_VOICE,
                    "passage_id": None,
                    "caption_segment_ids": [str(seg.id) for seg in buffer],
                    "start_ms": buffer[0].start_ms,
                    # Ticket 04: recoverable story order per (lesson, source).
                    "chunk_index": len(chunks),
                    "source_position": buffer[0].position,
                    "window_index": 0,
                },
            )
        )

    for seg in segments:
        seg_chars = len(seg.text) + 1
        if buffer and buffer_chars + seg_chars > max_chars:
            flush()
            carry: list[CaptionSegment] = []
            carry_chars = 0
            for prev in reversed(buffer):
                if carry_chars + len(prev.text) + 1 > overlap_chars:
                    break
                carry.append(prev)
                carry_chars += len(prev.text) + 1
            buffer = list(reversed(carry))
            buffer_chars = carry_chars
        buffer.append(seg)
        buffer_chars += seg_chars
    flush()
    return chunks


def _book_chunks(
    passages: list[BookPassage],
    links_by_passage: dict[uuid.UUID, list[ExplanationLink]],
    segments_by_id: dict[uuid.UUID, CaptionSegment],
    lesson: Lesson,
    course_id: uuid.UUID,
) -> list[_Chunk]:
    settings = get_settings()
    max_chars = settings.RAG_CHUNK_TOKENS * 4
    overlap_chars = settings.RAG_CHUNK_OVERLAP_TOKENS * 4
    step = max(1, max_chars - overlap_chars)
    chunks: list[_Chunk] = []
    for passage in passages:
        links = links_by_passage.get(passage.id, [])
        seg_ids = [str(link.caption_segment_id) for link in links]
        starts = [
            segments_by_id[link.caption_segment_id].start_ms
            for link in links
            if link.caption_segment_id in segments_by_id
        ]
        windows: list[str] = []
        text = passage.text
        if len(text) <= max_chars:
            windows = [text]
        else:
            start = 0
            while start < len(text):
                end = min(len(text), start + max_chars)
                if end < len(text):
                    cut = text.rfind(" ", start, end)
                    if cut > start:
                        end = cut
                windows.append(text[start:end].strip())
                if end >= len(text):
                    break
                start = max(start + step, end - overlap_chars)
        for index, window in enumerate(windows):
            if not window:
                continue
            chunks.append(
                _Chunk(
                    key=f"book:{passage.id}:{index}",
                    text=window,
                    payload={
                        "course_id": str(course_id),
                        "lesson_id": str(lesson.id),
                        "pages_from": passage.page_from,
                        "pages_to": passage.page_to,
                        "source_type": SOURCE_BOOK,
                        "passage_id": str(passage.id),
                        "caption_segment_ids": seg_ids,
                        "start_ms": min(starts) if starts else None,
                        # Ticket 04: one index across passages (position
                        # order) then windows — per-passage numbering
                        # could not order windows of different passages.
                        "chunk_index": len(chunks),
                        "source_position": passage.position,
                        "window_index": index,
                    },
                )
            )
    return chunks


async def _load_lesson_sources(
    db: AsyncSession, lesson: Lesson
) -> tuple[
    list[CaptionSegment],
    list[BookPassage],
    dict[uuid.UUID, list[ExplanationLink]],
    dict[uuid.UUID, CaptionSegment],
]:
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
    passages: list[BookPassage] = []
    links_by_passage: dict[uuid.UUID, list[ExplanationLink]] = {}
    if lesson.passages_reviewed_at is not None:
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
            # Ticket 04: segment order in book payloads is story order,
            # not DB-return order.
            links = list(
                (
                    await db.execute(
                        select(ExplanationLink)
                        .join(
                            CaptionSegment,
                            ExplanationLink.caption_segment_id == CaptionSegment.id,
                        )
                        .where(
                            ExplanationLink.passage_id.in_([p.id for p in passages])
                        )
                        .order_by(CaptionSegment.position)
                    )
                )
                .scalars()
                .all()
            )
            for link in links:
                links_by_passage.setdefault(link.passage_id, []).append(link)
    segments_by_id = {seg.id: seg for seg in segments}
    return segments, passages, links_by_passage, segments_by_id


async def _mark_index_failed(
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
            lesson.index_status != IndexStatus.processing
            or str(lesson.index_job_id) != job_id
        ):
            return
        lesson.index_status = IndexStatus.failed
        lesson.index_error = code
        await db.commit()
    except Exception:
        logger.exception("Could not persist indexing failure for lesson %s", lesson_id)


async def process_index_lesson(
    db: AsyncSession,
    *,
    lesson_id: str,
    job_id: str,
    clients: Mapping[str, ProviderClient],
    vectors: VectorStore,
) -> None:
    """Rebuild one lesson's points (delete-then-upsert, deterministic ids)."""
    settings = get_settings()
    try:
        lesson_uid = uuid.UUID(lesson_id)
    except (ValueError, AttributeError, TypeError):
        return
    lesson = (
        await db.execute(select(Lesson).where(Lesson.id == lesson_uid))
    ).scalars().first()
    if lesson is None:
        return
    if (
        lesson.index_status != IndexStatus.processing
        or lesson.index_job_id is None
        or str(lesson.index_job_id) != job_id
    ):
        return

    failure: KnowledgeErrorCode | None = None
    try:
        course_id = lesson.course_id
        segments, passages, links_by_passage, segments_by_id = (
            await _load_lesson_sources(db, lesson)
        )
        chunks: list[_Chunk] = []
        if lesson.transcription_status == TranscriptionStatus.ready and segments:
            chunks.extend(_voice_chunks(segments, lesson, course_id))
        if passages:
            chunks.extend(
                _book_chunks(passages, links_by_passage, segments_by_id, lesson, course_id)
            )

        points: list[VectorPoint] = []
        for chunk in chunks:
            vector = await _embed(db, clients, chunk.text, task_type="RETRIEVAL_DOCUMENT")
            point_id = str(
                uuid.uuid5(
                    _NAMESPACE, f"{course_id}:{lesson.id}:{chunk.key}"
                )
            )
            points.append(
                VectorPoint(
                    id=point_id,
                    vector=vector,
                    payload={**chunk.payload, "text": chunk.text},
                )
            )

        await vectors.ensure_collection(course_id, settings.EMBEDDING_DIMENSIONS)
        await vectors.delete_lesson(course_id, lesson.id)
        await vectors.upsert(course_id, points)
    except LlmUnavailable:
        logger.exception("No embedding key is available for lesson %s", lesson_uid)
        failure = KnowledgeErrorCode.indexing_quota_exceeded
    except (LlmCallFailed, LlmKeyError, UnsupportedOperation):
        logger.exception("Indexing failed for lesson %s", lesson_uid)
        failure = KnowledgeErrorCode.indexing_failed
    except Exception:
        logger.exception("Unexpected indexing failure for lesson %s", lesson_uid)
        failure = KnowledgeErrorCode.indexing_failed

    if failure is not None:
        await _mark_index_failed(db, lesson_uid, job_id, failure)
        return

    locked = (
        await db.execute(
            select(Lesson).where(Lesson.id == lesson_uid).with_for_update()
        )
    ).scalars().first()
    if (
        locked is None
        or locked.index_status != IndexStatus.processing
        or str(locked.index_job_id) != job_id
    ):
        return
    locked.index_status = IndexStatus.ready
    locked.index_error = None
    # Ticket 04: indexed content just changed under this course — bump
    # the chat-cache epoch in the same transaction (every content
    # mutation queues indexing, so this one point covers them all).
    await bump_knowledge_version(db, locked.course_id)
    await db.commit()


async def start_course_reindex(
    db: AsyncSession, actor: User, course_id: str, queue: KnowledgeQueue
) -> int:
    course = await course_repository.get_by_id(db, course_id)
    if course is None:
        raise KnowledgeNotFound("Course not found.")
    if not can_write(actor, course):
        raise KnowledgeForbidden("Not authorized.")
    lessons = await lesson_repository.list_for_course(db, course.id)
    queued = 0
    for lesson in lessons:
        await queue_lesson_index(db, lesson, queue)
        queued += 1
    return queued


async def delete_lesson_points(
    course_id: uuid.UUID, lesson_id: uuid.UUID, vectors: VectorStore
) -> None:
    try:
        await vectors.delete_lesson(course_id, lesson_id)
    except Exception:
        logger.exception("Could not delete index points for lesson %s", lesson_id)


# --- Retrieval + answer ------------------------------------------------------


class _AnswerOut(BaseModel):
    """Structured answer shape (Pydantic-validated by the integration).

    Ticket 04: the model cites registry refs (``S1``…``Sn``), never
    positions or lesson ids — the server owns the registry and builds
    every citation from it.
    """

    refused: bool
    answer: str = ""
    source_refs: list[str] = []


@dataclass
class AnswerResult:
    refused: bool
    answer: str | None
    citations: list[dict]
    # Ticket 04 Slice 4C: set by the chat surface when the turn was
    # persisted to a conversation; eval/writer-preview paths leave None.
    session_id: str | None = None


@dataclass(frozen=True)
class ConversationMessage:
    """One prior turn handed to the prompt as context (ticket 04 Slice 4C).

    History is context, never evidence: it is rendered in its own
    labelled block, outside the numbered sources, and citations still
    come only from the source registry.
    """

    role: str  # "user" | "assistant"
    text: str
    refused: bool = False


async def chat_enabled(
    db: AsyncSession,
    course_id: uuid.UUID,
    pipeline_version: str | None = None,
) -> bool:
    """Ticket 04: a pass certifies only the pipeline that produced it.

    The gate must be passed *and* stamped with the serving pipeline
    version (derived, never hand-kept). Legacy/NULL stamps and passes
    graded under another arm or radius stay closed — fail-safe.
    """
    gate = (
        await db.execute(
            select(RagQualityGate).where(RagQualityGate.course_id == course_id)
        )
    ).scalars().first()
    if gate is None or gate.status != RagGateStatus.passed:
        return False
    return gate.pipeline_version == (pipeline_version or serving_pipeline_version())


def effective_gate_status(
    gate_status: RagGateStatus, stored_version: str | None
) -> EffectiveGateStatus:
    """What the Admin panel should claim: a stored pass under any other
    pipeline version is ``stale``, not ``passed`` (ticket 04)."""
    if gate_status == RagGateStatus.passed:
        return (
            EffectiveGateStatus.passed
            if stored_version == serving_pipeline_version()
            else EffectiveGateStatus.stale
        )
    return EffectiveGateStatus(gate_status.value)


async def bump_knowledge_version(db: AsyncSession, course_id: uuid.UUID) -> None:
    """Advance a course's chat-cache epoch (ticket 04).

    Atomic increment in the caller's transaction: indexing success and
    lesson delete bump here so cached answers over changed content
    become unreachable by key construction, with no delete sweep.
    """
    await db.execute(
        update(Course)
        .where(Course.id == course_id)
        .values(knowledge_version=Course.knowledge_version + 1)
    )


async def _course_or_404(db: AsyncSession, course_id: str) -> Course:
    course = await course_repository.get_by_id(db, course_id)
    if course is None:
        raise KnowledgeNotFound("Course not found.")
    return course


_ANSWER_INSTRUCTIONS = (
    "أنت مساعد يجيب عن أسئلة الطلاب من مصادر الدروس فقط. استخدم المصادر المرقمة "
    "أدناه حصريًا، ولا تضف معلومة من خارجها. إن لم تجب المصادر عن السؤال اجعل "
    "refused=true واترك answer فارغًا. اذكر في source_refs مراجع المصادر "
    "(مثل S1) التي استندت إليها. أجب بالعربية الفصحى المختصرة."
)


@dataclass(frozen=True)
class SourceEntry:
    """One retrievable evidence chunk in the server-side registry.

    Ticket 04: refs are assigned server-side in presentation order and
    never change once assigned within one retrieval; the model may cite
    a ref, but only this registry can turn it into a citation.
    """

    ref: str
    point_id: str
    lesson_id: uuid.UUID
    lesson_title: str
    source_type: str
    chunk_index: int | None
    page_from: int | None
    page_to: int | None
    start_ms: int | None
    text: str
    # Ticket 07: bridge enrichment needs the source passage/segment ids
    # carried by indexed payloads; linked entries leave them empty/default.
    passage_id: uuid.UUID | None = None
    caption_segment_ids: tuple[uuid.UUID, ...] = ()


def _as_uuid(raw: object) -> uuid.UUID | None:
    if not raw:
        return None
    try:
        return uuid.UUID(str(raw))
    except (ValueError, AttributeError, TypeError):
        return None


def _payload_uuid(payload: dict) -> uuid.UUID | None:
    return _as_uuid(payload.get("lesson_id"))


def _payload_uuid_field(payload: dict, key: str) -> uuid.UUID | None:
    return _as_uuid(payload.get(key))


def _payload_uuid_list(payload: dict, key: str) -> tuple[uuid.UUID, ...]:
    raw = payload.get(key)
    if not isinstance(raw, list):
        return ()
    parsed: list[uuid.UUID] = []
    for item in raw:
        value = _as_uuid(item)
        if value is not None:
            parsed.append(value)
    return tuple(parsed)


def _payload_int(payload: dict, key: str) -> int | None:
    value = payload.get(key)
    return value if isinstance(value, int) else None


def _chunk_sort_key(payload: dict) -> int:
    """Story-order key: indexed chunks by index, unindexed (pre-ticket-04
    points) last within their group."""
    value = _payload_int(payload, "chunk_index")
    return value if value is not None else UNINDEXED_CHUNK_LAST


async def _lesson_titles(
    db: AsyncSession, lesson_ids: set[uuid.UUID]
) -> dict[uuid.UUID, str]:
    if not lesson_ids:
        return {}
    lessons = (
        await db.execute(select(Lesson).where(Lesson.id.in_(lesson_ids)))
    ).scalars().all()
    return {lesson.id: lesson.title for lesson in lessons}


async def retrieve_evidence(
    db: AsyncSession,
    *,
    course: Course,
    question: str,
    clients: Mapping[str, ProviderClient],
    vectors: VectorStore,
    expand_radius: int,
) -> list[SourceEntry]:
    """Embed → search → deterministic neighbour expansion → registry.

    The one retrieval core shared by the serving path, the eval arms
    and (ticket 04B) the agent graph. Expansion is Qdrant/Postgres
    only — it never spends a provider call. Stale points (lesson gone)
    are filtered before and after expansion, so they never reach a
    prompt; refs are assigned last, in presentation order (anchors by
    relevance, grouped per lesson+source in story order).
    """
    settings = get_settings()
    vector = await _embed(db, clients, question, task_type="RETRIEVAL_QUERY")
    hits = await vectors.search(
        course.id,
        vector,
        limit=settings.RAG_TOP_K,
        score_threshold=settings.RAG_MIN_SCORE,
    )
    if not hits:
        return []

    titles = await _lesson_titles(
        db,
        {
            lid
            for hit in hits
            if (lid := _payload_uuid(hit.payload)) is not None
        },
    )
    # Stale points of deleted lessons never reach the prompt.
    hits = [
        hit
        for hit in hits
        if (lid := _payload_uuid(hit.payload)) is not None and lid in titles
    ]
    if not hits:
        return []

    # Anchors first (relevance order), then nearest neighbours.
    selected: dict[str, VectorHit] = {hit.id: hit for hit in hits}
    if expand_radius > 0:
        anchors: list[tuple[uuid.UUID, str, int]] = []
        seen_anchors: set[tuple[uuid.UUID, str, int]] = set()
        for hit in hits:
            lid = _payload_uuid(hit.payload)
            chunk_index = _payload_int(hit.payload, "chunk_index")
            source_type = hit.payload.get("source_type")
            if lid is None or chunk_index is None or not source_type:
                continue
            anchor = (lid, str(source_type), chunk_index)
            if anchor not in seen_anchors:
                seen_anchors.add(anchor)
                anchors.append(anchor)
        candidates: dict[str, tuple[int, int, str, VectorHit]] = {}
        for lid, source_type, chunk_index in anchors:
            fetched = await vectors.fetch_by_chunk_range(
                course.id,
                lid,
                source_type,
                chunk_index - expand_radius,
                chunk_index + expand_radius,
            )
            for neighbour in fetched:
                if neighbour.id in selected:
                    continue
                if _payload_uuid(neighbour.payload) not in titles:
                    continue
                n_index = _payload_int(neighbour.payload, "chunk_index")
                if n_index is None:
                    continue
                distance = abs(n_index - chunk_index)
                existing = candidates.get(neighbour.id)
                if existing is None or distance < existing[0]:
                    candidates[neighbour.id] = (
                        distance,
                        n_index,
                        neighbour.id,
                        neighbour,
                    )
        for _distance, _index, point_id, neighbour in sorted(
            candidates.values(), key=lambda item: (item[0], item[1], item[2])
        ):
            selected[point_id] = neighbour

    # Evidence caps (config, not constants): caps apply in selection
    # order — anchors first, then nearest neighbours. The token budget
    # uses the chunker's approximation (chars ≈ tokens × 4); one
    # oversize chunk is always admitted so a tiny budget cannot empty
    # the evidence entirely.
    budget_chars = settings.CHAT_MAX_EVIDENCE_TOKENS * 4
    capped: list[VectorHit] = []
    used_chars = 0
    for hit in selected.values():
        if len(capped) >= settings.CHAT_MAX_EVIDENCE_CHUNKS:
            break
        text_len = len(str(hit.payload.get("text", "")))
        if capped and used_chars + text_len > budget_chars:
            continue
        capped.append(hit)
        used_chars += text_len
    if not capped:
        return []

    # Presentation order: groups in first-appearance order, story order
    # (chunk_index) inside each (lesson, source) group.
    groups: dict[tuple[str, str], list[VectorHit]] = {}
    for hit in capped:
        lid = _payload_uuid(hit.payload)
        key = (str(lid), str(hit.payload.get("source_type", SOURCE_VOICE)))
        groups.setdefault(key, []).append(hit)
    ordered: list[VectorHit] = []
    for group in groups.values():
        group.sort(key=lambda hit: _chunk_sort_key(hit.payload))
        ordered.extend(group)

    entries: list[SourceEntry] = []
    for hit in ordered:
        payload = hit.payload
        lid = _payload_uuid(payload)
        if lid is None or lid not in titles:
            continue
        entries.append(
            SourceEntry(
                ref=f"S{len(entries) + 1}",
                point_id=hit.id,
                lesson_id=lid,
                lesson_title=titles[lid],
                source_type=str(payload.get("source_type", SOURCE_VOICE)),
                chunk_index=_payload_int(payload, "chunk_index"),
                page_from=_payload_int(payload, "pages_from"),
                page_to=_payload_int(payload, "pages_to"),
                start_ms=_payload_int(payload, "start_ms"),
                text=str(payload.get("text", "")),
                passage_id=_payload_uuid_field(payload, "passage_id"),
                caption_segment_ids=_payload_uuid_list(
                    payload, "caption_segment_ids"
                ),
            )
        )
    return entries


def _history_block(history: list[ConversationMessage]) -> str:
    lines = ["محادثة سابقة (سياق فقط، ليست من المصادر ولا تُستشهد بها):"]
    for message in history:
        if message.role == "user":
            lines.append(f"سؤال الطالب: {message.text}")
        elif message.refused:
            lines.append("إجابة المساعد السابقة: لم يُجب لعدم وجود مصدر في الدروس.")
        else:
            lines.append(f"إجابة المساعد السابقة: {message.text}")
    return "\n".join(lines)


def source_block(entry: SourceEntry) -> str:
    """One labelled evidence block shared by the one-shot and agent prompts."""
    pages_label = f"صفحات {entry.page_from}" if entry.page_from else "بدون رقم صفحة"
    return (
        f"[{entry.ref}] درس «{entry.lesson_title}» "
        f"({entry.source_type}, {pages_label}):\n{entry.text}"
    )


def render_source_blocks(entries: list[SourceEntry]) -> list[str]:
    return [source_block(entry) for entry in entries]


def build_citations(
    entries: list[SourceEntry], source_refs: Iterable[str]
) -> list[dict]:
    """Validate model refs against the registry and build citations.

    Refs the model invented are dropped, and every surviving citation is
    server-built from the registry (presentation-deduped).
    """
    registry = {entry.ref: entry for entry in entries}
    citations: list[dict] = []
    seen: set[tuple[str, int | None, int | None, int | None]] = set()
    for ref in source_refs:
        entry = registry.get(ref)
        if entry is None:
            continue
        key = (
            str(entry.lesson_id),
            entry.page_from,
            entry.page_to,
            entry.start_ms,
        )
        if key in seen:
            continue
        seen.add(key)
        link = f"/lessons/{entry.lesson_id}"
        if entry.start_ms is not None:
            link += f"?t={entry.start_ms // 1000}"
        citations.append(
            {
                "lesson_id": str(entry.lesson_id),
                "lesson_title": entry.lesson_title,
                "page_from": entry.page_from,
                "page_to": entry.page_to,
                "source_type": entry.source_type,
                "chunk_index": entry.chunk_index,
                "start_ms": entry.start_ms,
                "link": link,
            }
        )
    return citations


async def answer_course_question(
    db: AsyncSession,
    *,
    course_id: str,
    question: str,
    clients: Mapping[str, ProviderClient],
    vectors: VectorStore,
    enforce_gate: bool = True,
    expand_radius: int | None = None,
    history: list[ConversationMessage] | None = None,
    mode: Literal["oneshot", "agent"] | None = None,
) -> AnswerResult:
    """Embed → retrieve → structured generation → server-built citations.

    ``history`` (ticket 04 Slice 4C) is bounded prior conversation the
    chat surface loaded from Postgres; it reaches the prompt as context
    only — never as citable evidence. ``mode`` selects pipeline shaping:
    ``None`` follows deployment config (``CHAT_AGENT_MODE=on`` serves the
    agent); an explicit ``"agent"`` lets the eval CLI invoke arm C even
    while ``shadow``/``off`` keeps one-shot serving.
    """
    settings = get_settings()
    resolved_mode = mode
    if resolved_mode is None:
        resolved_mode = "agent" if settings.CHAT_AGENT_MODE == "on" else "oneshot"
    if resolved_mode == "agent":
        from app.services.chat_agent import answer_with_agent

        return await answer_with_agent(
            db,
            course_id=course_id,
            question=question,
            clients=clients,
            vectors=vectors,
            enforce_gate=enforce_gate,
            expand_radius=expand_radius,
            history=history,
        )

    course = await _course_or_404(db, course_id)
    if enforce_gate and not await chat_enabled(db, course.id):
        raise KnowledgeGateClosed("AI chat is not available yet.")

    entries = await retrieve_evidence(
        db,
        course=course,
        question=question,
        clients=clients,
        vectors=vectors,
        expand_radius=(
            settings.CHAT_EXPAND_RADIUS if expand_radius is None else expand_radius
        ),
    )
    if not entries:
        return AnswerResult(refused=True, answer=None, citations=[])

    joined = "\n\n".join(render_source_blocks(entries))
    prompt = f"{_ANSWER_INSTRUCTIONS}\n\n{joined}\n\n"
    if history:
        prompt += f"{_history_block(history)}\n\n"
    prompt += f"السؤال: {question}"

    provider = LlmProvider(settings.RAG_ANSWER_PROVIDER)
    model_name = model_for(provider, "strong")
    call = await call_with_key(
        db,
        provider,
        clients,
        purpose=LlmPurpose.generation,
        build_op=lambda key: ProviderOp(
            kind="chat",
            model=model_name,
            text=prompt,
            max_tokens=settings.CORRECTION_MAX_TOKENS,
            timeout_sec=settings.RAG_ANSWER_HTTP_TIMEOUT_SEC,
            temperature=0.0,
            schema=_AnswerOut,
        ),
    )
    structured = call.result.structured
    if not isinstance(structured, _AnswerOut) or structured.refused:
        return AnswerResult(refused=True, answer=None, citations=[])

    citations = build_citations(entries, structured.source_refs)
    answer_text = structured.answer.strip()
    if not citations or not answer_text:
        return AnswerResult(refused=True, answer=None, citations=[])
    return AnswerResult(refused=False, answer=answer_text, citations=citations)


async def ask_endpoint(
    db: AsyncSession,
    actor: User,
    course_id: str,
    question: str,
    clients: Mapping[str, ProviderClient],
    vectors: VectorStore,
) -> AnswerResult:
    course = await _course_or_404(db, course_id)
    if not await can_view(db, actor, course):
        raise KnowledgeForbidden("Not authorized.")
    return await answer_course_question(
        db,
        course_id=str(course.id),
        question=question,
        clients=clients,
        vectors=vectors,
        enforce_gate=True,
    )


# --- Eval runs + quality gate --------------------------------------------------


async def record_eval_run(
    db: AsyncSession,
    *,
    course_id: str,
    admin: User,
    results: list[AnswerResult],
    questions: list[str],
    pipeline_version: str | None = None,
) -> RagEvalRun:
    course = await _course_or_404(db, course_id)
    # Ticket 04: stamp the run with the pipeline that produced it
    # (derived by the caller — eval CLI arm or serving settings).
    # Grading copies it onto the gate; chat opens only on a match.
    run = RagEvalRun(
        course_id=course.id,
        created_by=admin.id,
        pipeline_version=pipeline_version or serving_pipeline_version(),
    )
    db.add(run)
    await db.flush()
    for position, (question, result) in enumerate(zip(questions, results, strict=True)):
        db.add(
            RagEvalResult(
                run_id=run.id,
                position=position,
                question=question,
                answer=result.answer,
                refused=result.refused,
                citations=result.citations,
                verdict=EvalVerdict.pending,
            )
        )
    gate = (
        await db.execute(
            select(RagQualityGate).where(RagQualityGate.course_id == course.id)
        )
    ).scalars().first()
    if gate is None:
        db.add(RagQualityGate(course_id=course.id, status=RagGateStatus.pending))
    await db.commit()
    await db.refresh(run)
    return run


async def run_eval_questions(
    db: AsyncSession,
    *,
    course_id: str,
    questions: list[str],
    clients: Mapping[str, ProviderClient],
    vectors: VectorStore,
    expand_radius: int | None = None,
    mode: Literal["oneshot", "agent"] | None = None,
) -> list[AnswerResult]:
    """The CLI path: answers every question with the gate bypassed.

    ``expand_radius`` selects the eval arm explicitly (0 = arm A,
    serving config = arm B); it is a parameter, never a settings
    mutation, so arms stay reproducible on one deployment. ``mode``
    selects arm C (``"agent"``) explicitly even while deployment config
    keeps the one-shot pipeline serving.
    """
    results: list[AnswerResult] = []
    for question in questions:
        results.append(
            await answer_course_question(
                db,
                course_id=course_id,
                question=question,
                clients=clients,
                vectors=vectors,
                enforce_gate=False,
                expand_radius=expand_radius,
                mode=mode,
            )
        )
    return results


async def latest_eval_run(
    db: AsyncSession, course_id: str
) -> tuple[RagEvalRun | None, list[RagEvalResult], RagQualityGate | None]:
    course = await _course_or_404(db, course_id)
    run = (
        await db.execute(
            select(RagEvalRun)
            .where(RagEvalRun.course_id == course.id)
            .order_by(RagEvalRun.created_at.desc())
            .limit(1)
        )
    ).scalars().first()
    results: list[RagEvalResult] = []
    if run is not None:
        results = list(
            (
                await db.execute(
                    select(RagEvalResult)
                    .where(RagEvalResult.run_id == run.id)
                    .order_by(RagEvalResult.position)
                )
            )
            .scalars()
            .all()
        )
    gate = (
        await db.execute(
            select(RagQualityGate).where(RagQualityGate.course_id == course.id)
        )
    ).scalars().first()
    return run, results, gate


async def submit_eval_grades(
    db: AsyncSession,
    *,
    actor: User,
    course_id: str,
    run_id: str,
    grades: list[tuple[str, EvalVerdict, str | None]],
) -> RagGateStatus:
    """Record admin verdicts and recompute the course gate from the run."""
    from datetime import UTC, datetime

    course = await _course_or_404(db, course_id)
    try:
        run_uid = uuid.UUID(run_id)
    except (ValueError, AttributeError, TypeError):
        raise KnowledgeNotFound("Eval run not found.") from None
    run = (
        await db.execute(
            select(RagEvalRun).where(
                RagEvalRun.id == run_uid, RagEvalRun.course_id == course.id
            )
        )
    ).scalars().first()
    if run is None:
        raise KnowledgeNotFound("Eval run not found.")
    results = list(
        (
            await db.execute(
                select(RagEvalResult).where(RagEvalResult.run_id == run.id)
            )
        )
        .scalars()
        .all()
    )
    by_id = {str(r.id): r for r in results}
    for result_id, verdict, note in grades:
        row = by_id.get(result_id)
        if row is None:
            raise KnowledgeNotFound("Eval result not found.")
        row.verdict = verdict
        if note:
            row.note = note

    gate = (
        await db.execute(
            select(RagQualityGate).where(RagQualityGate.course_id == course.id)
        )
    ).scalars().first()
    if gate is None:
        gate = RagQualityGate(course_id=course.id, status=RagGateStatus.pending)
        db.add(gate)
    # Ticket 04: the gate certifies the run's pipeline, whatever the
    # verdict — a pass stamped with another arm/version stays closed.
    gate.pipeline_version = run.pipeline_version
    graded = [r for r in results if r.verdict != EvalVerdict.pending]
    if results and len(graded) == len(results):
        passed = sum(1 for r in results if r.verdict == EvalVerdict.passed)
        rate = passed / len(results)
        # The gate set is 20-30 questions (ticket 03): a smaller run can
        # never pass, however it was graded.
        gate.status = (
            RagGateStatus.passed
            if len(results) >= 20 and rate >= get_settings().RAG_EVAL_PASS_RATE
            else RagGateStatus.failed
        )
        gate.graded_by = actor.id
        gate.graded_at = datetime.now(UTC)
    else:
        gate.status = RagGateStatus.pending
    await db.commit()
    return gate.status

