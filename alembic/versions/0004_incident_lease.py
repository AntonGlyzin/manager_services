"""Очередь инцидентов: lease/claim/retry и поля ошибок анализа.

Revision ID: 0004_incident_lease
Revises: 0003_service_process
Create Date: 2026-12-29
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0004_incident_lease"
down_revision = "0003_service_process"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("incidents") as batch:
        batch.add_column(sa.Column("claimed_by", sa.String(length=64), nullable=True))
        batch.add_column(sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(
            sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0"))
        )
        batch.add_column(
            sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True)
        )
        batch.add_column(sa.Column("last_error", sa.Text(), nullable=True))
    with op.batch_alter_table("ai_analyses") as batch:
        batch.add_column(
            sa.Column("steps", sa.Integer(), nullable=False, server_default=sa.text("0"))
        )
        batch.add_column(sa.Column("error", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("ai_analyses") as batch:
        batch.drop_column("error")
        batch.drop_column("steps")
    with op.batch_alter_table("incidents") as batch:
        batch.drop_column("last_error")
        batch.drop_column("next_retry_at")
        batch.drop_column("attempts")
        batch.drop_column("claimed_at")
        batch.drop_column("claimed_by")
