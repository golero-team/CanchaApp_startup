"""Blueprint de Administración: Agenda, Pagos, Tarifas, Clientes, Fijas, Reportes (Excel/PDF) y Recordatorios."""


from datetime import date, timedelta


import io


from CanchaApp.db import errors as sqlite3


from urllib.parse import quote


from flask import Blueprint, flash, jsonify, redirect, render_template, request, send_file, session, url_for


from werkzeug.security import generate_password_hash


from CanchaApp.config import (
    DEPORTES_CATALOGO,
    DEPORTES_NOMBRES,
    DIAS_SEMANA,
    HORAS_DISPONIBLES,
    IMAGENES_PREDETERMINADAS,
    METODOS_PAGO,
    MODALIDADES_POR_DEPORTE,
    TIPOS_CANCHA,
    SUPERFICIE_POR_DEPORTE,
    ahora_colombia,
    hoy_colombia,
    imagen_por_defecto_deporte,
    modalidad_valida,
    normalizar_celular_colombiano,
    telefono_whatsapp_co,
)


from CanchaApp.db.agenda import (
    crear_reserva_fija,
    finalizar_reserva_fija,
    generar_reservas_fijas_pendientes,
    marcar_recordatorio_enviado,
    obtener_clientes_frecuentes,
    obtener_detalle_cliente,
    obtener_mapa_calor_horas_muertas,
    obtener_ocupacion_por_franja,
    obtener_historial_turnos,
    obtener_recordatorios_admin,
    obtener_reporte_ganancias,
    obtener_reservas_fijas_admin,
    sugerir_clientes_admin,
)


from CanchaApp.db.canchas import (
    actualizar_cancha,
    alternar_bloqueo_turno,
    alternar_cancha_activa,
    cancelar_reserva,
    crear_cancha,
    crear_tarifa_cancha,
    eliminar_cancha,
    eliminar_tarifa_cancha,
    marcar_no_asistio,
    obtener_agenda_dia,
    obtener_cancha_por_id,
    obtener_canchas_por_administrador,
    obtener_deportes_de_cancha,
    obtener_parrilla_horaria,
    obtener_tarifas_cancha,
    perdonar_red_flag,
    registrar_pago_reserva,
)


from CanchaApp.db.negocios import (
    COLOR_MARCA_DEFECTO,
    actualizar_negocio,
    color_marca_valido,
    crear_negocio,
    eliminar_negocio,
    obtener_canchas_de_negocio,
    obtener_metricas_negocio_hoy,
    obtener_negocio_por_id,
    obtener_negocios_por_administrador,
)


from CanchaApp.db.partidos import crear_notificacion


from CanchaApp.db.reservas import (
    formatear_resumen_calificacion,
    obtener_resumen_calificaciones_cancha,
    obtener_resumen_calificaciones_negocio,
)


from CanchaApp.db.connection import obtener_conexion


from CanchaApp.db.usuarios import (
    alternar_activo_empleado,
    crear_empleado,
    listar_empleados,
    obtener_dueno_y_negocio_empleado,
)


from CanchaApp.maps_util import extraer_coordenadas_google_maps


from CanchaApp.media import formatear_precio, guardar_imagen_subida


from CanchaApp.db.canchas import agregar_foto_cancha, eliminar_foto_cancha, obtener_fotos_cancha


from CanchaApp.security import requiere_dueno, requiere_rol


admin_bp = Blueprint("admin", __name__)


NOMBRES_DIA = {idx: nombre for idx, nombre, _ in DIAS_SEMANA}


ABREV_DIA = {idx: abrev for idx, _, abrev in DIAS_SEMANA}


def _contexto_operador():
    """Resuelve (dueno_id, negocio_id, es_empleado) según la sesión actual.

    El dueño ve todos sus negocios (negocio_id=None). El empleado queda acotado al
    negocio al que está vinculado y nunca hereda permisos de gestión del negocio.
    """
    if session.get("tipo_usuario") == "empleado":
        dueno_id = session.get("dueno_id")
        negocio_id = session.get("negocio_id")
        if not dueno_id or not negocio_id:
            dueno_id, negocio_id = obtener_dueno_y_negocio_empleado(session["usuario_id"])
            session["dueno_id"] = dueno_id
            session["negocio_id"] = negocio_id
        return dueno_id, negocio_id, True
    return session["usuario_id"], None, False


def _cancha_del_operador(cancha_id, dueno_id, negocio_empleado_id=None):
    """Devuelve la cancha si pertenece al dueño (y al negocio del empleado), o None."""
    cancha = obtener_cancha_por_id(cancha_id)
    if not cancha or cancha["administrador_id"] != dueno_id:
        return None
    if negocio_empleado_id and cancha["negocio_id"] != negocio_empleado_id:
        return None
    return cancha


def _canchas_del_operador(dueno_id, negocio_empleado_id=None):
    """Canchas visibles para el operador; el empleado solo ve las de su negocio."""
    canchas = obtener_canchas_por_administrador(dueno_id)
    if negocio_empleado_id:
        return [c for c in canchas if c["negocio_id"] == negocio_empleado_id]
    return canchas


def _canchas_activas(dueno_id, negocio_empleado_id=None):
    """Solo canchas activas, para las pestañas de la agenda por cancha individual."""
    return [
        c for c in _canchas_del_operador(dueno_id, negocio_empleado_id)
        if (c["activa"] if c["activa"] is not None else 1)
    ]


def _crear_reservas_agenda(
    dueno_id, cancha, fecha_iso, hora_inicio, duracion, nombre_cliente, telefono,
    cliente_id, estado_pago, monto_abonado, metodo_pago, registrado_por,
):
    from CanchaApp.services.reservas import crear_reservas_agenda
    return crear_reservas_agenda(
        dueno_id, cancha, fecha_iso, hora_inicio, duracion, nombre_cliente, telefono,
        cliente_id, estado_pago, monto_abonado, metodo_pago, registrado_por,
    )


def _etiqueta_dias(dias_csv):
    """Convierte '0,1,2,3,4' en 'Lun a Vie' o 'Sáb, Dom'."""
    nums = sorted({int(x) for x in (dias_csv or "").split(",") if x.isdigit()})
    if nums == [0, 1, 2, 3, 4]:
        return "Lun a Vie"
    if nums == [5, 6]:
        return "Sáb y Dom"
    if nums == [0, 1, 2, 3, 4, 5, 6]:
        return "Todos los días"
    return ", ".join(ABREV_DIA.get(n, str(n)) for n in nums)


def _campo(obj, clave, default=""):
    """Lee una clave de sqlite3.Row o dict sin lanzar KeyError."""
    try:
        if obj is None:
            return default
        if hasattr(obj, "keys") and clave in obj.keys():
            val = obj[clave]
            return default if val is None else val
        if isinstance(obj, dict) and clave in obj:
            val = obj[clave]
            return default if val is None else val
    except (KeyError, IndexError):
        pass
    return default


def _hm_a_min(hora):
    try:
        h, m = str(hora).strip().split(":")
        return int(h) * 60 + int(m)
    except (ValueError, AttributeError):
        return None


def _texto_rango_negocio(apertura, cierre):
    """Devuelve ' (08:00 a 22:00)' para mensajes de validación, o '' si no hay rango."""
    if apertura and cierre:
        return f" ({apertura} a {cierre})"
    return ""


def _validar_horario_negocio(apertura, cierre):
    """Valida el horario maestro del negocio. Devuelve un mensaje de error o None."""
    if not apertura and not cierre:
        return None
    if not apertura or not cierre:
        return "Completa la hora de apertura y la hora de cierre del negocio."
    ap = _hm_a_min(apertura)
    ci = _hm_a_min(cierre)
    if ap is None or ci is None:
        return "El horario del negocio no es válido."
    if ci <= ap:
        return "La hora de cierre del negocio debe ser mayor que la hora de apertura."
    return None


def _validar_franjas(apertura, cierre, f1i, f1f, f2i, f2f, precio2_texto):
    """Valida que las franjas de la cancha estén dentro de [hora_apertura, hora_cierre] del negocio y bien ordenadas."""
    error_horario = _validar_horario_negocio(apertura, cierre)
    if error_horario:
        return error_horario

    ap = _hm_a_min(apertura)
    ci = _hm_a_min(cierre)
    rango = _texto_rango_negocio(apertura, cierre)

    def dentro(h):
        m = _hm_a_min(h)
        if m is None:
            return False
        if ap is not None and ci is not None:
            return ap <= m <= ci
        return True

    def validar_par(inicio, fin, etiqueta):
        if not (inicio and fin):
            return f"Completa inicio y fin de {etiqueta}."
        mi = _hm_a_min(inicio)
        mf = _hm_a_min(fin)
        if mi is None or mf is None:
            return f"El horario de {etiqueta} no es válido."
        if mf <= mi:
            return "La hora de cierre de la cancha debe ser mayor que la hora de apertura."
        if not dentro(inicio) or not dentro(fin):
            return f"El horario de la cancha debe estar dentro del horario del negocio{rango}."
        return None

    # Franja 1 (opcional; si se define, ambos extremos y orden)
    if f1i or f1f:
        error = validar_par(f1i, f1f, "la franja 1")
        if error:
            return error

    # Franja 2 (opcional; si se activa, ambos extremos + precio 2 + orden + dentro del horario)
    f2_activa = f2i or f2f or precio2_texto
    if f2_activa:
        error = validar_par(f2i, f2f, "la franja 2")
        if error:
            return error
        if precio2_texto and not precio2_texto.isdigit():
            return "La tarifa de franja 2 debe ser un número."
        if not precio2_texto or int(precio2_texto) <= 0:
            return "Indica la tarifa de la franja 2."

    return None


def _leer_formulario_cancha(imagen_por_defecto, negocio):
    """Extrae y valida los campos de una cancha; dirección y celular los hereda de su negocio."""
    nombre = request.form.get("nombre", "").strip()[:60]
    direccion = negocio["direccion"]
    telefono = negocio["telefono"] or ""
    precio_texto = request.form.get("precio", "").strip()
    deporte = request.form.get("deporte", "Fútbol").strip()
    tipo_futbol = request.form.get("tipo_futbol", "").strip()
    tipo_cancha = request.form.get("tipo_cancha", "Sintética").strip()
    descripcion = request.form.get("descripcion", "").strip()[:500]
    caracteristicas = request.form.get("caracteristicas", "").strip()[:240]
    deportes_extra = [d for d in request.form.getlist("deportes_extra") if d in DEPORTES_NOMBRES]
    img_pred = request.form.get("imagen_predeterminada", "auto").strip()

    if not nombre or not precio_texto or deporte not in DEPORTES_NOMBRES:
        return None, "Completa el nombre de la cancha, el precio y el deporte."

    if not modalidad_valida(deporte, tipo_futbol):
        return None, f"La modalidad no corresponde a {deporte}."

    if tipo_cancha not in TIPOS_CANCHA:
        tipo_cancha = "Sintética"

    if not precio_texto.isdigit() or int(precio_texto) <= 0:
        return None, "El precio por hora debe ser un número mayor que cero."

    ruta_imagen = imagen_por_defecto
    if img_pred == "auto":
        ruta_imagen = imagen_por_defecto_deporte(deporte)
    elif img_pred in IMAGENES_PREDETERMINADAS:
        ruta_imagen = img_pred

    nueva_foto, error_foto = guardar_imagen_subida(request.files.get("foto"), "cancha", session["usuario_id"])
    if error_foto:
        return None, error_foto
    if nueva_foto:
        ruta_imagen = nueva_foto

    # ---- Doble tarifa horaria + validación estricta dentro del horario maestro del negocio ----
    franja1_inicio = request.form.get("franja1_inicio", "").strip()
    franja1_fin = request.form.get("franja1_fin", "").strip()
    franja2_inicio = request.form.get("franja2_inicio", "").strip()
    franja2_fin = request.form.get("franja2_fin", "").strip()
    precio2_texto = request.form.get("precio_hora_2", "").strip()

    ap = _campo(negocio, "hora_apertura")
    ci = _campo(negocio, "hora_cierre")

    error_franja = _validar_franjas(
        ap, ci, franja1_inicio, franja1_fin, franja2_inicio, franja2_fin, precio2_texto
    )
    if error_franja:
        return None, error_franja

    precio_hora_2 = int(precio2_texto) if precio2_texto.isdigit() else 0

    # Galería: una o varias fotos (name="fotos", multiple). La foto principal sigue siendo `imagen`.
    fotos_extra = []
    try:
        for _f in request.files.getlist("fotos"):
            if _f and _f.filename:
                _ruta, _err = guardar_imagen_subida(_f, "cancha", session["usuario_id"])
                if not _err and _ruta:
                    fotos_extra.append(_ruta)
    except Exception:
        pass

    return {
        "nombre": nombre,
        "direccion": direccion,
        "telefono": telefono,
        "precio": int(precio_texto),
        "deporte": deporte,
        "tipo_futbol": tipo_futbol,
        "deportes_extra": deportes_extra,
        "tipo_cancha": tipo_cancha,
        "descripcion": descripcion,
        "caracteristicas": caracteristicas,
        "imagen": ruta_imagen,
        "franja1_inicio": franja1_inicio,
        "franja1_fin": franja1_fin,
        "franja2_inicio": franja2_inicio,
        "franja2_fin": franja2_fin,
        "precio_hora_2": precio_hora_2,
        "fotos_extra": fotos_extra,
    }, None


def _leer_formulario_negocio(logo_actual=""):
    """Extrae y valida los datos de marca de un negocio (nombre, slogan, logo, color, contacto)."""
    nombre = request.form.get("nombre", "").strip()[:60]
    slogan = request.form.get("slogan", "").strip()[:80]
    descripcion = request.form.get("descripcion", "").strip()[:500]
    direccion = request.form.get("direccion", "").strip()[:120]
    telefono_raw = request.form.get("telefono", "").strip()
    color = request.form.get("color", COLOR_MARCA_DEFECTO).strip()

    if len(nombre) < 2 or not direccion:
        return None, "Escribe el nombre y la dirección de tu negocio."

    telefono = ""
    if telefono_raw:
        telefono = normalizar_celular_colombiano(telefono_raw)
        if not telefono:
            return None, "El celular del negocio debe ser colombiano válido (10 dígitos, empieza por 3)."

    if not color_marca_valido(color):
        color = COLOR_MARCA_DEFECTO

    logo = "" if request.form.get("quitar_logo") == "1" else logo_actual
    nuevo_logo, error_logo = guardar_imagen_subida(request.files.get("logo"), "logo", session["usuario_id"])
    if error_logo:
        return None, error_logo
    if nuevo_logo:
        logo = nuevo_logo

    return {
        "nombre": nombre,
        "slogan": slogan,
        "descripcion": descripcion,
        "direccion": direccion,
        "telefono": telefono,
        "color": color,
        "logo": logo,
    }, None


def _construir_canchas_detalle(admin_id, mis_canchas, solo_negocio_id=None):
    """Arma la lista de canchas con tarifas, fijas y deportes ofrecidos (opcionalmente filtrada por negocio)."""
    canchas_detalle = []
    for c in mis_canchas:
        if solo_negocio_id is not None and c["negocio_id"] != solo_negocio_id:
            continue
        dep_p = c["deporte"] if c["deporte"] else "Fútbol"
        tarifas = [
            {
                "id": t["id"],
                "dias_texto": _etiqueta_dias(t["dias_semana"]),
                "hora_inicio": t["hora_inicio"],
                "hora_fin": t["hora_fin"],
                "precio": t["precio"],
            }
            for t in obtener_tarifas_cancha(c["id"])
        ]
        fijas = [
            {
                "id": rf["id"],
                "dia_nombre": NOMBRES_DIA.get(rf["dia_semana"], ""),
                "hora": rf["hora"],
                "nombre_cliente": rf["nombre_cliente"],
                "telefono_cliente": rf["telefono_cliente"],
            }
            for rf in obtener_reservas_fijas_admin(admin_id, c["id"])
        ]
        calificacion = formatear_resumen_calificacion(obtener_resumen_calificaciones_cancha(c["id"]))
        canchas_detalle.append({
            "cancha": c,
            "deportes_ofrecidos": obtener_deportes_de_cancha(c["id"], dep_p),
            "tarifas": tarifas,
            "fijas": fijas,
            "fotos": obtener_fotos_cancha(c["id"]),
            "calificacion": calificacion,
        })
    return canchas_detalle


def _contexto_panel_negocio(negocio, admin_id, abrir_nueva_cancha=False, abrir_editar_negocio=False, **extra):
    """Contexto compartido del panel de negocio (también para re-renderizar errores sin perder datos)."""
    negocio_id = negocio["id"]

    # Proceso idempotente: asegura turnos generados de reservas fijas para próximas 8 semanas
    generar_reservas_fijas_pendientes(administrador_id=admin_id)

    canchas_negocio = obtener_canchas_de_negocio(negocio_id)
    canchas_detalle = _construir_canchas_detalle(admin_id, canchas_negocio, solo_negocio_id=negocio_id)
    deportes = sorted({d for i in canchas_detalle for d in i["deportes_ofrecidos"]})

    # Métricas operativas de hoy (solo visibles para el dueño)
    metricas_hoy = obtener_metricas_negocio_hoy(negocio_id, hoy_colombia().isoformat())

    contexto = {
        "negocio": negocio,
        "negocios": [negocio],
        "canchas_detalle": canchas_detalle,
        "total_canchas": len(canchas_detalle),
        "deportes": deportes,
        "metricas_hoy": metricas_hoy,
        "calificacion_negocio": formatear_resumen_calificacion(
            obtener_resumen_calificaciones_negocio(negocio_id)
        ),
        "whatsapp": telefono_whatsapp_co(negocio["telefono"]),
        "abrir_nueva_cancha": abrir_nueva_cancha,
        "abrir_editar_negocio": abrir_editar_negocio,
        "dias_semana": DIAS_SEMANA,
        "horas_disponibles": HORAS_DISPONIBLES,
        "deportes_catalogo": DEPORTES_CATALOGO,
        "modalidades_por_deporte": MODALIDADES_POR_DEPORTE,
        "tipos_cancha": TIPOS_CANCHA,
        "tipos_futbol": MODALIDADES_POR_DEPORTE["Fútbol"],
        "superficie_por_deporte": SUPERFICIE_POR_DEPORTE,
    }
    contexto.update(extra)
    return contexto


def _campo_error_negocio(mensaje):
    """Asocia el mensaje de validación con el campo que el usuario debe corregir."""
    texto = (mensaje or "").lower()
    if "celular" in texto or "telefono" in texto or "teléfono" in texto:
        return "telefono"
    if "hora" in texto or "horario" in texto:
        return "hora_apertura"
    if "portada" in texto or "banner" in texto:
        return "portada"
    if "logo" in texto or "imagen" in texto:
        return "logo"
    return "nombre"


def _negocio_propio_o_redirect(negocio_id, admin_id, destino_tab="canchas"):
    negocio = obtener_negocio_por_id(negocio_id)
    if not negocio or negocio["administrador_id"] != admin_id:
        flash("No puedes gestionar un negocio que no te pertenece.", "error")
        return None, redirect(url_for("admin.panel_administrador", tab=destino_tab))
    return negocio, None


def _lat_extraida_o_manual(maps_url, campo):
    lat, _lng = extraer_coordenadas_google_maps(maps_url)
    if lat is not None:
        return lat
    return _float_or_none(request.form.get(campo, ""))


def _lng_extraida_o_manual(maps_url, campo):
    _lat, lng = extraer_coordenadas_google_maps(maps_url)
    if lng is not None:
        return lng
    return _float_or_none(request.form.get(campo, ""))


def _guardar_fotos_extra(cancha_id, datos):
    if not cancha_id:
        return
    for ruta in (datos.get("fotos_extra") or []):
        try:
            agregar_foto_cancha(cancha_id, ruta)
        except Exception:
            pass


def _float_or_none(valor):
    try:
        v = (valor or "").strip()
        return float(v) if v else None
    except (ValueError, AttributeError):
        return None


def _leer_filtros_reporte(admin_id):
    mis_canchas = obtener_canchas_por_administrador(admin_id)
    cancha_id_raw = request.args.get("cancha_id", "").strip()
    cancha_id = None
    nombre_cancha = "Todas mis canchas"
    if cancha_id_raw.isdigit():
        match = next((c for c in mis_canchas if c["id"] == int(cancha_id_raw)), None)
        if match:
            cancha_id = match["id"]
            nombre_cancha = match["nombre"]
    elif len(mis_canchas) == 1:
        cancha_id = mis_canchas[0]["id"]
        nombre_cancha = mis_canchas[0]["nombre"]

    modo = request.args.get("modo", "mes").strip()
    if modo not in ("dia", "mes"):
        modo = "mes"
    hoy = hoy_colombia()
    periodo_def = hoy.isoformat() if modo == "dia" else hoy.strftime("%Y-%m")
    periodo = request.args.get("periodo", "").strip() or periodo_def
    if modo == "dia" and len(periodo) != 10:
        periodo = hoy.isoformat()
    if modo == "mes" and len(periodo) != 7:
        periodo = hoy.strftime("%Y-%m")

    return mis_canchas, cancha_id, nombre_cancha, modo, periodo


def _horas_operativas_negocio(apertura, cierre):
    """Franjas de HORAS_DISPONIBLES dentro del horario del negocio (sin rango -> todas)."""
    if not apertura or not cierre:
        return list(HORAS_DISPONIBLES)
    return [h for h in HORAS_DISPONIBLES if apertura <= h <= cierre]


def _construir_analisis_canchas(admin_id, canchas, modo, periodo, cancha_sel_id):
    """Rendimiento y horas muertas por cancha individual (Fase 6.3).

    Devuelve una tarjeta por cancha con el resumen monetario del periodo y la
    actividad horaria de la cancha seleccionada. Soporta negocios sin reservas:
    en ese caso todo el horario operativo aparece como horas muertas y los
    totales quedan en cero.
    """
    canchas = list(canchas)
    if not canchas:
        return {"tarjetas": [], "seleccionada": None, "seleccionada_id": None, "dias_periodo": 0}

    ids = [c["id"] for c in canchas]
    marcas = ",".join("?" for _ in ids)
    conexion = obtener_conexion()
    horarios = {
        fila["cancha_id"]: (fila["hora_apertura"] or "", fila["hora_cierre"] or "")
        for fila in conexion.execute(
            f"""
            SELECT canchas.id AS cancha_id, negocios.hora_apertura, negocios.hora_cierre
            FROM canchas
            LEFT JOIN negocios ON canchas.negocio_id = negocios.id
            WHERE canchas.id IN ({marcas})
            """,
            ids,
        ).fetchall()
    }

    # Capacidad del periodo: un día en modo día, todos los días del mes en modo mes.
    if modo == "dia":
        dias_periodo = 1
    else:
        anio, mes = int(periodo[:4]), int(periodo[5:7])
        siguiente = date(anio + 1, 1, 1) if mes == 12 else date(anio, mes + 1, 1)
        dias_periodo = (siguiente - date(anio, mes, 1)).days

    # Conteo de reservas por hora y cancha para el periodo (solo estados activos).
    conteos = {}
    if modo == "mes":
        for fila in conexion.execute(
            f"""
            SELECT reservas.cancha_id AS cancha_id, reservas.hora AS hora, COUNT(*) AS total
            FROM reservas
            JOIN canchas ON reservas.cancha_id = canchas.id
            WHERE canchas.administrador_id = ?
              AND substr(reservas.fecha, 1, 7) = ?
              AND reservas.estado IN ('confirmada', 'pendiente')
              AND reservas.cancha_id IN ({marcas})
            GROUP BY reservas.cancha_id, reservas.hora
            """,
            [admin_id, periodo] + ids,
        ).fetchall():
            conteos.setdefault(fila["cancha_id"], {})[fila["hora"]] = int(fila["total"] or 0)
    conexion.close()

    tarjetas = []
    seleccionada = None
    for cancha in canchas:
        reporte = obtener_reporte_ganancias(admin_id, cancha["id"], modo, periodo)
        apertura, cierre = horarios.get(cancha["id"], ("", ""))

        if modo == "dia":
            # En el día se usa la agenda real para distinguir vendida / bloqueada / libre.
            actividad = []
            vendidas = 0
            for franja in obtener_agenda_dia(cancha["id"], periodo):
                if franja["estado"] == "reservado":
                    estado = "vendida"
                    vendidas += 1
                elif franja["estado"] == "bloqueado":
                    estado = "bloqueada"
                else:
                    estado = "muerta"
                actividad.append({
                    "hora": franja["hora"],
                    "vendidas": 1 if estado == "vendida" else 0,
                    "pct": 100 if estado == "vendida" else 0,
                    "estado": estado,
                })
            capacidad = len(actividad)
            ocupacion = round((vendidas * 100) / capacidad) if capacidad else 0
            horas_muertas = [a for a in actividad if a["estado"] == "muerta"]
            horas_operativas = capacidad
        else:
            horas = _horas_operativas_negocio(apertura, cierre)
            conteo_cancha = conteos.get(cancha["id"], {})
            actividad = []
            vendidas = 0
            for hora in horas:
                cantidad = int(conteo_cancha.get(hora, 0))
                vendidas += cantidad
                actividad.append({
                    "hora": hora,
                    "vendidas": cantidad,
                    "pct": min(100, round((cantidad * 100) / dias_periodo)) if dias_periodo else 0,
                    "estado": "vendida" if cantidad else "muerta",
                })
            capacidad = len(horas) * dias_periodo
            ocupacion = min(100, round((vendidas * 100) / capacidad)) if capacidad else 0
            horas_muertas = [a for a in actividad if a["estado"] == "muerta"]
            horas_operativas = len(horas)

        item = {
            "cancha": cancha,
            "reporte": reporte,
            "actividad": actividad,
            "horas_muertas": horas_muertas,
            "ocupacion": ocupacion,
            "horas_operativas": horas_operativas,
            "dias_periodo": dias_periodo,
        }
        tarjetas.append(item)
        if cancha["id"] == cancha_sel_id:
            seleccionada = item

    if seleccionada is None:
        seleccionada = tarjetas[0]
        cancha_sel_id = seleccionada["cancha"]["id"]

    return {
        "tarjetas": tarjetas,
        "seleccionada": seleccionada,
        "seleccionada_id": cancha_sel_id,
        "dias_periodo": dias_periodo,
    }


__all__ = ['ABREV_DIA', 'DEPORTES_CATALOGO', 'DIAS_SEMANA', 'HORAS_DISPONIBLES', 'METODOS_PAGO', 'MODALIDADES_POR_DEPORTE', 'NOMBRES_DIA', 'TIPOS_CANCHA', '_campo_error_negocio', '_cancha_del_operador', '_canchas_activas', '_canchas_del_operador', '_construir_analisis_canchas', '_construir_canchas_detalle', '_contexto_operador', '_contexto_panel_negocio', '_crear_reservas_agenda', '_guardar_fotos_extra', '_lat_extraida_o_manual', '_leer_filtros_reporte', '_leer_formulario_cancha', '_leer_formulario_negocio', '_lng_extraida_o_manual', '_negocio_propio_o_redirect', '_validar_horario_negocio', 'actualizar_cancha', 'actualizar_negocio', 'admin_bp', 'ahora_colombia', 'alternar_activo_empleado', 'alternar_bloqueo_turno', 'alternar_cancha_activa', 'cancelar_reserva', 'crear_cancha', 'crear_empleado', 'crear_negocio', 'crear_notificacion', 'crear_reserva_fija', 'crear_tarifa_cancha', 'date', 'eliminar_cancha', 'eliminar_foto_cancha', 'eliminar_negocio', 'eliminar_tarifa_cancha', 'extraer_coordenadas_google_maps', 'finalizar_reserva_fija', 'flash', 'formatear_precio', 'generar_reservas_fijas_pendientes', 'generate_password_hash', 'guardar_imagen_subida', 'hoy_colombia', 'io', 'jsonify', 'listar_empleados', 'marcar_no_asistio', 'marcar_recordatorio_enviado', 'normalizar_celular_colombiano', 'obtener_agenda_dia', 'obtener_cancha_por_id', 'obtener_clientes_frecuentes', 'obtener_conexion', 'obtener_detalle_cliente', 'obtener_historial_turnos', 'obtener_mapa_calor_horas_muertas', 'obtener_negocio_por_id', 'obtener_negocios_por_administrador', 'obtener_ocupacion_por_franja', 'obtener_parrilla_horaria', 'obtener_recordatorios_admin', 'obtener_reporte_ganancias', 'perdonar_red_flag', 'quote', 'redirect', 'registrar_pago_reserva', 'render_template', 'request', 'requiere_dueno', 'requiere_rol', 'send_file', 'session', 'sqlite3', 'sugerir_clientes_admin', 'telefono_whatsapp_co', 'timedelta', 'url_for']
