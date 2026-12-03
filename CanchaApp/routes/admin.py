"""Blueprint de Administración: Agenda, Pagos, Tarifas, Clientes, Fijas, Reportes (Excel/PDF) y Recordatorios."""

from datetime import date, timedelta
import io
import sqlite3
from urllib.parse import quote

from flask import Blueprint, flash, jsonify, redirect, render_template, request, send_file, session, url_for
from werkzeug.security import generate_password_hash

from config import (
    DEPORTES_CATALOGO,
    DEPORTES_NOMBRES,
    DIAS_SEMANA,
    ESTADOS_PAGO,
    HORAS_DISPONIBLES,
    IMAGENES_PREDETERMINADAS,
    METODOS_PAGO,
    METODO_PAGO_HISTORICO,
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
from db.agenda import (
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
from db.canchas import (
    actualizar_cancha,
    actualizar_estado_pago,
    alternar_bloqueo_turno,
    alternar_cancha_activa,
    cancelar_reserva,
    crear_cancha,
    crear_reserva_atomica,
    crear_tarifa_cancha,
    eliminar_cancha,
    eliminar_tarifa_cancha,
    hora_dentro_horario_negocio,
    calcular_precio_turno,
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
from db.negocios import (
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
from db.partidos import crear_notificacion
from db.reservas import (
    formatear_resumen_calificacion,
    obtener_resumen_calificaciones_cancha,
    obtener_resumen_calificaciones_negocio,
)
from db.connection import obtener_conexion
from db.usuarios import (
    alternar_activo_empleado,
    crear_empleado,
    listar_empleados,
    obtener_dueno_y_negocio_empleado,
)
from maps_util import extraer_coordenadas_google_maps
from media import formatear_precio, guardar_imagen_subida
from db.canchas import agregar_foto_cancha, eliminar_foto_cancha, obtener_fotos_cancha
from security import requiere_dueno, requiere_rol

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
    """Crea 1 o 2 turnos consecutivos en una sola transacción BEGIN IMMEDIATE.

    Valida que TODAS las horas estén libres antes de insertar y suma las tarifas
    reales de cada hora (incluye franjas nocturnas/tarifas personalizadas).
    Devuelve (ok, mensaje, ids, total_cobrado).
    """
    duracion = 2 if str(duracion) == "2" else 1
    try:
        inicio = HORAS_DISPONIBLES.index(hora_inicio)
    except ValueError:
        return False, "La hora seleccionada no es válida.", [], 0
    horas = HORAS_DISPONIBLES[inicio:inicio + duracion]
    if len(horas) != duracion:
        return False, "La duración supera el horario disponible del día.", [], 0

    conexion = obtener_conexion()
    try:
        conexion.execute("BEGIN IMMEDIATE")
        cursor = conexion.cursor()
        precios = []
        for hora in horas:
            if not hora_dentro_horario_negocio(
                hora, cancha_id=cancha["id"], conexion_externa=conexion
            ):
                conexion.rollback()
                return False, f"La hora {hora} está fuera del horario del negocio.", [], 0
            bloqueo = cursor.execute(
                "SELECT id FROM horarios WHERE cancha_id=? AND fecha=? AND hora=? AND bloqueado=1",
                (cancha["id"], fecha_iso, hora),
            ).fetchone()
            if bloqueo:
                conexion.rollback()
                return False, f"La hora {hora} está bloqueada por la cancha.", [], 0
            ocupada = cursor.execute(
                "SELECT id FROM reservas WHERE cancha_id=? AND fecha=? AND hora=? "
                "AND estado IN ('confirmada','pendiente')",
                (cancha["id"], fecha_iso, hora),
            ).fetchone()
            if ocupada:
                conexion.rollback()
                mensaje = (
                    "La duración de 2 horas necesita ambas horas libres; "
                    f"el turno de {hora} ya está ocupado."
                    if duracion == 2 else "Ese turno ya fue reservado. Elige otra hora."
                )
                return False, mensaje, [], 0
            precios.append(
                int(calcular_precio_turno(cancha["id"], fecha_iso, hora, cancha["precio"], conexion) or 0)
            )

        total = sum(precios)
        try:
            abono = max(0, min(int(monto_abonado or 0), total))
        except (TypeError, ValueError):
            abono = 0
        if estado_pago == "pagado":
            abono = total
        restante = abono
        ids = []
        ahora = ahora_colombia().isoformat()

        for hora, precio in zip(horas, precios):
            pago_hora = min(restante, precio)
            restante -= pago_hora
            estado_hora = "pagado" if pago_hora >= precio and precio > 0 else ("abonado" if pago_hora > 0 else "pendiente")
            cursor.execute(
                """
                INSERT INTO reservas (
                    usuario_id, cancha_id, fecha, hora, estado,
                    nombre_reserva, deporte_reserva, modalidad_reserva,
                    origen, estado_pago, monto_abonado, precio_aplicado,
                    telefono_reserva, cliente_id, cliente_nombre, cliente_telefono, metodo_pago
                ) VALUES (?, ?, ?, ?, 'confirmada', ?, ?, ?, 'admin', ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    dueno_id, cancha["id"], fecha_iso, hora,
                    nombre_cliente,
                    cancha["deporte"] or "Fútbol",
                    cancha["tipo_futbol"] or "",
                    estado_hora, pago_hora, precio,
                    telefono or "", cliente_id, nombre_cliente, telefono or "",
                    metodo_pago if pago_hora > 0 else "",
                ),
            )
            reserva_id = cursor.lastrowid
            ids.append(reserva_id)
            if pago_hora > 0:
                cursor.execute(
                    """
                    INSERT INTO reserva_pagos
                        (reserva_id, monto, metodo_pago, concepto, fecha_registro, registrado_por)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        reserva_id, pago_hora, metodo_pago,
                        "Abono inicial" if abono < total else "Pago total",
                        ahora, registrado_por or dueno_id,
                    ),
                )
        conexion.commit()
        mensaje = (
            f"Turnos agendados para {nombre_cliente}: {horas[0]}–{horas[-1]} ({duracion} h)."
            if duracion == 2 else f"Turno agendado para {nombre_cliente} ({hora_inicio})."
        )
        return True, mensaje, ids, total
    except sqlite3.IntegrityError:
        conexion.rollback()
        return False, "Ese turno acaba de ser reservado por otra persona.", [], 0
    except sqlite3.OperationalError:
        conexion.rollback()
        return False, "El horario no está disponible en este momento. Intenta de nuevo.", [], 0
    finally:
        conexion.close()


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


# ---------------- FASE 1, 2, 3, 5: AGENDA Y GESTIÓN DE CANCHAS ----------------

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


@admin_bp.route("/administrador")
@requiere_rol("administrador", destino_error="inicio.inicio", mensaje="Acceso exclusivo para administradores.", permitir_empleado=True)
def panel_administrador():
    admin_id, negocio_empleado_id, es_empleado = _contexto_operador()
    if not admin_id:
        session.clear()
        flash("Tu cuenta de empleado no está vinculada a un negocio activo.", "error")
        return redirect(url_for("auth.login"))

    # Proceso idempotente: asegura turnos generados de reservas fijas para próximas 8 semanas
    if not es_empleado:
        generar_reservas_fijas_pendientes(administrador_id=admin_id)

    tab_activo = request.args.get("tab", "agenda").strip()
    if tab_activo not in ("agenda", "canchas", "equipo"):
        tab_activo = "agenda"
    # El empleado opera la agenda; no administra canchas, negocios ni equipo.
    if es_empleado:
        tab_activo = "agenda"

    vista = request.args.get("vista", "lista").strip()
    if vista not in ("lista", "parrilla"):
        vista = "lista"

    mis_canchas = _canchas_del_operador(admin_id, negocio_empleado_id)
    canchas_activas = _canchas_activas(admin_id, negocio_empleado_id)
    hoy = hoy_colombia()
    fecha_hoy = hoy.isoformat()
    hora_actual = ahora_colombia().strftime("%H:%M")

    # Selector previo: la agenda NO se abre sola. Solo se muestra al elegir una
    # cancha con ?cancha_id=<id>. En la parrilla (vista global) se conserva una
    # cancha de referencia para los formularios que dependen de ella.
    cancha_id_param = request.args.get("cancha_id", "").strip()
    cancha_activa = None
    if cancha_id_param.isdigit():
        cancha_activa = next((c for c in canchas_activas if c["id"] == int(cancha_id_param)), None)
    if not cancha_activa and vista == "parrilla" and canchas_activas:
        cancha_activa = canchas_activas[0]

    # Se permiten fechas pasadas: se muestran en modo solo lectura.
    fecha_param = request.args.get("fecha", "").strip()
    try:
        fecha_sel_dt = date.fromisoformat(fecha_param) if fecha_param else hoy
    except ValueError:
        fecha_sel_dt = hoy
    modo_lectura = fecha_sel_dt < hoy
    fecha_sel = fecha_sel_dt.isoformat()

    base_strip = fecha_sel_dt
    dias_strip = []
    for offset in range(0, 14):
        d = base_strip + timedelta(days=offset)
        dias_strip.append({
            "iso": d.isoformat(),
            "abrev": "Hoy" if d == hoy else ("Ayer" if d < hoy else ABREV_DIA[d.weekday()]),
            "dia": d.day,
            "es_hoy": d == hoy,
            "pasado": d < hoy,
        })

    franjas = obtener_agenda_dia(cancha_activa["id"], fecha_sel) if cancha_activa else []
    for franja in franjas:
        franja["es_ahora"] = (fecha_sel == fecha_hoy and franja["hora"][:2] == hora_actual[:2])
        franja["solo_lectura"] = modo_lectura
        # Bloque horario visible "08:00 - 09:00" en la vista lista.
        try:
            _h, _m = franja["hora"].split(":")
            franja["hora_fin"] = f"{(int(_h) + 1) % 24:02d}:{_m}"
        except (ValueError, AttributeError):
            franja["hora_fin"] = franja["hora"]

    # Tarjetas del selector previo: nombre, modalidad y turnos del día por cancha.
    canchas_selector = []
    if tab_activo == "agenda":
        for c in canchas_activas:
            agenda_c = obtener_agenda_dia(c["id"], fecha_sel)
            canchas_selector.append({
                "cancha": c,
                "libres": sum(1 for f in agenda_c if f["estado"] == "libre" and not f["pasado"]),
                "ocupadas": sum(1 for f in agenda_c if f["estado"] in ("reservado", "bloqueado")),
                "total": len(agenda_c),
            })
    clientes_sugeridos = (
        sugerir_clientes_admin(admin_id, negocio_id=negocio_empleado_id) if tab_activo == "agenda" else []
    )
    recordatorios_pend = 0
    if not es_empleado:
        recordatorios_pend = sum(1 for r in obtener_recordatorios_admin(admin_id) if not r["enviado"])

    # Parrilla horaria: columnas = canchas activas del operador, filas = horas de apertura.
    parrilla = {"canchas": [], "horas": [], "filas": [], "fecha": fecha_sel}
    if vista == "parrilla" and mis_canchas:
        cancha_grid = cancha_activa["id"] if (cancha_id_param.isdigit() and cancha_activa) else None
        parrilla = obtener_parrilla_horaria(
            admin_id, fecha_sel, negocio_id=negocio_empleado_id, cancha_id=cancha_grid
        )

    # Datos para la pestaña Canchas (tarifas + reservas fijas + deportes)
    canchas_detalle = _construir_canchas_detalle(admin_id, mis_canchas) if tab_activo == "canchas" else []

    # Equipo / Empleados (solo dueño)
    empleados = listar_empleados(admin_id) if tab_activo == "equipo" else []

    # Negocios (marca) con sus canchas agrupadas para la pestaña de gestión
    negocios = obtener_negocios_por_administrador(admin_id) if not es_empleado else []
    negocios_detalle = [
        {
            "negocio": n,
            "canchas": [i for i in canchas_detalle if i["cancha"]["negocio_id"] == n["id"]],
            # Deportes disponibles en el negocio (unión de los deportes de sus canchas)
            "deportes": sorted({d for i in canchas_detalle if i["cancha"]["negocio_id"] == n["id"] for d in i["deportes_ofrecidos"]}),
        }
        for n in negocios
    ]
    abrir_nueva_cancha = request.args.get("nueva_cancha", "").strip()
    if es_empleado or not (abrir_nueva_cancha.isdigit() and any(n["id"] == int(abrir_nueva_cancha) for n in negocios)):
        abrir_nueva_cancha = ""

    # Choques pendientes de confirmación si el admin intentó crear una reserva fija con fechas ocupadas
    choques_fija = session.pop("choques_fija_pendiente", None)
    bloqueo_masivo_resultado = session.pop("bloqueo_masivo_resultado", None)

    return render_template(
        "administrador.html",
        tab_activo=tab_activo,
        vista=vista,
        es_empleado=es_empleado,
        puede_gestionar=not es_empleado,
        mis_canchas=mis_canchas,
        canchas_activas=canchas_activas,
        canchas_selector=canchas_selector,
        cancha_activa=cancha_activa,
        hora_actual=hora_actual,
        modo_lectura=modo_lectura,
        bloqueo_masivo_resultado=bloqueo_masivo_resultado,
        canchas_detalle=canchas_detalle,
        empleados=empleados,
        negocios=negocios,
        negocios_detalle=negocios_detalle,
        abrir_nueva_cancha=abrir_nueva_cancha,
        dias_strip=dias_strip,
        fecha_sel=fecha_sel,
        fecha_hoy=fecha_hoy,
        fecha_ant=(fecha_sel_dt - timedelta(days=1)).isoformat(),
        fecha_sig=(fecha_sel_dt + timedelta(days=1)).isoformat(),
        franjas=franjas,
        parrilla=parrilla,
        clientes_sugeridos=clientes_sugeridos,
        recordatorios_pend=recordatorios_pend,
        choques_fija=choques_fija,
        dias_semana=DIAS_SEMANA,
        horas_disponibles=HORAS_DISPONIBLES,
        metodos_pago=METODOS_PAGO,
        deportes_catalogo=DEPORTES_CATALOGO,
        modalidades_por_deporte=MODALIDADES_POR_DEPORTE,
        tipos_cancha=TIPOS_CANCHA,
        tipos_futbol=MODALIDADES_POR_DEPORTE["Fútbol"],
    )


# ---------------- VISTA DETALLADA DE UN NEGOCIO (Paso 2: panel individual por negocio_id) ----------------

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


@admin_bp.route("/owner/negocio/<int:negocio_id>")
@admin_bp.route("/administrador/negocio/<int:negocio_id>")
@requiere_dueno(destino_error="inicio.inicio")
def panel_negocio(negocio_id):
    """Panel individual de un negocio: clic en la tarjeta resumen abre aquí; aquí se gestionan sus canchas."""
    admin_id = session["usuario_id"]
    negocio = obtener_negocio_por_id(negocio_id)
    if not negocio or negocio["administrador_id"] != admin_id:
        flash("No puedes ver un negocio que no te pertenece.", "error")
        return redirect(url_for("admin.panel_administrador", tab="canchas"))

    abrir_nueva_cancha = request.args.get("nueva_cancha", "").strip() == "1"
    abrir_editar_negocio = request.args.get("editar", "").strip() == "1"

    return render_template(
        "negocio_detalle.html",
        **_contexto_panel_negocio(
            negocio,
            admin_id,
            abrir_nueva_cancha=abrir_nueva_cancha,
            abrir_editar_negocio=abrir_editar_negocio,
        ),
    )


# ---------------- GESTIÓN DEL NEGOCIO DESDE EL PANEL INDIVIDUAL ----------------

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


@admin_bp.route("/owner/reserva/<int:reserva_id>/confirmar", methods=["POST"])
@admin_bp.route("/administrador/reserva/<int:reserva_id>/confirmar", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio", permitir_empleado=True)
def confirmar_reserva_dueno(reserva_id):
    """Marca confirmada_por_dueno=True si la reserva pertenece al operador. JSON limpio."""
    admin_id, negocio_empleado_id, _es_empleado = _contexto_operador()
    conexion = obtener_conexion()
    try:
        reserva = conexion.execute(
            """
            SELECT reservas.id FROM reservas
            JOIN canchas ON reservas.cancha_id = canchas.id
            WHERE reservas.id = ? AND canchas.administrador_id = ?
              AND (? IS NULL OR canchas.negocio_id = ?)
            """,
            (reserva_id, admin_id, negocio_empleado_id, negocio_empleado_id),
        ).fetchone()
        if not reserva:
            return jsonify({"ok": False, "error": "No puedes confirmar una reserva que no te pertenece."}), 403
        conexion.execute("UPDATE reservas SET confirmada_por_dueno = 1 WHERE id = ?", (reserva_id,))
        conexion.commit()
        return jsonify({"ok": True, "confirmada_por_dueno": True, "mensaje": "Confirmada 100%"})
    except Exception as e:
        conexion.rollback()
        return jsonify({"ok": False, "error": str(e)}), 500
    finally:
        conexion.close()


@admin_bp.route("/owner/negocio/<int:negocio_id>/editar", methods=["POST"])
@admin_bp.route("/administrador/negocio/<int:negocio_id>/editar", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio")
def panel_negocio_editar(negocio_id):
    """Actualiza datos básicos + visuales del negocio (logo de perfil y portada/banner) sin perder datos."""
    admin_id = session["usuario_id"]
    negocio, redir = _negocio_propio_o_redirect(negocio_id, admin_id)
    if redir:
        return redir

    volver = url_for("admin.panel_negocio", negocio_id=negocio_id)

    datos, error = _leer_formulario_negocio(negocio["logo"])
    if error:
        return render_template(
            "negocio_detalle.html",
            **_contexto_panel_negocio(
                negocio,
                admin_id,
                abrir_editar_negocio=True,
                form_negocio=request.form,
                error_negocio=error,
                campo_negocio=_campo_error_negocio(error),
            ),
        )

    # Portada / banner (independiente del logo de perfil)
    claves = negocio.keys()
    portada = (negocio["portada"] if "portada" in claves and negocio["portada"] else "")
    if request.form.get("quitar_portada") == "1":
        portada = ""
    nueva_portada, error_portada = guardar_imagen_subida(request.files.get("portada"), "portada", admin_id)
    if error_portada:
        return render_template(
            "negocio_detalle.html",
            **_contexto_panel_negocio(
                negocio,
                admin_id,
                abrir_editar_negocio=True,
                form_negocio=request.form,
                error_negocio=error_portada,
                campo_negocio="portada",
            ),
        )
    if nueva_portada:
        portada = nueva_portada

    ciudad = request.form.get("ciudad", "").strip()[:80]
    maps_url = request.form.get("maps_url", "").strip()[:400]
    hora_apertura = request.form.get("hora_apertura", "").strip()[:5]
    hora_cierre = request.form.get("hora_cierre", "").strip()[:5]
    activo = 1 if request.form.get("activo", "1") in ("1", "on", "true", "si", "sí") else 0

    error_horario = _validar_horario_negocio(hora_apertura, hora_cierre)
    if error_horario:
        return render_template(
            "negocio_detalle.html",
            **_contexto_panel_negocio(
                negocio,
                admin_id,
                abrir_editar_negocio=True,
                form_negocio=request.form,
                error_negocio=error_horario,
                campo_negocio="hora_apertura",
            ),
        )

    actualizar_negocio(
        negocio_id,
        admin_id,
        datos["nombre"],
        datos["slogan"],
        datos["descripcion"],
        datos["direccion"],
        datos["telefono"],
        datos["logo"],
        datos["color"],
        portada=portada,
        ciudad=ciudad,
        maps_url=maps_url,
        hora_apertura=hora_apertura,
        hora_cierre=hora_cierre,
        activo=activo,
        puntos_activo=1 if request.form.get("puntos_activo") in ("1", "on", "true") else 0,
        horas_meta_premio=int(request.form.get("horas_meta_premio", "10") or 10) if request.form.get("horas_meta_premio", "10").isdigit() else 10,
        descripcion_premio=request.form.get("descripcion_premio", "").strip()[:120],
        latitud=_lat_extraida_o_manual(maps_url, "latitud"),
        longitud=_lng_extraida_o_manual(maps_url, "longitud"),
    )
    flash("Negocio actualizado.", "exito")
    return redirect(volver)


@admin_bp.route("/owner/negocio/<int:negocio_id>/cancha/crear", methods=["POST"])
@admin_bp.route("/administrador/negocio/<int:negocio_id>/cancha/crear", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio")
def panel_negocio_cancha_crear(negocio_id):
    """Crea una cancha vinculada a este negocio (nombre, deporte, modalidad, superficie, precio, imagen, activa)."""
    admin_id = session["usuario_id"]
    negocio, redir = _negocio_propio_o_redirect(negocio_id, admin_id)
    if redir:
        return redir

    volver = url_for("admin.panel_negocio", negocio_id=negocio_id)

    datos, error = _leer_formulario_cancha("imagenes/cancha1.jpg", negocio)
    if error:
        flash(error, "error")
        return redirect(volver)

    _cid = crear_cancha(
        datos["nombre"],
        negocio["direccion"],
        datos["precio"],
        datos["tipo_futbol"],
        datos["imagen"],
        admin_id,
        datos["deporte"],
        datos["deportes_extra"],
        datos["tipo_cancha"],
        datos["descripcion"],
        datos["caracteristicas"],
        negocio["telefono"] or "",
        negocio_id,
        franja1_inicio=datos["franja1_inicio"],
        franja1_fin=datos["franja1_fin"],
        franja2_inicio=datos["franja2_inicio"],
        franja2_fin=datos["franja2_fin"],
        precio_hora_2=datos["precio_hora_2"],
    )
    _guardar_fotos_extra(_cid, datos)
    flash(f"Cancha '{datos['nombre']}' agregada.", "exito")
    return redirect(volver)


@admin_bp.route("/owner/negocio/<int:negocio_id>/cancha/<int:cancha_id>/toggle", methods=["POST"])
@admin_bp.route("/administrador/negocio/<int:negocio_id>/cancha/<int:cancha_id>/toggle", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio")
def panel_negocio_cancha_toggle(negocio_id, cancha_id):
    """Activa/desactiva una cancha sin borrarla."""
    admin_id = session["usuario_id"]
    negocio, redir = _negocio_propio_o_redirect(negocio_id, admin_id)
    if redir:
        return redir

    cancha = obtener_cancha_por_id(cancha_id)
    if not cancha or cancha["administrador_id"] != admin_id or cancha["negocio_id"] != negocio_id:
        flash("No puedes gestionar una cancha que no te pertenece.", "error")
        return redirect(url_for("admin.panel_negocio", negocio_id=negocio_id))

    nuevo = alternar_cancha_activa(cancha_id, admin_id)
    flash("Cancha activada." if nuevo else "Cancha desactivada.", "exito")
    return redirect(url_for("admin.panel_negocio", negocio_id=negocio_id))


@admin_bp.route("/administrador/agendar", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio", permitir_empleado=True)
def agendar_manual():
    """Agenda una reserva presencial o telefónica (sin crear cuenta de usuario)."""
    dueno_id, negocio_empleado_id, _es_empleado = _contexto_operador()
    cancha_id = request.form.get("cancha_id", "").strip()
    fecha = request.form.get("fecha", "").strip()
    hora = request.form.get("hora", "").strip()
    nombre_cliente = request.form.get("nombre_cliente", "").strip()
    telefono_raw = request.form.get("telefono_cliente", "").strip()
    monto_abonado = request.form.get("monto_abonado", "0").strip()
    metodo_pago = request.form.get("metodo_pago", "Efectivo").strip()
    cliente_id_raw = request.form.get("cliente_id", "").strip()
    duracion = request.form.get("duracion", "1").strip()

    if not cancha_id.isdigit() or not fecha or hora not in HORAS_DISPONIBLES:
        flash("Datos de turno no válidos.", "error")
        return redirect(url_for("admin.panel_administrador"))

    cancha_id_num = int(cancha_id)
    cancha = _cancha_del_operador(cancha_id_num, dueno_id, negocio_empleado_id)
    if not cancha:
        flash("No puedes agendar en una cancha que no te pertenece.", "error")
        return redirect(url_for("admin.panel_administrador"))

    if len(nombre_cliente) < 2:
        flash("Escribe a nombre de quién queda la reserva.", "error")
        return redirect(url_for("admin.panel_administrador", cancha_id=cancha_id_num, fecha=fecha))

    telefono = ""
    if telefono_raw:
        telefono = normalizar_celular_colombiano(telefono_raw)
        if not telefono:
            flash("Si ingresas celular, debe ser colombiano válido (10 dígitos, empieza por 3).", "error")
            return redirect(url_for("admin.panel_administrador", cancha_id=cancha_id_num, fecha=fecha))

    # Asocia la reserva a la ficha del cliente del negocio (historial y alerta de inasistencias).
    cliente_id = None
    negocio_id_cancha = cancha["negocio_id"]
    if negocio_id_cancha:
        from db.clientes_negocio import obtener_cliente_negocio, obtener_o_crear_cliente_negocio

        if cliente_id_raw.isdigit():
            ficha = obtener_cliente_negocio(int(cliente_id_raw), negocio_id=negocio_id_cancha)
            if ficha:
                cliente_id = ficha["id"]
                if not telefono:
                    telefono = ficha["telefono"] or ""
        if not cliente_id:
            cliente_id, _creado = obtener_o_crear_cliente_negocio(
                negocio_id_cancha, nombre_cliente, telefono, usuario_id=None
            )

    try:
        monto_abono = max(0, int(monto_abonado or 0))
    except (TypeError, ValueError):
        monto_abono = 0
    estado_final = "abonado" if monto_abono > 0 else "pendiente"

    ok, msg, _ids, _total = _crear_reservas_agenda(
        dueno_id=dueno_id,
        cancha=cancha,
        fecha_iso=fecha,
        hora_inicio=hora,
        duracion=duracion,
        nombre_cliente=nombre_cliente,
        telefono=telefono,
        cliente_id=cliente_id,
        estado_pago=estado_final,
        monto_abonado=monto_abono,
        metodo_pago=metodo_pago if metodo_pago in METODOS_PAGO else "Efectivo",
        registrado_por=session["usuario_id"],
    )
    flash(msg if ok else msg, "exito" if ok else "error")
    return redirect(url_for("admin.panel_administrador", cancha_id=cancha_id_num, fecha=fecha))


@admin_bp.route("/administrador/pago/<int:reserva_id>", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio", permitir_empleado=True)
def cambiar_estado_pago_admin(reserva_id):
    """Registra un abono o el saldo final con su método de pago real."""
    dueno_id, _negocio_empleado_id, _es_empleado = _contexto_operador()
    monto = request.form.get("monto", request.form.get("monto_abonado", "")).strip()
    metodo_pago = request.form.get("metodo_pago", "Efectivo").strip()
    concepto = request.form.get("concepto", "").strip()
    cancha_id = request.form.get("cancha_id", "").strip()
    fecha = request.form.get("fecha", "").strip()

    ok, msg, _datos = registrar_pago_reserva(
        reserva_id,
        dueno_id,
        monto,
        metodo_pago=metodo_pago,
        concepto=concepto,
        registrado_por=session["usuario_id"],
    )
    flash(msg, "exito" if ok else "error")
    return redirect(url_for("admin.panel_administrador", cancha_id=cancha_id or None, fecha=fecha or None))


@admin_bp.route("/administrador/cancelar_reserva/<int:reserva_id>", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio", permitir_empleado=True)
def cancelar_reserva_admin(reserva_id):
    motivo = request.form.get("motivo", "").strip()
    cancha_id = request.form.get("cancha_id", "").strip()
    fecha = request.form.get("fecha", "").strip()

    actor_rol = session.get("tipo_usuario", "administrador")
    ok, msg, reserva = cancelar_reserva(reserva_id, actor_rol, session["usuario_id"], motivo)
    if ok and reserva and reserva["origen"] != "admin" and reserva["usuario_id"] != session["usuario_id"]:
        texto_motivo = f" Motivo: {motivo}." if motivo else ""
        crear_notificacion(
            reserva["usuario_id"],
            "Reserva cancelada por la cancha",
            f"Tu turno en {reserva['nombre_cancha']} ({reserva['fecha']} · {reserva['hora']}) fue cancelado.{texto_motivo}",
            "/mis_reservas?tab=historial",
            "reserva",
            ahora_colombia().isoformat(),
        )
    flash(msg, "exito" if ok else "error")
    return redirect(url_for("admin.panel_administrador", cancha_id=cancha_id or None, fecha=fecha or None))


@admin_bp.route("/administrador/no_asistio/<int:reserva_id>", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio", permitir_empleado=True)
def marcar_no_asistio_admin(reserva_id):
    """Marca la reserva como 'No asistió', libera el turno y suma una falla al cliente."""
    cancha_id = request.form.get("cancha_id", "").strip()
    fecha = request.form.get("fecha", "").strip()
    actor_rol = session.get("tipo_usuario", "administrador")
    ok, msg, _datos = marcar_no_asistio(reserva_id, actor_rol, session["usuario_id"])
    flash(msg, "exito" if ok else "error")
    return redirect(url_for("admin.panel_administrador", cancha_id=cancha_id or None, fecha=fecha or None))


@admin_bp.route("/administrador/bloquear_turno", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio", permitir_empleado=True)
def bloquear_turno_agenda():
    dueno_id, negocio_empleado_id, _es_empleado = _contexto_operador()
    cancha_id = request.form.get("cancha_id", "").strip()
    fecha = request.form.get("fecha", "").strip()
    hora = request.form.get("hora", "").strip()

    if not cancha_id.isdigit() or not fecha or hora not in HORAS_DISPONIBLES:
        flash("Datos de turno no válidos.", "error")
        return redirect(url_for("admin.panel_administrador"))

    if not _cancha_del_operador(int(cancha_id), dueno_id, negocio_empleado_id):
        flash("No puedes bloquear turnos de una cancha que no te pertenece.", "error")
        return redirect(url_for("admin.panel_administrador"))

    motivo = request.form.get("motivo", "").strip()[:60]
    ok, msg = alternar_bloqueo_turno(int(cancha_id), fecha, hora, dueno_id, motivo=motivo)
    flash(msg, "exito" if ok else "error")
    return redirect(url_for("admin.panel_administrador", cancha_id=int(cancha_id), fecha=fecha))


@admin_bp.route("/administrador/bloquear_rango", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio", permitir_empleado=True)
def bloquear_rango_agenda():
    """Bloquea un rango de fechas/horas por lluvia o mantenimiento y lista los clientes afectados."""
    dueno_id, negocio_empleado_id, _es_empleado = _contexto_operador()
    fecha_desde = request.form.get("fecha_desde", "").strip()
    fecha_hasta = request.form.get("fecha_hasta", "").strip()
    hora_desde = request.form.get("hora_desde", "").strip()
    hora_hasta = request.form.get("hora_hasta", "").strip()
    motivo = request.form.get("motivo", "").strip()[:60] or "Bloqueo por mantenimiento"
    todas = request.form.get("todas_canchas") == "1"
    cancha_id_raw = request.form.get("cancha_id", "").strip()

    destino = url_for("admin.panel_administrador", cancha_id=cancha_id_raw or None, fecha=fecha_desde or None)
    try:
        desde_dt = date.fromisoformat(fecha_desde)
        hasta_dt = date.fromisoformat(fecha_hasta)
    except (TypeError, ValueError):
        flash("Selecciona un rango de fechas válido.", "error")
        return redirect(destino)
    if hasta_dt < desde_dt:
        desde_dt, hasta_dt = hasta_dt, desde_dt
    if (hasta_dt - desde_dt).days > 60:
        flash("El rango máximo de bloqueo es de 60 días.", "error")
        return redirect(destino)
    if hora_desde not in HORAS_DISPONIBLES or hora_hasta not in HORAS_DISPONIBLES:
        flash("Selecciona horas válidas dentro del horario de atención.", "error")
        return redirect(destino)
    idx_desde = HORAS_DISPONIBLES.index(hora_desde)
    idx_hasta = HORAS_DISPONIBLES.index(hora_hasta)
    if idx_hasta < idx_desde:
        idx_desde, idx_hasta = idx_hasta, idx_desde
    horas = HORAS_DISPONIBLES[idx_desde:idx_hasta + 1]

    canchas = _canchas_activas(dueno_id, negocio_empleado_id)
    if not todas:
        if not cancha_id_raw.isdigit():
            flash("Elige una cancha o marca 'Todas las canchas activas'.", "error")
            return redirect(destino)
        canchas = [c for c in canchas if c["id"] == int(cancha_id_raw)]
        if not canchas:
            flash("No puedes bloquear una cancha que no te pertenece o que está inactiva.", "error")
            return redirect(destino)
    if not canchas:
        flash("No hay canchas activas para bloquear.", "error")
        return redirect(destino)

    fechas = [desde_dt + timedelta(days=i) for i in range((hasta_dt - desde_dt).days + 1)]
    ids_canchas = [c["id"] for c in canchas]
    marcas = ",".join("?" for _ in ids_canchas)
    conexion = obtener_conexion()
    try:
        conexion.execute("BEGIN IMMEDIATE")
        cursor = conexion.cursor()
        bloqueados = 0
        omitidos = 0
        for dia in fechas:
            fecha_iso = dia.isoformat()
            for cancha_id_c in ids_canchas:
                for hora in horas:
                    activa = cursor.execute(
                        "SELECT id FROM reservas WHERE cancha_id=? AND fecha=? AND hora=? "
                        "AND estado IN ('confirmada','pendiente')",
                        (cancha_id_c, fecha_iso, hora),
                    ).fetchone()
                    if activa:
                        omitidos += 1
                        continue
                    existente = cursor.execute(
                        "SELECT id, bloqueado FROM horarios WHERE cancha_id=? AND fecha=? AND hora=?",
                        (cancha_id_c, fecha_iso, hora),
                    ).fetchone()
                    if existente:
                        if not existente["bloqueado"]:
                            cursor.execute(
                                "UPDATE horarios SET bloqueado=1, motivo_bloqueo=? WHERE id=?",
                                (motivo, existente["id"]),
                            )
                    else:
                        cursor.execute(
                            "INSERT INTO horarios (cancha_id, fecha, hora, bloqueado, motivo_bloqueo) "
                            "VALUES (?, ?, ?, 1, ?)",
                            (cancha_id_c, fecha_iso, hora, motivo),
                        )
                    bloqueados += 1

        afectadas = cursor.execute(
            f"""
            SELECT reservas.id, reservas.fecha, reservas.hora,
                   COALESCE(reservas.cliente_nombre, reservas.nombre_reserva) AS nombre_cliente,
                   COALESCE(reservas.cliente_telefono, reservas.telefono_reserva, usuarios.telefono) AS telefono,
                   canchas.nombre AS cancha_nombre,
                   negocios.nombre AS negocio_nombre
            FROM reservas
            JOIN canchas ON reservas.cancha_id = canchas.id
            LEFT JOIN negocios ON canchas.negocio_id = negocios.id
            JOIN usuarios ON reservas.usuario_id = usuarios.id
            WHERE reservas.cancha_id IN ({marcas})
              AND reservas.fecha BETWEEN ? AND ?
              AND reservas.hora BETWEEN ? AND ?
              AND reservas.estado IN ('confirmada','pendiente')
            ORDER BY reservas.fecha ASC, reservas.hora ASC
            """,
            ids_canchas + [desde_dt.isoformat(), hasta_dt.isoformat(), horas[0], horas[-1]],
        ).fetchall()
        conexion.commit()
    except sqlite3.OperationalError:
        conexion.rollback()
        flash("No se pudo aplicar el bloqueo por concurrencia. Intenta de nuevo.", "error")
        return redirect(destino)
    finally:
        conexion.close()

    lista_afectados = []
    for reserva in afectadas:
        nombre = (reserva["nombre_cliente"] or "Cliente").strip()
        tel = reserva["telefono"] or ""
        wa = telefono_whatsapp_co(tel)
        complejo = reserva["negocio_nombre"] or reserva["cancha_nombre"] or "Ready Match"
        texto = (
            f"Hola {nombre}, te escribimos de {complejo}. "
            f"Por {motivo.lower()} tu turno del {reserva['fecha']} a las {reserva['hora']} "
            f"en {reserva['cancha_nombre']} fue afectado. Te contactaremos para reprogramar."
        )
        lista_afectados.append({
            "id": reserva["id"],
            "nombre": nombre,
            "fecha": reserva["fecha"],
            "hora": reserva["hora"],
            "cancha": reserva["cancha_nombre"],
            "telefono": tel,
            "wa_link": f"https://wa.me/{wa}?text={quote(texto, safe='')}" if wa else "",
        })

    session["bloqueo_masivo_resultado"] = {
        "desde": desde_dt.isoformat(),
        "hasta": hasta_dt.isoformat(),
        "hora_desde": horas[0],
        "hora_hasta": horas[-1],
        "motivo": motivo,
        "bloqueados": bloqueados,
        "omitidos": omitidos,
        "afectados": lista_afectados,
    }
    flash(
        f"Bloqueo masivo aplicado: {bloqueados} turnos bloqueados · "
        f"{omitidos} con reserva activa omitidos · {len(lista_afectados)} clientes para avisar.",
        "exito",
    )
    return redirect(url_for("admin.panel_administrador", cancha_id=canchas[0]["id"], fecha=desde_dt.isoformat()))


# ---------------- FASE 3: TARIFAS POR HORARIO ----------------

@admin_bp.route("/administrador/tarifas/agregar", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio")
def agregar_tarifa_admin():
    cancha_id = request.form.get("cancha_id", "").strip()
    dias = request.form.getlist("dias_semana")
    hora_inicio = request.form.get("hora_inicio", "").strip()
    hora_fin = request.form.get("hora_fin", "").strip()
    precio_txt = request.form.get("precio", "").strip()

    if not cancha_id.isdigit() or not precio_txt.isdigit():
        flash("Completa cancha, días, horario y un precio válido.", "error")
        return redirect(url_for("admin.panel_administrador", tab="canchas"))

    ok, msg = crear_tarifa_cancha(
        int(cancha_id), session["usuario_id"], dias, hora_inicio, hora_fin, int(precio_txt)
    )
    flash(msg, "exito" if ok else "error")
    return redirect(url_for("admin.panel_administrador", tab="canchas"))


@admin_bp.route("/administrador/tarifas/eliminar/<int:tarifa_id>", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio")
def eliminar_tarifa_admin(tarifa_id):
    if eliminar_tarifa_cancha(tarifa_id, session["usuario_id"]):
        flash("Tarifa eliminada.", "exito")
    else:
        flash("No se pudo eliminar esa tarifa.", "error")
    return redirect(url_for("admin.panel_administrador", tab="canchas"))


# ---------------- FASE 5: RESERVAS FIJAS ----------------

@admin_bp.route("/administrador/fijas/crear", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio")
def crear_fija_admin():
    cancha_id = request.form.get("cancha_id", "").strip()
    dia_semana = request.form.get("dia_semana", "").strip()
    hora = request.form.get("hora", "").strip()
    nombre_cliente = request.form.get("nombre_cliente", "").strip()
    telefono_raw = request.form.get("telefono_cliente", "").strip()
    fecha_inicio = request.form.get("fecha_inicio", hoy_colombia().isoformat()).strip()
    omitir_choques = request.form.get("omitir_choques", "") == "1"

    if not cancha_id.isdigit() or not dia_semana.isdigit():
        flash("Datos inválidos para la reserva fija.", "error")
        return redirect(url_for("admin.panel_administrador"))

    telefono = ""
    if telefono_raw:
        telefono = normalizar_celular_colombiano(telefono_raw)
        if not telefono:
            flash("Celular inválido (debe tener 10 dígitos y empezar por 3).", "error")
            return redirect(url_for("admin.panel_administrador", cancha_id=int(cancha_id)))

    ok, msg, choques = crear_reserva_fija(
        int(cancha_id),
        session["usuario_id"],
        int(dia_semana),
        hora,
        nombre_cliente,
        telefono,
        fecha_inicio,
        omitir_choques=omitir_choques,
    )
    if not ok and choques:
        # Guardamos los datos en sesión para mostrar las fechas en conflicto y preguntar si las omite
        session["choques_fija_pendiente"] = {
            "cancha_id": int(cancha_id),
            "dia_semana": int(dia_semana),
            "dia_nombre": NOMBRES_DIA.get(int(dia_semana), ""),
            "hora": hora,
            "nombre_cliente": nombre_cliente,
            "telefono_cliente": telefono,
            "fecha_inicio": fecha_inicio,
            "choques": choques,
        }
        flash(f"Hay {len(choques)} fecha(s) ocupada(s): {', '.join(choques)}. Confirma si deseas omitirlas.", "error")
        return redirect(url_for("admin.panel_administrador", cancha_id=int(cancha_id)))

    flash(msg, "exito" if ok else "error")
    return redirect(url_for("admin.panel_administrador", cancha_id=int(cancha_id)))


@admin_bp.route("/administrador/fijas/finalizar/<int:fija_id>", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio")
def finalizar_fija_admin(fija_id):
    if finalizar_reserva_fija(fija_id, session["usuario_id"]):
        flash("Reserva fija finalizada y turnos futuros liberados.", "exito")
    else:
        flash("No se pudo finalizar la reserva fija.", "error")
    return redirect(url_for("admin.panel_administrador", tab="canchas"))


# ---------------- FASE 4: CLIENTES FRECUENTES ----------------

@admin_bp.route("/administrador/clientes")
@requiere_rol("administrador", destino_error="inicio.inicio", permitir_empleado=True)
def ver_clientes_admin():
    dueno_id, negocio_empleado_id, es_empleado = _contexto_operador()
    busqueda = request.args.get("q", "").strip()
    clientes = obtener_clientes_frecuentes(dueno_id, busqueda, negocio_id=negocio_empleado_id)
    return render_template(
        "admin_clientes.html",
        clientes=clientes,
        busqueda=busqueda,
        cliente_detalle=None,
        es_empleado=es_empleado,
    )


@admin_bp.route("/administrador/clientes/detalle")
@requiere_rol("administrador", destino_error="inicio.inicio", permitir_empleado=True)
def detalle_cliente_admin():
    dueno_id, negocio_empleado_id, es_empleado = _contexto_operador()
    clave = request.args.get("clave", "").strip()
    info, reservas = obtener_detalle_cliente(dueno_id, clave)
    if not info:
        flash("Cliente no encontrado en tus canchas.", "error")
        return redirect(url_for("admin.ver_clientes_admin"))
    # Un empleado solo puede ver fichas de clientes de su propio negocio.
    if negocio_empleado_id and info.get("negocio_id") and info.get("negocio_id") != negocio_empleado_id:
        flash("Ese cliente no pertenece a tu negocio.", "error")
        return redirect(url_for("admin.ver_clientes_admin"))
    return render_template(
        "admin_clientes.html",
        clientes=[],
        busqueda="",
        cliente_detalle=info,
        reservas_cliente=reservas,
        es_empleado=es_empleado,
    )


@admin_bp.route("/administrador/clientes/<int:cliente_id>/perdonar", methods=["POST"])
@requiere_dueno(destino_error="inicio.inicio")
def perdonar_red_flag_admin(cliente_id):
    """Quita la alerta roja de inasistencias de un cliente (conserva el historial)."""
    ok, msg, _fallas = perdonar_red_flag(cliente_id, session["usuario_id"])
    flash(msg, "exito" if ok else "error")
    return redirect(request.referrer or url_for("admin.ver_clientes_admin"))


# ---------------- FASE 4: EQUIPO / EMPLEADOS DEL NEGOCIO ----------------

@admin_bp.route("/administrador/equipo/crear", methods=["POST"])
@requiere_dueno(destino_error="inicio.inicio")
def crear_empleado_admin():
    """Crea una cuenta de empleado vinculada a uno de los negocios del dueño."""
    nombre = request.form.get("nombre", "").strip()
    correo = request.form.get("correo", "").strip().lower()
    telefono_raw = request.form.get("telefono", "").strip()
    contrasena = request.form.get("contrasena", "")
    negocio_id = request.form.get("negocio_id", "").strip()

    volver = redirect(url_for("admin.panel_administrador", tab="equipo"))
    if len(nombre) < 2:
        flash("Escribe el nombre del empleado.", "error")
        return volver
    if "@" not in correo or "." not in correo:
        flash("Ingresa un correo electrónico válido para el empleado.", "error")
        return volver
    if len(contrasena) < 6:
        flash("La contraseña del empleado debe tener al menos 6 caracteres.", "error")
        return volver
    if not negocio_id.isdigit():
        flash("Elige el negocio al que pertenece el empleado.", "error")
        return volver

    telefono = ""
    if telefono_raw:
        telefono = normalizar_celular_colombiano(telefono_raw)
        if not telefono:
            flash("Si ingresas celular, debe ser colombiano válido (10 dígitos, empieza por 3).", "error")
            return volver

    _empleado_id, error = crear_empleado(
        int(negocio_id),
        session["usuario_id"],
        nombre,
        correo,
        generate_password_hash(contrasena),
        telefono,
    )
    if error:
        flash(error, "error")
    else:
        flash(f"Empleado '{nombre}' creado. Ya puede iniciar sesión con su correo.", "exito")
    return volver


@admin_bp.route("/administrador/equipo/<int:empleado_id>/toggle", methods=["POST"])
@requiere_dueno(destino_error="inicio.inicio")
def alternar_empleado_admin(empleado_id):
    """Activa o desactiva una cuenta de empleado del dueño."""
    ok, _estado, msg = alternar_activo_empleado(empleado_id, session["usuario_id"])
    flash(msg, "exito" if ok else "error")
    return redirect(url_for("admin.panel_administrador", tab="equipo"))


# ---------------- FASE 7: RECORDATORIOS POR WHATSAPP ----------------

@admin_bp.route("/administrador/recordatorios")
@requiere_rol("administrador", destino_error="inicio.inicio")
def ver_recordatorios_admin():
    generar_reservas_fijas_pendientes(administrador_id=session["usuario_id"])
    recordatorios = obtener_recordatorios_admin(session["usuario_id"])
    return render_template("admin_recordatorios.html", recordatorios=recordatorios)


@admin_bp.route("/administrador/recordatorios/<int:reserva_id>/marcar", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio")
def marcar_recordatorio_admin(reserva_id):
    ok, msg = marcar_recordatorio_enviado(reserva_id, session["usuario_id"])
    flash(msg, "exito" if ok else "error")
    return redirect(url_for("admin.ver_recordatorios_admin"))


# ---------------- FASE 6: REPORTES Y EXPORTACIÓN EXCEL / PDF ----------------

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


@admin_bp.route("/administrador/reportes")
@requiere_rol("administrador", destino_error="inicio.inicio", permitir_empleado=True)
def ver_reportes_admin():
    admin_id, _negocio_empleado_id, _es_empleado = _contexto_operador()
    mis_canchas, cancha_id, nombre_cancha, modo, periodo = _leer_filtros_reporte(admin_id)
    reporte = obtener_reporte_ganancias(admin_id, cancha_id, modo, periodo)

    # Ocupación por franja horaria (horas pico vs horas valle) en el rango elegido
    negocio_id_raw = request.args.get("negocio_id", "").strip()
    negocio_id = int(negocio_id_raw) if negocio_id_raw.isdigit() else None
    rango = request.args.get("rango", "").strip()
    if modo == "dia":
        desde = hasta = periodo
    else:
        desde = periodo + "-01"
        hasta = periodo + "-31"
        if rango == "3m":
            anio, num_mes = int(periodo[:4]), int(periodo[5:7])
            m0 = (anio * 12 + (num_mes - 1)) - 2
            desde = "%04d-%02d-01" % (m0 // 12, (m0 % 12) + 1)
            hasta = periodo + "-31"
    ocupacion_franja = obtener_ocupacion_por_franja(admin_id, cancha_id, desde, hasta, negocio_id)

    # ---- Fase 6.3: rendimiento y horas muertas por cancha individual ----
    canchas_analisis = [
        c for c in mis_canchas
        if not negocio_id or c["negocio_id"] == negocio_id
    ]
    analisis_raw = request.args.get("analisis_cancha", "").strip()
    analisis_sel_id = None
    if analisis_raw.isdigit():
        analisis_sel_id = next((c["id"] for c in canchas_analisis if c["id"] == int(analisis_raw)), None)
    # Si el filtro superior ya eligió una cancha, el análisis arranca en ella.
    if not analisis_sel_id and cancha_id:
        analisis_sel_id = next((c["id"] for c in canchas_analisis if c["id"] == cancha_id), None)
    if not analisis_sel_id and canchas_analisis:
        activas = [c for c in canchas_analisis if c["activa"]]
        analisis_sel_id = (activas or canchas_analisis)[0]["id"]
    analisis_canchas = _construir_analisis_canchas(
        admin_id, canchas_analisis, modo, periodo, analisis_sel_id
    )

    # ---- Historial detallado de canchas y turnos (Hoy / Última semana / Por semana / Día) ----
    hoy_d = hoy_colombia()
    hist_cancha = request.args.get("hist_cancha", "").strip()
    hist_cancha_id = int(hist_cancha) if hist_cancha.isdigit() else None
    hist_rango = request.args.get("hist_rango", "hoy").strip()
    if hist_rango == "semana":
        sem = request.args.get("hist_semana", "").strip()
        try:
            anio, num_sem = sem.split("-W")
            lunes = date.fromisocalendar(int(anio), int(num_sem), 1)
        except (ValueError, AttributeError):
            lunes = hoy_d - timedelta(days=hoy_d.weekday())
        hist_desde = lunes.isoformat()
        hist_hasta = (lunes + timedelta(days=6)).isoformat()
    elif hist_rango == "dia":
        hist_desde = hist_hasta = request.args.get("hist_dia", hoy_d.isoformat()).strip() or hoy_d.isoformat()
    elif hist_rango == "ultima_semana":
        hist_desde = (hoy_d - timedelta(days=6)).isoformat()
        hist_hasta = hoy_d.isoformat()
    else:
        hist_rango = "hoy"
        hist_desde = hist_hasta = hoy_d.isoformat()
    historial = obtener_historial_turnos(admin_id, hist_cancha_id or cancha_id, hist_desde, hist_hasta)

    return render_template(
        "admin_reportes.html",
        mis_canchas=mis_canchas,
        cancha_id_sel=cancha_id,
        nombre_cancha=nombre_cancha,
        modo=modo,
        periodo=periodo,
        reporte=reporte,
        analisis_canchas=analisis_canchas,
        negocios=obtener_negocios_por_administrador(admin_id),
        negocio_id_sel=negocio_id,
        rango=rango or "mes",
        ocupacion_franja=ocupacion_franja,
        historial=historial,
        hist_rango=hist_rango,
        hist_cancha_id=hist_cancha_id,
        hist_desde=hist_desde,
        hist_hasta=hist_hasta,
        hist_semana=request.args.get("hist_semana", ""),
        hist_dia=request.args.get("hist_dia", hoy_d.isoformat()),
        hoy_iso=hoy_d.isoformat(),
    )


@admin_bp.route("/administrador/reportes/exportar.xlsx")
@requiere_rol("administrador", destino_error="inicio.inicio", permitir_empleado=True)
def exportar_reporte_excel():
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    admin_id, _negocio_empleado_id, _es_empleado = _contexto_operador()
    _, cancha_id, nombre_cancha, modo, periodo = _leer_filtros_reporte(admin_id)
    reporte = obtener_reporte_ganancias(admin_id, cancha_id, modo, periodo)
    calor = obtener_mapa_calor_horas_muertas(admin_id, cancha_id, periodo[:7])

    wb = Workbook()
    ws = wb.active
    ws.title = "Resumen y Reservas"

    azul_fill = PatternFill("solid", fgColor="0D1B34")
    blanco_bold = Font(color="FFFFFF", bold=True)
    bold = Font(bold=True)

    ws.append(["Ready Match — Reporte de Ganancias"])
    ws["A1"].font = Font(size=13, bold=True, color="0D1B34")
    ws.append(["Cancha:", nombre_cancha, "Periodo:", f"{modo.capitalize()} {periodo}"])
    ws.append([])
    ws.append(["Alquileres activos", reporte["total_alquileres"], "Canceladas", reporte["total_canceladas"]])
    ws.append(["No asistió (pagos retenidos)", reporte.get("total_inasistencias", 0)])
    ws.append(["Total generado", formatear_precio(reporte["total_ingresos"])])
    ws.append(["Cobrado (pagado + abonos)", formatear_precio(reporte["total_cobrado"])])
    ws.append(["Pendiente por cobrar", formatear_precio(reporte["total_pendiente"])])
    ws.append([])
    ws.append(["Desglose real por método de pago (reserva_pagos)"])
    for item in reporte.get("desglose_metodos", []):
        ws.append([item["metodo"], formatear_precio(item["total"])])
    ws.append([])

    encabezados = ["Fecha", "Hora", "Cancha", "Cliente", "Pago", "Precio", "Cobrado", "Pendiente"]
    ws.append(encabezados)
    fila_enc = ws.max_row
    for col_idx in range(1, len(encabezados) + 1):
        celda = ws.cell(row=fila_enc, column=col_idx)
        celda.fill = azul_fill
        celda.font = blanco_bold

    for r in reporte["reservas"]:
        ws.append([
            r["fecha"],
            r["hora"],
            r["cancha"],
            r["cliente"],
            r["estado_pago"].capitalize(),
            formatear_precio(r["precio"]),
            formatear_precio(r["cobrado"]),
            formatear_precio(r["pendiente"]),
        ])

    for col in ("A", "B", "C", "D", "E", "F", "G", "H"):
        ws.column_dimensions[col].width = 18

    # Segunda hoja: Horas muertas del mes
    ws2 = wb.create_sheet("Horas muertas")
    ws2.append(["Día", "Hora", "Ocupación %", "Alquileres", "Capacidad"])
    for col_idx in range(1, 6):
        c = ws2.cell(row=1, column=col_idx)
        c.fill = azul_fill
        c.font = blanco_bold
    for h in calor["horas_muertas"]:
        ws2.append([h["dia_nombre"], h["hora"], f"{h['pct']}%", h["usados"], h["capacidad"]])
    for col in ("A", "B", "C", "D", "E"):
        ws2.column_dimensions[col].width = 16

    salida = io.BytesIO()
    wb.save(salida)
    salida.seek(0)
    return send_file(
        salida,
        as_attachment=True,
        download_name=f"ready_match_reporte_{periodo}.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@admin_bp.route("/administrador/reportes/exportar.pdf")
@requiere_rol("administrador", destino_error="inicio.inicio", permitir_empleado=True)
def exportar_reporte_pdf():
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    admin_id, _negocio_empleado_id, _es_empleado = _contexto_operador()
    _, cancha_id, nombre_cancha, modo, periodo = _leer_filtros_reporte(admin_id)
    reporte = obtener_reporte_ganancias(admin_id, cancha_id, modo, periodo)
    calor = obtener_mapa_calor_horas_muertas(admin_id, cancha_id, periodo[:7])

    salida = io.BytesIO()
    doc = SimpleDocTemplate(salida, pagesize=letter, leftMargin=36, rightMargin=36, topMargin=36, bottomMargin=36)
    estilos = getSampleStyleSheet()
    elementos = []

    elementos.append(Paragraph("Ready Match — Reporte de Ganancias y Control", estilos["Title"]))
    elementos.append(Paragraph(f"Establecimiento: <b>{nombre_cancha}</b> | Periodo: <b>{modo.capitalize()} {periodo}</b>", estilos["Normal"]))
    elementos.append(Spacer(1, 12))

    resumen_datos = [
        ["Métrica", "Valor"],
        ["Canchas alquiladas (activas)", str(reporte["total_alquileres"])],
        ["Reservas canceladas", str(reporte["total_canceladas"])],
        ["No asistió (pagos retenidos)", str(reporte.get("total_inasistencias", 0))],
        ["Total generado", formatear_precio(reporte["total_ingresos"])],
        ["Cobrado (pagado + abonos)", formatear_precio(reporte["total_cobrado"])],
        ["Pendiente por cobrar", formatear_precio(reporte["total_pendiente"])],
    ]
    tabla_res = Table(resumen_datos, colWidths=[260, 180])
    tabla_res.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0D1B34")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E4")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F3F6FB")]),
        ("PADDING", (0, 0), (-1, -1), 6),
    ]))
    elementos.append(tabla_res)
    elementos.append(Spacer(1, 12))
    elementos.append(Paragraph("Cierre de caja por método de pago", estilos["Heading3"]))
    filas_met = [["Método", "Total cobrado"]]
    for item in reporte.get("desglose_metodos", []):
        filas_met.append([item["metodo"], formatear_precio(item["total"])])
    tabla_met = Table(filas_met, colWidths=[260, 180])
    tabla_met.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#FF6B00")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E4")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F3F6FB")]),
        ("PADDING", (0, 0), (-1, -1), 6),
    ]))
    elementos.append(tabla_met)
    elementos.append(Spacer(1, 16))

    if reporte["reservas"]:
        elementos.append(Paragraph("Detalle de reservas activas", estilos["Heading3"]))
        filas_det = [["Fecha", "Hora", "Cancha", "Cliente", "Pago", "Cobrado", "Pendiente"]]
        for r in reporte["reservas"][:60]:
            filas_det.append([
                r["fecha"],
                r["hora"],
                r["cancha"][:22],
                r["cliente"][:20],
                r["estado_pago"].capitalize(),
                formatear_precio(r["cobrado"]),
                formatear_precio(r["pendiente"]),
            ])
        tabla_det = Table(filas_det, colWidths=[68, 44, 118, 102, 60, 74, 74])
        tabla_det.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0066EE")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 8.5),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E4")),
            ("PADDING", (0, 0), (-1, -1), 4),
        ]))
        elementos.append(tabla_det)
        elementos.append(Spacer(1, 14))

    elementos.append(Paragraph(f"Horas muertas del mes ({calor['mes']})", estilos["Heading3"]))
    filas_hm = [["Día", "Hora", "Ocupación", "Alquileres"]]
    for h in calor["horas_muertas"]:
        filas_hm.append([h["dia_nombre"], h["hora"], f"{h['pct']}%", f"{h['usados']}/{h['capacidad']}"])
    tabla_hm = Table(filas_hm, colWidths=[120, 80, 100, 100])
    tabla_hm.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0D1B34")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E4")),
        ("PADDING", (0, 0), (-1, -1), 5),
    ]))
    elementos.append(tabla_hm)

    doc.build(elementos)
    salida.seek(0)
    return send_file(
        salida,
        as_attachment=True,
        download_name=f"ready_match_reporte_{periodo}.pdf",
        mimetype="application/pdf",
    )


# ---------------- NEGOCIOS (MARCA) ----------------

@admin_bp.route("/administrador/negocios/crear", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio")
def agregar_negocio():
    datos, error = _leer_formulario_negocio()
    if error:
        flash(error, "error")
        return redirect(url_for("admin.panel_administrador", tab="canchas"))

    negocio_id = crear_negocio(
        session["usuario_id"],
        datos["nombre"],
        datos["slogan"],
        datos["descripcion"],
        datos["direccion"],
        datos["telefono"],
        datos["logo"],
        datos["color"],
    )
    # Google Maps + extracción automática de coordenadas
    maps_url = request.form.get("maps_url", "").strip()[:400]
    _lat, _lng = extraer_coordenadas_google_maps(maps_url)
    try:
        _con = obtener_conexion()
        _con.execute(
            "UPDATE negocios SET maps_url = ?, latitud = ?, longitud = ? WHERE id = ?",
            (maps_url, _lat, _lng, negocio_id),
        )
        _con.commit()
        _con.close()
    except Exception:
        pass
    flash(f"Negocio '{datos['nombre']}' creado. Ahora agrega sus canchas.", "exito")
    return redirect(url_for("admin.panel_administrador", tab="canchas", nueva_cancha=negocio_id))


@admin_bp.route("/administrador/negocios/<int:negocio_id>/editar", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio")
def editar_negocio(negocio_id):
    negocio = obtener_negocio_por_id(negocio_id)
    if not negocio or negocio["administrador_id"] != session["usuario_id"]:
        flash("No puedes editar un negocio que no te pertenece.", "error")
        return redirect(url_for("admin.panel_administrador", tab="canchas"))

    datos, error = _leer_formulario_negocio(negocio["logo"])
    if error:
        flash(error, "error")
        return redirect(url_for("admin.panel_administrador", tab="canchas"))

    actualizar_negocio(
        negocio_id,
        session["usuario_id"],
        datos["nombre"],
        datos["slogan"],
        datos["descripcion"],
        datos["direccion"],
        datos["telefono"],
        datos["logo"],
        datos["color"],
    )
    flash(f"Negocio '{datos['nombre']}' actualizado.", "exito")
    return redirect(url_for("admin.panel_administrador", tab="canchas"))


@admin_bp.route("/administrador/negocios/<int:negocio_id>/eliminar", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio")
def eliminar_negocio_admin(negocio_id):
    ok, msg = eliminar_negocio(negocio_id, session["usuario_id"])
    flash(msg, "exito" if ok else "error")
    return redirect(url_for("admin.panel_administrador", tab="canchas"))


# ---------------- CRUD DE CANCHAS (DENTRO DE UN NEGOCIO) ----------------

@admin_bp.route("/administrador/cancha-foto/<int:foto_id>/eliminar", methods=["POST"])
@admin_bp.route("/owner/cancha-foto/<int:foto_id>/eliminar", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio")
def eliminar_foto_cancha_admin(foto_id):
    ok = eliminar_foto_cancha(foto_id, administrador_id=session["usuario_id"])
    if ok:
        flash("Foto eliminada.", "exito")
    else:
        flash("No se pudo eliminar la foto.", "error")
    return redirect(request.referrer or url_for("admin.panel_administrador", tab="canchas"))


@admin_bp.route("/administrador/agregar_cancha", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio")
def agregar_cancha():
    negocio_id = request.form.get("negocio_id", "").strip()
    negocio = obtener_negocio_por_id(int(negocio_id)) if negocio_id.isdigit() else None
    if not negocio or negocio["administrador_id"] != session["usuario_id"]:
        flash("Elige el negocio al que pertenece la cancha.", "error")
        return redirect(url_for("admin.panel_administrador", tab="canchas"))

    datos, error = _leer_formulario_cancha("imagenes/cancha1.jpg", negocio)
    if error:
        flash(error, "error")
        return redirect(url_for("admin.panel_administrador", tab="canchas"))

    _cid = crear_cancha(
        datos["nombre"],
        datos["direccion"],
        datos["precio"],
        datos["tipo_futbol"],
        datos["imagen"],
        session["usuario_id"],
        datos["deporte"],
        datos["deportes_extra"],
        datos["tipo_cancha"],
        datos["descripcion"],
        datos["caracteristicas"],
        datos["telefono"],
        negocio["id"],
        franja1_inicio=datos["franja1_inicio"],
        franja1_fin=datos["franja1_fin"],
        franja2_inicio=datos["franja2_inicio"],
        franja2_fin=datos["franja2_fin"],
        precio_hora_2=datos["precio_hora_2"],
    )
    _guardar_fotos_extra(_cid, datos)
    flash(f"Cancha '{datos['nombre']}' agregada a {negocio['nombre']}.", "exito")
    return redirect(url_for("admin.panel_administrador", tab="canchas"))


@admin_bp.route("/administrador/editar_cancha/<int:cancha_id>", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio")
def editar_cancha(cancha_id):
    cancha = obtener_cancha_por_id(cancha_id)
    if not cancha or cancha["administrador_id"] != session["usuario_id"]:
        flash("No puedes editar una cancha que no te pertenece.", "error")
        return redirect(url_for("admin.panel_administrador", tab="canchas"))

    negocio = obtener_negocio_por_id(cancha["negocio_id"]) if cancha["negocio_id"] else None
    if not negocio:
        negocio = {"direccion": cancha["direccion"], "telefono": cancha["telefono"]}

    datos, error = _leer_formulario_cancha(cancha["imagen"], negocio)
    if error:
        flash(error, "error")
        return redirect(url_for("admin.panel_administrador", tab="canchas"))

    actualizar_cancha(
        cancha_id,
        session["usuario_id"],
        datos["nombre"],
        datos["direccion"],
        datos["precio"],
        datos["tipo_futbol"],
        datos["imagen"],
        datos["deporte"],
        datos["deportes_extra"],
        datos["tipo_cancha"],
        datos["descripcion"],
        datos["caracteristicas"],
        datos["telefono"],
        franja1_inicio=datos["franja1_inicio"],
        franja1_fin=datos["franja1_fin"],
        franja2_inicio=datos["franja2_inicio"],
        franja2_fin=datos["franja2_fin"],
        precio_hora_2=datos["precio_hora_2"],
    )
    _guardar_fotos_extra(cancha_id, datos)
    flash(f"Cancha '{datos['nombre']}' actualizada.", "exito")
    return redirect(url_for("admin.panel_administrador", tab="canchas"))


@admin_bp.route("/administrador/eliminar_cancha/<int:cancha_id>", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio")
def eliminar_cancha_admin(cancha_id):
    if eliminar_cancha(cancha_id, session["usuario_id"]):
        flash("Cancha eliminada.", "exito")
    else:
        flash("No puedes eliminar una cancha que no te pertenece.", "error")
    return redirect(url_for("admin.panel_administrador", tab="canchas"))
