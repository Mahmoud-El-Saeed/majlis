"""ticket 07 chat_grade purpose

Revision ID: 62e5848c987b
Revises: d0f94fe604bb
Create Date: 2026-12-18 19:21:26.799703

Hand-written enum alteration (standing ENUM flow): autogenerate does not
detect new values on existing native PG enums. ADR-0022 adds ``chat_grade``
to ``llm_purpose`` so the agent's fused grade/rewrite call is visible in the
usage log instead of being buried under ``generation``.

Downgrade note (the awkward part): Postgres cannot drop a value from an
existing enum type without recreating the type and rewriting every column
that uses it. The downgrade therefore succeeds by deleting ``chat_grade``
usage rows (so the old application never meets an enum value it does not
know) and leaving the value present but unused in ``llm_purpose``. Re-running
upgrade is idempotent via ``IF NOT EXISTS``.
"""
from alembic import op


revision = "62e5848c987b"
down_revision = "d0f94fe604bb"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TYPE llm_purpose ADD VALUE IF NOT EXISTS 'chat_grade'")


def downgrade() -> None:
    # Remove rows the pre-ticket-07 application cannot decode, then leave the
    # enum value in place (Postgres cannot remove an enum value in place).
    op.execute("DELETE FROM llm_usage_log WHERE purpose = 'chat_grade'")
