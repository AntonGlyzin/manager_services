"""Добавить services.start_command и services.autostart.

Revision ID: 0003_service_process
Revises: 0002_service_source
Create Date: 2026-12-28
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003_service_process"
down_revision = "0002_service_source"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("services") as batch:
        batch.add_column(sa.Column("start_command", sa.Text(), nullable=True))
        batch.add_column(
            sa.Column(
                "autostart",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("0"),
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("services") as batch:
        batch.drop_column("autostart")
        batch.drop_column("start_command")
