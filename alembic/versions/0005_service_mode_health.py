"""Режим сервиса и health_url для внешних сервисов.

Revision ID: 0005_service_mode_health
Revises: 0004_incident_lease
Create Date: 2026-12-31
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0005_service_mode_health"
down_revision = "0004_incident_lease"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("services") as batch:
        batch.add_column(
            sa.Column(
                "mode",
                sa.String(length=16),
                nullable=False,
                server_default=sa.text("'managed'"),
            )
        )
        batch.add_column(sa.Column("health_url", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("services") as batch:
        batch.drop_column("health_url")
        batch.drop_column("mode")
