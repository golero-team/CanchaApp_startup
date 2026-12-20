"""Blueprint de Mis reservas: reserva confirmada inmediata, Próximas/Historial y regla 3h."""


from CanchaApp.horas import formato_12h
from urllib.parse import quote

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from CanchaApp.config import (
    HORAS_MIN_CANCELACION,
    MODALIDADES_POR_DEPORTE,
    ahora_colombia,
    fecha_hora_colombia,
    modalidad_valida,
    normalizar_celular_colombiano,
    telefono_whatsapp_co,
)
from CanchaApp.db.canchas import (
    cancelar_reserva,
    crear_reserva_atomica,
    negocio_horario,
    obtener_cancha_por_id,
    obtener_reservas_por_usuario,
    puede_cancelar_jugador,
)
from CanchaApp.db.partidos import crear_notificacion
from CanchaApp.db.reservas import crear_calificacion_reserva, puede_calificar_reserva
from CanchaApp.db.usuarios import actualizar_telefono_usuario, buscar_usuario_por_id
from CanchaApp.security import requiere_rol

reservas_bp = Blueprint("reservas", __name__)


def _crear_reserva_web_dos_horas(usuario_id, cancha, fecha_iso, hora_inicio, nombre_reserva, telefono, deporte, modalidad):
    from CanchaApp.services.reservas import crear_reserva_web_dos_horas
    return crear_reserva_web_dos_horas(
        usuario_id, cancha, fecha_iso, hora_inicio, nombre_reserva, telefono, deporte, modalidad,
    )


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
        apertura, cierre = negocio_horario(cancha_id=cancha_id_num)
        if fecha_hora_colombia(fecha, hora, apertura, cierre) <= ahora_colombia():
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
        f"{nombre_reserva} reservó {cancha['nombre_completo']} el {fecha} a las {formato_12h(hora)} ({duracion_txt}).",
        f"/administrador?cancha_id={cancha_id_num}&fecha={fecha}",
        "reserva",
        ahora_colombia().isoformat(),
    )

    flash(
        f"Reserva confirmada en {cancha['nombre_completo']} ({fecha} · {formato_12h(hora)} · {duracion_txt}). "
        f"Total: ${precio_total:,}".replace(",", ".") + ".",
        "exito",
    )
    return redirect(url_for("reservas.mis_reservas", tab="proximas", nueva="1"))


def enlace_confirmacion_whatsapp(r):
    """Enlace wa.me para que el jugador confirme su reserva con la cancha (hora en 12h)."""
    tel = telefono_whatsapp_co(r["telefono_cancha"] or "")
    if not tel:
        return ""
    precio = int(r["precio_aplicado"] or r["precio_cancha"] or 0)
    mensaje = "\n".join([
        f"Hola, confirmo mi reserva en {r['nombre_cancha']}.",
        f"Fecha: {r['fecha']} · Hora: {formato_12h(r['hora'])}",
        f"A nombre de: {r['nombre_reserva'] or session.get('usuario_nombre') or 'Jugador'}",
        f"Valor: ${precio:,}".replace(",", "."),
        f"Reserva #{r['id']} — Golero",
    ])
    return f"https://wa.me/{tel}?text={quote(mensaje, safe='')}"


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
        apertura, cierre = r["hora_apertura"] or "", r["hora_cierre"] or ""
        dt_turno = fecha_hora_colombia(r["fecha"], r["hora"], apertura, cierre)
        es_futura_activa = estado_efectivo == "confirmada" and dt_turno > ahora

        puede_canc, motivo_no_canc = (
            puede_cancelar_jugador(r["fecha"], r["hora"], apertura, cierre) if es_futura_activa else (False, "")
        )
        calificacion_id = r["calificacion_id"] if "calificacion_id" in r.keys() else None
        puede_calificar, _ = puede_calificar_reserva(
            {
                "estado": estado_efectivo,
                "fecha": r["fecha"],
                "hora": r["hora"],
                "hora_apertura": apertura,
                "hora_cierre": cierre,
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
            "wa_confirmacion": enlace_confirmacion_whatsapp(r) if es_futura_activa else "",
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
            f"{reserva['nombre_reserva'] or session.get('usuario_nombre')} canceló {reserva['nombre_cancha']} ({reserva['fecha']} · {formato_12h(reserva['hora'])}).",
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
