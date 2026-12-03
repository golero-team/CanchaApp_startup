"""Clientes propios de un negocio (Fase 2): ficha, historial y puntos/premios."""

from config import ahora_colombia
from db.connection import obtener_conexion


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


def buscar_clientes_negocio(negocio_id, q=""):
    """Lista clientes del negocio filtrados por nombre (NUNCA se expone el teléfono en sugerencias salvo ficha)."""
    conexion = obtener_conexion()
    if q:
        like = "%" + _norm_nombre(q).lower() + "%"
        filas = conexion.execute(
            "SELECT * FROM clientes_negocio WHERE negocio_id = ? AND lower(trim(nombre)) LIKE ? ORDER BY nombre ASC LIMIT 50",
            (negocio_id, like),
        ).fetchall()
    else:
        filas = conexion.execute(
            "SELECT * FROM clientes_negocio WHERE negocio_id = ? ORDER BY nombre ASC LIMIT 200", (negocio_id,)
        ).fetchall()
    conexion.close()
    return filas


def existe_nombre_con_telefono_distinto(negocio_id, nombre, telefono, excluir_id=None):
    """True si ya hay un cliente con ese nombre (normalizado) en el negocio y su teléfono es distinto/no vacío."""
    nombre_n = _norm_nombre(nombre).lower()
    tel_n = _norm_tel(telefono)
    conexion = obtener_conexion()
    try:
        sql = "SELECT id, telefono FROM clientes_negocio WHERE negocio_id = ? AND lower(trim(nombre)) = ?"
        params = [negocio_id, nombre_n]
        if excluir_id:
            sql += " AND id != ?"
            params.append(excluir_id)
        for f in conexion.execute(sql, params).fetchall():
            existente = _norm_tel(f["telefono"])
            if existente and tel_n and existente != tel_n:
                return True
            if existente and not tel_n:
                return True
        return False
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


def metricas_cliente(negocio_id, cliente_id):
    """Métricas + historial del cliente dentro del negocio."""
    conexion = obtener_conexion()
    negocio_id = int(negocio_id)
    cliente_id = int(cliente_id)
    base = """
        FROM reservas
        JOIN canchas ON reservas.cancha_id = canchas.id
        WHERE canchas.negocio_id = ? AND reservas.cliente_id = ? AND COALESCE(reservas.es_bloqueo,0) = 0
    """
    total_reservas = conexion.execute("SELECT COUNT(*) AS n " + base + " AND reservas.estado != 'cancelada'", (negocio_id, cliente_id)).fetchone()["n"]
    total_invertido = conexion.execute(
        "SELECT COALESCE(SUM(reservas.precio_aplicado),0) AS s " + base + " AND reservas.estado IN ('confirmada','pendiente','pagado')",
        (negocio_id, cliente_id),
    ).fetchone()["s"]
    cancha_row = conexion.execute(
        "SELECT canchas.nombre AS nombre, COUNT(*) AS n " + base + " AND reservas.estado != 'cancelada' GROUP BY reservas.cancha_id ORDER BY n DESC, canchas.nombre ASC LIMIT 1",
        (negocio_id, cliente_id),
    ).fetchone()
    cancha_mas = cancha_row["nombre"] if cancha_row else None
    historial = conexion.execute(
        """
        SELECT reservas.fecha, reservas.hora, reservas.estado, reservas.estado_pago, reservas.precio_aplicado,
               canchas.nombre AS cancha, reservas.es_bloqueo
        FROM reservas JOIN canchas ON reservas.cancha_id = canchas.id
        WHERE canchas.negocio_id = ? AND reservas.cliente_id = ?
        ORDER BY reservas.fecha DESC, reservas.hora DESC
        """,
        (negocio_id, cliente_id),
    ).fetchall()
    conexion.close()
    return {
        "total_reservas": total_reservas,
        "total_invertido": total_invertido,
        "cancha_mas_reservada": cancha_mas,
        "historial": historial,
    }


def canjear_premio(cliente_id, horas_meta):
    """Marca un premio reclamado si el cliente alcanzó la meta; resta las horas usadas. Devuelve (ok,msg)."""
    conexion = obtener_conexion()
    try:
        f = conexion.execute("SELECT horas_acumuladas, premios_reclamados FROM clientes_negocio WHERE id = ?", (cliente_id,)).fetchone()
        if not f:
            return False, "Cliente no encontrado."
        if (f["horas_acumuladas"] or 0) < horas_meta:
            return False, "El cliente aún no alcanza la meta."
        conexion.execute(
            "UPDATE clientes_negocio SET horas_acumuladas = horas_acumuladas - ?, premios_reclamados = premios_reclamados + 1 WHERE id = ?",
            (horas_meta, cliente_id),
        )
        conexion.commit()
        return True, "Premio canjeado."
    finally:
        conexion.close()
