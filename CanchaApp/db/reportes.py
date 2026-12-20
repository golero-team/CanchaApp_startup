"""Reportes del dueño.

Dos fechas distintas, como en el cierre de caja diario:

- Lo VENDIDO (alquileres, generado, cobrado y pendiente de esas reservas) va por la
  fecha de la reserva.
- La CAJA (ingresos por método, devoluciones, gastos y caja neta) va por la fecha en
  que se registró el pago. Un abono recibido hoy para una reserva del mes que viene
  entra en la caja de hoy.

Las sumas de pagos se hacen en SQL (agrupadas), así el reporte no baja un pago por fila.
"""

import calendar
from datetime import date, timedelta
from urllib.parse import quote

from CanchaApp.config import (
    METODOS_PAGO,
    METODO_PAGO_HISTORICO,
    ZONA_COLOMBIA,
    hoy_colombia,
    inicio_turno_fila,
    metodo_pago_normalizado,
)
from CanchaApp.db.connection import obtener_conexion
from CanchaApp.db.gastos import obtener_gastos
from CanchaApp.media import formatear_precio

MODOS = ("dia", "mes", "anio", "rango")
MESES = [
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
]
MAX_DIAS_RANGO = 731
_CLIENTE_SQL = "COALESCE(NULLIF(reservas.cliente_nombre, ''), NULLIF(reservas.nombre_reserva, ''), 'Cliente')"
_CANCHA_SQL = (
    "CASE WHEN negocios.nombre IS NULL OR LOWER(TRIM(negocios.nombre)) = LOWER(TRIM(canchas.nombre)) "
    "THEN canchas.nombre ELSE negocios.nombre || ' · ' || canchas.nombre END"
)


# ---------------------------------------------------------------- períodos

def _fecha(valor):
    try:
        return date.fromisoformat(str(valor or "").strip()[:10])
    except ValueError:
        return None


def _fin_de_mes(anio, mes):
    return date(anio, mes, calendar.monthrange(anio, mes)[1])


def _mes_anterior(anio, mes):
    return (anio - 1, 12) if mes == 1 else (anio, mes - 1)


def nombre_mes(anio_mes):
    anio, mes = int(anio_mes[:4]), int(anio_mes[5:7])
    return f"{MESES[mes - 1].capitalize()} {anio}"


def rango_periodo(modo, periodo="", desde="", hasta="", hoy=None):
    """Normaliza el período pedido.

    modo: dia (periodo AAAA-MM-DD), mes (AAAA-MM), anio (AAAA) o rango (desde/hasta).
    Devuelve desde/hasta ISO, cómo agrupar la serie, una etiqueta y el período anterior
    del mismo tamaño para comparar.
    """
    hoy = hoy or hoy_colombia()
    periodo = (periodo or "").strip()
    if modo not in MODOS:
        modo = "mes"

    if modo == "dia":
        d = _fecha(periodo) if len(periodo) == 10 else None
        d = d or hoy
        ant = d - timedelta(days=1)
        return {
            "modo": modo, "periodo": d.isoformat(), "desde": d.isoformat(), "hasta": d.isoformat(),
            "agrupar": "hora", "etiqueta": f"Día {d.isoformat()}",
            "anterior": {"desde": ant.isoformat(), "hasta": ant.isoformat(), "etiqueta": f"Día {ant.isoformat()}"},
        }

    if modo == "anio":
        anio = int(periodo) if periodo.isdigit() and len(periodo) == 4 and 2000 <= int(periodo) <= 2100 else hoy.year
        return {
            "modo": modo, "periodo": str(anio), "desde": f"{anio}-01-01", "hasta": f"{anio}-12-31",
            "agrupar": "mes", "etiqueta": f"Año {anio}",
            "anterior": {"desde": f"{anio - 1}-01-01", "hasta": f"{anio - 1}-12-31", "etiqueta": f"Año {anio - 1}"},
        }

    if modo == "rango":
        a = _fecha(desde) or hoy.replace(day=1)
        b = _fecha(hasta) or hoy
        if a > b:
            a, b = b, a
        if (b - a).days + 1 > MAX_DIAS_RANGO:
            a = b - timedelta(days=MAX_DIAS_RANGO - 1)
        dias = (b - a).days + 1
        ant_hasta = a - timedelta(days=1)
        ant_desde = ant_hasta - timedelta(days=dias - 1)
        return {
            "modo": modo, "periodo": f"{a.isoformat()}_a_{b.isoformat()}",
            "desde": a.isoformat(), "hasta": b.isoformat(),
            "agrupar": "dia" if dias <= 62 else "mes",
            "etiqueta": f"Del {a.isoformat()} al {b.isoformat()}",
            "anterior": {"desde": ant_desde.isoformat(), "hasta": ant_hasta.isoformat(),
                         "etiqueta": f"Del {ant_desde.isoformat()} al {ant_hasta.isoformat()}"},
        }

    # mes
    try:
        anio, mes = int(periodo[:4]), int(periodo[5:7])
        if len(periodo) != 7 or not 1 <= mes <= 12:
            raise ValueError
    except ValueError:
        anio, mes = hoy.year, hoy.month
    a_ant, m_ant = _mes_anterior(anio, mes)
    clave = f"{anio:04d}-{mes:02d}"
    clave_ant = f"{a_ant:04d}-{m_ant:02d}"
    return {
        "modo": "mes", "periodo": clave, "desde": f"{clave}-01", "hasta": _fin_de_mes(anio, mes).isoformat(),
        "agrupar": "dia", "etiqueta": nombre_mes(clave),
        "anterior": {"desde": f"{clave_ant}-01", "hasta": _fin_de_mes(a_ant, m_ant).isoformat(),
                     "etiqueta": nombre_mes(clave_ant)},
    }


def _claves_serie(desde, hasta, agrupar):
    """Todas las claves del período (días o meses) para que la serie no tenga huecos."""
    a, b = date.fromisoformat(desde), date.fromisoformat(hasta)
    if agrupar == "dia":
        return [(a + timedelta(days=i)).isoformat() for i in range((b - a).days + 1)]
    if agrupar == "mes":
        claves, anio, mes = [], a.year, a.month
        while (anio, mes) <= (b.year, b.month):
            claves.append(f"{anio:04d}-{mes:02d}")
            anio, mes = (anio + 1, 1) if mes == 12 else (anio, mes + 1)
        return claves
    return []


def _clave(fecha, hora, agrupar):
    if agrupar == "hora":
        return hora or ""
    if agrupar == "mes":
        return (fecha or "")[:7]
    return (fecha or "")[:10]


def _etiqueta(clave, agrupar, un_mes):
    if agrupar == "mes":
        return MESES[int(clave[5:7]) - 1][:3].capitalize() + " " + clave[:4]
    if agrupar == "dia":
        return clave[8:10] if un_mes else clave[5:10]
    return clave


# ---------------------------------------------------------------- reporte

def _filtros(params, cancha_id, negocio_id):
    sql = ""
    if cancha_id:
        sql += " AND reservas.cancha_id = ?"
        params.append(int(cancha_id))
    if negocio_id:
        sql += " AND canchas.negocio_id = ?"
        params.append(int(negocio_id))
    return sql


def _cobrado(precio, pagado, n_pagos, estado_pago, monto_abonado):
    """Lo cobrado de una reserva: los movimientos reales; sin movimientos, el estado histórico."""
    if n_pagos:
        return max(0, min(int(pagado or 0), precio))
    if estado_pago == "pagado":
        return precio
    if estado_pago == "abonado":
        return max(0, min(int(monto_abonado or 0), precio))
    return 0


def obtener_reporte(administrador_id, desde, hasta, agrupar="dia", cancha_id=None, negocio_id=None):
    """Reporte de un período [desde, hasta] (fechas ISO, inclusive)."""
    conexion = obtener_conexion()

    # 1) Lo vendido: reservas del período, con lo pagado de cada una sumado en SQL.
    params = [administrador_id, desde, hasta]
    filtro = _filtros(params, cancha_id, negocio_id)
    filas = conexion.execute(
        f"""
        SELECT reservas.id, reservas.fecha, reservas.hora, reservas.estado, reservas.estado_pago,
               reservas.monto_abonado, reservas.precio_aplicado, reservas.cancha_id,
               COALESCE(reservas.telefono_reserva, '') AS telefono,
               {_CLIENTE_SQL} AS cliente, {_CANCHA_SQL} AS nombre_cancha, canchas.precio AS precio_base,
               (SELECT COALESCE(SUM(rp.monto), 0) FROM reserva_pagos rp WHERE rp.reserva_id = reservas.id) AS pagado,
               (SELECT COUNT(*) FROM reserva_pagos rp WHERE rp.reserva_id = reservas.id) AS n_pagos
        FROM reservas
        JOIN canchas ON reservas.cancha_id = canchas.id
        LEFT JOIN negocios ON canchas.negocio_id = negocios.id
        WHERE canchas.administrador_id = ? AND reservas.fecha >= ? AND reservas.fecha <= ?
          AND COALESCE(reservas.es_bloqueo, 0) = 0{filtro}
        ORDER BY reservas.fecha ASC, reservas.hora ASC
        """,
        params,
    ).fetchall()

    # 2) La caja: movimientos por fecha del pago, agrupados por día, método y tipo.
    params = [administrador_id, desde, hasta]
    filtro = _filtros(params, cancha_id, negocio_id)
    movimientos = conexion.execute(
        f"""
        SELECT substr(reserva_pagos.fecha_registro, 1, 10) AS dia,
               reserva_pagos.metodo_pago AS metodo,
               CASE WHEN COALESCE(reserva_pagos.tipo_movimiento, 'pago') = 'devolucion' OR reserva_pagos.monto < 0
                    THEN 'devolucion' ELSE 'pago' END AS tipo,
               COALESCE(SUM(reserva_pagos.monto), 0) AS total
        FROM reserva_pagos
        JOIN reservas ON reservas.id = reserva_pagos.reserva_id
        JOIN canchas ON canchas.id = reservas.cancha_id
        WHERE canchas.administrador_id = ?
          AND substr(reserva_pagos.fecha_registro, 1, 10) >= ?
          AND substr(reserva_pagos.fecha_registro, 1, 10) <= ?{filtro}
        GROUP BY 1, 2, 3
        """,
        params,
    ).fetchall()
    conexion.close()

    # Un gasto no se puede asignar a una cancha: con filtro de cancha no se restan gastos.
    gastos_aplican = not cancha_id
    gastos = obtener_gastos(administrador_id, desde, hasta, negocio_id=negocio_id) if gastos_aplican else []

    metodos = METODOS_PAGO + [METODO_PAGO_HISTORICO]
    un_mes = desde[:7] == hasta[:7]
    serie = {c: None for c in _claves_serie(desde, hasta, agrupar)}

    def punto(clave):
        if serie.get(clave) is None:
            serie[clave] = {
                "clave": clave, "etiqueta": _etiqueta(clave, agrupar, un_mes),
                "alquileres": 0, "total": 0, "cobrado": 0, "pendiente": 0,
                "ingresos": 0, "devoluciones": 0, "gastos": 0,
                "metodos": {m: 0 for m in metodos},
            }
        return serie[clave]

    t = {"alquileres": 0, "canceladas": 0, "inasistencias": 0, "total": 0, "cobrado": 0, "pendiente": 0}
    por_cancha, por_cliente, reservas_validas = {}, {}, []
    historico_sin_movimiento = 0

    for r in filas:
        if r["estado"] in ("cancelada", "rechazada"):
            t["canceladas"] += 1
            continue
        precio = int(r["precio_aplicado"] or r["precio_base"] or 0)
        ep = r["estado_pago"] or "pendiente"
        cobrado = _cobrado(precio, r["pagado"], r["n_pagos"], ep, r["monto_abonado"])
        pendiente = max(0, precio - cobrado)
        inasistencia = r["estado"] == "no_asistio"

        t["alquileres"] += 1
        t["total"] += precio
        t["cobrado"] += cobrado
        t["pendiente"] += pendiente
        t["inasistencias"] += 1 if inasistencia else 0

        p = punto(_clave(r["fecha"], r["hora"], agrupar))
        p["alquileres"] += 1
        p["total"] += precio
        p["cobrado"] += cobrado
        p["pendiente"] += pendiente

        if not r["n_pagos"] and cobrado:
            # Pagos anteriores a los movimientos: no tienen fecha de pago, van al día de la reserva.
            historico_sin_movimiento += cobrado
            if agrupar != "hora":
                p["ingresos"] += cobrado
                p["metodos"][METODO_PAGO_HISTORICO] += cobrado

        c = por_cancha.setdefault(r["cancha_id"], {
            "cancha_id": r["cancha_id"], "cancha": r["nombre_cancha"],
            "total_alquileres": 0, "total_ingresos": 0, "total_cobrado": 0, "total_pendiente": 0,
        })
        c["total_alquileres"] += 1
        c["total_ingresos"] += precio
        c["total_cobrado"] += cobrado
        c["total_pendiente"] += pendiente

        clave_cli = (r["cliente"] or "Cliente").strip().lower()
        cli = por_cliente.setdefault(clave_cli, {
            "cliente": r["cliente"], "telefono": r["telefono"], "alquileres": 0,
            "inasistencias": 0, "total": 0, "cobrado": 0, "pendiente": 0,
        })
        cli["telefono"] = cli["telefono"] or r["telefono"]
        cli["alquileres"] += 1
        cli["inasistencias"] += 1 if inasistencia else 0
        cli["total"] += precio
        cli["cobrado"] += cobrado
        cli["pendiente"] += pendiente

        reservas_validas.append({
            "id": r["id"], "fecha": r["fecha"], "hora": r["hora"], "cancha": r["nombre_cancha"],
            "cliente": r["cliente"], "estado_pago": ep, "estado": r["estado"], "inasistencia": inasistencia,
            "precio": precio, "cobrado": cobrado, "pendiente": pendiente,
        })

    # Caja por fecha de pago
    por_metodo = {m: 0 for m in metodos}
    por_metodo[METODO_PAGO_HISTORICO] = historico_sin_movimiento
    ingresos = historico_sin_movimiento
    devoluciones = 0
    for m in movimientos:
        total = int(m["total"] or 0)
        metodo = metodo_pago_normalizado(m["metodo"])
        p = punto(_clave(m["dia"], "", "mes" if agrupar == "mes" else "dia")) if agrupar != "hora" else None
        if m["tipo"] == "devolucion":
            devoluciones += abs(total)
            if p:
                p["devoluciones"] += abs(total)
        else:
            ingresos += total
            por_metodo[metodo] += total
            if p:
                p["ingresos"] += total
                p["metodos"][metodo] += total

    total_gastos = sum(g["monto"] for g in gastos)
    if agrupar != "hora":
        for g in gastos:
            punto(_clave(g["fecha"], "", agrupar))["gastos"] += g["monto"]

    for clave in list(serie):  # días o meses sin ventas también cuentan (barra en cero)
        punto(clave)
    serie_lista = list(serie.values())
    if agrupar == "hora":
        serie_lista.sort(key=lambda x: x["clave"])
    max_valor = max((x["total"] for x in serie_lista), default=0) or 1
    for x in serie_lista:
        x["pct_cobrado"] = round(x["cobrado"] * 100 / max_valor)
        x["pct_pendiente"] = round(x["pendiente"] * 100 / max_valor)
        x["neta"] = x["ingresos"] - x["devoluciones"] - x["gastos"]
    con_ventas = [x for x in serie_lista if x["total"]]
    mejor = max(con_ventas, key=lambda x: x["total"]) if con_ventas and agrupar != "hora" else None

    neta = ingresos - devoluciones - total_gastos
    return {
        "desde": desde,
        "hasta": hasta,
        "agrupar": agrupar,
        # Lo vendido (por fecha de la reserva). Se mantienen los nombres anteriores.
        "total_alquileres": t["alquileres"],
        "total_canceladas": t["canceladas"],
        "total_inasistencias": t["inasistencias"],
        "total_ingresos": t["total"],
        "total_cobrado": t["cobrado"],
        "total_pendiente": t["pendiente"],
        "reservas": reservas_validas,
        "serie": serie_lista,
        "mejor": mejor,
        "por_cancha": sorted(por_cancha.values(), key=lambda x: -x["total_ingresos"]),
        "por_cliente": sorted(por_cliente.values(), key=lambda x: (-x["total"], x["cliente"].lower())),
        # La caja (por fecha del pago).
        # "No especificado" solo aparece si hay pagos viejos sin método.
        "desglose_metodos": [{"metodo": m, "total": por_metodo[m]} for m in metodos
                             if m in METODOS_PAGO or por_metodo[m]],
        "caja": {
            "ingresos": ingresos,
            "devoluciones": devoluciones,
            "gastos": total_gastos if gastos_aplican else None,
            "neta": neta,
            "historico": historico_sin_movimiento,
        },
        "gastos": gastos,
        "gastos_aplican": gastos_aplican,
    }


def comparar(actual, anterior):
    """Variación entre dos reportes en las cifras principales."""
    def fila(nombre, a, b, dinero=True):
        variacion = None if not b else round((a - b) * 100 / abs(b))
        return {"nombre": nombre, "actual": a, "anterior": b, "variacion": variacion, "dinero": dinero}

    return [
        fila("Alquileres", actual["total_alquileres"], anterior["total_alquileres"], dinero=False),
        fila("Vendido", actual["total_ingresos"], anterior["total_ingresos"]),
        fila("Ingresos en caja", actual["caja"]["ingresos"], anterior["caja"]["ingresos"]),
        fila("Caja neta", actual["caja"]["neta"], anterior["caja"]["neta"]),
    ]


# ---------------------------------------------------------------- cartera

def obtener_cartera(administrador_id, ahora, cancha_id=None, negocio_id=None):
    """Lo que deben los clientes hoy, de todas las fechas: turnos ya empezados con saldo pendiente."""
    # Se traen los turnos hasta mañana y se filtra por el inicio real: la madrugada de un
    # negocio que cierra tarde (p. ej. la 1 AM del día operativo de hoy) es mañana.
    if ahora.tzinfo is None:
        ahora = ahora.replace(tzinfo=ZONA_COLOMBIA)
    manana = (ahora.date() + timedelta(days=1)).isoformat()
    params = [administrador_id, manana]
    filtro = _filtros(params, cancha_id, negocio_id)
    conexion = obtener_conexion()
    filas = conexion.execute(
        f"""
        SELECT reservas.id, reservas.fecha, reservas.hora, reservas.estado_pago, reservas.monto_abonado,
               reservas.precio_aplicado, COALESCE(reservas.telefono_reserva, '') AS telefono,
               {_CLIENTE_SQL} AS cliente, {_CANCHA_SQL} AS nombre_cancha, canchas.precio AS precio_base,
               (SELECT COALESCE(SUM(rp.monto), 0) FROM reserva_pagos rp WHERE rp.reserva_id = reservas.id) AS pagado,
               (SELECT COUNT(*) FROM reserva_pagos rp WHERE rp.reserva_id = reservas.id) AS n_pagos,
               negocios.hora_apertura AS hora_apertura, negocios.hora_cierre AS hora_cierre
        FROM reservas
        JOIN canchas ON reservas.cancha_id = canchas.id
        LEFT JOIN negocios ON canchas.negocio_id = negocios.id
        WHERE canchas.administrador_id = ? AND reservas.estado = 'confirmada'
          AND COALESCE(reservas.es_bloqueo, 0) = 0 AND COALESCE(reservas.estado_pago, '') != 'pagado'
          AND reservas.fecha <= ?{filtro}
        ORDER BY reservas.fecha ASC, reservas.hora ASC
        """,
        params,
    ).fetchall()
    conexion.close()

    clientes = {}
    total = 0
    for r in filas:
        try:
            if inicio_turno_fila(r) > ahora:
                continue  # el turno aún no empieza
        except ValueError:
            continue
        precio = int(r["precio_aplicado"] or r["precio_base"] or 0)
        saldo = precio - _cobrado(precio, r["pagado"], r["n_pagos"], r["estado_pago"] or "", r["monto_abonado"])
        if saldo <= 0:
            continue
        total += saldo
        c = clientes.setdefault((r["cliente"] or "Cliente").strip().lower(), {
            "cliente": r["cliente"], "telefono": r["telefono"], "saldo": 0, "turnos": [], "desde": r["fecha"],
        })
        c["telefono"] = c["telefono"] or r["telefono"]
        c["saldo"] += saldo
        c["turnos"].append({"id": r["id"], "fecha": r["fecha"], "hora": r["hora"],
                            "cancha": r["nombre_cancha"], "precio": precio, "saldo": saldo})
    lista = sorted(clientes.values(), key=lambda c: (-c["saldo"], c["desde"]))
    return {"total": total, "clientes": lista, "n_clientes": len(lista),
            "n_turnos": sum(len(c["turnos"]) for c in lista)}


# ---------------------------------------------------------------- WhatsApp

def _plata(valor):
    return formatear_precio(valor or 0)


def texto_whatsapp(reporte, etiqueta, alcance, cartera=None):
    """Resumen del período listo para pegar en WhatsApp."""
    caja = reporte["caja"]
    l = [f"*Golero · Resumen {etiqueta}*", f"_{alcance}_", ""]
    extra = []
    if reporte["total_canceladas"]:
        extra.append(f"canceladas {reporte['total_canceladas']}")
    if reporte["total_inasistencias"]:
        extra.append(f"no asistió {reporte['total_inasistencias']}")
    l.append(f"Alquileres: {reporte['total_alquileres']}" + (f" ({', '.join(extra)})" if extra else ""))
    l.append(f"Vendido: {_plata(reporte['total_ingresos'])}")
    l.append(f"   Cobrado: {_plata(reporte['total_cobrado'])} · Pendiente: {_plata(reporte['total_pendiente'])}")
    l += ["", "*Caja (por fecha de pago)*"]
    for item in reporte["desglose_metodos"]:
        if item["total"]:
            l.append(f"{item['metodo']}: {_plata(item['total'])}")
    l.append(f"Ingresos: {_plata(caja['ingresos'])}")
    if caja["devoluciones"]:
        l.append(f"Devoluciones: -{_plata(caja['devoluciones'])}")
    if caja["gastos"]:
        l.append(f"Gastos: -{_plata(caja['gastos'])}")
        if len(reporte["gastos"]) <= 8:
            for g in reporte["gastos"]:
                l.append(f"   - {g['concepto']}: {_plata(g['monto'])}")
    l.append(f"*Caja neta: {_plata(caja['neta'])}*")
    if caja["gastos"] is None:
        l.append("_Sin gastos: los gastos no se reparten por cancha._")
    if reporte.get("mejor"):
        m = reporte["mejor"]
        l += ["", f"Mejor {'mes' if reporte['agrupar'] == 'mes' else 'día'}: {m['clave']} · {_plata(m['total'])}"]
    if cartera and cartera["total"]:
        l += ["", f"*Deuda de clientes hoy: {_plata(cartera['total'])}* ({cartera['n_clientes']} cliente"
                  f"{'' if cartera['n_clientes'] == 1 else 's'})"]
        for c in cartera["clientes"][:5]:
            l.append(f"   - {c['cliente']}: {_plata(c['saldo'])}")
    return "\n".join(l)


def texto_whatsapp_caja(caja, fecha_iso, alcance, gastos):
    """Cierre de caja del día listo para WhatsApp."""
    total_gastos = sum(g["monto"] for g in gastos)
    l = [f"*Golero · Cierre de caja {fecha_iso}*", f"_{alcance}_", ""]
    for item in caja["por_metodo"]:
        if item["total"]:
            l.append(f"{item['metodo']}: {_plata(item['total'])}")
    l.append(f"Total recibido: {_plata(caja['total_recibido'])}")
    if caja.get("ingresos_tienda"):
        l.append(f"   Canchas: {_plata(caja.get('ingresos_canchas', 0))} · Tienda: {_plata(caja['ingresos_tienda'])}")
    if caja["devoluciones"]:
        l.append(f"Devoluciones: -{_plata(caja['devoluciones'])}")
    if total_gastos:
        l.append(f"Gastos: -{_plata(total_gastos)}")
        for g in gastos[:8]:
            l.append(f"   - {g['concepto']}: {_plata(g['monto'])}")
    l.append(f"*Caja neta: {_plata(caja['total_recibido'] - caja['devoluciones'] - total_gastos)}*")
    devuelto_efectivo = sum(
        m["monto"] for m in [*caja["movimientos"], *caja.get("movimientos_tienda", [])]
        if m["es_devolucion"] and m["metodo"] == "Efectivo"
    )
    efectivo = (caja["efectivo_recibido"] - devuelto_efectivo
                - sum(g["monto"] for g in gastos if g["metodo"] == "Efectivo"))
    l.append(f"Efectivo que debe haber en caja: {_plata(efectivo)}")
    if caja["abonos_retenidos"]:
        l.append(f"Abonos retenidos por cancelación: {_plata(caja['abonos_retenidos'])}")
    if caja["saldo_pendiente"]:
        l.append(f"Pendiente por cobrar de hoy: {_plata(caja['saldo_pendiente'])}")
    return "\n".join(l)


def enlace_whatsapp(texto):
    return "https://wa.me/?text=" + quote(texto)


# ---------------------------------------------------------------- gráficos

DIAS_CORTOS = ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"]
DIAS_LARGOS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábados", "domingos"]
_ANCHO, _ALTO, _ARRIBA, _ABAJO = 640, 240, 24, 200


def _etiquetas_barra(clave, agrupar):
    """(etiqueta corta bajo la barra, etiqueta larga para el detalle)."""
    if agrupar == "mes":
        mes = MESES[int(clave[5:7]) - 1]
        return mes[:3].capitalize(), f"{mes.capitalize()} {clave[:4]}"
    if agrupar == "dia":
        d = date.fromisoformat(clave)
        return str(d.day), f"{DIAS_CORTOS[d.weekday()]} {d.day} {MESES[d.month - 1][:3]}"
    hora = int(clave[:2]) if clave[:2].isdigit() else 0
    corta = f"{(hora % 12) or 12}{'a' if hora < 12 else 'p'}"
    return corta, clave


def grafico_ventas(serie, agrupar):
    """Barras verticales (SVG) de lo vendido en cada día, mes u hora de la serie.

    Devuelve la geometría lista para dibujar, la barra más alta marcada como la mejor
    y, por día, el día de la semana que más vende en promedio.
    """
    puntos = list(serie)
    if not puntos or not any(p["total"] for p in puntos):
        return None
    n = len(puntos)
    paso = _ANCHO / n
    ancho = max(2.0, paso * 0.72)
    maximo = max(p["total"] for p in puntos)
    alto_util = _ABAJO - _ARRIBA
    cada = max(1, -(-n // 16))  # como mucho ~16 etiquetas para que no se pisen
    mejor = max(puntos, key=lambda p: p["total"])
    barras = []
    for i, p in enumerate(puntos):
        alto = round(p["total"] * alto_util / maximo, 1) if maximo else 0
        corta, larga = _etiquetas_barra(p["clave"], agrupar)
        barras.append({
            "x": round(i * paso + (paso - ancho) / 2, 1),
            "y": round(_ABAJO - alto, 1),
            "ancho": round(ancho, 1),
            "alto": alto,
            "centro": round(i * paso + paso / 2, 1),
            "etiqueta": corta if (i % cada == 0 or p is mejor) else "",
            "detalle": larga,
            "total": p["total"],
            "alquileres": p["alquileres"],
            "mejor": p is mejor,
        })

    dia_semana = None
    if agrupar == "dia" and n >= 7:
        suma, cuenta = [0] * 7, [0] * 7
        for p in puntos:
            wd = date.fromisoformat(p["clave"]).weekday()
            suma[wd] += p["total"]
            cuenta[wd] += 1
        promedios = [suma[i] / cuenta[i] if cuenta[i] else 0 for i in range(7)]
        top = max(range(7), key=lambda i: promedios[i])
        if promedios[top]:
            dia_semana = {"nombre": DIAS_LARGOS[top], "promedio": round(promedios[top])}

    return {
        "ancho": _ANCHO, "alto": _ALTO, "base": _ABAJO, "y_etiqueta": _ABAJO + 22,
        "barras": barras,
        "mejor": next(b for b in barras if b["mejor"]),
        "dia_semana": dia_semana,
        "total": sum(p["total"] for p in puntos),
    }
