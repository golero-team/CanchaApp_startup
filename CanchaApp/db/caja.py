"""Cierre de caja diario y resumen operativo (Vista General) del negocio."""

from datetime import date, timedelta

from CanchaApp.config import (
    METODOS_PAGO,
    METODO_PAGO_HISTORICO,
    fecha_hora_colombia,
    inicio_turno_fila,
    metodo_pago_normalizado,
)
from CanchaApp.db.connection import obtener_conexion
from CanchaApp.db.tienda import resumen_tienda_caja


def _filtro_negocio(negocio_id, params):
    if negocio_id:
        params.append(int(negocio_id))
        return " AND canchas.negocio_id = ?"
    return ""


def obtener_cierre_caja(administrador_id, fecha_iso, negocio_id=None, registrado_por=None):
    """
    Suma por separado el dinero del día ``fecha_iso`` (por fecha del movimiento):

    - efectivo_recibido: pagos/abonos en efectivo recibidos ese día.
    - total_recibido y por_metodo: todos los ingresos del día por método.
    - abonos_retenidos: abonos de reservas canceladas ese día que se quedaron en caja.
    - devoluciones: abonos devueltos ese día (egresos).
    - saldo_pendiente: lo que falta cobrar en cancha de las reservas activas del día.
    - ingresos_canchas / ingresos_tienda / devoluciones_tienda: desglose por origen. La tienda
      se lee de ``tienda_pagos`` (nunca de ``reserva_pagos``) y se suma a los totales por
      método, total_recibido, devoluciones y neto_caja.
    - cuentas_tienda_abiertas, ventas_anuladas_hoy, cambios_precio_hoy: alertas de la tienda.

    Con ``registrado_por`` (empleado) solo cuenta lo que esa persona registró en su turno.
    """
    conexion = obtener_conexion()

    params = [administrador_id, fecha_iso]
    filtro = _filtro_negocio(negocio_id, params)
    if registrado_por:
        filtro += " AND reserva_pagos.registrado_por = ?"
        params.append(int(registrado_por))
    movimientos = conexion.execute(
        f"""
        SELECT reserva_pagos.*, reservas.fecha AS fecha_reserva, reservas.hora AS hora_reserva,
               COALESCE(NULLIF(reservas.cliente_nombre, ''), NULLIF(reservas.nombre_reserva, ''), 'Cliente') AS cliente,
               canchas.nombre AS cancha, usuarios.nombre AS registrado_por_nombre
        FROM reserva_pagos
        JOIN reservas ON reservas.id = reserva_pagos.reserva_id
        JOIN canchas ON canchas.id = reservas.cancha_id
        LEFT JOIN usuarios ON usuarios.id = reserva_pagos.registrado_por
        WHERE canchas.administrador_id = ? AND substr(reserva_pagos.fecha_registro, 1, 10) = ?{filtro}
        ORDER BY reserva_pagos.fecha_registro DESC, reserva_pagos.id DESC
        """,
        params,
    ).fetchall()

    por_metodo = {m: 0 for m in METODOS_PAGO}
    por_metodo[METODO_PAGO_HISTORICO] = 0
    total_recibido = 0
    devoluciones = 0
    lista_movimientos = []
    for m in movimientos:
        monto = int(m["monto"] or 0)
        es_devolucion = (m["tipo_movimiento"] or "pago") == "devolucion" or monto < 0
        metodo = metodo_pago_normalizado(m["metodo_pago"])
        if es_devolucion:
            devoluciones += abs(monto)
        else:
            total_recibido += monto
            por_metodo[metodo] += monto
        lista_movimientos.append({
            "id": m["id"],
            "hora_registro": (m["fecha_registro"] or "")[11:16],
            "cliente": m["cliente"],
            "cancha": m["cancha"],
            "fecha_reserva": m["fecha_reserva"],
            "hora_reserva": m["hora_reserva"],
            "metodo": metodo,
            "concepto": m["concepto"] or ("Devolución" if es_devolucion else "Pago"),
            "monto": abs(monto),
            "es_devolucion": es_devolucion,
            "registrado_por": m["registrado_por_nombre"] or "",
        })
    ingresos_canchas = total_recibido
    devoluciones_canchas = devoluciones

    tienda = resumen_tienda_caja(conexion, administrador_id, fecha_iso, negocio_id, registrado_por)
    ingresos_tienda = 0
    devoluciones_tienda = 0
    for m in tienda["movimientos"]:
        if m["es_devolucion"]:
            devoluciones_tienda += m["monto"]
        else:
            ingresos_tienda += m["monto"]
            por_metodo[m["metodo"]] = por_metodo.get(m["metodo"], 0) + m["monto"]
    total_recibido += ingresos_tienda
    devoluciones += devoluciones_tienda

    params = [administrador_id, fecha_iso]
    filtro = _filtro_negocio(negocio_id, params)
    if registrado_por:
        filtro += " AND reservas.cancelada_por_id = ?"
        params.append(int(registrado_por))
    retenidas = conexion.execute(
        f"""
        SELECT reservas.id, reservas.fecha, reservas.hora, reservas.monto_retenido,
               COALESCE(NULLIF(reservas.cliente_nombre, ''), NULLIF(reservas.nombre_reserva, ''), 'Cliente') AS cliente,
               canchas.nombre AS cancha
        FROM reservas JOIN canchas ON canchas.id = reservas.cancha_id
        WHERE canchas.administrador_id = ? AND reservas.estado_abono = 'retenido'
          AND substr(reservas.cancelada_en, 1, 10) = ?{filtro}
        ORDER BY reservas.cancelada_en DESC
        """,
        params,
    ).fetchall()
    abonos_retenidos = sum(int(r["monto_retenido"] or 0) for r in retenidas)

    params = [administrador_id, fecha_iso]
    filtro = _filtro_negocio(negocio_id, params)
    activas = conexion.execute(
        f"""
        SELECT reservas.id, reservas.hora, reservas.precio_aplicado, reservas.estado_pago, reservas.monto_abonado,
               COALESCE(NULLIF(reservas.cliente_nombre, ''), NULLIF(reservas.nombre_reserva, ''), 'Cliente') AS cliente,
               canchas.nombre AS cancha, canchas.precio AS precio_base,
               (SELECT COUNT(*) FROM reserva_pagos rp WHERE rp.reserva_id = reservas.id) AS n_pagos,
               (SELECT COALESCE(SUM(rp.monto), 0) FROM reserva_pagos rp WHERE rp.reserva_id = reservas.id) AS pagado
        FROM reservas JOIN canchas ON canchas.id = reservas.cancha_id
        WHERE canchas.administrador_id = ? AND reservas.fecha = ?
          AND reservas.estado IN ('confirmada', 'pendiente') AND COALESCE(reservas.es_bloqueo, 0) = 0{filtro}
        ORDER BY reservas.hora
        """,
        params,
    ).fetchall()
    saldo_pendiente = 0
    pendientes = []
    for r in activas:
        precio = int(r["precio_aplicado"] or r["precio_base"] or 0)
        if r["n_pagos"]:
            pagado = int(r["pagado"] or 0)
        elif (r["estado_pago"] or "") == "pagado":
            pagado = precio
        else:
            pagado = int(r["monto_abonado"] or 0)
        saldo = max(0, precio - pagado)
        if saldo > 0:
            saldo_pendiente += saldo
            pendientes.append({"id": r["id"], "hora": r["hora"], "cliente": r["cliente"],
                               "cancha": r["cancha"], "precio": precio, "pagado": pagado, "saldo": saldo})

    # Abonos de reservas canceladas por el jugador que el dueño aún no ha definido.
    por_definir = []
    if not registrado_por:
        params = [administrador_id]
        filtro = _filtro_negocio(negocio_id, params)
        por_definir = [
            {"id": r["id"], "fecha": r["fecha"], "hora": r["hora"], "cliente": r["cliente"],
             "cancha": r["cancha"], "abono": max(0, int(r["abono"] or 0))}
            for r in conexion.execute(
                f"""
                SELECT reservas.id, reservas.fecha, reservas.hora, canchas.nombre AS cancha,
                       COALESCE(NULLIF(reservas.cliente_nombre, ''), NULLIF(reservas.nombre_reserva, ''), 'Cliente') AS cliente,
                       COALESCE((SELECT SUM(rp.monto) FROM reserva_pagos rp WHERE rp.reserva_id = reservas.id),
                                reservas.monto_abonado) AS abono
                FROM reservas JOIN canchas ON canchas.id = reservas.cancha_id
                WHERE canchas.administrador_id = ? AND reservas.estado_abono = 'por_definir'{filtro}
                ORDER BY reservas.cancelada_en DESC
                """,
                params,
            ).fetchall()
        ]
    conexion.close()

    efectivo = por_metodo.get("Efectivo", 0)
    return {
        "fecha": fecha_iso,
        "efectivo_recibido": efectivo,
        "total_recibido": total_recibido,
        "por_metodo": [{"metodo": k, "total": v} for k, v in por_metodo.items() if v or k in METODOS_PAGO],
        "abonos_retenidos": abonos_retenidos,
        "devoluciones": devoluciones,
        "saldo_pendiente": saldo_pendiente,
        "neto_caja": total_recibido - devoluciones,
        "movimientos": lista_movimientos,
        "retenidas": [dict(r) for r in retenidas],
        "pendientes": pendientes,
        "por_definir": por_definir,
        "ingresos_canchas": ingresos_canchas,
        "devoluciones_canchas": devoluciones_canchas,
        "ingresos_tienda": ingresos_tienda,
        "devoluciones_tienda": devoluciones_tienda,
        "movimientos_tienda": tienda["movimientos"],
        "cuentas_tienda_abiertas": tienda["cuentas_abiertas"],
        "ventas_anuladas_hoy": tienda["anuladas"],
        "cambios_precio_hoy": tienda["cambios_precio"],
    }


def obtener_resumen_operativo(administrador_id, fecha_iso, hora_hm, negocio_id=None):
    """Resumen del día para la Vista General: reservas activas y canchas ocupadas ahora."""
    conexion = obtener_conexion()
    params = [administrador_id]
    filtro = _filtro_negocio(negocio_id, params)
    canchas = conexion.execute(
        f"""
        SELECT canchas.id, canchas.nombre FROM canchas
        WHERE canchas.administrador_id = ? AND COALESCE(canchas.activa, 1) = 1{filtro}
        ORDER BY canchas.nombre
        """,
        params,
    ).fetchall()
    # También se leen los turnos de ayer: la madrugada de un negocio que cierra tarde
    # (p. ej. el turno de la 1 AM del día anterior) está ocurriendo hoy.
    ayer_iso = (date.fromisoformat(fecha_iso) - timedelta(days=1)).isoformat()
    params = [administrador_id, ayer_iso, fecha_iso]
    filtro = _filtro_negocio(negocio_id, params)
    reservas = conexion.execute(
        f"""
        SELECT reservas.id, reservas.cancha_id, reservas.fecha, reservas.hora, reservas.estado_pago,
               COALESCE(reservas.es_bloqueo, 0) AS es_bloqueo,
               COALESCE(NULLIF(reservas.cliente_nombre, ''), NULLIF(reservas.nombre_reserva, ''), 'Cliente') AS cliente,
               canchas.nombre AS cancha,
               negocios.hora_apertura AS hora_apertura, negocios.hora_cierre AS hora_cierre
        FROM reservas JOIN canchas ON canchas.id = reservas.cancha_id
        LEFT JOIN negocios ON negocios.id = canchas.negocio_id
        WHERE canchas.administrador_id = ? AND reservas.fecha IN (?, ?)
          AND reservas.estado IN ('confirmada', 'pendiente'){filtro}
        ORDER BY reservas.fecha, reservas.hora
        """,
        params,
    ).fetchall()
    bloqueos = conexion.execute(
        """
        SELECT horarios.cancha_id, horarios.fecha, horarios.hora,
               negocios.hora_apertura AS hora_apertura, negocios.hora_cierre AS hora_cierre
        FROM horarios
        JOIN canchas ON canchas.id = horarios.cancha_id
        LEFT JOIN negocios ON negocios.id = canchas.negocio_id
        WHERE horarios.fecha IN (?, ?) AND horarios.bloqueado = 1
        """,
        (ayer_iso, fecha_iso),
    ).fetchall()
    conexion.close()

    hora_ahora = fecha_hora_colombia(fecha_iso, f"{hora_hm[:2]}:00")

    def inicio(fila):
        try:
            return inicio_turno_fila(fila)
        except ValueError:
            return None

    ids_canchas = {c["id"] for c in canchas}
    # Reservas del día: las de hoy y la madrugada de ayer que todavía no termina.
    del_dia = [
        (inicio(r), r) for r in reservas
        if r["fecha"] == fecha_iso or (inicio(r) and inicio(r) >= hora_ahora)
    ]
    del_dia = [(dt, r) for dt, r in del_dia if dt is not None]
    del_dia.sort(key=lambda par: par[0])
    ocupadas_ahora = {r["cancha_id"] for dt, r in del_dia if dt == hora_ahora}
    ocupadas_ahora |= {b["cancha_id"] for b in bloqueos
                       if b["cancha_id"] in ids_canchas and inicio(b) == hora_ahora}
    activas = [(dt, r) for dt, r in del_dia if not r["es_bloqueo"]]
    proximas = [dict(r) for dt, r in activas if dt >= hora_ahora][:6]
    activas = [r for _dt, r in activas]
    return {
        "reservas_activas": len(activas),
        "total_canchas": len(canchas),
        "canchas_ocupadas": len(ocupadas_ahora & ids_canchas),
        "canchas_disponibles": len(ids_canchas - ocupadas_ahora),
        "estado_canchas": [
            {"id": c["id"], "nombre": c["nombre"], "ocupada": c["id"] in ocupadas_ahora} for c in canchas
        ],
        "proximas": proximas,
    }
