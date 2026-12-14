import enum
import uuid
from datetime import UTC, date, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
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


class ChatMessageRole(enum.StrEnum):
    """Who wrote one stored chat message (ticket 04, Slice 4C)."""

    user = "user"
    assistant = "assistant"


class EffectiveGateStatus(enum.StrEnum):
    """Ticket 04 derived verdict (not a column): the stored status
    re-judged against the serving pipeline version — a pass stamped
    with another version reads ``stale``, never ``passed``."""

    pending = "pending"
    passed = "passed"
    failed = "failed"
    stale = "stale"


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
    # Ticket 04: the pipeline version that produced this run, derived via
    # pipeline_version_for(mode, radius, prompt_version) — never a
    # hand-maintained string. NULL only on rows predating the column.
    pipeline_version: Mapped[str | None] = mapped_column(String(120), nullable=True)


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
    # Ticket 04: the pipeline version the recorded verdict certifies.
    # Chat opens only when this equals the currently serving version.
    pipeline_version: Mapped[str | None] = mapped_column(String(120), nullable=True)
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


class ChatDailyUsage(Base):
    """Atomic per-UTC-day chat question counter (ticket 04).

    The Chat surface's cost bound: one row per (student, course, day),
    claimed with a conditional upsert before any provider call, exactly
    like ``LlmKeyDailyUsage`` — counting from an audit log would race,
    and a Redis counter would silently reset the quota on flush.
    """

    __tablename__ = "chat_daily_usage"

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    course_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("courses.id", ondelete="CASCADE"), primary_key=True
    )
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    attempted: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    __table_args__ = (
        CheckConstraint("attempted >= 0", name="ck_chat_daily_usage_attempted"),
    )


class ChatSession(Base):
    """One student's per-course conversation (ticket 04, Slice 4C).

    Product history Majlis owns in Postgres — never LangGraph execution
    state. Ownership is per-user regardless of role: an admin previews
    chat with their *own* sessions and can never read a student's.
    Hard delete cascades to messages (and account/course deletion
    cascades here by FK); there is no purge job in v1.
    """

    __tablename__ = "chat_sessions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    course_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("courses.id", ondelete="CASCADE"), index=True
    )
    # First user question, server-truncated by the chat service.
    title: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


# The sessions list reads newest-activity first per (user, course).
Index(
    "ix_chat_sessions_user_course_updated_desc",
    ChatSession.user_id,
    ChatSession.course_id,
    ChatSession.updated_at.desc(),
)


class ChatMessage(Base):
    """One stored turn half (ticket 04, Slice 4C): a user question or the
    assistant's completed answer/refusal. `position` is assigned
    sequentially in the append transaction — ordering never depends on
    timestamp ties. `citations` is a JSON snapshot of the answer DTO
    (citations only, never source text); `pipeline_version` stamps the
    serving pipeline that produced the turn, for later eval/debugging.
    `refused` is meaningful on assistant rows only.
    """

    __tablename__ = "chat_messages"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("chat_sessions.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer)
    role: Mapped[ChatMessageRole] = mapped_column(
        SQLEnum(
            ChatMessageRole,
            name="chat_message_role",
            native_enum=True,
            validate_strings=True,
        ),
    )
    text: Mapped[str] = mapped_column(Text)
    refused: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    citations: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    pipeline_version: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        UniqueConstraint("session_id", "position", name="uq_chat_messages_session_position"),
    )
