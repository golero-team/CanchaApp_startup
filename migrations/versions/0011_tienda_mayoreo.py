"""Tienda: precio por mayoreo (precio más barato desde cierta cantidad).

precio_mayoreo = 0 significa que el producto no tiene precio por mayoreo.
Migración no destructiva: cada columna se agrega solo si aún no existe.

Revision ID: 0011
"""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

COLUMNAS = [
    sa.Column("precio_mayoreo", sa.Integer(), nullable=False, server_default="0"),
    sa.Column("cantidad_mayoreo", sa.Integer(), nullable=False, server_default="0"),
]


def upgrade():
    existentes = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("tienda_productos")}
    for columna in COLUMNAS:
        if columna.name not in existentes:
            op.add_column("tienda_productos", columna)


def downgrade():
    raise RuntimeError("El precio por mayoreo es parte del historial de precios; revísalo antes de eliminarlo.")
