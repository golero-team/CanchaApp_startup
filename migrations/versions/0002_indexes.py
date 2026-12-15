"""Índices de lectura para agenda, usuarios y duelos."""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

INDEXES = {
    "idx_reservas_usuario_fecha": ("reservas", ["usuario_id", "fecha"]),
    "idx_reservas_cancha_fecha": ("reservas", ["cancha_id", "fecha"]),
    "idx_horarios_cancha_fecha": ("horarios", ["cancha_id", "fecha", "hora"]),
    "idx_canchas_admin": ("canchas", ["administrador_id"]),
    "idx_negocios_admin": ("negocios", ["administrador_id"]),
    "idx_solicitudes_partido_estado": ("solicitudes", ["partido_id", "estado"]),
    "idx_partidos_fecha": ("partidos", ["fecha", "hora"]),
    "idx_notificaciones_usuario": ("notificaciones", ["usuario_id", "enviada"]),
}


def upgrade():
    for name, (table, columns) in INDEXES.items():
        op.create_index(name, table, columns)


def downgrade():
    for name, (table, _) in INDEXES.items():
        op.drop_index(name, table_name=table)
