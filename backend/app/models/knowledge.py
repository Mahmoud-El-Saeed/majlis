import enum
import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy import Enum as SQLEnum
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class ExplanationLinkSource(enum.StrEnum):
    """Who proposed an Explanation link: the mapping workflow or the teacher."""

    ai_proposed = "ai_proposed"
    teacher = "teacher"


class EvalVerdict(enum.StrEnum):
    """Admin's manual grade for one eval answer (the quality gate)."""

    pending = "pending"
    passed = "passed"
    failed = "failed"


class RagGateStatus(enum.StrEnum):
    """Per-course quality-gate state recorded from eval grading."""

    pending = "pending"
    passed = "passed"
    failed = "failed"


class BookPassage(Base):
    """A Book passage (CONTEXT.md): an identified slice of a lesson's pasted
    book transcript. The unit used for RAG indexing and citation."""

    __tablename__ = "book_passages"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    lesson_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("lessons.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    page_from: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page_to: Mapped[int | None] = mapped_column(Integer, nullable=True)

    __table_args__ = (
        UniqueConstraint("lesson_id", "position", name="uq_book_passages_lesson_position"),
        CheckConstraint(
            "page_from IS NULL OR page_to IS NULL OR page_from <= page_to",
            name="ck_book_passages_pages_range",
        ),
    )


class ExplanationLink(Base):
    """An Explanation link (CONTEXT.md): passage ↔ caption segment where the
    sheikh explained it. Queryable rows, never an opaque document."""

    __tablename__ = "explanation_links"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    passage_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("book_passages.id", ondelete="CASCADE"), index=True
    )
    caption_segment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("caption_segments.id", ondelete="CASCADE"), index=True
    )
    source: Mapped[ExplanationLinkSource] = mapped_column(
        SQLEnum(
            ExplanationLinkSource,
            name="explanation_link_source",
            native_enum=True,
            validate_strings=True,
        ),
        default=ExplanationLinkSource.ai_proposed,
        server_default="ai_proposed",
    )

    __table_args__ = (
        UniqueConstraint(
            "passage_id", "caption_segment_id", name="uq_explanation_links_pair"
        ),
    )


class RagEvalRun(Base):
    """One manual quality-gate eval run over a course's knowledge base."""

    __tablename__ = "rag_eval_runs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    course_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("courses.id", ondelete="CASCADE"), index=True
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )


class RagEvalResult(Base):
    """One eval question, its answer + citations snapshot, and the admin's
    manual verdict. `citations` is a JSON snapshot of the DTO the answerer
    returned (lesson/page/timestamp), never source text."""

    __tablename__ = "rag_eval_results"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("rag_eval_runs.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    question: Mapped[str] = mapped_column(Text)
    answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    refused: Mapped[bool] = mapped_column(default=False, server_default="false")
    citations: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    verdict: Mapped[EvalVerdict] = mapped_column(
        SQLEnum(
            EvalVerdict,
            name="eval_verdict",
            native_enum=True,
            validate_strings=True,
        ),
        default=EvalVerdict.pending,
        server_default="pending",
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)


class RagQualityGate(Base):
    """The recorded gate verdict per course. Chat (ticket 04) reads this row;
    recording a pass is enforced here, never merely documented."""

    __tablename__ = "rag_quality_gates"

    course_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("courses.id", ondelete="CASCADE"), primary_key=True
    )
    status: Mapped[RagGateStatus] = mapped_column(
        SQLEnum(
            RagGateStatus,
            name="rag_gate_status",
            native_enum=True,
            validate_strings=True,
        ),
        default=RagGateStatus.pending,
        server_default="pending",
    )
    graded_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    graded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
