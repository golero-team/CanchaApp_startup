"""Protege las tablas frente a la Data API pública de Supabase."""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

TABLES = (
    "usuarios", "suscripciones", "negocios", "canchas", "cancha_deportes", "cancha_fotos",
    "tarifas_cancha", "horarios", "reservas", "reserva_pagos", "reservas_fijas",
    "reservas_fijas_excepciones", "clientes_negocio", "calificaciones_cancha", "favoritos",
    "equipos", "equipo_integrantes", "partidos", "solicitudes", "notificaciones",
)


def upgrade():
    connection = op.get_bind()
    if connection.dialect.name == "postgresql":
        for table in TABLES:
            name = connection.dialect.identifier_preparer.quote(table)
            connection.exec_driver_sql(f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY")


def downgrade():
    raise RuntimeError("La protección de la Data API debe revisarse explícitamente antes de desactivarla.")
