"""ticket 05 exam draft and generation

Revision ID: d0f94fe604bb
Revises: b2edc96e2039
Create Date: 2026-12-18 16:16:19.084107

Reviewed autogenerate candidate (standing workflow):
- The five native PG ENUMs are created explicitly with checkfirst=True and
  every column uses create_type=False, so autogenerate's inline ENUM cannot
  race a second CREATE TYPE (same pattern as bd89570f92b7).
- Existing exams predate draft-first authoring and stay published: the column
  is added nullable, backfilled to published, then made NOT NULL with the
  draft default for every new row (manual and AI-generated).
- Downgrade drops the table/column first, then every enum type, so no enum
  values or orphan types remain.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "d0f94fe604bb"
down_revision = "b2edc96e2039"
branch_labels = None
depends_on = None

exam_status = postgresql.ENUM("draft", "published", name="exam_status", create_type=False)
exam_generation_scope = postgresql.ENUM(
    "lesson", "lessons", "course", name="exam_generation_scope", create_type=False
)
exam_difficulty = postgresql.ENUM(
    "easy", "medium", "hard", name="exam_difficulty", create_type=False
)
exam_generation_status = postgresql.ENUM(
    "processing", "ready", "failed", name="exam_generation_status", create_type=False
)
exam_generation_error_code = postgresql.ENUM(
    "generation_failed",
    "generation_quota_exceeded",
    "generation_no_content",
    name="exam_generation_error_code",
    create_type=False,
)
_ENUMS = (
    exam_status,
    exam_generation_scope,
    exam_difficulty,
    exam_generation_status,
    exam_generation_error_code,
)


def upgrade() -> None:
    bind = op.get_bind()
    for enum_type in _ENUMS:
        enum_type.create(bind, checkfirst=True)

    op.create_table(
        "exam_generations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("course_id", sa.Uuid(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=True),
        sa.Column(
            "scope", exam_generation_scope, server_default="course", nullable=False
        ),
        sa.Column("lesson_ids", sa.JSON(), server_default="[]", nullable=False),
        sa.Column("specs", sa.JSON(), server_default="[]", nullable=False),
        sa.Column(
            "difficulty", exam_difficulty, server_default="medium", nullable=False
        ),
        sa.Column("example_questions", sa.Text(), nullable=True),
        sa.Column("language", sa.String(length=16), server_default="ar", nullable=False),
        sa.Column(
            "status", exam_generation_status, server_default="processing", nullable=False
        ),
        sa.Column("error", exam_generation_error_code, nullable=True),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("exam_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["course_id"], ["courses.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["exam_id"], ["exams.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_exam_generations_course_id"),
        "exam_generations",
        ["course_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_exam_generations_exam_id"),
        "exam_generations",
        ["exam_id"],
        unique=False,
    )
    op.add_column(
        "exams",
        sa.Column("status", exam_status, nullable=True),
    )
    op.execute("UPDATE exams SET status = 'published' WHERE status IS NULL")
    op.alter_column(
        "exams",
        "status",
        nullable=False,
        server_default="draft",
    )


def downgrade() -> None:
    op.drop_column("exams", "status")
    op.drop_index(op.f("ix_exam_generations_exam_id"), table_name="exam_generations")
    op.drop_index(op.f("ix_exam_generations_course_id"), table_name="exam_generations")
    op.drop_table("exam_generations")
    bind = op.get_bind()
    for enum_type in reversed(_ENUMS):
        enum_type.drop(bind, checkfirst=True)
