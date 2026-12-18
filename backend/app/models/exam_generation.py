import enum
import uuid
from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime, ForeignKey, String, Text, Uuid
from sqlalchemy import Enum as SQLEnum
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class ExamGenerationScope(enum.StrEnum):
    """Which lessons the generated draft may draw from."""

    lesson = "lesson"
    lessons = "lessons"
    course = "course"


class ExamDifficulty(enum.StrEnum):
    """Requested difficulty for a generated draft."""

    easy = "easy"
    medium = "medium"
    hard = "hard"


class ExamGenerationStatus(enum.StrEnum):
    """Background generation lifecycle (ticket 05)."""

    processing = "processing"
    ready = "ready"
    failed = "failed"


class ExamGenerationErrorCode(enum.StrEnum):
    """User-facing generation failure reasons (Arabic lives in the frontend)."""

    generation_failed = "generation_failed"
    generation_quota_exceeded = "generation_quota_exceeded"
    generation_no_content = "generation_no_content"


class ExamGeneration(Base):
    """One durable AI exam-generation job.

    The job row owns status/error and the claim token; the generated draft is
    created atomically with its Questions when the job succeeds, so a failed
    run never leaves an empty Exam in the teacher's list.
    """

    __tablename__ = "exam_generations"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    course_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("courses.id", ondelete="CASCADE"), index=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    scope: Mapped[ExamGenerationScope] = mapped_column(
        SQLEnum(
            ExamGenerationScope,
            name="exam_generation_scope",
            native_enum=True,
            validate_strings=True,
        ),
        default=ExamGenerationScope.course,
        server_default="course",
    )
    # JSON list of lesson UUID strings; empty for whole-course scope.
    lesson_ids: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    # JSON list of {type, count, score} requested question specs.
    specs: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    difficulty: Mapped[ExamDifficulty] = mapped_column(
        SQLEnum(
            ExamDifficulty,
            name="exam_difficulty",
            native_enum=True,
            validate_strings=True,
        ),
        default=ExamDifficulty.medium,
        server_default="medium",
    )
    example_questions: Mapped[str | None] = mapped_column(Text, nullable=True)
    language: Mapped[str] = mapped_column(String(16), default="ar", server_default="ar")
    status: Mapped[ExamGenerationStatus] = mapped_column(
        SQLEnum(
            ExamGenerationStatus,
            name="exam_generation_status",
            native_enum=True,
            validate_strings=True,
        ),
        default=ExamGenerationStatus.processing,
        server_default="processing",
    )
    error: Mapped[ExamGenerationErrorCode | None] = mapped_column(
        SQLEnum(
            ExamGenerationErrorCode,
            name="exam_generation_error_code",
            native_enum=True,
            validate_strings=True,
        ),
        nullable=True,
    )
    job_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    exam_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("exams.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
