"""add system_bootstrap_state singleton table for atomic admin bootstrap

Revision ID: c3a1f7b2e904
Revises: b1d4e9a2c701
Create Date: 2026-12-26 15:10:00.000000
"""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa

from alembic import op

revision: str = "c3a1f7b2e904"
down_revision: str | None = "b1d4e9a2c701"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "system_bootstrap_state",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("singleton_key", sa.String(length=40), nullable=False),
        sa.Column("admin_user_id", sa.Uuid(), nullable=False),
        sa.Column("method", sa.String(length=40), nullable=False),
        sa.Column("bootstrapped_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["admin_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("singleton_key", name="uq_system_bootstrap_singleton_key"),
    )

    # En instalaciones existentes que ya tienen un administrador, sellar el estado de bootstrap
    # automáticamente para impedir cualquier re-inicialización posterior.
    conn = op.get_bind()
    admin_row = conn.execute(
        sa.text("SELECT id FROM users WHERE role = 'admin' ORDER BY created_at ASC LIMIT 1")
    ).first()
    if admin_row is not None:
        conn.execute(
            sa.text(
                "INSERT INTO system_bootstrap_state (id, singleton_key, admin_user_id, method, bootstrapped_at) "
                "VALUES (:id, 'initial_admin', :admin_user_id, 'existing_installation_migration', :ts)"
            ),
            {
                "id": str(uuid.uuid4()).replace("-", "")
                if conn.dialect.name == "sqlite"
                else uuid.uuid4(),
                "admin_user_id": admin_row[0],
                "ts": datetime.now(UTC),
            },
        )


def downgrade() -> None:
    op.drop_table("system_bootstrap_state")
