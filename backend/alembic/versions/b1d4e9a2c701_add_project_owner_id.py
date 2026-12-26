"""add project owner_id for per-user isolation

Revision ID: b1d4e9a2c701
Revises: 95bd2fac5072
Create Date: 2026-12-26 09:15:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b1d4e9a2c701"
down_revision: str | None = "95bd2fac5072"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("projects") as batch_op:
        batch_op.add_column(sa.Column("owner_id", sa.Uuid(), nullable=True))
        batch_op.create_index("ix_projects_owner_id", ["owner_id"], unique=False)
        batch_op.create_foreign_key(
            "fk_projects_owner_id_users",
            "users",
            ["owner_id"],
            ["id"],
            ondelete="CASCADE",
        )

    # Asigna proyectos heredados sin dueño al primer administrador registrado.
    conn = op.get_bind()
    admin_row = conn.execute(
        sa.text("SELECT id FROM users WHERE role = 'admin' ORDER BY created_at ASC LIMIT 1")
    ).first()
    if admin_row is not None:
        conn.execute(
            sa.text("UPDATE projects SET owner_id = :owner_id WHERE owner_id IS NULL"),
            {"owner_id": admin_row[0]},
        )


def downgrade() -> None:
    with op.batch_alter_table("projects") as batch_op:
        batch_op.drop_constraint("fk_projects_owner_id_users", type_="foreignkey")
        batch_op.drop_index("ix_projects_owner_id")
        batch_op.drop_column("owner_id")
