"""Acceso y reglas de canchas: agenda."""

from datetime import timedelta

from CanchaApp.horas import formato_12h, horas_del_horario, minutos_operativos
from CanchaApp.db import errors as sqlite3
from CanchaApp.config import (
    GRACIA_AGENDAR_MIN,
    HORAS_DISPONIBLES,
    HORAS_POR_DEFECTO,
    ahora_colombia,
    fecha_hora_colombia,
)
from CanchaApp.db.connection import obtener_conexion
from .utilidades import _cobrado_de_reserva, _mapa_red_flags_negocio, _pagos_por_reserva, _red_flag_de_reserva, construir_enlace_comprobante_whatsapp
from .tarifas import calcular_precios_turnos


def obtener_agenda_dia(cancha_id, fecha_iso):
    """
    Fuente única de verdad de disponibilidad por día y hora para una cancha.
    Combina horarios (bloqueos), reservas activas (confirmada/pendiente), canceladas,
    inasistencias, pagos reales y alertas de inasistencia del cliente.
    """
    conexion = obtener_conexion()
    cancha = conexion.execute(
        """
        SELECT canchas.precio, canchas.negocio_id, canchas.nombre AS cancha_nombre,
               canchas.administrador_id,
               negocios.nombre AS negocio_nombre, negocios.telefono AS negocio_telefono
        FROM canchas
        LEFT JOIN negocios ON canchas.negocio_id = negocios.id
        WHERE canchas.id = ?
        """,
        (cancha_id,),
    ).fetchone()
    if not cancha:
        conexion.close()
        return []
    precio_base = int(cancha["precio"])
    negocio_id = cancha["negocio_id"]
    nombre_negocio = cancha["negocio_nombre"] or cancha["cancha_nombre"] or "Golero"

    # Filtrar franjas al horario maestro del negocio [hora_apertura, hora_cierre]
    # Si cierra de madrugada (p. ej. 16:00 a 03:00) los turnos 00:00-02:00 van al final de este día.
    _ap = _ci = ""
    if negocio_id is not None:
        _n = conexion.execute("SELECT hora_apertura, hora_cierre FROM negocios WHERE id = ?", (negocio_id,)).fetchone()
        _ap = (_n["hora_apertura"] or "") if _n else ""
        _ci = (_n["hora_cierre"] or "") if _n else ""
    horas_rango = horas_del_horario(_ap, _ci, HORAS_POR_DEFECTO)

    bloqueos = {
        h["hora"]: h["id"]
        for h in conexion.execute(
            "SELECT id, hora FROM horarios WHERE cancha_id = ? AND fecha = ? AND bloqueado = 1",
            (cancha_id, fecha_iso),
        ).fetchall()
    }

    reservas_dia = conexion.execute(
        """
        SELECT reservas.*, usuarios.nombre AS nombre_usuario, usuarios.telefono AS telefono_usuario
        FROM reservas
        JOIN usuarios ON reservas.usuario_id = usuarios.id
        WHERE reservas.cancha_id = ? AND reservas.fecha = ?
        ORDER BY reservas.id DESC
        """,
        (cancha_id, fecha_iso),
    ).fetchall()

    activas = {}
    canceladas = {}
    no_asistio = {}
    for r in reservas_dia:
        hora = r["hora"]
        if r["estado"] in ("confirmada", "pendiente") and hora not in activas:
            activas[hora] = dict(r)
        elif r["estado"] == "cancelada" and hora not in canceladas:
            canceladas[hora] = dict(r)
        elif r["estado"] == "no_asistio" and hora not in no_asistio:
            no_asistio[hora] = dict(r)

    pagos = _pagos_por_reserva(conexion, [r["id"] for r in activas.values()])
    mapa_red = _mapa_red_flags_negocio(conexion, negocio_id)
    ahora = ahora_colombia()

    franjas = []
    precios = calcular_precios_turnos(cancha_id, fecha_iso, horas_rango, precio_base, conexion)
    for hora in horas_rango:
        precio_turno = precios[hora]
        dt_turno = fecha_hora_colombia(fecha_iso, hora, _ap, _ci)
        pasado = dt_turno <= ahora
        # El operador puede agendar un turno que empezó hace poco (cliente sin reserva).
        en_gracia = pasado and ahora <= dt_turno + timedelta(minutes=GRACIA_AGENDAR_MIN)

        reserva_activa = activas.get(hora)
        bloqueo_id = bloqueos.get(hora)
        reserva_cancelada = canceladas.get(hora)
        reserva_no_asistio = no_asistio.get(hora)

        if reserva_activa:
            estado = "reservado"
            info_pago = pagos.get(reserva_activa["id"], {})
            cobrado = _cobrado_de_reserva(reserva_activa, info_pago)
            precio_reserva = int(reserva_activa.get("precio_aplicado") or precio_turno)
            red_flag, inasistencias = _red_flag_de_reserva(mapa_red, reserva_activa)
            reserva_activa.update({
                "total_pagado": cobrado,
                "saldo_pendiente": max(0, precio_reserva - cobrado),
                "metodos_pago": info_pago.get("metodos", ""),
                "red_flag": red_flag,
                "inasistencias": inasistencias,
                "telefono_cliente": reserva_activa.get("telefono_reserva") or reserva_activa.get("telefono_usuario") or "",
                "nombre_cliente_mostrar": reserva_activa.get("cliente_nombre") or reserva_activa.get("nombre_reserva") or reserva_activa.get("nombre_usuario") or "Cliente",
            })
            reserva_activa["wa_comprobante"] = construir_enlace_comprobante_whatsapp(
                nombre_negocio=nombre_negocio,
                nombre_cancha=cancha["cancha_nombre"],
                fecha_iso=fecha_iso,
                hora_hm=hora,
                precio=precio_reserva,
                pagado=cobrado,
                telefono=reserva_activa["telefono_cliente"],
                confirmada=bool(reserva_activa.get("confirmada_por_dueno")),
                nombre_cliente=reserva_activa["nombre_cliente_mostrar"],
            )
        elif bloqueo_id:
            estado = "bloqueado"
        elif reserva_no_asistio:
            estado = "no_asistio"
            reserva_no_asistio["nombre_cliente_mostrar"] = (
                reserva_no_asistio.get("cliente_nombre")
                or reserva_no_asistio.get("nombre_reserva")
                or "Cliente"
            )
        elif reserva_cancelada:
            estado = "cancelado"
        else:
            estado = "libre"

        # Para jugadores: libre, cancelado o no_asistio (ya liberado) y en el futuro
        disponible_jugador = (estado in ("libre", "cancelado", "no_asistio")) and not pasado

        franjas.append({
            "fecha": fecha_iso,
            "hora": hora,
            "estado": estado,
            "precio": precio_turno,
            "pasado": pasado,
            "en_gracia": en_gracia,
            "agendable_operador": estado in ("libre", "cancelado", "no_asistio") and (not pasado or en_gracia),
            "disponible_jugador": disponible_jugador,
            "bloqueo_id": bloqueo_id,
            "reserva": reserva_activa,
            "cancelada": reserva_cancelada,
            "no_asistio_reserva": reserva_no_asistio,
        })

    conexion.close()
    return franjas


def obtener_parrilla_horaria(administrador_id, fecha_iso, negocio_id=None, cancha_id=None):
    """Matriz hora x cancha activa para la Vista Parrilla Horaria del panel."""
    conexion = obtener_conexion()
    where = ["canchas.administrador_id = ?", "COALESCE(canchas.activa, 1) = 1"]
    params = [administrador_id]
    if negocio_id:
        where.append("canchas.negocio_id = ?")
        params.append(int(negocio_id))
    if cancha_id:
        where.append("canchas.id = ?")
        params.append(int(cancha_id))
    canchas = conexion.execute(
        f"""
        SELECT canchas.id, canchas.nombre, canchas.precio, canchas.deporte, canchas.negocio_id,
               negocios.nombre AS negocio_nombre, negocios.hora_apertura, negocios.hora_cierre
        FROM canchas
        LEFT JOIN negocios ON canchas.negocio_id = negocios.id
        WHERE {' AND '.join(where)}
        ORDER BY canchas.id ASC
        """,
        params,
    ).fetchall()
    conexion.close()

    if not canchas:
        return {"canchas": [], "horas": [], "filas": [], "fecha": fecha_iso, "agendas": {}}

    horas = []
    orden = {}
    for c in canchas:
        apertura = c["hora_apertura"] or ""
        cierre = c["hora_cierre"] or ""
        if apertura and cierre:
            for h in horas_del_horario(apertura, cierre, HORAS_POR_DEFECTO):
                if h not in horas:
                    horas.append(h)
                    orden[h] = minutos_operativos(h, apertura, cierre)
    if not horas:
        horas = list(HORAS_POR_DEFECTO)
        orden = {h: minutos_operativos(h) for h in horas}
    # Orden del día operativo: la madrugada (de negocios que cierran tarde) va al final.
    horas.sort(key=lambda h: orden[h])

    # Agenda real de cada cancha (se devuelve también para que el panel cuente
    # turnos libres/ocupados sin volver a consultar la misma fecha).
    agendas_lista = {c["id"]: obtener_agenda_dia(c["id"], fecha_iso) for c in canchas}
    agendas = {cid: {f["hora"]: f for f in lista} for cid, lista in agendas_lista.items()}
    columnas = []
    for c in canchas:
        columnas.append({
            "id": c["id"],
            "nombre": c["nombre"],
            "negocio_nombre": c["negocio_nombre"] or "",
            "deporte": c["deporte"] or "",
        })

    filas = []
    for hora in horas:
        celdas = []
        for c in canchas:
            franja = agendas.get(c["id"], {}).get(hora)
            if not franja:
                franja = {
                    "fecha": fecha_iso,
                    "hora": hora,
                    "estado": "libre",
                    "precio": int(c["precio"] or 0),
                    "reserva": None,
                    "cancelada": None,
                    "no_asistio_reserva": None,
                }
            franja = dict(franja)
            franja["cancha_id"] = c["id"]
            franja["cancha_nombre"] = c["nombre"]
            celdas.append(franja)
        filas.append({"hora": hora, "celdas": celdas})

    return {
        "canchas": columnas,
        "horas": horas,
        "filas": filas,
        "fecha": fecha_iso,
        "agendas": agendas_lista,
    }


def alternar_bloqueo_turno(cancha_id, fecha_iso, hora_hm, administrador_id, motivo=""):
    """Bloquea o desbloquea un turno dentro de una transacción atómica BEGIN IMMEDIATE.

    La verificación y la escritura ocurren bajo el mismo lock de escritura, por lo que dos
    operadores simultáneos no pueden dejar el turno en un estado inconsistente.
    """
    if hora_hm not in HORAS_DISPONIBLES:
        return False, "Hora no válida."

    conexion = obtener_conexion()
    try:
        conexion.begin_atomic(f"cancha:{cancha_id}")
        cursor = conexion.cursor()
        cancha = cursor.execute(
            "SELECT id FROM canchas WHERE id = ? AND administrador_id = ?",
            (cancha_id, administrador_id),
        ).fetchone()
        if not cancha:
            conexion.rollback()
            return False, "No puedes modificar esta cancha."

        existente = cursor.execute(
            "SELECT id, bloqueado FROM horarios WHERE cancha_id = ? AND fecha = ? AND hora = ?",
            (cancha_id, fecha_iso, hora_hm),
        ).fetchone()

        if existente and existente["bloqueado"]:
            cursor.execute("UPDATE horarios SET bloqueado = 0, motivo_bloqueo = '' WHERE id = ?", (existente["id"],))
            conexion.commit()
            return True, f"Horario {formato_12h(hora_hm)} desbloqueado."

        # No permitir bloquear un turno que ya tiene reserva activa
        activa = cursor.execute(
            """
            SELECT id FROM reservas
            WHERE cancha_id = ? AND fecha = ? AND hora = ? AND estado IN ('confirmada', 'pendiente')
            """,
            (cancha_id, fecha_iso, hora_hm),
        ).fetchone()
        if activa:
            conexion.rollback()
            return False, "Ese turno ya tiene una reserva activa. Cancélala primero si necesitas bloquearlo."

        if existente:
            cursor.execute("UPDATE horarios SET bloqueado = 1, motivo_bloqueo = ? WHERE id = ?", (motivo or '', existente["id"]))
        else:
            cursor.execute(
                "INSERT INTO horarios (cancha_id, fecha, hora, bloqueado, motivo_bloqueo) VALUES (?, ?, ?, 1, ?)",
                (cancha_id, fecha_iso, hora_hm, motivo or ''),
            )
        conexion.commit()
        return True, f"Horario {formato_12h(hora_hm)} bloqueado."
    except sqlite3.OperationalError:
        conexion.rollback()
        return False, "El horario está siendo modificado por otra operación. Intenta de nuevo."
    finally:
        conexion.close()
