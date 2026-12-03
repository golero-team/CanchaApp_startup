"""Blueprint de Mis reservas: reserva confirmada inmediata, Próximas/Historial y regla 3h."""

import sqlite3

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from config import (
    HORAS_DISPONIBLES,
    HORAS_MIN_CANCELACION,
    MODALIDADES_POR_DEPORTE,
    ahora_colombia,
    fecha_hora_colombia,
    modalidad_valida,
    normalizar_celular_colombiano,
)
from db.canchas import (
    calcular_precio_turno,
    cancelar_reserva,
    crear_reserva_atomica,
    hora_dentro_horario_negocio,
    obtener_cancha_por_id,
    obtener_reservas_por_usuario,
    puede_cancelar_jugador,
)
from db.connection import obtener_conexion
from db.partidos import crear_notificacion
from db.reservas import crear_calificacion_reserva, puede_calificar_reserva
from db.usuarios import actualizar_telefono_usuario, buscar_usuario_por_id
from security import requiere_rol

reservas_bp = Blueprint("reservas", __name__)


def _crear_reserva_web_dos_horas(usuario_id, cancha, fecha_iso, hora_inicio, nombre_reserva, telefono, deporte, modalidad):
    """Reserva 2 horas consecutivas en una sola transacción, validando ambas horas.

    Devuelve (ok, mensaje, ids, precio_total).
    """
    try:
        indice = HORAS_DISPONIBLES.index(hora_inicio)
    except ValueError:
        return False, "La hora seleccionada no es válida.", [], 0
    if indice + 1 >= len(HORAS_DISPONIBLES):
        return False, "No hay una hora siguiente disponible para reservar 2 horas.", [], 0
    horas = [hora_inicio, HORAS_DISPONIBLES[indice + 1]]

    conexion = obtener_conexion()
    try:
        conexion.execute("BEGIN IMMEDIATE")
        cursor = conexion.cursor()
        precios = []
        for hora in horas:
            if not hora_dentro_horario_negocio(hora, cancha_id=cancha["id"], conexion_externa=conexion):
                conexion.rollback()
                return False, f"La hora {hora} está fuera del horario del negocio.", [], 0
            bloqueada = cursor.execute(
                "SELECT id FROM horarios WHERE cancha_id=? AND fecha=? AND hora=? AND bloqueado=1",
                (cancha["id"], fecha_iso, hora),
            ).fetchone()
            if bloqueada:
                conexion.rollback()
                return False, f"La hora {hora} está bloqueada por la cancha.", [], 0
            ocupada = cursor.execute(
                "SELECT id FROM reservas WHERE cancha_id=? AND fecha=? AND hora=? "
                "AND estado IN ('confirmada','pendiente')",
                (cancha["id"], fecha_iso, hora),
            ).fetchone()
            if ocupada:
                conexion.rollback()
                return False, f"Para reservar 2 horas necesitas que estén libres {horas[0]} y {hora}.", [], 0
            precios.append(int(calcular_precio_turno(cancha["id"], fecha_iso, hora, cancha["precio"], conexion) or 0))

        total = sum(precios)
        ids = []
        for hora, precio in zip(horas, precios):
            cursor.execute(
                """
                INSERT INTO reservas (
                    usuario_id, cancha_id, fecha, hora, estado,
                    nombre_reserva, deporte_reserva, modalidad_reserva,
                    origen, estado_pago, monto_abonado, precio_aplicado, telefono_reserva
                ) VALUES (?, ?, ?, ?, 'confirmada', ?, ?, ?, 'web', 'pendiente', 0, ?, ?)
                """,
                (usuario_id, cancha["id"], fecha_iso, hora, nombre_reserva, deporte, modalidad, precio, telefono),
            )
            ids.append(cursor.lastrowid)
        conexion.commit()
        return True, f"Reserva de 2 horas confirmada ({horas[0]}–{horas[1]}).", ids, total
    except sqlite3.IntegrityError:
        conexion.rollback()
        return False, "Ese turno acaba de ser reservado por otra persona.", [], 0
    except sqlite3.OperationalError:
        conexion.rollback()
        return False, "El horario no está disponible en este momento. Intenta de nuevo.", [], 0
    finally:
        conexion.close()


@reservas_bp.route("/reservar", methods=["POST"])
@requiere_rol("jugador", destino_error="canchas.ver_canchas", mensaje="Solo los jugadores pueden reservar.")
def solicitar_reserva():
    cancha_id = request.form.get("cancha_id", "").strip()
    fecha = request.form.get("fecha", "").strip()
    hora = request.form.get("hora", "").strip()
    nombre_reserva = request.form.get("nombre_reserva", "").strip()
    duracion = request.form.get("duracion", "1").strip()
    telefono_raw = request.form.get("telefono_reserva", "").strip()

    if not cancha_id.isdigit() or not fecha or not hora:
        flash("Selecciona una fecha y hora válidas.", "error")
        return redirect(url_for("canchas.ver_canchas"))

    cancha_id_num = int(cancha_id)
    cancha = obtener_cancha_por_id(cancha_id_num)
    if not cancha:
        flash("La cancha seleccionada no existe.", "error")
        return redirect(url_for("canchas.ver_canchas"))

    # El formulario público vive en /negocio/<id>; volvemos ahí si algo falla.
    destino = (
        url_for("negocios.ver_negocio", negocio_id=cancha["negocio_id"], fecha=fecha)
        if cancha["negocio_id"]
        else url_for("canchas.detalle_cancha", cancha_id=cancha_id_num, fecha=fecha)
    )

    if len(nombre_reserva) < 3:
        flash("Ingresa tu nombre completo para la reserva.", "error")
        return redirect(destino)

    # Validamos celular colombiano (lo pedimos si el usuario aún no lo tiene en su perfil)
    usuario = buscar_usuario_por_id(session["usuario_id"])
    tel_cuenta = (usuario["telefono"] or "") if usuario else ""
    telefono_final = normalizar_celular_colombiano(telefono_raw or tel_cuenta)
    if not telefono_final:
        flash("Ingresa un celular colombiano válido (10 dígitos, empieza por 3) para recordatorios.", "error")
        return redirect(destino)

    if telefono_final != tel_cuenta:
        actualizar_telefono_usuario(session["usuario_id"], telefono_final)

    # Verificar en hora de Colombia que el turno sea futuro
    try:
        if fecha_hora_colombia(fecha, hora) <= ahora_colombia():
            flash("No puedes reservar un turno que ya pasó.", "error")
            return redirect(destino)
    except ValueError:
        flash("Fecha u hora con formato inválido.", "error")
        return redirect(destino)

    # Deporte y modalidad SIEMPRE se toman de la configuración real de la cancha
    # en SQLite. El jugador no puede alterarlos desde el formulario.
    deporte_reserva = cancha["deporte"] if cancha["deporte"] else "Fútbol"
    if deporte_reserva not in MODALIDADES_POR_DEPORTE:
        deporte_reserva = "Fútbol"
    modalidad_reserva = cancha["tipo_futbol"] or ""
    if not modalidad_valida(deporte_reserva, modalidad_reserva):
        modalidad_reserva = MODALIDADES_POR_DEPORTE[deporte_reserva][0]

    if duracion == "2":
        ok, msg, _ids, precio_total = _crear_reserva_web_dos_horas(
            session["usuario_id"], cancha, fecha, hora,
            nombre_reserva, telefono_final, deporte_reserva, modalidad_reserva,
        )
    else:
        ok, msg, _reserva_id, precio_total = crear_reserva_atomica(
            usuario_id=session["usuario_id"],
            cancha_id=cancha_id_num,
            fecha_iso=fecha,
            hora_hm=hora,
            nombre_reserva=nombre_reserva,
            deporte_reserva=deporte_reserva,
            modalidad_reserva=modalidad_reserva,
            origen="web",
            telefono_reserva=telefono_final,
        )
    if not ok:
        flash(msg, "error")
        return redirect(destino)

    # Notificación inmediata al administrador: la reserva nació confirmada
    duracion_txt = "2 horas" if duracion == "2" else "1 hora"
    crear_notificacion(
        cancha["administrador_id"],
        "Nueva reserva confirmada",
        f"{nombre_reserva} reservó {cancha['nombre_completo']} el {fecha} a las {hora} ({duracion_txt}).",
        f"/administrador?cancha_id={cancha_id_num}&fecha={fecha}",
        "reserva",
        ahora_colombia().isoformat(),
    )

    flash(
        f"Reserva confirmada en {cancha['nombre_completo']} ({fecha} · {hora} · {duracion_txt}). "
        f"Total: ${precio_total:,}".replace(",", ".") + ".",
        "exito",
    )
    return redirect(url_for("reservas.mis_reservas", tab="proximas", nueva="1"))


@reservas_bp.route("/mis_reservas")
@requiere_rol(
    "jugador",
    destino_error="admin.panel_administrador",
    mensaje="Esta sección es para jugadores.",
)
def mis_reservas():
    tab_activo = request.args.get("tab", "proximas").strip()
    if tab_activo not in ("proximas", "historial"):
        tab_activo = "proximas"

    reserva_nueva = request.args.get("nueva") == "1"
    ahora = ahora_colombia()
    todas = obtener_reservas_por_usuario(session["usuario_id"])

    proximas = []
    historial = []
    for r in todas:
        estado_efectivo = "confirmada" if r["estado"] == "pendiente" else r["estado"]
        dt_turno = fecha_hora_colombia(r["fecha"], r["hora"])
        es_futura_activa = estado_efectivo == "confirmada" and dt_turno > ahora

        puede_canc, motivo_no_canc = puede_cancelar_jugador(r["fecha"], r["hora"]) if es_futura_activa else (False, "")
        calificacion_id = r["calificacion_id"] if "calificacion_id" in r.keys() else None
        puede_calificar, _ = puede_calificar_reserva(
            {
                "estado": estado_efectivo,
                "fecha": r["fecha"],
                "hora": r["hora"],
                "calificacion_id": calificacion_id,
            },
            ahora=ahora,
        )
        item = {
            "id": r["id"],
            "cancha_id": r["cancha_id"],
            "nombre_cancha": r["nombre_cancha"],
            "direccion_cancha": r["direccion_cancha"],
            "telefono_cancha": r["telefono_cancha"] or "",
            "fecha": r["fecha"],
            "hora": r["hora"],
            "estado": estado_efectivo,
            "estado_pago": r["estado_pago"] or "pendiente",
            "precio_cancha": r["precio_aplicado"] or r["precio_cancha"],
            "deporte_reserva": r["deporte_reserva"] or r["deporte_cancha"] or "Fútbol",
            "modalidad_reserva": r["modalidad_reserva"] or r["tipo_futbol"],
            "es_fija": bool(r["reserva_fija_id"]),
            "puede_cancelar": puede_canc,
            "motivo_no_cancelar": motivo_no_canc,
            "cancelada_por_rol": r["cancelada_por_rol"] or "",
            "motivo_cancelacion": r["motivo_cancelacion"] or "",
            "calificacion_id": calificacion_id,
            "calificacion_estrellas": r["calificacion_estrellas"] if "calificacion_estrellas" in r.keys() else None,
            "calificacion_comentario": r["calificacion_comentario"] if "calificacion_comentario" in r.keys() else "",
            "puede_calificar": puede_calificar,
        }
        if es_futura_activa:
            proximas.append(item)
        else:
            historial.append(item)

    return render_template(
        "mis_reservas.html",
        tab_activo=tab_activo,
        reserva_nueva=reserva_nueva,
        proximas=proximas,
        historial=historial,
        horas_min_cancelacion=HORAS_MIN_CANCELACION,
    )


@reservas_bp.route("/mis_reservas/cancelar/<int:reserva_id>", methods=["POST"])
@requiere_rol("jugador", destino_error="inicio.inicio")
def cancelar_mi_reserva(reserva_id):
    motivo = request.form.get("motivo", "").strip()
    ok, msg, reserva = cancelar_reserva(reserva_id, "jugador", session["usuario_id"], motivo)
    if not ok:
        flash(msg, "error")
        return redirect(url_for("reservas.mis_reservas", tab="proximas"))

    # Notificamos al administrador que el jugador canceló su reserva
    if reserva:
        crear_notificacion(
            reserva["administrador_id"],
            "Reserva cancelada por jugador",
            f"{reserva['nombre_reserva'] or session.get('usuario_nombre')} canceló {reserva['nombre_cancha']} ({reserva['fecha']} · {reserva['hora']}).",
            f"/administrador?cancha_id={reserva['cancha_id']}&fecha={reserva['fecha']}",
            "reserva",
            ahora_colombia().isoformat(),
        )
    flash("Reserva cancelada. El horario quedó libre.", "exito")
    return redirect(url_for("reservas.mis_reservas", tab="historial"))


@reservas_bp.route("/mis_reservas/calificar/<int:reserva_id>", methods=["POST"])
@requiere_rol("jugador", destino_error="inicio.inicio")
def calificar_reserva(reserva_id):
    estrellas = request.form.get("estrellas", "").strip()
    comentario = request.form.get("comentario", "").strip()
    ok, msg = crear_calificacion_reserva(reserva_id, session["usuario_id"], estrellas, comentario)
    flash(msg, "exito" if ok else "error")
    return redirect(url_for("reservas.mis_reservas", tab="historial"))
