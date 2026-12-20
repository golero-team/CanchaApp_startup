"""Lógica de datos para Clientes (Fase 4), Reservas Fijas (Fase 5), Reportes (Fase 6) y Recordatorios (Fase 7)."""

from CanchaApp.horas import formato_12h
import calendar
from datetime import date, timedelta
from urllib.parse import quote

from CanchaApp.config import (
    DIAS_SEMANA,
    HORAS_DISPONIBLES,
    METODOS_PAGO,
    METODO_PAGO_HISTORICO,
    SEMANAS_VENTANA_FIJAS,
    ahora_colombia,
    fecha_hora_colombia,
    hoy_colombia,
    normalizar_celular_colombiano,
    telefono_whatsapp_co,
)
from CanchaApp.db.canchas import crear_reserva_atomica
from CanchaApp.db.connection import obtener_conexion


# ---------------- FASE 4: CLIENTES FRECUENTES Y AUTOCOMPLETADO ----------------

def _clave_y_datos_cliente(fila):
    """Genera una clave estable separando clientes con cuenta web de agendados por admin."""
    if fila["origen"] != "admin" and fila["usuario_id"] != fila["administrador_id"]:
        clave = f"u:{fila['usuario_id']}"
        nombre = (fila["nombre_usuario"] or fila["nombre_reserva"] or "Jugador").strip()
        tel = normalizar_celular_colombiano(fila["telefono_reserva"] or fila["telefono_usuario"] or "")
        es_cuenta = True
    else:
        nombre = (fila["nombre_reserva"] or "Cliente sin nombre").strip()
        tel = normalizar_celular_colombiano(fila["telefono_reserva"] or "")
        clave = f"a:{nombre.lower()}|{tel}"
        es_cuenta = False
    return clave, nombre, tel, es_cuenta


def _clientes_negocio_del_admin(administrador_id):
    """Clientes propios de todos los negocios del dueño, para cruzar alertas por teléfono/usuario/nombre."""
    conexion = obtener_conexion()
    filas = conexion.execute(
        """
        SELECT clientes_negocio.*, negocios.nombre AS negocio_nombre
        FROM clientes_negocio
        JOIN negocios ON clientes_negocio.negocio_id = negocios.id
        WHERE negocios.administrador_id = ?
        ORDER BY clientes_negocio.id ASC
        """,
        (administrador_id,),
    ).fetchall()
    conexion.close()
    return [dict(f) for f in filas]


def _buscar_cliente_propio(clientes, nombre, telefono, usuario_id=None):
    """Encuentra la ficha de cliente_negocio que corresponde a un cliente derivado de reservas."""
    tel = normalizar_celular_colombiano(telefono) or "".join(ch for ch in (telefono or "") if ch.isdigit())
    nombre_n = " ".join((nombre or "").strip().split()).lower()
    if usuario_id:
        for c in clientes:
            if c.get("usuario_id") == usuario_id:
                return c
    if tel:
        for c in clientes:
            if (normalizar_celular_colombiano(c.get("telefono")) or "".join(ch for ch in (c.get("telefono") or "") if ch.isdigit())) == tel:
                return c
    if nombre_n:
        for c in clientes:
            if " ".join((c.get("nombre") or "").strip().split()).lower() == nombre_n:
                return c
    return None


def _aplicar_red_flag(destino, clientes, nombre, telefono, usuario_id=None):
    """Adjunta cliente_id, inasistencias y red_flag a un dict de cliente."""
    ficha = _buscar_cliente_propio(clientes, nombre, telefono, usuario_id)
    destino["cliente_id"] = ficha["id"] if ficha else None
    destino["negocio_id"] = ficha["negocio_id"] if ficha else None
    destino["inasistencias"] = int(ficha.get("inasistencias") or 0) if ficha else 0
    destino["red_flag"] = 1 if (ficha and ficha.get("red_flag")) else 0


def obtener_clientes_frecuentes(administrador_id, busqueda="", negocio_id=None):
    """Deriva la lista de clientes frecuentes de las canchas del administrador desde reservas."""
    conexion = obtener_conexion()
    filtro_negocio = ""
    params = [administrador_id]
    if negocio_id:
        filtro_negocio = " AND canchas.negocio_id = ?"
        params.append(int(negocio_id))
    filas = conexion.execute(
        f"""
        SELECT reservas.*, CASE WHEN negocios.nombre IS NULL OR LOWER(TRIM(negocios.nombre)) = LOWER(TRIM(canchas.nombre)) THEN canchas.nombre ELSE negocios.nombre || ' · ' || canchas.nombre END AS nombre_cancha,
               canchas.administrador_id AS administrador_id,
               usuarios.nombre AS nombre_usuario,
               usuarios.telefono AS telefono_usuario
        FROM reservas
        JOIN canchas ON reservas.cancha_id = canchas.id
        LEFT JOIN negocios ON canchas.negocio_id = negocios.id
        JOIN usuarios ON reservas.usuario_id = usuarios.id
        WHERE canchas.administrador_id = ?{filtro_negocio}
        ORDER BY reservas.fecha DESC, reservas.hora DESC
        """,
        params,
    ).fetchall()
    conexion.close()

    clientes_propios = _clientes_negocio_del_admin(administrador_id)
    ahora = ahora_colombia()
    agrupados = {}

    for fila in filas:
        clave, nombre, tel, es_cuenta = _clave_y_datos_cliente(fila)
        if clave not in agrupados:
            agrupados[clave] = {
                "clave": clave,
                "nombre": nombre,
                "telefono": tel,
                "es_cuenta": es_cuenta,
                "partidos_jugados": 0,
                "proximas": 0,
                "canceladas": 0,
                "inasistencias_reservas": 0,
                "ultima_fecha": "",
            }
        cliente = agrupados[clave]
        if tel and not cliente["telefono"]:
            cliente["telefono"] = tel

        if fila["estado"] in ("confirmada", "pendiente"):
            dt_turno = fecha_hora_colombia(fila["fecha"], fila["hora"])
            if dt_turno <= ahora:
                cliente["partidos_jugados"] += 1
                if not cliente["ultima_fecha"] or fila["fecha"] > cliente["ultima_fecha"]:
                    cliente["ultima_fecha"] = fila["fecha"]
            else:
                cliente["proximas"] += 1
        elif fila["estado"] == "cancelada":
            cliente["canceladas"] += 1
        elif fila["estado"] == "no_asistio":
            cliente["inasistencias_reservas"] += 1

    for cliente in agrupados.values():
        usuario_id = None
        if cliente["clave"].startswith("u:"):
            try:
                usuario_id = int(cliente["clave"].split(":", 1)[1])
            except ValueError:
                usuario_id = None
        _aplicar_red_flag(cliente, clientes_propios, cliente["nombre"], cliente["telefono"], usuario_id)
        # El contador de fallas de la ficha es la fuente oficial; si es 0, usa las reservas no asistidas.
        if cliente["inasistencias"] == 0 and cliente["inasistencias_reservas"]:
            cliente["inasistencias"] = cliente["inasistencias_reservas"]
            cliente["red_flag"] = 1

    lista = list(agrupados.values())
    q = (busqueda or "").strip().lower()
    if q:
        q_digitos = normalizar_celular_colombiano(q) or "".join(ch for ch in q if ch.isdigit())
        filtrada = []
        for c in lista:
            if q in c["nombre"].lower():
                filtrada.append(c)
            elif q_digitos and q_digitos in (c["telefono"] or ""):
                filtrada.append(c)
        lista = filtrada

    lista.sort(key=lambda x: (-x["red_flag"], -x["inasistencias"], -x["partidos_jugados"], -x["proximas"], x["nombre"].lower()))
    return lista


def obtener_detalle_cliente(administrador_id, clave_cliente, negocio_id=None):
    """Devuelve los datos y el historial de reservas de un cliente en las canchas del admin.

    Con negocio_id (empleados), solo se miran las reservas de ese negocio.
    """
    conexion = obtener_conexion()
    filas = conexion.execute(
        """
        SELECT reservas.*, CASE WHEN negocios.nombre IS NULL OR LOWER(TRIM(negocios.nombre)) = LOWER(TRIM(canchas.nombre)) THEN canchas.nombre ELSE negocios.nombre || ' · ' || canchas.nombre END AS nombre_cancha,
               canchas.administrador_id AS administrador_id,
               usuarios.nombre AS nombre_usuario,
               usuarios.telefono AS telefono_usuario
        FROM reservas
        JOIN canchas ON reservas.cancha_id = canchas.id
        LEFT JOIN negocios ON canchas.negocio_id = negocios.id
        JOIN usuarios ON reservas.usuario_id = usuarios.id
        WHERE canchas.administrador_id = ?
          AND (CAST(? AS INTEGER) IS NULL OR canchas.negocio_id = ?)
        ORDER BY reservas.fecha DESC, reservas.hora DESC
        """,
        (administrador_id, negocio_id, negocio_id),
    ).fetchall()
    conexion.close()

    ahora = ahora_colombia()
    info = None
    reservas_cliente = []
    for fila in filas:
        clave, nombre, tel, es_cuenta = _clave_y_datos_cliente(fila)
        if clave != clave_cliente:
            continue
        if info is None:
            info = {
                "clave": clave,
                "nombre": nombre,
                "telefono": tel,
                "es_cuenta": es_cuenta,
                "partidos_jugados": 0,
                "proximas": 0,
                "canceladas": 0,
                "inasistencias_reservas": 0,
            }
        if tel and not info["telefono"]:
            info["telefono"] = tel
        if fila["estado"] in ("confirmada", "pendiente"):
            if fecha_hora_colombia(fila["fecha"], fila["hora"]) <= ahora:
                info["partidos_jugados"] += 1
            else:
                info["proximas"] += 1
        elif fila["estado"] == "cancelada":
            info["canceladas"] += 1
        elif fila["estado"] == "no_asistio":
            info["inasistencias_reservas"] += 1
        reservas_cliente.append(fila)

    if info:
        clientes_propios = _clientes_negocio_del_admin(administrador_id)
        usuario_id = None
        if info["clave"].startswith("u:"):
            try:
                usuario_id = int(info["clave"].split(":", 1)[1])
            except ValueError:
                usuario_id = None
        _aplicar_red_flag(info, clientes_propios, info["nombre"], info["telefono"], usuario_id)
        if info["inasistencias"] == 0 and info["inasistencias_reservas"]:
            info["inasistencias"] = info["inasistencias_reservas"]
            info["red_flag"] = 1

    return info, reservas_cliente


def sugerir_clientes_admin(administrador_id, negocio_id=None):
    """Lista compacta de clientes previos para autocompletar al agendar, con alerta de inasistencias."""
    clientes = obtener_clientes_frecuentes(administrador_id, negocio_id=negocio_id)
    return [
        {
            "id": c.get("cliente_id"),
            "nombre": c["nombre"],
            "telefono": c["telefono"],
            "negocio_id": c.get("negocio_id"),
            "inasistencias": int(c.get("inasistencias") or 0),
            "red_flag": 1 if c.get("red_flag") else 0,
        }
        for c in clientes[:80]
    ]


# ---------------- FASE 5: RESERVAS FIJAS SEMANALES ----------------

def fechas_ventana_fija(dia_semana, fecha_inicio_iso, semanas=SEMANAS_VENTANA_FIJAS, hora_hm=None):
    """Calcula las fechas semanales dentro de la ventana móvil desde max(hoy, fecha_inicio).

    Con hora_hm, hoy solo cuenta si ese turno aún no ha empezado (no se crean turnos pasados).
    """
    hoy = hoy_colombia()
    try:
        inicio = date.fromisoformat(fecha_inicio_iso)
    except ValueError:
        inicio = hoy
    desde = max(hoy, inicio)
    hasta = hoy + timedelta(days=7 * semanas)

    desfase = (int(dia_semana) - desde.weekday()) % 7
    actual = desde + timedelta(days=desfase)
    fechas = []
    while actual <= hasta:
        fechas.append(actual.isoformat())
        actual += timedelta(days=7)
    if hora_hm and fechas and fechas[0] == hoy.isoformat():
        try:
            if fecha_hora_colombia(fechas[0], hora_hm) <= ahora_colombia():
                fechas = fechas[1:]
        except ValueError:
            pass
    return fechas


def verificar_choques_reserva_fija(cancha_id, dia_semana, hora_hm, fecha_inicio_iso):
    """Devuelve la lista de fechas de la ventana que ya están ocupadas o bloqueadas."""
    fechas = fechas_ventana_fija(dia_semana, fecha_inicio_iso, hora_hm=hora_hm)
    if not fechas:
        return []

    conexion = obtener_conexion()
    choques = []
    for f_iso in fechas:
        ocupada = conexion.execute(
            """
            SELECT id FROM reservas
            WHERE cancha_id = ? AND fecha = ? AND hora = ? AND estado IN ('confirmada', 'pendiente')
            """,
            (cancha_id, f_iso, hora_hm),
        ).fetchone()
        bloqueada = conexion.execute(
            "SELECT id FROM horarios WHERE cancha_id = ? AND fecha = ? AND hora = ? AND bloqueado = 1",
            (cancha_id, f_iso, hora_hm),
        ).fetchone()
        if ocupada or bloqueada:
            choques.append(f_iso)
    conexion.close()
    return choques


def generar_reservas_fijas_pendientes(administrador_id=None, cancha_id=None):
    """
    Proceso idempotente que genera las reservas reales de las próximas 8 semanas
    para todas las reservas fijas activas, respetando excepciones y turnos ocupados.
    """
    conexion = obtener_conexion()
    consulta = """
        SELECT rf.*, canchas.administrador_id AS administrador_id
        FROM reservas_fijas rf
        JOIN canchas ON rf.cancha_id = canchas.id
        WHERE rf.activa = 1
    """
    params = []
    if administrador_id:
        consulta += " AND canchas.administrador_id = ?"
        params.append(administrador_id)
    if cancha_id:
        consulta += " AND rf.cancha_id = ?"
        params.append(cancha_id)

    fijas = conexion.execute(consulta, params).fetchall()

    excepciones_por_fija = {}
    for rf in fijas:
        excs = {
            e["fecha"]
            for e in conexion.execute(
                "SELECT fecha FROM reservas_fijas_excepciones WHERE reserva_fija_id = ?",
                (rf["id"],),
            ).fetchall()
        }
        excepciones_por_fija[rf["id"]] = excs
    conexion.close()

    generadas = 0
    for rf in fijas:
        excs = excepciones_por_fija.get(rf["id"], set())
        fechas = fechas_ventana_fija(rf["dia_semana"], rf["fecha_inicio"], hora_hm=rf["hora"])
        usuario_destino = rf["usuario_id"] or rf["administrador_id"]
        origen_res = "web" if rf["usuario_id"] and rf["usuario_id"] != rf["administrador_id"] else "admin"

        for f_iso in fechas:
            if f_iso in excs:
                continue
            ok, _, _, _ = crear_reserva_atomica(
                usuario_id=usuario_destino,
                cancha_id=rf["cancha_id"],
                fecha_iso=f_iso,
                hora_hm=rf["hora"],
                nombre_reserva=rf["nombre_cliente"],
                deporte_reserva=rf["deporte_reserva"],
                modalidad_reserva=rf["modalidad_reserva"],
                origen=origen_res,
                telefono_reserva=rf["telefono_cliente"],
                reserva_fija_id=rf["id"],
            )
            if ok:
                generadas += 1
    return generadas


def crear_reserva_fija(
    cancha_id,
    administrador_id,
    dia_semana,
    hora_hm,
    nombre_cliente,
    telefono_cliente,
    fecha_inicio_iso,
    deporte_reserva="Fútbol",
    modalidad_reserva="",
    omitir_choques=False,
):
    """Crea una reserva fija semanal. Si hay choques y omitir_choques=False, devuelve las fechas en conflicto."""
    if hora_hm not in HORAS_DISPONIBLES:
        return False, "Hora no válida.", []
    if not (0 <= int(dia_semana) <= 6):
        return False, "Día de la semana no válido.", []
    if len(nombre_cliente.strip()) < 2:
        return False, "Escribe el nombre del cliente.", []

    conexion = obtener_conexion()
    cancha = conexion.execute(
        "SELECT id, deporte, tipo_futbol FROM canchas WHERE id = ? AND administrador_id = ?",
        (cancha_id, administrador_id),
    ).fetchone()
    if not cancha:
        conexion.close()
        return False, "No puedes crear reservas fijas en una cancha que no te pertenece.", []

    choques = verificar_choques_reserva_fija(cancha_id, int(dia_semana), hora_hm, fecha_inicio_iso)
    if choques and not omitir_choques:
        conexion.close()
        return False, "Hay fechas ocupadas en las próximas semanas.", choques

    cursor = conexion.cursor()
    cursor.execute(
        """
        INSERT INTO reservas_fijas (
            cancha_id, dia_semana, hora, nombre_cliente, telefono_cliente,
            usuario_id, deporte_reserva, modalidad_reserva, fecha_inicio, activa, creada_en
        )
        VALUES (?, ?, ?, ?, ?, NULL, ?, ?, ?, 1, ?)
        """,
        (
            cancha_id,
            int(dia_semana),
            hora_hm,
            nombre_cliente.strip(),
            telefono_cliente,
            deporte_reserva or cancha["deporte"] or "Fútbol",
            modalidad_reserva or cancha["tipo_futbol"],
            fecha_inicio_iso,
            ahora_colombia().isoformat(),
        ),
    )
    fija_id = cursor.lastrowid

    # Si el admin decidió omitir los choques, los marcamos como excepciones para respetar las reservas previas
    for f_ch in choques:
        cursor.execute(
            """
            INSERT OR IGNORE INTO reservas_fijas_excepciones (reserva_fija_id, fecha, motivo, creada_en)
            VALUES (?, ?, 'Turno ya ocupado al crear fija', ?)
            """,
            (fija_id, f_ch, ahora_colombia().isoformat()),
        )

    conexion.commit()
    conexion.close()

    generadas = generar_reservas_fijas_pendientes(administrador_id=administrador_id, cancha_id=cancha_id)
    return True, f"Reserva fija creada ({generadas} turnos generados).", choques


def obtener_reservas_fijas_admin(administrador_id, cancha_id=None):
    """Lista las reservas fijas activas de las canchas del administrador."""
    conexion = obtener_conexion()
    consulta = """
        SELECT rf.*, CASE WHEN negocios.nombre IS NULL OR LOWER(TRIM(negocios.nombre)) = LOWER(TRIM(canchas.nombre)) THEN canchas.nombre ELSE negocios.nombre || ' · ' || canchas.nombre END AS nombre_cancha
        FROM reservas_fijas rf
        JOIN canchas ON rf.cancha_id = canchas.id
        LEFT JOIN negocios ON canchas.negocio_id = negocios.id
        WHERE canchas.administrador_id = ? AND rf.activa = 1
    """
    params = [administrador_id]
    if cancha_id:
        consulta += " AND rf.cancha_id = ?"
        params.append(cancha_id)
    consulta += " ORDER BY rf.dia_semana ASC, rf.hora ASC"
    filas = conexion.execute(consulta, params).fetchall()
    conexion.close()
    return filas


def finalizar_reserva_fija(fija_id, administrador_id):
    """Finaliza una reserva fija y cancela sus turnos futuros aún no jugados."""
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    fila = cursor.execute(
        """
        SELECT rf.id
        FROM reservas_fijas rf
        JOIN canchas ON rf.cancha_id = canchas.id
        WHERE rf.id = ? AND canchas.administrador_id = ?
        """,
        (fija_id, administrador_id),
    ).fetchone()
    if not fila:
        conexion.close()
        return False

    ahora = ahora_colombia()
    hoy_iso = ahora.date().isoformat()
    hora_actual = ahora.strftime("%H:%M")

    cursor.execute("UPDATE reservas_fijas SET activa = 0 WHERE id = ?", (fija_id,))
    cursor.execute(
        """
        UPDATE reservas
        SET estado = 'cancelada',
            cancelada_por_rol = 'administrador',
            cancelada_por_id = ?,
            cancelada_en = ?,
            motivo_cancelacion = 'Reserva fija finalizada'
        WHERE reserva_fija_id = ?
          AND estado IN ('confirmada', 'pendiente')
          AND (fecha > ? OR (fecha = ? AND hora > ?))
        """,
        (administrador_id, ahora.isoformat(), fija_id, hoy_iso, hoy_iso, hora_actual),
    )
    conexion.commit()
    conexion.close()
    return True


# ---------------- FASE 6: REPORTES, GANANCIAS Y HORAS MUERTAS ----------------

def _valor_fila(fila, clave, defecto=""):
    try:
        return fila[clave] or defecto
    except (KeyError, IndexError):
        return defecto


def obtener_reporte_ganancias(administrador_id, cancha_id=None, modo="mes", periodo=None):
    """
    Calcula alquileres y ganancias por día o mes con base en los movimientos reales de
    reserva_pagos, separando cobrado de pendiente y desglosando por método de pago
    (Efectivo, Nequi, Daviplata, Transferencia). Excluye canceladas/rechazadas y
    conserva los pagos retenidos de las inasistencias para que el cierre de caja sea exacto.
    """
    hoy = hoy_colombia()
    if modo == "dia":
        periodo_val = periodo if (periodo and len(periodo) == 10) else hoy.isoformat()
        filtro_fecha = "reservas.fecha = ?"
    else:
        modo = "mes"
        periodo_val = periodo if (periodo and len(periodo) == 7) else hoy.strftime("%Y-%m")
        filtro_fecha = "substr(reservas.fecha, 1, 7) = ?"

    conexion = obtener_conexion()
    consulta = f"""
        SELECT reservas.*, CASE WHEN negocios.nombre IS NULL OR LOWER(TRIM(negocios.nombre)) = LOWER(TRIM(canchas.nombre)) THEN canchas.nombre ELSE negocios.nombre || ' · ' || canchas.nombre END AS nombre_cancha, canchas.precio AS precio_base
        FROM reservas
        JOIN canchas ON reservas.cancha_id = canchas.id
        LEFT JOIN negocios ON canchas.negocio_id = negocios.id
        WHERE canchas.administrador_id = ? AND {filtro_fecha}
    """
    params = [administrador_id, periodo_val]
    if cancha_id:
        consulta += " AND reservas.cancha_id = ?"
        params.append(int(cancha_id))
    consulta += " ORDER BY reservas.fecha ASC, reservas.hora ASC"

    filas = conexion.execute(consulta, params).fetchall()

    # Movimientos reales por reserva y método (una sola consulta agregada).
    pagos = {}
    if filas:
        ids = [r["id"] for r in filas]
        marcas = ",".join("?" for _ in ids)
        for p in conexion.execute(
            f"""
            SELECT reserva_id, metodo_pago, COALESCE(SUM(monto), 0) AS total
            FROM reserva_pagos
            WHERE reserva_id IN ({marcas})
            GROUP BY reserva_id, metodo_pago
            """,
            ids,
        ).fetchall():
            metodo = p["metodo_pago"] if p["metodo_pago"] in METODOS_PAGO else METODO_PAGO_HISTORICO
            registro = pagos.setdefault(p["reserva_id"], {"total": 0, "metodos": {}})
            monto = int(p["total"] or 0)
            registro["total"] += monto
            registro["metodos"][metodo] = registro["metodos"].get(metodo, 0) + monto
    conexion.close()

    desglose = {m: 0 for m in METODOS_PAGO}
    desglose[METODO_PAGO_HISTORICO] = 0

    total_alquileres = 0
    total_canceladas = 0
    total_inasistencias = 0
    total_ingresos = 0
    total_cobrado = 0
    total_pendiente = 0
    reservas_validas = []
    por_clave = {}

    for r in filas:
        if r["estado"] in ("cancelada", "rechazada"):
            total_canceladas += 1
            # El abono retenido por cancelación sigue siendo dinero cobrado en caja.
            retenido = pagos.get(r["id"], {"total": 0, "metodos": {}})
            if (_valor_fila(r, "estado_abono") == "retenido") and retenido["total"] > 0:
                total_cobrado += int(retenido["total"])
                for metodo, monto_m in retenido["metodos"].items():
                    if monto_m > 0:
                        desglose[metodo] = desglose.get(metodo, 0) + monto_m
            continue

        es_inasistencia = r["estado"] == "no_asistio"
        precio = int(r["precio_aplicado"] or r["precio_base"] or 0)
        pago = pagos.get(r["id"], {"total": 0, "metodos": {}})
        ep = r["estado_pago"] or "pendiente"
        if pago["total"] > 0:
            cobrado = min(int(pago["total"]), precio)
        elif ep == "pagado":
            cobrado = precio
        elif ep == "abonado":
            cobrado = min(int(r["monto_abonado"] or 0), precio)
        else:
            cobrado = 0
        pendiente = max(0, precio - cobrado)

        # Desglose por método: si no hay movimientos se imputa al histórico.
        restante = cobrado
        if pago["metodos"]:
            for metodo in METODOS_PAGO + [METODO_PAGO_HISTORICO]:
                monto_m = pago["metodos"].get(metodo, 0)
                if monto_m <= 0 or restante <= 0:
                    continue
                usado = min(monto_m, restante)
                desglose[metodo] += usado
                restante -= usado
        if restante > 0:
            desglose[METODO_PAGO_HISTORICO] += restante

        total_alquileres += 1
        total_ingresos += precio
        total_cobrado += cobrado
        total_pendiente += pendiente
        if es_inasistencia:
            total_inasistencias += 1

        reservas_validas.append({
            "id": r["id"],
            "fecha": r["fecha"],
            "hora": r["hora"],
            "cancha": r["nombre_cancha"],
            "cliente": r["nombre_reserva"] or r["cliente_nombre"] or "Cliente",
            "estado_pago": ep,
            "estado": r["estado"],
            "inasistencia": es_inasistencia,
            "precio": precio,
            "cobrado": cobrado,
            "pendiente": pendiente,
        })

        clave = r["hora"] if modo == "dia" else r["fecha"][8:10]
        if clave not in por_clave:
            por_clave[clave] = {"etiqueta": clave, "alquileres": 0, "cobrado": 0, "pendiente": 0, "total": 0}
        por_clave[clave]["alquileres"] += 1
        por_clave[clave]["cobrado"] += cobrado
        por_clave[clave]["pendiente"] += pendiente
        por_clave[clave]["total"] += precio

    serie = sorted(por_clave.values(), key=lambda x: x["etiqueta"])
    max_valor = max((item["total"] for item in serie), default=1)
    for item in serie:
        item["pct_cobrado"] = round((item["cobrado"] / max_valor) * 100) if max_valor else 0
        item["pct_pendiente"] = round((item["pendiente"] / max_valor) * 100) if max_valor else 0

    return {
        "modo": modo,
        "periodo": periodo_val,
        "total_alquileres": total_alquileres,
        "total_canceladas": total_canceladas,
        "total_inasistencias": total_inasistencias,
        "total_ingresos": total_ingresos,
        "total_cobrado": total_cobrado,
        "total_pendiente": total_pendiente,
        "desglose_metodos": [{"metodo": m, "total": desglose.get(m, 0)} for m in METODOS_PAGO + [METODO_PAGO_HISTORICO]],
        "serie": serie,
        "reservas": reservas_validas,
    }


def obtener_mapa_calor_horas_muertas(administrador_id, cancha_id=None, mes_iso=None):
    """
    Calcula el porcentaje de ocupación mensual por (día de la semana, hora) para identificar horas muertas.
    """
    hoy = hoy_colombia()
    mes = mes_iso if (mes_iso and len(mes_iso) == 7) else hoy.strftime("%Y-%m")
    anio, num_mes = int(mes[:4]), int(mes[5:7])
    _, dias_en_mes = calendar.monthrange(anio, num_mes)

    # Cuántas veces cae cada día de la semana (0..6) en el mes elegido
    ocurrencias_dia = {d: 0 for d in range(7)}
    for dia_num in range(1, dias_en_mes + 1):
        ocurrencias_dia[date(anio, num_mes, dia_num).weekday()] += 1

    conexion = obtener_conexion()
    if cancha_id:
        total_canchas = 1
        filas = conexion.execute(
            """
            SELECT reservas.fecha, reservas.hora
            FROM reservas
            JOIN canchas ON reservas.cancha_id = canchas.id
            WHERE canchas.administrador_id = ?
              AND reservas.cancha_id = ?
              AND substr(reservas.fecha, 1, 7) = ?
              AND reservas.estado IN ('confirmada', 'pendiente')
            """,
            (administrador_id, int(cancha_id), mes),
        ).fetchall()
    else:
        total_canchas = max(
            1,
            conexion.execute(
                "SELECT COUNT(*) AS n FROM canchas WHERE administrador_id = ?",
                (administrador_id,),
            ).fetchone()["n"],
        )
        filas = conexion.execute(
            """
            SELECT reservas.fecha, reservas.hora
            FROM reservas
            JOIN canchas ON reservas.cancha_id = canchas.id
            WHERE canchas.administrador_id = ?
              AND substr(reservas.fecha, 1, 7) = ?
              AND reservas.estado IN ('confirmada', 'pendiente')
            """,
            (administrador_id, mes),
        ).fetchall()
    conexion.close()

    conteo = {}
    for f in filas:
        try:
            dw = date.fromisoformat(f["fecha"]).weekday()
            conteo[(dw, f["hora"])] = conteo.get((dw, f["hora"]), 0) + 1
        except ValueError:
            continue

    matriz = []
    lista_franjas = []
    nombres_dia = {idx: nombre for idx, nombre, _ in DIAS_SEMANA}

    for hora in HORAS_DISPONIBLES:
        celdas = []
        for dw, _, abrev in DIAS_SEMANA:
            capacidad = max(1, ocurrencias_dia[dw] * total_canchas)
            usados = conteo.get((dw, hora), 0)
            pct = min(100, round((usados / capacidad) * 100))
            nivel = 0 if pct == 0 else (1 if pct < 35 else (2 if pct < 70 else 3))
            celdas.append({"dia": dw, "abrev": abrev, "pct": pct, "usados": usados, "nivel": nivel})
            lista_franjas.append({
                "dia_nombre": nombres_dia[dw],
                "hora": hora,
                "pct": pct,
                "usados": usados,
                "capacidad": capacidad,
            })
        matriz.append({"hora": hora, "celdas": celdas})

    # Ordenadas de menor a mayor ocupación (horas muertas primero)
    lista_franjas.sort(key=lambda x: (x["pct"], x["hora"]))
    return {
        "mes": mes,
        "dias_cabecera": [abrev for _, _, abrev in DIAS_SEMANA],
        "matriz": matriz,
        "horas_muertas": lista_franjas[:8],
    }


# ---------------- FASE 7: RECORDATORIOS ASISTIDOS POR WHATSAPP ----------------

def construir_enlace_whatsapp_recordatorio(nombre_cliente, telefono, nombre_cancha, fecha_iso, hora_hm):
    """
    Construye el enlace wa.me prellenado para recordatorio manual en Colombia (+57).
    Separado en función propia para poder reemplazarse luego por la WhatsApp Business Cloud API.
    """
    tel_wa = telefono_whatsapp_co(telefono)
    if not tel_wa:
        return ""
    mensaje = (
        f"Hola {nombre_cliente}, te recordamos tu reserva en {nombre_cancha} "
        f"el {fecha_iso} a las {formato_12h(hora_hm)}. ¡Te esperamos! — Golero"
    )
    return f"https://wa.me/{tel_wa}?text={quote(mensaje)}"


def obtener_recordatorios_admin(administrador_id):
    """Devuelve reservas confirmadas de hoy y mañana (hora Colombia) que tienen celular válido."""
    hoy = hoy_colombia()
    manana = hoy + timedelta(days=1)

    conexion = obtener_conexion()
    filas = conexion.execute(
        """
        SELECT reservas.*, CASE WHEN negocios.nombre IS NULL OR LOWER(TRIM(negocios.nombre)) = LOWER(TRIM(canchas.nombre)) THEN canchas.nombre ELSE negocios.nombre || ' · ' || canchas.nombre END AS nombre_cancha,
               usuarios.nombre AS nombre_usuario, usuarios.telefono AS telefono_usuario
        FROM reservas
        JOIN canchas ON reservas.cancha_id = canchas.id
        LEFT JOIN negocios ON canchas.negocio_id = negocios.id
        JOIN usuarios ON reservas.usuario_id = usuarios.id
        WHERE canchas.administrador_id = ?
          AND reservas.estado IN ('confirmada', 'pendiente')
          AND reservas.fecha IN (?, ?)
        ORDER BY reservas.fecha ASC, reservas.hora ASC
        """,
        (administrador_id, hoy.isoformat(), manana.isoformat()),
    ).fetchall()
    conexion.close()

    recordatorios = []
    for r in filas:
        tel = normalizar_celular_colombiano(r["telefono_reserva"] or r["telefono_usuario"] or "")
        if not tel:
            continue
        nombre = (r["nombre_reserva"] or r["nombre_usuario"] or "Jugador").strip()
        enlace = construir_enlace_whatsapp_recordatorio(nombre, tel, r["nombre_cancha"], r["fecha"], r["hora"])
        recordatorios.append({
            "id": r["id"],
            "cliente": nombre,
            "telefono": tel,
            "cancha": r["nombre_cancha"],
            "fecha": r["fecha"],
            "es_hoy": r["fecha"] == hoy.isoformat(),
            "hora": r["hora"],
            "enviado": bool(r["recordatorio_enviado_en"]),
            "enviado_en": r["recordatorio_enviado_en"] or "",
            "enlace_wa": enlace,
        })
    return recordatorios


def marcar_recordatorio_enviado(reserva_id, administrador_id):
    """Registra la fecha/hora de envío del recordatorio evitando dobles registros."""
    conexion = obtener_conexion()
    cursor = conexion.cursor()
    fila = cursor.execute(
        """
        SELECT reservas.id, reservas.recordatorio_enviado_en
        FROM reservas
        JOIN canchas ON reservas.cancha_id = canchas.id
        WHERE reservas.id = ? AND canchas.administrador_id = ?
        """,
        (reserva_id, administrador_id),
    ).fetchone()
    if not fila:
        conexion.close()
        return False, "Reserva no encontrada."
    if fila["recordatorio_enviado_en"]:
        conexion.close()
        return False, "Ese recordatorio ya fue marcado como enviado."

    cursor.execute(
        "UPDATE reservas SET recordatorio_enviado_en = ? WHERE id = ?",
        (ahora_colombia().isoformat(), reserva_id),
    )
    conexion.commit()
    conexion.close()
    return True, "Recordatorio marcado como enviado."


def obtener_ocupacion_por_franja(administrador_id, cancha_id=None, desde=None, hasta=None, negocio_id=None):
    """Ocupación por franja horaria (hora del día): cuántas veces se reservó cada hora y cuánto facturó.
    Horas pico vs horas valle. Filtra por cancha/negocio y rango de fechas (ISO)."""
    conexion = obtener_conexion()
    where = ["canchas.administrador_id = ?", "reservas.estado IN ('confirmada', 'pendiente')"]
    params = [administrador_id]
    if cancha_id:
        where.append("reservas.cancha_id = ?")
        params.append(int(cancha_id))
    if negocio_id:
        where.append("canchas.negocio_id = ?")
        params.append(int(negocio_id))
    if desde:
        where.append("reservas.fecha >= ?")
        params.append(desde)
    if hasta:
        where.append("reservas.fecha <= ?")
        params.append(hasta)
    sql = (
        "SELECT reservas.hora AS hora, COUNT(*) AS reservas, COALESCE(SUM(reservas.precio_aplicado),0) AS ingresos "
        "FROM reservas JOIN canchas ON reservas.cancha_id = canchas.id WHERE " + " AND ".join(where) +
        " GROUP BY reservas.hora ORDER BY reservas.hora ASC"
    )
    filas = conexion.execute(sql, params).fetchall()
    conexion.close()
    resultado = [{"hora": f["hora"], "reservas": f["reservas"], "ingresos": f["ingresos"]} for f in filas]
    return sorted(resultado, key=lambda r: r["reservas"], reverse=True)


def obtener_historial_turnos(administrador_id, cancha_id=None, desde=None, hasta=None, negocio_id=None):
    """Historial detallado de canchas/turnos + resumen del período. Excluye bloqueos (es_bloqueo=1)."""
    conexion = obtener_conexion()
    where = ["canchas.administrador_id = ?", "COALESCE(reservas.es_bloqueo, 0) = 0", "reservas.estado != 'cancelada'"]
    params = [administrador_id]
    if cancha_id:
        where.append("reservas.cancha_id = ?"); params.append(int(cancha_id))
    if negocio_id:
        where.append("canchas.negocio_id = ?"); params.append(int(negocio_id))
    if desde:
        where.append("reservas.fecha >= ?"); params.append(desde)
    if hasta:
        where.append("reservas.fecha <= ?"); params.append(hasta)
    sql_base = "FROM reservas JOIN canchas ON reservas.cancha_id = canchas.id WHERE " + " AND ".join(where)
    filas = conexion.execute(
        "SELECT reservas.fecha, reservas.hora, reservas.estado, reservas.estado_pago, reservas.precio_aplicado, "
        "canchas.nombre AS cancha, COALESCE(NULLIF(reservas.cliente_nombre,''), NULLIF(reservas.nombre_reserva,''), reservas.nombre_reserva) AS cliente "
        + sql_base + " ORDER BY reservas.fecha DESC, reservas.hora DESC",
        params,
    ).fetchall()
    conexion.close()
    total_turnos = len(filas)
    ingresos = sum(int(f["precio_aplicado"] or 0) for f in filas if f["estado"] in ("confirmada", "pendiente"))
    horas_ocupadas = total_turnos  # 1 hora por turno
    items = [dict(f) for f in filas]
    return {
        "total_turnos": total_turnos,
        "horas_ocupadas": horas_ocupadas,
        "ingresos": ingresos,
        "turnos": items,
    }
