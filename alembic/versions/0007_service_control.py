"""Управление push-сервисами по имени службы/процесса: control_* и last_control_at.

Revision ID: 0007_service_control
Revises: 0006_service_heartbeat
Create Date: 2027-01-02
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0007_service_control"
down_revision = "0006_service_heartbeat"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("services") as batch:
        batch.add_column(
            sa.Column(
                "control_type",
                sa.String(length=32),
                nullable=False,
                server_default="none",
            )
        )
        batch.add_column(sa.Column("control_target", sa.Text(), nullable=True))
        batch.add_column(
            sa.Column("last_control_at", sa.DateTime(timezone=True), nullable=True)
        )


def downgrade() -> None:
    with op.batch_alter_table("services") as batch:
        batch.drop_column("last_control_at")
        batch.drop_column("control_target")
        batch.drop_column("control_type")
