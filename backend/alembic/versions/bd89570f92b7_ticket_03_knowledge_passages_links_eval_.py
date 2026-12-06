"""ticket 03 knowledge passages links eval gate

Revision ID: bd89570f92b7
Revises: cd6b30fe96b7
Create Date: 2026-12-06 10:19:37.258843

Reviewed autogenerate candidate (standing workflow):
- The six native PG ENUMs are created explicitly with checkfirst=True and
  every column uses create_type=False, so autogenerate's inline ENUM cannot
  race a second CREATE TYPE (same pattern as 5de9af2f74f2). Downgrade drops
  the columns/tables first, then every type, so no orphans remain.
- `knowledge_error_code` backs both lesson error columns (one type, as the
  models declare it).
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "bd89570f92b7"
down_revision = "cd6b30fe96b7"
branch_labels = None
depends_on = None

passage_status = postgresql.ENUM(
    "pending", "processing", "ready", "failed",
    name="passage_status", create_type=False,
)
index_status = postgresql.ENUM(
    "pending", "processing", "ready", "failed",
    name="index_status", create_type=False,
)
knowledge_error_code = postgresql.ENUM(
    "mapping_failed", "mapping_quota_exceeded",
    "indexing_failed", "indexing_quota_exceeded",
    name="knowledge_error_code", create_type=False,
)
explanation_link_source = postgresql.ENUM(
    "ai_proposed", "teacher",
    name="explanation_link_source", create_type=False,
)
eval_verdict = postgresql.ENUM(
    "pending", "passed", "failed",
    name="eval_verdict", create_type=False,
)
rag_gate_status = postgresql.ENUM(
    "pending", "passed", "failed",
    name="rag_gate_status", create_type=False,
)
_ENUMS = (
    passage_status,
    index_status,
    knowledge_error_code,
    explanation_link_source,
    eval_verdict,
    rag_gate_status,
)


def upgrade() -> None:
    bind = op.get_bind()
    for enum_type in _ENUMS:
        enum_type.create(bind, checkfirst=True)

    op.create_table(
        "rag_eval_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("course_id", sa.Uuid(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["course_id"], ["courses.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_rag_eval_runs_course_id"), "rag_eval_runs", ["course_id"], unique=False
    )
    op.create_table(
        "rag_quality_gates",
        sa.Column("course_id", sa.Uuid(), nullable=False),
        sa.Column(
            "status", rag_gate_status, server_default="pending", nullable=False
        ),
        sa.Column("graded_by", sa.Uuid(), nullable=True),
        sa.Column("graded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["course_id"], ["courses.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["graded_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("course_id"),
    )
    op.create_table(
        "book_passages",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("lesson_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("page_from", sa.Integer(), nullable=True),
        sa.Column("page_to", sa.Integer(), nullable=True),
        sa.CheckConstraint(
            "page_from IS NULL OR page_to IS NULL OR page_from <= page_to",
            name="ck_book_passages_pages_range",
        ),
        sa.ForeignKeyConstraint(["lesson_id"], ["lessons.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "lesson_id", "position", name="uq_book_passages_lesson_position"
        ),
    )
    op.create_index(
        op.f("ix_book_passages_lesson_id"), "book_passages", ["lesson_id"], unique=False
    )
    op.create_table(
        "rag_eval_results",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), server_default="0", nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("answer", sa.Text(), nullable=True),
        sa.Column("refused", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("citations", sa.JSON(), server_default="[]", nullable=False),
        sa.Column("verdict", eval_verdict, server_default="pending", nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["run_id"], ["rag_eval_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_rag_eval_results_run_id"), "rag_eval_results", ["run_id"], unique=False
    )
    op.create_table(
        "explanation_links",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("passage_id", sa.Uuid(), nullable=False),
        sa.Column("caption_segment_id", sa.Uuid(), nullable=False),
        sa.Column(
            "source",
            explanation_link_source,
            server_default="ai_proposed",
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["caption_segment_id"], ["caption_segments.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["passage_id"], ["book_passages.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "passage_id", "caption_segment_id", name="uq_explanation_links_pair"
        ),
    )
    op.create_index(
        op.f("ix_explanation_links_caption_segment_id"),
        "explanation_links",
        ["caption_segment_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_explanation_links_passage_id"),
        "explanation_links",
        ["passage_id"],
        unique=False,
    )
    op.add_column(
        "lessons",
        sa.Column(
            "passage_status",
            passage_status,
            server_default="pending",
            nullable=False,
        ),
    )
    op.add_column(
        "lessons",
        sa.Column("passage_error", knowledge_error_code, nullable=True),
    )
    op.add_column("lessons", sa.Column("passage_job_id", sa.Uuid(), nullable=True))
    op.add_column(
        "lessons",
        sa.Column("passages_reviewed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "lessons",
        sa.Column(
            "index_status", index_status, server_default="pending", nullable=False
        ),
    )
    op.add_column(
        "lessons",
        sa.Column("index_error", knowledge_error_code, nullable=True),
    )
    op.add_column("lessons", sa.Column("index_job_id", sa.Uuid(), nullable=True))


def downgrade() -> None:
    op.drop_column("lessons", "index_job_id")
    op.drop_column("lessons", "index_error")
    op.drop_column("lessons", "index_status")
    op.drop_column("lessons", "passages_reviewed_at")
    op.drop_column("lessons", "passage_job_id")
    op.drop_column("lessons", "passage_error")
    op.drop_column("lessons", "passage_status")
    op.drop_index(
        op.f("ix_explanation_links_passage_id"), table_name="explanation_links"
    )
    op.drop_index(
        op.f("ix_explanation_links_caption_segment_id"),
        table_name="explanation_links",
    )
    op.drop_table("explanation_links")
    op.drop_index(op.f("ix_rag_eval_results_run_id"), table_name="rag_eval_results")
    op.drop_table("rag_eval_results")
    op.drop_index(op.f("ix_book_passages_lesson_id"), table_name="book_passages")
    op.drop_table("book_passages")
    op.drop_table("rag_quality_gates")
    op.drop_index(op.f("ix_rag_eval_runs_course_id"), table_name="rag_eval_runs")
    op.drop_table("rag_eval_runs")

    bind = op.get_bind()
    for enum_type in reversed(_ENUMS):
        enum_type.drop(bind, checkfirst=True)
