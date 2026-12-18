"""experientiallabs provider

Revision ID: 2768b127098d
Revises: 62e5848c987b
Create Date: 2026-12-18 18:45:00.000000

Hand-written enum alteration (standing ENUM flow): autogenerate does not
detect new values on existing native PG enums. Adds ``experientiallabs`` to
``llm_provider`` for the OpenAI-compatible chat provider.

Downgrade note: Postgres cannot drop a value from an existing enum type in
place. The downgrade deletes rows carrying the new provider value (the old
application cannot decode it) and leaves the value present but unused.
Re-running upgrade is idempotent via ``IF NOT EXISTS``.
"""
from alembic import op


revision = "2768b127098d"
down_revision = "62e5848c987b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TYPE llm_provider ADD VALUE IF NOT EXISTS 'experientiallabs'"
    )


def downgrade() -> None:
    # Remove rows the pre-provider application cannot decode, then leave the
    # enum value in place (Postgres cannot remove an enum value in place).
    op.execute(
        "DELETE FROM llm_usage_log WHERE provider = 'experientiallabs'"
    )
    op.execute("DELETE FROM llm_api_keys WHERE provider = 'experientiallabs'")
