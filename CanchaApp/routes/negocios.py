"""Blueprint público de Negocio: página de marca con logo, datos de contacto y todas sus canchas."""

from datetime import date, timedelta

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from CanchaApp.config import DIAS_SEMANA, hoy_colombia, telefono_whatsapp_co
from CanchaApp.db.canchas import enriquecer_cancha, obtener_agenda_dia
from CanchaApp.db.negocios import obtener_canchas_de_negocio, obtener_negocio_por_id
from CanchaApp.db.reservas import formatear_resumen_calificacion, obtener_resumen_calificaciones_negocio
from CanchaApp.db.usuarios import obtener_ids_favoritos

negocios_bp = Blueprint("negocios", __name__)

ABREV_DIA = {idx: abrev for idx, _nombre, abrev in DIAS_SEMANA}


@negocios_bp.route("/negocio/<int:negocio_id>")
def ver_negocio(negocio_id):
    negocio = obtener_negocio_por_id(negocio_id)
    if not negocio:
        flash("El negocio que buscas no existe.", "error")
        return redirect(url_for("canchas.ver_canchas"))
    negocio_activo = negocio["activo"] if negocio["activo"] is not None else 1
    if not int(negocio_activo) and session.get("usuario_id") != negocio["administrador_id"]:
        flash("Este negocio no está recibiendo reservas por ahora.", "error")
        return redirect(url_for("canchas.ver_canchas"))

    hoy = hoy_colombia()
    fecha_hoy = hoy.isoformat()
    fecha_param = request.args.get("fecha", "").strip()
    try:
        fecha_sel_dt = date.fromisoformat(fecha_param) if fecha_param else hoy
    except ValueError:
        fecha_sel_dt = hoy
    fecha_sel = fecha_sel_dt.isoformat()

    dias_strip = []
    for offset in range(0, 14):
        dia = fecha_sel_dt + timedelta(days=offset)
        dias_strip.append({
            "iso": dia.isoformat(),
            "abrev": "Hoy" if dia == hoy else ABREV_DIA.get(dia.weekday(), ""),
            "dia": dia.day,
        })

    favoritos_ids = obtener_ids_favoritos(session.get("usuario_id"))
    canchas_publicas = []
    perfiles_canchas = {}
    total = 0
    for fila in obtener_canchas_de_negocio(negocio_id):
        # Canchas desactivadas (mantenimiento) no se ofrecen para reservar.
        if "activa" in fila.keys() and not fila["activa"]:
            continue
        item = enriquecer_cancha(fila, fecha_sel, favoritos_ids)
        item["mostrar_negocio"] = False
        # Datos extra para la ficha tipo producto (diurno/nocturno y etiquetas).
        item["precio_diurno"] = int(fila["precio"] or 0)
        item["precio_nocturno"] = int(fila["precio_hora_2"] or 0)
        item["franja2_inicio"] = fila["franja2_inicio"] or ""
        item["franja2_fin"] = fila["franja2_fin"] or ""
        item["caracteristicas_lista"] = [
            etiqueta.strip()
            for etiqueta in (fila["caracteristicas"] or "").split(",")
            if etiqueta.strip()
        ]
        canchas_publicas.append({
            "cancha": item,
            "franjas": obtener_agenda_dia(fila["id"], fecha_sel),
        })
        # Contador de fotos de la tarjeta pública (la foto principal + galería).
        rutas_fotos = [f["ruta_foto"] for f in item.get("fotos", []) if f.get("ruta_foto")]
        if item["imagen"] and item["imagen"] not in rutas_fotos:
            rutas_fotos.insert(0, item["imagen"])
        item["total_fotos"] = len(rutas_fotos)
        perfiles_canchas[item["id"]] = {
            "id": item["id"],
            "nombre": item["nombre_cancha"],
            "deporte": item["deporte"],
            "modalidad": item["tipo_futbol"],
            "tipo_cancha": item["tipo_cancha"],
            "descripcion": item["descripcion"],
            "caracteristicas": item["caracteristicas_lista"],
            "precio_diurno": item["precio_diurno"],
            "precio_nocturno": item["precio_nocturno"],
            "franja2_inicio": item["franja2_inicio"],
            "franja2_fin": item["franja2_fin"],
            "fotos": rutas_fotos,
        }
        total += 1

    calificacion_negocio = formatear_resumen_calificacion(
        obtener_resumen_calificaciones_negocio(negocio_id)
    )
    return render_template(
        "negocio_detalle.html",
        publica=True,
        negocio=negocio,
        canchas_publicas=canchas_publicas,
        perfiles_canchas=perfiles_canchas,
        total_canchas=total,
        fecha_sel=fecha_sel,
        fecha_hoy=fecha_hoy,
        dias_strip=dias_strip,
        whatsapp=telefono_whatsapp_co(negocio["telefono"]),
        calificacion_negocio=calificacion_negocio,
    )
