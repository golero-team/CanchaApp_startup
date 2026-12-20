"""Gastos del negocio para la caja neta (cobrado - devoluciones - gastos).

Migración no destructiva: la tabla se crea solo si aún no existe.

Revision ID: 0007
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    if "gastos" in inspector.get_table_names():
        return
    op.create_table(
        "gastos",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("administrador_id", sa.Integer(), sa.ForeignKey("usuarios.id"), nullable=False),
        # NULL = gasto general de todos los negocios del dueño.
        sa.Column("negocio_id", sa.Integer(), sa.ForeignKey("negocios.id"), nullable=True),
        sa.Column("fecha", sa.Text(), nullable=False),
        sa.Column("concepto", sa.Text(), nullable=False, server_default=""),
        sa.Column("monto", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("metodo_pago", sa.Text(), nullable=False, server_default="Efectivo"),
        sa.Column("registrado_por", sa.Integer(), sa.ForeignKey("usuarios.id"), nullable=True),
        sa.Column("creado_en", sa.Text(), nullable=False, server_default=""),
    )
    op.create_index("idx_gastos_admin_fecha", "gastos", ["administrador_id", "fecha"])


def downgrade():
    raise RuntimeError("La tabla gastos guarda historial de dinero; revísala antes de eliminarla.")
