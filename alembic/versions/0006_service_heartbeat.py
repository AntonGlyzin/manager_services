"""Push-heartbeat сервисов: last_heartbeat_at и heartbeat_payload.

Revision ID: 0006_service_heartbeat
Revises: 0005_service_mode_health
Create Date: 2026-12-31
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0006_service_heartbeat"
down_revision = "0005_service_mode_health"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("services") as batch:
        batch.add_column(sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("heartbeat_payload", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("services") as batch:
        batch.drop_column("heartbeat_payload")
        batch.drop_column("last_heartbeat_at")
