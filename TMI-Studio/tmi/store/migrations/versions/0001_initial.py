"""initial schema: app_meta, queue_jobs

Revision ID: 0001_initial
Revises:
Create Date: 2026-11-25
"""
from alembic import op
import sqlalchemy as sa

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "app_meta",
        sa.Column("key", sa.String(128), primary_key=True),
        sa.Column("value", sa.Text()),
        sa.Column("updated_at", sa.Float()),
    )
    op.create_table(
        "queue_jobs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("kind", sa.String(128), nullable=False),
        sa.Column("queue", sa.String(64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("run_at", sa.Float(), nullable=False),
        sa.Column("lease_owner", sa.String(128)),
        sa.Column("lease_expires_at", sa.Float()),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False),
        sa.Column("result", sa.JSON()),
        sa.Column("last_error", sa.Text()),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.Column("updated_at", sa.Float(), nullable=False),
        sa.Column("finished_at", sa.Float()),
    )
    op.create_index("ix_queue_jobs_claim", "queue_jobs", ["queue", "status", "run_at", "priority"])
    op.create_index("ix_queue_jobs_kind", "queue_jobs", ["kind"])


def downgrade() -> None:
    op.drop_index("ix_queue_jobs_kind", table_name="queue_jobs")
    op.drop_index("ix_queue_jobs_claim", table_name="queue_jobs")
    op.drop_table("queue_jobs")
    op.drop_table("app_meta")
