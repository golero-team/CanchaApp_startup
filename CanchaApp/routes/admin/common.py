"""Blueprint de Administración: Agenda, Pagos, Tarifas, Clientes, Fijas, Reportes (Excel/PDF) y Recordatorios."""


from datetime import date

from flask import Blueprint, flash, redirect, request, session, url_for

from CanchaApp.config import (
    DEPORTES_CATALOGO,
    DEPORTES_NOMBRES,
    DIAS_SEMANA,
    HORAS_POR_DEFECTO,
    IMAGENES_PREDETERMINADAS,
    MODALIDADES_POR_DEPORTE,
    SUPERFICIE_POR_DEPORTE,
    TIPOS_CANCHA,
    hoy_colombia,
    imagen_por_defecto_deporte,
    modalidad_valida,
    normalizar_celular_colombiano,
    telefono_whatsapp_co,
)
from CanchaApp.db.agenda import (
    generar_reservas_fijas_pendientes,
    obtener_reporte_ganancias,
    obtener_reservas_fijas_admin,
)
from CanchaApp.db.canchas import (
    agregar_foto_cancha,
    negocio_horario,
    obtener_agenda_dia,
    obtener_cancha_por_id,
    obtener_canchas_por_administrador,
    obtener_deportes_de_cancha,
    obtener_fotos_cancha,
    obtener_tarifas_cancha,
)
from CanchaApp.db.connection import obtener_conexion
from CanchaApp.db.negocios import (
    COLOR_MARCA_DEFECTO,
    color_marca_valido,
    obtener_canchas_de_negocio,
    obtener_metricas_negocio_hoy,
    obtener_negocio_por_id,
)
from CanchaApp.db.reservas import (
    formatear_resumen_calificacion,
    obtener_resumen_calificaciones_cancha,
    obtener_resumen_calificaciones_negocio,
)
from CanchaApp.db.usuarios import (
    obtener_dueno_y_negocio_empleado,
)
from CanchaApp.horas import cruza_medianoche, formato_12h, horas_del_horario, minutos_operativos
from CanchaApp.maps_util import es_enlace_google_maps, extraer_coordenadas_google_maps
from CanchaApp.media import guardar_imagen_subida

admin_bp = Blueprint("admin", __name__)


NOMBRES_DIA = {idx: nombre for idx, nombre, _ in DIAS_SEMANA}


ABREV_DIA = {idx: abrev for idx, _, abrev in DIAS_SEMANA}


def _error_turno_futuro(fecha_iso, hora_hm, gracia_min=0, cancha_id=None):
    """Valida en el servidor que el turno tenga fecha real y no haya empezado. None si está bien.

    Con gracia_min > 0 se acepta un turno que empezó hace menos de esos minutos
    (el operador agenda a un cliente que llegó sin reserva).
    """
    from datetime import timedelta

    from CanchaApp.config import ahora_colombia, fecha_hora_colombia

    try:
        apertura, cierre = negocio_horario(cancha_id=cancha_id) if cancha_id else ("", "")
        # La madrugada de un negocio que cierra tarde es del día calendario siguiente.
        inicio = fecha_hora_colombia(fecha_iso, hora_hm, apertura, cierre)
    except (TypeError, ValueError):
        return "La fecha del turno no es válida."
    ahora = ahora_colombia()
    # Sin gracia el turno debe ser futuro; con gracia vale hasta inicio + gracia (inclusive).
    vencido = (inicio + timedelta(minutes=gracia_min) < ahora) if gracia_min else (inicio <= ahora)
    if vencido:
        if gracia_min:
            return (f"Ese turno empezó hace más de {gracia_min} minutos. "
                    "Elige la hora siguiente o una fecha futura.")
        return "Ese turno ya pasó o ya empezó. Elige una fecha y hora futuras."
    return None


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
    if ci == ap:
        return "La hora de cierre del negocio debe ser distinta de la hora de apertura."
    # Si el cierre es menor que la apertura, el negocio cierra de madrugada (p. ej. 16:00 a 03:00).
    return None


def _validar_franjas(apertura, cierre, f1i, f1f, f2i, f2f, precio2_texto):
    """Valida que las franjas de la cancha estén dentro de [hora_apertura, hora_cierre] del negocio y bien ordenadas."""
    error_horario = _validar_horario_negocio(apertura, cierre)
    if error_horario:
        return error_horario

    rango = _texto_rango_negocio(apertura, cierre)
    tiene_horario = bool(apertura and cierre)
    ap_op = minutos_operativos(apertura, apertura, cierre) if tiene_horario else None
    ci_op = (minutos_operativos(cierre, apertura, cierre) if tiene_horario else None)
    if tiene_horario and cruza_medianoche(apertura, cierre):
        ci_op = _hm_a_min(cierre) + 24 * 60

    def operativo(h):
        # Minutos dentro del día operativo: con horario 16:00 a 03:00, las 01:00 valen 25:00.
        return minutos_operativos(h, apertura, cierre) if tiene_horario else _hm_a_min(h)

    def validar_par(inicio, fin, etiqueta):
        if not (inicio and fin):
            return f"Completa inicio y fin de {etiqueta}."
        if _hm_a_min(inicio) is None or _hm_a_min(fin) is None:
            return f"El horario de {etiqueta} no es válido."
        mi = operativo(inicio)
        mf = operativo(fin)
        if tiene_horario and cruza_medianoche(apertura, cierre) and _hm_a_min(fin) == _hm_a_min(apertura):
            mf += 24 * 60  # la franja termina justo a la hora de apertura del día siguiente
        if not tiene_horario and mf < mi:
            mf += 24 * 60  # sin horario del negocio, una franja de 6 PM a 2 AM cruza medianoche
        if tiene_horario and not (ap_op <= mi < ci_op):
            return f"El horario de la cancha debe estar dentro del horario del negocio{rango}."
        if mf <= mi:
            if tiene_horario and not cruza_medianoche(apertura, cierre) and _hm_a_min(fin) < _hm_a_min(inicio):
                return (f"La cancha no puede cerrar de madrugada porque el negocio cierra a las "
                        f"{formato_12h(cierre)}. Primero cambia la hora de cierre del negocio "
                        "(Editar negocio) a la hora en que cierran, por ejemplo 3:00 AM.")
            return "La hora de cierre de la cancha debe ser mayor que la hora de apertura."
        if tiene_horario and mf > ci_op:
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

    ubicacion, error_maps = _leer_ubicacion_google_maps()
    if error_maps:
        return None, error_maps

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
        **ubicacion,
    }, None


MENSAJE_MAPS_FALTA = (
    "Pega el enlace de Google Maps de tu negocio. En Google Maps busca tu negocio, "
    "toca Compartir y copia el enlace."
)
MENSAJE_MAPS_INVALIDO = (
    "Ese enlace no es de Google Maps. Abre tu negocio en Google Maps, toca Compartir "
    "y pega el enlace (por ejemplo https://maps.app.goo.gl/...)."
)
MENSAJE_MAPS_SIN_UBICACION = (
    "No pudimos leer la ubicación de ese enlace de Google Maps. Abre tu negocio en "
    "Google Maps, toca Compartir, copia el enlace y pégalo de nuevo."
)


def _leer_ubicacion_google_maps():
    """Valida el enlace de Google Maps (obligatorio) y saca de él latitud y longitud.

    Los enlaces cortos (maps.app.goo.gl) se resuelven en el servidor siguiendo la redirección."""
    maps_url = request.form.get("maps_url", "").strip()[:400]
    if not maps_url:
        return None, MENSAJE_MAPS_FALTA
    if not es_enlace_google_maps(maps_url):
        return None, MENSAJE_MAPS_INVALIDO
    latitud, longitud = extraer_coordenadas_google_maps(maps_url)
    if latitud is None or longitud is None:
        return None, MENSAJE_MAPS_SIN_UBICACION
    return {"maps_url": maps_url, "latitud": latitud, "longitud": longitud}, None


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
        "horas_disponibles": horas_del_horario(
            _campo(negocio, "hora_apertura"), _campo(negocio, "hora_cierre"), HORAS_POR_DEFECTO
        ),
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
    if "google maps" in texto:
        return "maps_url"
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


def _guardar_fotos_extra(cancha_id, datos):
    if not cancha_id:
        return
    for ruta in (datos.get("fotos_extra") or []):
        try:
            agregar_foto_cancha(cancha_id, ruta)
        except Exception:
            pass


def _leer_filtros_reporte(admin_id):
    """Filtros del reporte: negocio, cancha y período (día, mes, año o rango libre).

    Pantalla, Excel y PDF leen los mismos parámetros, así muestran las mismas cifras.
    """
    from CanchaApp.db.negocios import obtener_negocios_por_administrador
    from CanchaApp.db.reportes import rango_periodo

    mis_canchas = obtener_canchas_por_administrador(admin_id)
    negocios = obtener_negocios_por_administrador(admin_id)

    negocio_id = None
    negocio_raw = request.args.get("negocio_id", "").strip()
    if negocio_raw.isdigit() and any(n["id"] == int(negocio_raw) for n in negocios):
        negocio_id = int(negocio_raw)

    canchas_visibles = [c for c in mis_canchas if not negocio_id or c["negocio_id"] == negocio_id]
    cancha_id = None
    nombre_cancha = "Todas mis canchas"
    cancha_id_raw = request.args.get("cancha_id", "").strip()
    if cancha_id_raw.isdigit():
        match = next((c for c in canchas_visibles if c["id"] == int(cancha_id_raw)), None)
        if match:
            cancha_id = match["id"]
            nombre_cancha = match["nombre"]
    elif len(mis_canchas) == 1:
        cancha_id = mis_canchas[0]["id"]
        nombre_cancha = mis_canchas[0]["nombre"]

    rango = rango_periodo(
        request.args.get("modo", "mes").strip(),
        request.args.get("periodo", "").strip(),
        request.args.get("desde", "").strip(),
        request.args.get("hasta", "").strip(),
        hoy=hoy_colombia(),
    )

    nombre_negocio = next((n["nombre"] for n in negocios if n["id"] == negocio_id), "Todos mis negocios")
    alcance = nombre_negocio if not cancha_id else f"{nombre_negocio} · {nombre_cancha}"
    if len(negocios) <= 1 and cancha_id:
        alcance = nombre_cancha
    elif len(negocios) == 1 and not cancha_id:
        alcance = negocios[0]["nombre"]

    return {
        "mis_canchas": mis_canchas,
        "canchas_visibles": canchas_visibles,
        "negocios": negocios,
        "negocio_id": negocio_id,
        "cancha_id": cancha_id,
        "nombre_cancha": nombre_cancha,
        "rango": rango,
        "alcance": alcance,
    }


def _horas_operativas_negocio(apertura, cierre):
    """Turnos del horario del negocio en orden del día operativo (sin rango -> horario por defecto)."""
    return horas_del_horario(apertura, cierre, HORAS_POR_DEFECTO)


def _construir_analisis_canchas(admin_id, canchas, modo, periodo, cancha_sel_id,
                                desde=None, hasta=None, por_cancha=None):
    """Rendimiento y horas muertas por cancha individual (Fase 6.3).

    Devuelve una tarjeta por cancha con el resumen monetario del periodo y la
    actividad horaria de la cancha seleccionada. Soporta negocios sin reservas:
    en ese caso todo el horario operativo aparece como horas muertas y los
    totales quedan en cero. ``por_cancha`` (del reporte general) evita repetir
    el reporte completo por cada cancha.
    """
    canchas = list(canchas)
    if not canchas:
        return {"tarjetas": [], "seleccionada": None, "seleccionada_id": None, "dias_periodo": 0}

    if not desde or not hasta:
        from CanchaApp.db.reportes import rango_periodo

        r = rango_periodo(modo, periodo)
        desde, hasta = r["desde"], r["hasta"]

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

    # Capacidad del periodo: los días entre desde y hasta.
    dias_periodo = (date.fromisoformat(hasta) - date.fromisoformat(desde)).days + 1

    # Conteo de reservas por hora y cancha para el periodo (solo estados activos).
    conteos = {}
    if modo != "dia":
        for fila in conexion.execute(
            f"""
            SELECT reservas.cancha_id AS cancha_id, reservas.hora AS hora, COUNT(*) AS total
            FROM reservas
            JOIN canchas ON reservas.cancha_id = canchas.id
            WHERE canchas.administrador_id = ?
              AND reservas.fecha >= ? AND reservas.fecha <= ?
              AND reservas.estado IN ('confirmada', 'pendiente')
              AND COALESCE(reservas.es_bloqueo, 0) = 0
              AND reservas.cancha_id IN ({marcas})
            GROUP BY reservas.cancha_id, reservas.hora
            """,
            [admin_id, desde, hasta] + ids,
        ).fetchall():
            conteos.setdefault(fila["cancha_id"], {})[fila["hora"]] = int(fila["total"] or 0)
    conexion.close()

    vacio = {"total_alquileres": 0, "total_ingresos": 0, "total_cobrado": 0, "total_pendiente": 0}
    resumen = {c["cancha_id"]: c for c in (por_cancha or [])}

    tarjetas = []
    seleccionada = None
    for cancha in canchas:
        if por_cancha is not None:
            reporte = resumen.get(cancha["id"], vacio)
        else:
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


