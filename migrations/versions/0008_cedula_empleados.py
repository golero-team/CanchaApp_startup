"""Cédula en usuarios: los empleados pueden entrar con cédula y contraseña.

Migración no destructiva: la columna y el índice se crean solo si aún no existen.
La cédula vacía ('') no cuenta para la unicidad (índice parcial).

Revision ID: 0008
"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    existentes = {c["name"] for c in inspector.get_columns("usuarios")}
    if "cedula" not in existentes:
        op.add_column(
            "usuarios",
            sa.Column("cedula", sa.Text(), nullable=False, server_default=""),
        )
    indices = {i["name"] for i in inspector.get_indexes("usuarios")}
    if "idx_usuarios_cedula" not in indices:
        op.create_index(
            "idx_usuarios_cedula",
            "usuarios",
            ["cedula"],
            unique=True,
            sqlite_where=sa.text("cedula <> ''"),
            postgresql_where=sa.text("cedula <> ''"),
        )


def downgrade():
    op.drop_index("idx_usuarios_cedula", table_name="usuarios")
    with op.batch_alter_table("usuarios") as batch:
        batch.drop_column("cedula")
