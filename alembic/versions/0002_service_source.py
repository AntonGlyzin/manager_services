"""Добавить services.source_path и services.logging_type.

Revision ID: 0002_service_source
Revises: 0001_initial
Create Date: 2026-12-28
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002_service_source"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("services") as batch:
        batch.add_column(sa.Column("source_path", sa.Text(), nullable=True))
        batch.add_column(
            sa.Column(
                "logging_type",
                sa.String(length=32),
                nullable=False,
                server_default="python_logging",
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("services") as batch:
        batch.drop_column("logging_type")
        batch.drop_column("source_path")
