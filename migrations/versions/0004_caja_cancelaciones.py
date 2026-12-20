"""Caja: destino del abono al cancelar y tipo de movimiento de caja.

Migración no destructiva: cada columna se agrega solo si aún no existe, así que
se puede aplicar sobre bases de prueba con datos (SQLite) y sobre PostgreSQL.

Revision ID: 0004
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

COLUMNAS = {
    "reservas": [
        # '' (sin abono o sin decidir), 'retenido' (queda en caja) o 'devuelto' (egreso).
        sa.Column("estado_abono", sa.Text(), nullable=False, server_default=""),
        sa.Column("monto_retenido", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("monto_devuelto", sa.Integer(), nullable=False, server_default="0"),
    ],
    "reserva_pagos": [
        # 'pago' (ingreso) o 'devolucion' (egreso, se guarda con monto negativo).
        sa.Column("tipo_movimiento", sa.Text(), nullable=False, server_default="pago"),
    ],
}


def upgrade():
    inspector = sa.inspect(op.get_bind())
    for tabla, columnas in COLUMNAS.items():
        existentes = {c["name"] for c in inspector.get_columns(tabla)}
        for columna in columnas:
            if columna.name in existentes:
                continue
            try:
                op.add_column(tabla, columna)
            except Exception as exc:  # pragma: no cover - solo si otra instancia la creó a la vez
                if "duplicate" not in str(exc).lower():
                    raise


def downgrade():
    raise RuntimeError("Las columnas de caja guardan historial de dinero; revísalas antes de eliminarlas.")
