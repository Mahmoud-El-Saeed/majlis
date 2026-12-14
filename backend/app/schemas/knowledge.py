from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.models.knowledge import EffectiveGateStatus
from app.schemas.common import enum_str


class ExplanationLinkOut(BaseModel):
    segment_id: str
    source: str
    position: int
    start_ms: int
    end_ms: int
    text: str


class BookPassageOut(BaseModel):
    id: str
    position: int
    text: str
    page_from: int | None = None
    page_to: int | None = None
    links: list[ExplanationLinkOut] = []


class KnowledgeStatusOut(BaseModel):
    passage_status: str
    passage_error: str | None = None
    index_status: str
    index_error: str | None = None
    passages_reviewed_at: datetime | None = None


class BookPassagesOut(KnowledgeStatusOut):
    passages: list[BookPassageOut] = []


class ExplanationLinkIn(BaseModel):
    passage_id: str
    segment_id: str


class ExplanationLinksIn(BaseModel):
    links: list[ExplanationLinkIn] = []


class ReindexOut(BaseModel):
    queued: int


class KnowledgeAskIn(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    # Ticket 04 Slice 4C: absent/null creates a session on the first
    # completed turn; a supplied id continues that conversation.
    session_id: str | None = None


class CitationOut(BaseModel):
    lesson_id: str
    lesson_title: str
    page_from: int | None = None
    page_to: int | None = None
    source_type: str
    # Ticket 04: story position of the cited chunk. Defaulted because
    # stored eval snapshots predate the field and must still validate;
    # new citations always populate it.
    chunk_index: int | None = None
    start_ms: int | None = None
    link: str = ""


class KnowledgeAnswerOut(BaseModel):
    refused: bool
    answer: str | None = None
    citations: list[CitationOut] = []
    # Ticket 04 Slice 4C: the conversation this turn was persisted to.
    session_id: str | None = None


class ChatSessionOut(BaseModel):
    id: str
    title: str
    created_at: datetime
    updated_at: datetime


class ChatMessageOut(BaseModel):
    position: int
    role: str
    text: str
    refused: bool = False
    citations: list[dict] = []


class ChatSessionDetailOut(ChatSessionOut):
    messages: list[ChatMessageOut] = []


class RagEvalResultOut(BaseModel):
    id: str
    question: str
    answer: str | None = None
    refused: bool
    citations: list[dict] = []
    verdict: str
    note: str | None = None


class RagEvalRunOut(BaseModel):
    id: str
    course_id: str
    created_at: datetime
    pipeline_version: str | None = None
    results: list[RagEvalResultOut] = []


class KnowledgeChatStatusOut(BaseModel):
    """Member-readable chat availability (ticket 04): the version-aware
    gate verdict plus this actor's quota state for the course."""

    chat_enabled: bool
    quota_applies: bool
    daily_limit: int
    used_today: int
    remaining_today: int | None = None


class RagLatestEvalOut(BaseModel):
    gate_status: str
    run: RagEvalRunOut | None = None
    # Ticket 04: a stored pass certifies only its own pipeline version.
    # ``effective_status`` is what the Admin panel must claim: "stale"
    # for a pass stamped with any other version than the serving one.
    stored_pipeline_version: str | None = None
    serving_pipeline_version: str = ""
    effective_status: EffectiveGateStatus = EffectiveGateStatus.pending


class EvalGradeIn(BaseModel):
    result_id: str
    verdict: Literal["passed", "failed"]
    note: str | None = Field(default=None, max_length=500)


class EvalGradesIn(BaseModel):
    grades: list[EvalGradeIn] = []


def to_knowledge_status(lesson) -> KnowledgeStatusOut:  # type: ignore[no-untyped-def]
    return KnowledgeStatusOut(
        passage_status=enum_str(lesson.passage_status),
        passage_error=enum_str(lesson.passage_error)
        if lesson.passage_error is not None
        else None,
        index_status=enum_str(lesson.index_status),
        index_error=enum_str(lesson.index_error)
        if lesson.index_error is not None
        else None,
        passages_reviewed_at=lesson.passages_reviewed_at,
    )
