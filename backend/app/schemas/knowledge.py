from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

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


class CitationOut(BaseModel):
    lesson_id: str
    lesson_title: str
    page_from: int | None = None
    page_to: int | None = None
    source_type: str
    start_ms: int | None = None
    link: str = ""


class KnowledgeAnswerOut(BaseModel):
    refused: bool
    answer: str | None = None
    citations: list[CitationOut] = []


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
    results: list[RagEvalResultOut] = []


class RagLatestEvalOut(BaseModel):
    gate_status: str
    run: RagEvalRunOut | None = None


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
