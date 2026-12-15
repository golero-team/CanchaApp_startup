"""Clientes propios de un negocio (Fase 2): ficha, historial y puntos/premios."""

from CanchaApp.config import ahora_colombia
from CanchaApp.db.connection import obtener_conexion


def _norm_nombre(nombre):
    """Normaliza un nombre: colapsa espacios y trim (comparación ignora mayúsculas)."""
    return " ".join((nombre or "").strip().split())


def _norm_tel(telefono):
    return "".join(ch for ch in (telefono or "") if ch.isdigit())


def obtener_o_crear_cliente_negocio(negocio_id, nombre, telefono="", usuario_id=None, notas=""):
    """Devuelve el cliente del negocio (match por teléfono si hay, si no por nombre normalizado). Crea si no existe."""
    nombre_n = _norm_nombre(nombre)
    tel_n = _norm_tel(telefono)
    conexion = obtener_conexion()
    try:
        # match por teléfono dentro del negocio
        fila = None
        if tel_n:
            fila = conexion.execute(
                "SELECT * FROM clientes_negocio WHERE negocio_id = ? AND REPLACE(REPLACE(telefono,' ',''),'+','') = ? ORDER BY id ASC LIMIT 1",
                (negocio_id, tel_n),
            ).fetchone()
        # si no, match por nombre normalizado
        if not fila and nombre_n:
            fila = conexion.execute(
                "SELECT * FROM clientes_negocio WHERE negocio_id = ? AND lower(trim(nombre)) = ? ORDER BY id ASC LIMIT 1",
                (negocio_id, nombre_n.lower()),
            ).fetchone()
        if fila:
            return fila["id"], False
        cursor = conexion.cursor()
        cursor.execute(
            """
            INSERT INTO clientes_negocio (negocio_id, nombre, telefono, notas, usuario_id, horas_acumuladas, premios_reclamados, fecha_creacion)
            VALUES (?, ?, ?, ?, ?, 0, 0, ?)
            """,
            (negocio_id, nombre_n or "Cliente", telefono or "", notas or "", usuario_id, ahora_colombia().isoformat()),
        )
        conexion.commit()
        return cursor.lastrowid, True
    finally:
        conexion.close()


def obtener_cliente_negocio(cliente_id, negocio_id=None):
    conexion = obtener_conexion()
    if negocio_id is not None:
        f = conexion.execute(
            "SELECT * FROM clientes_negocio WHERE id = ? AND negocio_id = ?", (cliente_id, negocio_id)
        ).fetchone()
    else:
        f = conexion.execute("SELECT * FROM clientes_negocio WHERE id = ?", (cliente_id,)).fetchone()
    conexion.close()
    return f

