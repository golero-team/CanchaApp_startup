"""Recuperación de contraseña: contador de intentos fallidos del código.

Migración no destructiva: la columna se agrega solo si aún no existe.

Revision ID: 0005
"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    existentes = {c["name"] for c in inspector.get_columns("usuarios")}
    if "intentos_recuperacion" in existentes:
        return
    try:
        op.add_column(
            "usuarios",
            sa.Column("intentos_recuperacion", sa.Integer(), nullable=False, server_default="0"),
        )
    except Exception as exc:  # pragma: no cover - solo si otra instancia la creó a la vez
        if "duplicate" not in str(exc).lower():
            raise


def downgrade():
    with op.batch_alter_table("usuarios") as batch:
        batch.drop_column("intentos_recuperacion")
