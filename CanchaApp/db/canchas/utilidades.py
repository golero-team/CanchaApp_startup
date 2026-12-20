"""Acceso y reglas de canchas: utilidades."""

from CanchaApp.horas import formato_12h
from urllib.parse import quote
from CanchaApp.config import (
    metodo_pago_normalizado,
    telefono_whatsapp_co,
)


def _solo_digitos(valor):
    return "".join(ch for ch in str(valor or "") if ch.isdigit())


def _metodo_pago_valido(metodo):
    return metodo_pago_normalizado(metodo)


def construir_enlace_comprobante_whatsapp(
    nombre_negocio,
    nombre_cancha,
    fecha_iso,
    hora_hm,
    precio,
    pagado,
    telefono,
    confirmada=False,
    nombre_cliente="",
    duracion_min=60,
):
    """Devuelve un enlace wa.me con el comprobante digital estructurado de la reserva."""
    tel_wa = telefono_whatsapp_co(telefono)
    if not tel_wa:
        return ""
    precio = max(0, int(precio or 0))
    pagado = max(0, min(int(pagado or 0), precio))
    saldo = max(0, precio - pagado)
    estado = "Confirmada 100%" if confirmada else "Reservada (pendiente de confirmación)"
    lineas = [
        f"*{nombre_negocio or 'Golero'}*",
        "Comprobante de reserva",
        "",
        f"Cliente: {nombre_cliente or 'Cliente'}",
        f"Cancha: {nombre_cancha}",
        f"Fecha: {fecha_iso}",
        f"Hora: {formato_12h(hora_hm)} · Duración: {duracion_min} minutos",
        f"Valor total: ${precio:,}".replace(",", "."),
        f"Pagado / abonado: ${pagado:,}".replace(",", "."),
        f"Saldo pendiente en cancha: ${saldo:,}".replace(",", "."),
        f"Estado: {estado}",
        "",
        "¡Te esperamos! — Golero",
    ]
    return f"https://wa.me/{tel_wa}?text={quote(chr(10).join(lineas), safe='')}"


def _hora_a_minutos(hora_hm):
    """'HH:MM' -> minutos desde medianoche, o None si no es válido."""
    try:
        h, m = str(hora_hm).strip().split(":")
        return int(h) * 60 + int(m)
    except (ValueError, AttributeError):
        return None


def _hora_dentro(hora_hm, inicio, fin):
    """True si inicio <= hora_hm <= fin (strings HH:MM; vacíos se ignoran)."""
    if not inicio or not fin:
        return False
    h = _hora_a_minutos(hora_hm)
    i = _hora_a_minutos(inicio)
    f = _hora_a_minutos(fin)
    if h is None or i is None or f is None:
        return False
    return i <= h <= f


def _turno_dentro_horario(hora_hm, apertura, cierre):
    """True si un turno de 1 hora que empieza en hora_hm cabe en el horario del negocio.

    La apertura es inclusiva y el cierre exclusivo: si el negocio cierra a las 22:00,
    el último turno es el de las 21:00. Sin horario definido, cualquier hora vale.
    """
    if not apertura or not cierre:
        return True
    h = _hora_a_minutos(hora_hm)
    i = _hora_a_minutos(apertura)
    f = _hora_a_minutos(cierre)
    if h is None or i is None or f is None:
        return False
    return i <= h < f


def _valor(fila, clave, defecto=""):
    """Lee un campo opcional de una fila SQLite sin fallar si la consulta no lo incluyó."""
    try:
        valor = fila[clave]
    except (IndexError, KeyError):
        return defecto
    return defecto if valor is None else valor


def _mapa_red_flags_negocio(conexion, negocio_id):
    """Índice de clientes del negocio para detectar inasistencias por id, usuario, teléfono o nombre."""
    mapa = {"id": {}, "usuario": {}, "tel": {}, "nombre": {}}
    if not negocio_id:
        return mapa
    filas = conexion.execute(
        """
        SELECT id, nombre, telefono, usuario_id, inasistencias, red_flag
        FROM clientes_negocio WHERE negocio_id = ?
        """,
        (negocio_id,),
    ).fetchall()
    for fila in filas:
        datos = dict(fila)
        mapa["id"].setdefault(fila["id"], datos)
        tel = _solo_digitos(fila["telefono"])
        if tel:
            mapa["tel"].setdefault(tel, datos)
        nombre = " ".join((fila["nombre"] or "").strip().split()).lower()
        if nombre:
            mapa["nombre"].setdefault(nombre, datos)
        if fila["usuario_id"]:
            mapa["usuario"].setdefault(fila["usuario_id"], datos)
    return mapa


def _red_flag_de_reserva(mapa, reserva):
    """Devuelve (red_flag, inasistencias) del cliente asociado a una reserva."""
    if not reserva:
        return 0, 0
    cliente = mapa["id"].get(reserva.get("cliente_id"))
    if not cliente and reserva.get("usuario_id"):
        cliente = mapa["usuario"].get(reserva["usuario_id"])
    if not cliente:
        tel = _solo_digitos(reserva.get("cliente_telefono") or reserva.get("telefono_reserva") or reserva.get("telefono_usuario"))
        if tel:
            cliente = mapa["tel"].get(tel)
    if not cliente:
        nombre = " ".join((reserva.get("cliente_nombre") or reserva.get("nombre_reserva") or reserva.get("nombre_usuario") or "").strip().split()).lower()
        if nombre:
            cliente = mapa["nombre"].get(nombre)
    if not cliente:
        return 0, 0
    return (1 if cliente.get("red_flag") else 0), int(cliente.get("inasistencias") or 0)


def _pagos_por_reserva(conexion, reserva_ids):
    """Suma real de movimientos en reserva_pagos y métodos usados por reserva."""
    if not reserva_ids:
        return {}
    marcas = ",".join("?" for _ in reserva_ids)
    filas = conexion.execute(
        f"""
        SELECT reserva_id, COALESCE(SUM(monto), 0) AS total,
               GROUP_CONCAT(DISTINCT metodo_pago) AS metodos
        FROM reserva_pagos
        WHERE reserva_id IN ({marcas})
        GROUP BY reserva_id
        """,
        list(reserva_ids),
    ).fetchall()
    return {
        f["reserva_id"]: {"total": int(f["total"] or 0), "metodos": ",".join(dict.fromkeys(
            metodo_pago_normalizado(m) for m in (f["metodos"] or "").split(",") if m
        ))}
        for f in filas
    }


def _cobrado_de_reserva(reserva, pago_info=None):
    """Cobrado real: movimientos de reserva_pagos; si no hay, respaldo en campos históricos."""
    precio = int(reserva.get("precio_aplicado") or reserva.get("precio_base") or reserva.get("precio") or 0)
    total = int((pago_info or {}).get("total") or 0)
    if total > 0:
        return min(total, precio)
    estado = (reserva.get("estado_pago") or "pendiente").lower()
    if estado == "pagado":
        return precio
    if estado == "abonado":
        return min(int(reserva.get("monto_abonado") or 0), precio)
    return 0
