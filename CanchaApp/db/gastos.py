"""Gastos del negocio (arriendo, luz, arbitraje, aseo...) para calcular la caja neta."""

from CanchaApp.config import METODOS_PAGO, ahora_colombia, metodo_pago_normalizado
from CanchaApp.db.connection import obtener_conexion

MAX_MONTO_GASTO = 100_000_000


def registrar_gasto(administrador_id, fecha_iso, concepto, monto, metodo_pago="Efectivo",
                    negocio_id=None, registrado_por=None):
    """Guarda un gasto. Devuelve (ok, mensaje)."""
    concepto = (concepto or "").strip()[:120]
    if not concepto:
        return False, "Escribe en qué se gastó el dinero."
    try:
        monto = int(str(monto).replace(".", "").replace(",", "").replace("$", "").strip())
    except (TypeError, ValueError):
        return False, "El monto del gasto no es válido."
    if monto <= 0 or monto > MAX_MONTO_GASTO:
        return False, "El monto del gasto debe ser mayor que cero."
    if metodo_pago not in METODOS_PAGO:
        metodo_pago = "Efectivo"
    conexion = obtener_conexion()
    if negocio_id:
        dueno = conexion.execute(
            "SELECT 1 FROM negocios WHERE id = ? AND administrador_id = ?", (int(negocio_id), administrador_id)
        ).fetchone()
        if not dueno:
            conexion.close()
            return False, "Ese negocio no es tuyo."
    conexion.execute(
        """
        INSERT INTO gastos (administrador_id, negocio_id, fecha, concepto, monto, metodo_pago, registrado_por, creado_en)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (administrador_id, int(negocio_id) if negocio_id else None, fecha_iso, concepto, monto,
         metodo_pago, registrado_por, ahora_colombia().isoformat()),
    )
    conexion.commit()
    conexion.close()
    return True, "Gasto registrado."


def eliminar_gasto(gasto_id, administrador_id):
    conexion = obtener_conexion()
    cursor = conexion.execute(
        "DELETE FROM gastos WHERE id = ? AND administrador_id = ?", (int(gasto_id), administrador_id)
    )
    conexion.commit()
    borrado = (cursor.rowcount or 0) > 0
    conexion.close()
    return borrado


def obtener_gastos(administrador_id, desde, hasta, negocio_id=None, registrado_por=None):
    """Gastos entre dos fechas ISO (inclusive). Con negocio_id solo los de ese negocio."""
    where = ["gastos.administrador_id = ?", "gastos.fecha >= ?", "gastos.fecha <= ?"]
    params = [administrador_id, desde, hasta]
    if negocio_id:
        where.append("gastos.negocio_id = ?")
        params.append(int(negocio_id))
    if registrado_por:
        where.append("gastos.registrado_por = ?")
        params.append(int(registrado_por))
    conexion = obtener_conexion()
    filas = conexion.execute(
        f"""
        SELECT gastos.*, negocios.nombre AS negocio, usuarios.nombre AS registrado_por_nombre
        FROM gastos
        LEFT JOIN negocios ON negocios.id = gastos.negocio_id
        LEFT JOIN usuarios ON usuarios.id = gastos.registrado_por
        WHERE {" AND ".join(where)}
        ORDER BY gastos.fecha ASC, gastos.id ASC
        """,
        params,
    ).fetchall()
    conexion.close()
    return [
        {
            "id": f["id"],
            "fecha": f["fecha"],
            "concepto": f["concepto"],
            "monto": int(f["monto"] or 0),
            "metodo": metodo_pago_normalizado(f["metodo_pago"]),
            "negocio": f["negocio"] or "General",
            "registrado_por": f["registrado_por_nombre"] or "",
        }
        for f in filas
    ]
