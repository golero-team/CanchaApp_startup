"""Reservas de media hora: minutos jugados por turno.

Migración no destructiva: la columna se agrega solo si aún no existe. NULL
significa una hora completa (60 minutos), así las reservas existentes no cambian.

Revision ID: 0006
"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    existentes = {c["name"] for c in inspector.get_columns("reservas")}
    if "duracion_min" in existentes:
        return
    try:
        op.add_column("reservas", sa.Column("duracion_min", sa.Integer(), nullable=True))
    except Exception as exc:  # pragma: no cover - solo si otra instancia la creó a la vez
        if "duplicate" not in str(exc).lower():
            raise


def downgrade():
    with op.batch_alter_table("reservas") as batch:
        batch.drop_column("duracion_min")
