"""Nómina (fase 1): ficha del personal, plantillas de turno y horarios de empleados.

Migración no destructiva: cada tabla e índice se crea solo si aún no existe, así
que se puede aplicar varias veces sobre SQLite y PostgreSQL. Incluye un backfill
idempotente: cada empleado con login que aún no tenga ficha recibe una.

Nota de numeración: 0008 la usa la migración de cédula de empleados (PR 18).
Esta migración cuelga de 0007; si 0008 se fusiona antes, basta cambiar
down_revision a "0008" para dejar una sola cabeza.

Revision ID: 0009
"""

from datetime import datetime, timedelta, timezone

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0007"
branch_labels = None
depends_on = None

TABLAS = ("personal_negocio", "turnos_plantilla", "horarios_empleados")
CORREO_INTERNO = "%@empleado.golero.invalid"


def _crear_personal_negocio():
    op.create_table(
        "personal_negocio",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("administrador_id", sa.Integer(), sa.ForeignKey("usuarios.id"), nullable=False),
        sa.Column("negocio_id", sa.Integer(), sa.ForeignKey("negocios.id"), nullable=False),
        # NULL = personal sin cuenta de login (aseo, celador, árbitros ocasionales...).
        sa.Column("usuario_id", sa.Integer(), sa.ForeignKey("usuarios.id"), nullable=True),
        sa.Column("nombre", sa.Text(), nullable=False, server_default=""),
        # Correo de nómina/comprobantes: independiente de usuarios.correo (login).
        sa.Column("correo", sa.Text(), nullable=False, server_default=""),
        sa.Column("telefono", sa.Text(), nullable=False, server_default=""),
        sa.Column("whatsapp", sa.Text(), nullable=False, server_default=""),
        sa.Column("tipo_documento", sa.Text(), nullable=False, server_default="CC"),
        sa.Column("documento", sa.Text(), nullable=False, server_default=""),
        sa.Column("cargo", sa.Text(), nullable=False, server_default=""),
        # fijo, por_turno, por_hora, temporal
        sa.Column("tipo_contrato", sa.Text(), nullable=False, server_default="por_turno"),
        sa.Column("valor_base", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("metodo_pago", sa.Text(), nullable=False, server_default=""),
        sa.Column("banco", sa.Text(), nullable=False, server_default=""),
        # Ahorros, Corriente, Billetera o ''
        sa.Column("tipo_cuenta", sa.Text(), nullable=False, server_default=""),
        sa.Column("numero_cuenta", sa.Text(), nullable=False, server_default=""),
        sa.Column("aplica_seguridad_social", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("fecha_ingreso", sa.Text(), nullable=False, server_default=""),
        sa.Column("notas", sa.Text(), nullable=False, server_default=""),
        sa.Column("activo", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("creado_en", sa.Text(), nullable=False, server_default=""),
    )


def _crear_turnos_plantilla():
    op.create_table(
        "turnos_plantilla",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("administrador_id", sa.Integer(), sa.ForeignKey("usuarios.id"), nullable=False),
        sa.Column("negocio_id", sa.Integer(), sa.ForeignKey("negocios.id"), nullable=False),
        sa.Column("nombre", sa.Text(), nullable=False, server_default=""),
        sa.Column("hora_inicio", sa.Text(), nullable=False, server_default=""),
        sa.Column("hora_fin", sa.Text(), nullable=False, server_default=""),
        sa.Column("horas", sa.Float(), nullable=False, server_default="0"),
        sa.Column("es_descanso", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("valor_turno", sa.Integer(), nullable=True),
        sa.Column("activo", sa.Integer(), nullable=False, server_default="1"),
    )


def _crear_horarios_empleados():
    op.create_table(
        "horarios_empleados",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("administrador_id", sa.Integer(), sa.ForeignKey("usuarios.id"), nullable=False),
        sa.Column("negocio_id", sa.Integer(), sa.ForeignKey("negocios.id"), nullable=False),
        sa.Column("personal_id", sa.Integer(), sa.ForeignKey("personal_negocio.id"), nullable=False),
        sa.Column("fecha", sa.Text(), nullable=False),  # YYYY-MM-DD (día en que empieza el turno)
        sa.Column("turno_id", sa.Integer(), sa.ForeignKey("turnos_plantilla.id"), nullable=True),
        sa.Column("hora_inicio", sa.Text(), nullable=False, server_default=""),
        sa.Column("hora_fin", sa.Text(), nullable=False, server_default=""),
        sa.Column("horas", sa.Float(), nullable=False, server_default="0"),
        # programado, cumplido, falta, descanso, reemplazo
        sa.Column("estado", sa.Text(), nullable=False, server_default="programado"),
        sa.Column("reemplazo_de_id", sa.Integer(), sa.ForeignKey("personal_negocio.id"), nullable=True),
        sa.Column("nota", sa.Text(), nullable=False, server_default=""),
        sa.Column("creado_en", sa.Text(), nullable=False, server_default=""),
    )


INDICES = {
    "idx_personal_admin_negocio": ("personal_negocio", ["administrador_id", "negocio_id"]),
    "idx_turnos_plantilla_admin_negocio": ("turnos_plantilla", ["administrador_id", "negocio_id"]),
    "idx_horarios_emp_admin_negocio": ("horarios_empleados", ["administrador_id", "negocio_id"]),
    "idx_horarios_emp_personal_fecha": ("horarios_empleados", ["personal_id", "fecha"]),
}


def _backfill_empleados(connection, inspector):
    """Crea la ficha de cada empleado con login que aún no la tenga (idempotente)."""
    columnas_usuarios = {c["name"] for c in inspector.get_columns("usuarios")}
    documento = "COALESCE(u.cedula, '')" if "cedula" in columnas_usuarios else "''"
    ahora = datetime.now(timezone(timedelta(hours=-5))).isoformat()
    connection.execute(
        sa.text(
            f"""
            INSERT INTO personal_negocio
                (administrador_id, negocio_id, usuario_id, nombre, correo, telefono, whatsapp,
                 documento, activo, creado_en)
            SELECT n.administrador_id, u.negocio_id, u.id, COALESCE(u.nombre, ''),
                   CASE WHEN u.correo LIKE :interno THEN '' ELSE COALESCE(u.correo, '') END,
                   COALESCE(u.telefono, ''), COALESCE(u.telefono, ''), {documento},
                   COALESCE(u.activo, 1), :ahora
            FROM usuarios u
            JOIN negocios n ON n.id = u.negocio_id
            WHERE u.tipo_usuario = 'empleado'
              AND NOT EXISTS (SELECT 1 FROM personal_negocio p WHERE p.usuario_id = u.id)
            """
        ),
        {"interno": CORREO_INTERNO, "ahora": ahora},
    )


def upgrade():
    connection = op.get_bind()
    inspector = sa.inspect(connection)
    existentes = set(inspector.get_table_names())
    if "personal_negocio" not in existentes:
        _crear_personal_negocio()
    if "turnos_plantilla" not in existentes:
        _crear_turnos_plantilla()
    if "horarios_empleados" not in existentes:
        _crear_horarios_empleados()

    inspector = sa.inspect(connection)
    for tabla in TABLAS:
        indices = {i["name"] for i in inspector.get_indexes(tabla)}
        if tabla == "personal_negocio" and "idx_personal_usuario_unico" not in indices:
            # Un login = una ficha. Índice único parcial (como idx_reservas_turno_activo).
            op.create_index(
                "idx_personal_usuario_unico", "personal_negocio", ["usuario_id"], unique=True,
                sqlite_where=sa.text("usuario_id IS NOT NULL"),
                postgresql_where=sa.text("usuario_id IS NOT NULL"),
            )
        for nombre, (tabla_idx, columnas) in INDICES.items():
            if tabla_idx == tabla and nombre not in indices:
                op.create_index(nombre, tabla, columnas)

    if connection.dialect.name == "postgresql":
        for tabla in TABLAS:
            nombre = connection.dialect.identifier_preparer.quote(tabla)
            connection.exec_driver_sql(f"ALTER TABLE {nombre} ENABLE ROW LEVEL SECURITY")

    _backfill_empleados(connection, inspector)


def downgrade():
    raise RuntimeError("Las tablas de nómina guardan datos del personal; revísalas antes de eliminarlas.")
