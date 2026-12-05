"""drop llm_api_keys model column

Revision ID: cd6b30fe96b7
Revises: 5de9af2f74f2
Create Date: 2026-12-05 17:05:02.908886

Reviewed autogenerate candidate (standing workflow): the only change is
dropping ``llm_api_keys.model``. Model names are deployment configuration
now (per provider: fast/strong/embedding — see ``llm_key_service.model_for``);
a credential row carries only its provider, since one credential works for
every model its provider offers. ``llm_usage_log.model`` is untouched: it is
the audit record of the model actually called.

Downgrade re-adds the column with an empty-string server default so existing
rows satisfy NOT NULL; the per-key model names themselves are not restored
(they live in configuration now).
"""

from alembic import op
import sqlalchemy as sa

revision = "cd6b30fe96b7"
down_revision = "5de9af2f74f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_column("llm_api_keys", "model")


def downgrade() -> None:
    op.add_column(
        "llm_api_keys",
        sa.Column("model", sa.String(length=120), server_default="", nullable=False),
    )
    # Drop the temporary default so the restored schema matches the original
    # column exactly (no server_default) — downgrade→autogenerate stays clean.
    op.alter_column("llm_api_keys", "model", server_default=None)
