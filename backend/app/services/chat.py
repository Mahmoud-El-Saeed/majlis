"""Chat surface (ticket 04): the seam students touch for AI.

Owns everything around the Knowledge core's grounded answer: the
version-aware quality gate, the per-minute burst bucket, the Redis
answer cache, the 30/day/student-per-course Postgres quota, and
(Slice 4C) the persistent per-course conversation history.
Delegates retrieval+generation to ``knowledge.answer_course_question``
— this service never builds prompts or citations itself (it hands over
bounded prior turns as context; the Knowledge core renders them).

Order matters: 404 → membership 403 → session 404 (Slice 4C; an invalid
conversation id never counts quota) → gate 409 → burst 429 → history
load → cache → reserve → provider → persist the completed turn. Gate,
membership, and session resolution precede the cache so a cached answer
can never leak past any of them; the quota is reserved before any
provider call (atomic, race-free) and refunded only when the provider
turn fails busy — the student spent nothing, and nothing is persisted.
"""

import hashlib
import json
import logging
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.chat_cache import ChatCache, chat_cache_key
from app.core.config import get_settings
from app.core.llm.providers import ProviderClient, ProviderFailure
from app.core.rate_limit import allow as rate_limit_allow
from app.core.vector_store import VectorStore
from app.models.knowledge import ChatMessage, ChatSession
from app.models.user import User
from app.repositories.chat_repository import chat_repository
from app.repositories.course_repository import course_repository
from app.schemas.knowledge import CitationOut
from app.services.course_service import can_view, can_write
from app.services.knowledge import (
    AnswerResult,
    ConversationMessage,
    KnowledgeForbidden,
    KnowledgeGateClosed,
    KnowledgeNotFound,
    answer_course_question,
    chat_enabled,
    serving_pipeline_version,
)
from app.services.llm_key_service import LlmCallFailed, LlmKeyError, LlmUnavailable

logger = logging.getLogger(__name__)


class ChatError(Exception):
    def __init__(self, message: str):
        self.message = message
        super().__init__(message)


class ChatQuotaExceeded(ChatError):
    """The student's daily per-course quota is spent (429).

    Raised with its literal detail at the raise site so the
    error-details contract scanner can enumerate the string.
    """


class ChatBurstLimited(ChatError):
    """Too many asks inside one minute (429; existing catalogued detail)."""


@dataclass(frozen=True)
class ChatStatus:
    chat_enabled: bool
    quota_applies: bool
    daily_limit: int
    used_today: int
    remaining_today: int | None


_ARABIC_DIACRITICS = re.compile("[\u064b-\u065f\u0670\u06d6-\u06ed]")
_TATWEEL = "ـ"
_ALEF_FORMS = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه"})


def normalize_chat_question(question: str) -> str:
    """Cache-key normalization only (ticket 04): the question that
    reaches the provider is always the original. Folds the spelling
    variants a student would plausibly retype — diacritics, tatweel,
    alef/ya/ta-marbuta forms, Latin case, whitespace — so repeats hit
    one cached answer."""
    text = question.replace(_TATWEEL, "")
    text = _ARABIC_DIACRITICS.sub("", text)
    text = text.translate(_ALEF_FORMS).lower()
    return " ".join(text.split())


def _deserialize(raw: str) -> AnswerResult | None:
    """A corrupt or foreign cache value is a miss, never an error."""
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    refused = data.get("refused")
    answer = data.get("answer")
    citations = data.get("citations")
    if not isinstance(refused, bool) or not isinstance(citations, list):
        return None
    clean = [c for c in citations if isinstance(c, dict)]
    if len(clean) != len(citations):
        return None
    # Semantically corrupt entries (dicts that are not citations) are
    # misses too — never let one reach the response DTO and 500 the ask.
    try:
        validated = [CitationOut(**c).model_dump() for c in clean]
    except ValidationError:
        return None
    if refused:
        return AnswerResult(refused=True, answer=None, citations=validated)
    if not isinstance(answer, str) or not answer.strip() or not validated:
        return None
    return AnswerResult(refused=False, answer=answer, citations=validated)


async def _viewable_course_or_404(db: AsyncSession, actor: User, course_id: str):
    course = await course_repository.get_by_id(db, course_id)
    if course is None:
        raise KnowledgeNotFound("Course not found.")
    if not await can_view(db, actor, course):
        raise KnowledgeForbidden("Not authorized.")
    return course


_SESSION_TITLE_MAX_CHARS = 120


def _session_title(question: str) -> str:
    """First question, server-truncated (ticket 04 Slice 4C; no LLM titles)."""
    text = question.strip() or question
    return text[:_SESSION_TITLE_MAX_CHARS]


async def _owned_session_or_none(
    db: AsyncSession, actor: User, course, session_id: str | None
) -> ChatSession | None:
    """Resolve a client-supplied session id to the actor's own session.

    Absent id → None (create-on-first-ask). A supplied id that is
    malformed, missing, foreign, or belongs to another course reads as
    404 — never 403, so existence cannot be probed across users.
    """
    if session_id is None:
        return None
    try:
        parsed = uuid.UUID(session_id)
    except (ValueError, AttributeError, TypeError):
        raise KnowledgeNotFound("Chat session not found.") from None
    session = await chat_repository.get_owned_session(
        db, session_id=parsed, user_id=actor.id, course_id=course.id
    )
    if session is None:
        raise KnowledgeNotFound("Chat session not found.")
    return session


async def _persist_turn(
    db: AsyncSession,
    *,
    session: ChatSession | None,
    actor: User,
    course,
    question: str,
    result: AnswerResult,
    pipeline_version: str,
) -> AnswerResult:
    stored = await chat_repository.append_turn(
        db,
        session=session,
        user_id=actor.id,
        course_id=course.id,
        title=_session_title(question),
        question=question,
        answer_text=result.answer or "",
        refused=result.refused,
        citations=result.citations,
        pipeline_version=pipeline_version,
    )
    return AnswerResult(
        refused=result.refused,
        answer=result.answer,
        citations=result.citations,
        session_id=str(stored.id),
    )


async def _recent_history(
    db: AsyncSession, session: ChatSession | None, limit: int
) -> list[ConversationMessage]:
    """The session's last ``limit`` stored messages as prompt context."""
    if session is None or limit <= 0:
        return []
    messages = await chat_repository.list_messages(db, session_id=session.id)
    return [
        ConversationMessage(role=m.role.value, text=m.text, refused=m.refused)
        for m in messages[-limit:]
    ]


def _history_digest(history: list[ConversationMessage]) -> str | None:
    if not history:
        return None
    joined = "\n".join(f"{m.role}:{m.text}:{m.refused}" for m in history)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


async def ask_chat(
    db: AsyncSession,
    actor: User,
    course_id: str,
    question: str,
    *,
    clients: Mapping[str, ProviderClient],
    vectors: VectorStore,
    cache: ChatCache,
    session_id: str | None = None,
) -> AnswerResult:
    settings = get_settings()
    course = await _viewable_course_or_404(db, actor, course_id)
    # Slice 4C: resolve the conversation before gate/cache/reserve — an
    # invalid session id 404s here and never counts quota.
    session = await _owned_session_or_none(db, actor, course, session_id)
    pipeline_version = serving_pipeline_version()
    if not await chat_enabled(db, course.id, pipeline_version):
        raise KnowledgeGateClosed("AI chat is not available yet.")

    quota_applies = not can_write(actor, course)

    if not await rate_limit_allow(
        f"rl:chat-ask:{course.id}:{actor.id}", settings.CHAT_ASK_RATE_PER_MIN
    ):
        raise ChatBurstLimited("Too many requests. Try again in a minute.")

    history = await _recent_history(db, session, settings.CHAT_HISTORY_TURNS)
    key = chat_cache_key(
        course.id,
        course.knowledge_version,
        pipeline_version,
        normalize_chat_question(question),
        history_digest=_history_digest(history),
    )
    try:
        cached_raw = await cache.get(key)
    except Exception:
        logger.warning("Chat cache get failed; treating as miss", exc_info=True)
        cached_raw = None
    if cached_raw is not None:
        cached = _deserialize(cached_raw)
        if cached is not None:
            # A cache hit is still a completed turn: it persists (free of
            # quota, but part of this conversation's history).
            return await _persist_turn(
                db,
                session=session,
                actor=actor,
                course=course,
                question=question,
                result=cached,
                pipeline_version=pipeline_version,
            )
        logger.warning("Chat cache entry unusable; treating as miss")

    day = datetime.now(UTC).date()
    if quota_applies and not await chat_repository.reserve(
        db,
        user_id=actor.id,
        course_id=course.id,
        day=day,
        limit=settings.CHAT_DAILY_QUOTA_PER_STUDENT,
    ):
        raise ChatQuotaExceeded("Daily chat quota exceeded.")

    try:
        result = await answer_course_question(
            db,
            course_id=str(course.id),
            question=question,
            clients=clients,
            vectors=vectors,
            enforce_gate=True,
            history=history or None,
        )
    except (
        KnowledgeGateClosed,
        LlmUnavailable,
        LlmCallFailed,
        LlmKeyError,
        ProviderFailure,
    ):
        # Busy family refunds (the student spent nothing); a gate that
        # flipped between the surface check and the Knowledge core check
        # refunds too — the gate never counts, whatever committed the
        # reservation mid-request.
        if quota_applies:
            try:
                await chat_repository.refund(
                    db, user_id=actor.id, course_id=course.id, day=day
                )
            except Exception:
                logger.warning("Chat quota refund failed", exc_info=True)
        raise

    try:
        await cache.set(
            key,
            json.dumps(
                {
                    "refused": result.refused,
                    "answer": result.answer,
                    "citations": result.citations,
                },
                ensure_ascii=False,
            ),
            settings.CHAT_CACHE_TTL_SEC,
        )
    except Exception:
        logger.warning("Chat cache set failed; answer still returned", exc_info=True)
    # Only a completed grounded/refused result reaches here — busy turns
    # re-raised above, so they persist nothing (and were refunded).
    return await _persist_turn(
        db,
        session=session,
        actor=actor,
        course=course,
        question=question,
        result=result,
        pipeline_version=pipeline_version,
    )


async def chat_status(
    db: AsyncSession, actor: User, course_id: str
) -> ChatStatus:
    settings = get_settings()
    course = await _viewable_course_or_404(db, actor, course_id)
    enabled = await chat_enabled(db, course.id, serving_pipeline_version())
    quota_applies = not can_write(actor, course)
    used = 0
    if quota_applies:
        used = await chat_repository.used_today(
            db,
            user_id=actor.id,
            course_id=course.id,
            day=datetime.now(UTC).date(),
        )
    remaining = (
        max(settings.CHAT_DAILY_QUOTA_PER_STUDENT - used, 0) if quota_applies else None
    )
    return ChatStatus(
        chat_enabled=enabled,
        quota_applies=quota_applies,
        daily_limit=settings.CHAT_DAILY_QUOTA_PER_STUDENT,
        used_today=used,
        remaining_today=remaining,
    )


async def list_chat_sessions(
    db: AsyncSession, actor: User, course_id: str, *, limit: int
) -> list[ChatSession]:
    """The actor's own sessions for the course, newest activity first."""
    course = await _viewable_course_or_404(db, actor, course_id)
    capped = min(limit, get_settings().CHAT_SESSIONS_LIST_MAX)
    return await chat_repository.list_sessions(
        db, user_id=actor.id, course_id=course.id, limit=capped
    )


async def get_chat_session(
    db: AsyncSession, actor: User, course_id: str, session_id: str
) -> tuple[ChatSession, list[ChatMessage]]:
    """One owned session + its messages in position order.

    Checks run course 404 → membership 403 → session 404 (missing or
    not owned), so a foreign id is indistinguishable from a missing one.
    """
    course = await _viewable_course_or_404(db, actor, course_id)
    session = await _owned_session_or_none(db, actor, course, session_id)
    assert session is not None  # a supplied id always resolves or raises
    messages = await chat_repository.list_messages(db, session_id=session.id)
    return session, messages


async def delete_chat_session(
    db: AsyncSession, actor: User, course_id: str, session_id: str
) -> None:
    """Owner-only hard delete; messages cascade by FK."""
    course = await _viewable_course_or_404(db, actor, course_id)
    session = await _owned_session_or_none(db, actor, course, session_id)
    assert session is not None
    await chat_repository.delete_session(db, session)
