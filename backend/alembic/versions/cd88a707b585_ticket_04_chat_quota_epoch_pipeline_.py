"""ticket 04 chat quota epoch pipeline version

Revision ID: cd88a707b585
Revises: bd89570f92b7
Create Date: 2026-12-11 16:42:54.872248

"""
from alembic import op
import sqlalchemy as sa


revision = 'cd88a707b585'
down_revision = 'bd89570f92b7'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('chat_daily_usage',
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('course_id', sa.Uuid(), nullable=False),
    sa.Column('day', sa.Date(), nullable=False),
    sa.Column('attempted', sa.Integer(), server_default='0', nullable=False),
    sa.CheckConstraint('attempted >= 0', name='ck_chat_daily_usage_attempted'),
    sa.ForeignKeyConstraint(['course_id'], ['courses.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', 'course_id', 'day')
    )
    op.add_column('courses', sa.Column('knowledge_version', sa.Integer(), server_default='0', nullable=False))
    op.add_column('rag_eval_runs', sa.Column('pipeline_version', sa.String(length=120), nullable=True))
    op.add_column('rag_quality_gates', sa.Column('pipeline_version', sa.String(length=120), nullable=True))
    # Rows predating versioning graded a one-shot pipeline that exists no
    # longer; name it explicitly so it can never equal a serving version
    # (which is derived from mode/radius/prompt by pipeline_version_for).
    op.execute(
        "UPDATE rag_eval_runs SET pipeline_version = 'legacy-one-shot' "
        "WHERE pipeline_version IS NULL"
    )
    op.execute(
        "UPDATE rag_quality_gates SET pipeline_version = 'legacy-one-shot' "
        "WHERE pipeline_version IS NULL"
    )


def downgrade() -> None:
    op.drop_column('rag_quality_gates', 'pipeline_version')
    op.drop_column('rag_eval_runs', 'pipeline_version')
    op.drop_column('courses', 'knowledge_version')
    op.drop_table('chat_daily_usage')
