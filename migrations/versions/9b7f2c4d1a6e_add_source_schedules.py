"""add source schedules

Revision ID: 9b7f2c4d1a6e
Revises: 63ede1880ce1
Create Date: 2026-12-26 11:00:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "9b7f2c4d1a6e"
down_revision: Union[str, None] = "63ede1880ce1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "source_schedules",
        sa.Column("source_id", sa.String(length=64), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_discovery_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_outcome", sa.String(length=24), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("last_request_key", sa.String(length=200), nullable=True),
        sa.Column("last_request_kind", sa.String(length=32), nullable=True),
        sa.Column("last_run_id", sa.Uuid(), nullable=True),
        sa.Column(
            "consecutive_successes", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "consecutive_failures", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("cooldown_level", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("cooldown_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("runs_attempted", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("runs_succeeded", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("runs_blocked", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "consecutive_successes >= 0", name="ck_schedule_successes_nonnegative"
        ),
        sa.CheckConstraint(
            "consecutive_failures >= 0", name="ck_schedule_failures_nonnegative"
        ),
        sa.CheckConstraint("cooldown_level >= 0", name="ck_schedule_level_nonnegative"),
        sa.CheckConstraint("runs_attempted >= 0", name="ck_schedule_attempts_nonnegative"),
        sa.CheckConstraint("runs_succeeded >= 0", name="ck_schedule_succeeded_nonnegative"),
        sa.CheckConstraint("runs_blocked >= 0", name="ck_schedule_blocked_nonnegative"),
        sa.ForeignKeyConstraint(["last_run_id"], ["ingestion_runs.id"]),
        sa.PrimaryKeyConstraint("source_id"),
    )
    op.create_index(
        op.f("ix_source_schedules_next_attempt_at"),
        "source_schedules",
        ["next_attempt_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_source_schedules_next_attempt_at"), table_name="source_schedules"
    )
    op.drop_table("source_schedules")
