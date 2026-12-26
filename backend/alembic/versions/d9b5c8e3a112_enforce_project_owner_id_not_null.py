"""enforce projects.owner_id NOT NULL after safe administrative verification

Revision ID: d9b5c8e3a112
Revises: c3a1f7b2e904
Create Date: 2026-12-26 15:25:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d9b5c8e3a112"
down_revision: str | None = "c3a1f7b2e904"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    conn = op.get_bind()
    null_count = conn.execute(
        sa.text("SELECT COUNT(*) FROM projects WHERE owner_id IS NULL")
    ).scalar_one()
    if null_count > 0:
        raise RuntimeError(
            f"No se puede aplicar NOT NULL a projects.owner_id: existen {null_count} proyecto(s) "
            "sin propietario. Ejecuta primero el procedimiento de recuperación administrativa "
            "`python -m app.modules.auth.ownership_recovery --dry-run` y resuelve cada proyecto "
            "mediante evidencia o `--assign <project_id>=<owner_email>`."
        )

    with op.batch_alter_table("projects") as batch_op:
        batch_op.alter_column("owner_id", existing_type=sa.Uuid(), nullable=False)


def downgrade() -> None:
    with op.batch_alter_table("projects") as batch_op:
        batch_op.alter_column("owner_id", existing_type=sa.Uuid(), nullable=True)
