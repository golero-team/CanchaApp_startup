"""Tienda / cantina interna: productos, ventas, pagos, inventario e historial de precios.

Migración no destructiva: cada tabla e índice se crea solo si aún no existe, así
que se puede aplicar varias veces sobre SQLite y PostgreSQL. El dinero de la tienda
vive en ``tienda_pagos`` y nunca toca ``reserva_pagos``.

Revision ID: 0010
"""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

TABLAS = (
    "tienda_productos", "tienda_ventas", "tienda_venta_items",
    "tienda_pagos", "tienda_inventario_mov", "tienda_precio_historial",
)


def _id():
    return sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True)


def _usuario(nombre, nullable=False):
    return sa.Column(nombre, sa.Integer(), sa.ForeignKey("usuarios.id"), nullable=nullable)


def _negocio():
    return sa.Column("negocio_id", sa.Integer(), sa.ForeignKey("negocios.id"), nullable=False)


def _texto(nombre, default=""):
    return sa.Column(nombre, sa.Text(), nullable=False, server_default=default)


def _entero(nombre, default="0"):
    return sa.Column(nombre, sa.Integer(), nullable=False, server_default=default)


def _crear_productos():
    op.create_table(
        "tienda_productos",
        _id(), _usuario("administrador_id"), _negocio(),
        # Código de barras escaneado o código corto manual (ej. 244), normalizado en mayúsculas.
        _texto("codigo"),
        sa.Column("nombre", sa.Text(), nullable=False),
        _texto("categoria", "Bebida"),  # Cerveza, Bebida, Snack, Otro
        sa.Column("precio_venta", sa.Integer(), nullable=False),
        _entero("costo_compra"),
        _entero("stock_actual"),
        _entero("stock_minimo"),
        _entero("activo", "1"),
        sa.Column("creado_en", sa.Text(), nullable=False),
    )


def _crear_ventas():
    op.create_table(
        "tienda_ventas",
        _id(), _usuario("administrador_id"), _negocio(),
        sa.Column("reserva_id", sa.Integer(), sa.ForeignKey("reservas.id", ondelete="SET NULL"), nullable=True),
        sa.Column("cliente_id", sa.Integer(), sa.ForeignKey("clientes_negocio.id", ondelete="SET NULL"),
                  nullable=True),
        _texto("etiqueta", "Mostrador"),
        _texto("estado", "abierta"),  # abierta, pagada, anulada
        _entero("total"),
        _entero("monto_pagado"),
        _usuario("registrado_por"),
        sa.Column("creado_en", sa.Text(), nullable=False),
        _texto("cerrada_en"),
        _usuario("anulada_por", nullable=True),
        _texto("anulada_en"),
        _texto("motivo_anulacion"),
    )


def _crear_items():
    op.create_table(
        "tienda_venta_items",
        _id(),
        sa.Column("venta_id", sa.Integer(), sa.ForeignKey("tienda_ventas.id", ondelete="CASCADE"), nullable=False),
        sa.Column("producto_id", sa.Integer(), sa.ForeignKey("tienda_productos.id"), nullable=False),
        sa.Column("nombre_snapshot", sa.Text(), nullable=False),
        sa.Column("cantidad", sa.Integer(), nullable=False),
        sa.Column("precio_unitario", sa.Integer(), nullable=False),
        _entero("costo_unitario"),
    )


def _crear_pagos():
    op.create_table(
        "tienda_pagos",
        _id(),
        sa.Column("venta_id", sa.Integer(), sa.ForeignKey("tienda_ventas.id", ondelete="CASCADE"), nullable=False),
        sa.Column("monto", sa.Integer(), nullable=False),  # negativo si es devolución
        sa.Column("metodo_pago", sa.Text(), nullable=False),
        _texto("tipo_movimiento", "pago"),  # pago, devolucion
        _texto("concepto"),
        sa.Column("fecha_registro", sa.Text(), nullable=False),
        _usuario("registrado_por"),
    )


def _crear_inventario():
    op.create_table(
        "tienda_inventario_mov",
        _id(), _usuario("administrador_id"), _negocio(),
        sa.Column("producto_id", sa.Integer(), sa.ForeignKey("tienda_productos.id"), nullable=False),
        sa.Column("tipo", sa.Text(), nullable=False),  # entrada, venta, anulacion, merma, ajuste
        sa.Column("cantidad", sa.Integer(), nullable=False),  # + entra, - sale
        _entero("costo_unitario"),
        sa.Column("venta_id", sa.Integer(), sa.ForeignKey("tienda_ventas.id", ondelete="SET NULL"), nullable=True),
        _texto("nota"),
        _usuario("registrado_por"),
        sa.Column("creado_en", sa.Text(), nullable=False),
    )


def _crear_precio_historial():
    op.create_table(
        "tienda_precio_historial",
        _id(), _usuario("administrador_id"), _negocio(),
        sa.Column("producto_id", sa.Integer(), sa.ForeignKey("tienda_productos.id"), nullable=False),
        sa.Column("campo", sa.Text(), nullable=False),  # precio_venta, costo_compra
        sa.Column("valor_anterior", sa.Integer(), nullable=False),
        sa.Column("valor_nuevo", sa.Integer(), nullable=False),
        _texto("motivo"),
        _usuario("usuario_id"),
        sa.Column("creado_en", sa.Text(), nullable=False),
    )


CREADORES = {
    "tienda_productos": _crear_productos,
    "tienda_ventas": _crear_ventas,
    "tienda_venta_items": _crear_items,
    "tienda_pagos": _crear_pagos,
    "tienda_inventario_mov": _crear_inventario,
    "tienda_precio_historial": _crear_precio_historial,
}

INDICES = {
    "idx_tienda_productos_admin_negocio": ("tienda_productos", ["administrador_id", "negocio_id", "activo"]),
    "idx_tienda_ventas_admin_negocio_estado": ("tienda_ventas", ["administrador_id", "negocio_id", "estado"]),
    "idx_tienda_ventas_reserva": ("tienda_ventas", ["reserva_id"]),
    "idx_tienda_venta_items_venta": ("tienda_venta_items", ["venta_id"]),
    "idx_tienda_pagos_venta": ("tienda_pagos", ["venta_id"]),
    "idx_tienda_pagos_fecha": ("tienda_pagos", ["fecha_registro"]),
    "idx_tienda_inv_producto_fecha": ("tienda_inventario_mov", ["producto_id", "creado_en"]),
    "idx_tienda_precio_admin_negocio_fecha": ("tienda_precio_historial", ["administrador_id", "negocio_id", "creado_en"]),
}


def upgrade():
    connection = op.get_bind()
    inspector = sa.inspect(connection)
    existentes = set(inspector.get_table_names())
    for tabla in TABLAS:  # en orden: las FKs apuntan a tablas ya creadas
        if tabla not in existentes:
            CREADORES[tabla]()

    inspector = sa.inspect(connection)
    for tabla in TABLAS:
        indices = {i["name"] for i in inspector.get_indexes(tabla)}
        if tabla == "tienda_productos" and "idx_tienda_productos_codigo_unico" not in indices:
            # Código único por negocio, permitiendo varios productos sin código ('').
            # Índice único parcial (mismo patrón que idx_reservas_turno_activo).
            condicion = sa.text("codigo IS NOT NULL AND codigo <> ''")
            op.create_index(
                "idx_tienda_productos_codigo_unico", "tienda_productos", ["negocio_id", "codigo"], unique=True,
                sqlite_where=condicion, postgresql_where=condicion,
            )
        for nombre, (tabla_idx, columnas) in INDICES.items():
            if tabla_idx == tabla and nombre not in indices:
                op.create_index(nombre, tabla, columnas)

    if connection.dialect.name == "postgresql":
        for tabla in TABLAS:
            nombre = connection.dialect.identifier_preparer.quote(tabla)
            connection.exec_driver_sql(f"ALTER TABLE {nombre} ENABLE ROW LEVEL SECURITY")


def downgrade():
    raise RuntimeError("Las tablas de la tienda guardan historial de dinero e inventario; revísalas antes de eliminarlas.")
