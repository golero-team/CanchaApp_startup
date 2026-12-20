"""Vistas administrativas: agenda."""

from datetime import date, timedelta
from urllib.parse import quote

from flask import flash, jsonify, redirect, request, session, url_for

from CanchaApp.config import (
    GRACIA_AGENDAR_MIN,
    HORAS_DISPONIBLES,
    HORAS_POR_DEFECTO,
    METODOS_PAGO,
    ahora_colombia,
    hoy_colombia,
    normalizar_celular_colombiano,
    telefono_whatsapp_co,
)
from CanchaApp.db import errors as sqlite3
from CanchaApp.db.agenda import crear_reserva_fija, finalizar_reserva_fija
from CanchaApp.db.canchas import (
    negocio_horario,
    alternar_bloqueo_turno,
    cancelar_reserva,
    marcar_no_asistio,
    registrar_pago_reserva,
)
from CanchaApp.db.connection import obtener_conexion
from CanchaApp.db.partidos import crear_notificacion
from CanchaApp.horas import formato_12h, horas_del_horario, minutos_operativos
from CanchaApp.security import requiere_rol

from .common import (
    NOMBRES_DIA,
    _error_turno_futuro,
    _cancha_del_operador,
    _canchas_activas,
    _contexto_operador,
    _crear_reservas_agenda,
    admin_bp,
)


def _volver_agenda(cancha_id=None, fecha=None):
    """Destino tras una acción de agenda.

    Si el formulario se envió desde la pantalla principal (origen_agenda=general)
    se vuelve a ella con la misma fecha; desde la parrilla de la Vista general
    (origen_agenda=parrilla) se vuelve a la parrilla; si se envió dentro de una
    cancha, se vuelve a esa cancha y fecha (Vista Lista).
    """
    fecha = fecha or None
    origen = request.form.get("origen_agenda")
    if origen == "parrilla":
        return url_for("admin.panel_administrador", fecha=fecha, vista="general")
    if origen == "general":
        return url_for("admin.panel_administrador", fecha=fecha)
    return url_for("admin.panel_administrador", cancha_id=cancha_id or None, fecha=fecha)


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
              AND (CAST(? AS INTEGER) IS NULL OR canchas.negocio_id = ?)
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
        return redirect(_volver_agenda(None, fecha))

    error_fecha = _error_turno_futuro(fecha, hora, gracia_min=GRACIA_AGENDAR_MIN, cancha_id=int(cancha_id))
    if error_fecha:
        flash(error_fecha, "error")
        return redirect(_volver_agenda(int(cancha_id), fecha))

    cancha_id_num = int(cancha_id)
    cancha = _cancha_del_operador(cancha_id_num, dueno_id, negocio_empleado_id)
    if not cancha:
        flash("No puedes agendar en una cancha que no te pertenece.", "error")
        return redirect(url_for("admin.panel_administrador", fecha=fecha or None))

    if len(nombre_cliente) < 2:
        flash("Escribe a nombre de quién queda la reserva.", "error")
        return redirect(_volver_agenda(cancha_id_num, fecha))

    telefono = ""
    if telefono_raw:
        telefono = normalizar_celular_colombiano(telefono_raw)
        if not telefono:
            flash("Si ingresas celular, debe ser colombiano válido (10 dígitos, empieza por 3).", "error")
            return redirect(_volver_agenda(cancha_id_num, fecha))

    # Asocia la reserva a la ficha del cliente del negocio (historial y alerta de inasistencias).
    cliente_id = None
    negocio_id_cancha = cancha["negocio_id"]
    if negocio_id_cancha:
        from CanchaApp.db.clientes_negocio import obtener_cliente_negocio, obtener_o_crear_cliente_negocio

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
    return redirect(_volver_agenda(cancha_id_num, fecha))


@admin_bp.route("/administrador/reserva/<int:reserva_id>/extender", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio", permitir_empleado=True)
def extender_reserva_admin(reserva_id):
    """Vende una hora más seguida al mismo cliente (queda como reserva aparte, pendiente de pago)."""
    dueno_id, negocio_empleado_id, _es_empleado = _contexto_operador()
    fecha_form = request.form.get("fecha", "").strip()
    conexion = obtener_conexion()
    try:
        reserva = conexion.execute(
            """
            SELECT reservas.id, reservas.cancha_id, reservas.fecha, reservas.hora, reservas.estado,
                   reservas.cliente_id, reservas.cliente_nombre, reservas.cliente_telefono,
                   reservas.nombre_reserva, reservas.telefono_reserva,
                   usuarios.nombre AS nombre_usuario, usuarios.telefono AS telefono_usuario
            FROM reservas
            JOIN canchas ON reservas.cancha_id = canchas.id
            LEFT JOIN usuarios ON reservas.usuario_id = usuarios.id
            WHERE reservas.id = ? AND canchas.administrador_id = ?
              AND (CAST(? AS INTEGER) IS NULL OR canchas.negocio_id = ?)
            """,
            (reserva_id, dueno_id, negocio_empleado_id, negocio_empleado_id),
        ).fetchone()
    finally:
        conexion.close()
    if not reserva:
        flash("No puedes extender una reserva que no te pertenece.", "error")
        return redirect(_volver_agenda(None, fecha_form))
    destino = _volver_agenda(reserva["cancha_id"], reserva["fecha"])
    if reserva["estado"] not in ("confirmada", "pendiente"):
        flash("Solo se puede agregar una hora a una reserva activa.", "error")
        return redirect(destino)
    apertura, cierre = negocio_horario(cancha_id=reserva["cancha_id"])
    horas_dia = horas_del_horario(apertura, cierre, HORAS_POR_DEFECTO)
    try:
        siguiente = horas_dia[horas_dia.index(reserva["hora"]) + 1]
    except (ValueError, IndexError):
        flash("No hay una hora siguiente dentro del horario del día.", "error")
        return redirect(destino)
    error_fecha = _error_turno_futuro(reserva["fecha"], siguiente, gracia_min=GRACIA_AGENDAR_MIN,
                                      cancha_id=reserva["cancha_id"])
    if error_fecha:
        flash(error_fecha, "error")
        return redirect(destino)
    cancha = _cancha_del_operador(reserva["cancha_id"], dueno_id, negocio_empleado_id)
    if not cancha:
        flash("No puedes agendar en una cancha que no te pertenece.", "error")
        return redirect(destino)

    nombre = reserva["cliente_nombre"] or reserva["nombre_reserva"] or reserva["nombre_usuario"] or "Cliente"
    telefono = (reserva["cliente_telefono"] or reserva["telefono_reserva"] or reserva["telefono_usuario"] or "")
    ok, msg, _ids, _total = _crear_reservas_agenda(
        dueno_id=dueno_id,
        cancha=cancha,
        fecha_iso=reserva["fecha"],
        hora_inicio=siguiente,
        duracion="1",
        nombre_cliente=nombre,
        telefono=telefono,
        cliente_id=reserva["cliente_id"],
        estado_pago="pendiente",
        monto_abonado=0,
        metodo_pago="Efectivo",
        registrado_por=session["usuario_id"],
    )
    if ok:
        msg = f"Se agregó 1 hora más para {nombre} ({formato_12h(siguiente)}). Queda pendiente de pago."
    elif "ya fue reservado" in msg:
        msg = f"La hora siguiente ({formato_12h(siguiente)}) ya está ocupada."
    flash(msg, "exito" if ok else "error")
    return redirect(destino)


@admin_bp.route("/administrador/pago/<int:reserva_id>", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio", permitir_empleado=True)
def cambiar_estado_pago_admin(reserva_id):
    """Registra un abono o el saldo final con su método de pago real."""
    dueno_id, negocio_empleado_id, _es_empleado = _contexto_operador()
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
        negocio_id=negocio_empleado_id,
    )
    flash(msg, "exito" if ok else "error")
    return redirect(_volver_agenda(cancha_id, fecha))


@admin_bp.route("/administrador/cancelar_reserva/<int:reserva_id>", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio", permitir_empleado=True)
def cancelar_reserva_admin(reserva_id):
    motivo = request.form.get("motivo", "").strip()
    cancha_id = request.form.get("cancha_id", "").strip()
    fecha = request.form.get("fecha", "").strip()

    destino_abono = request.form.get("destino_abono", "").strip() or None

    actor_rol = session.get("tipo_usuario", "administrador")
    ok, msg, reserva = cancelar_reserva(
        reserva_id, actor_rol, session["usuario_id"], motivo, destino_abono=destino_abono
    )
    if ok and destino_abono == "retener":
        msg = "Reserva cancelada. El abono quedó retenido en caja y el horario está libre."
    elif ok and destino_abono == "devolver":
        msg = "Reserva cancelada. La devolución del abono quedó registrada en caja y el horario está libre."
    if ok and reserva and reserva["origen"] != "admin" and reserva["usuario_id"] != session["usuario_id"]:
        texto_motivo = f" Motivo: {motivo}." if motivo else ""
        crear_notificacion(
            reserva["usuario_id"],
            "Reserva cancelada por la cancha",
            f"Tu turno en {reserva['nombre_cancha']} ({reserva['fecha']} · {formato_12h(reserva['hora'])}) fue cancelado.{texto_motivo}",
            "/mis_reservas?tab=historial",
            "reserva",
            ahora_colombia().isoformat(),
        )
    flash(msg, "exito" if ok else "error")
    return redirect(_volver_agenda(cancha_id, fecha))


@admin_bp.route("/administrador/no_asistio/<int:reserva_id>", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio", permitir_empleado=True)
def marcar_no_asistio_admin(reserva_id):
    """Marca la reserva como 'No asistió', libera el turno y suma una falla al cliente."""
    cancha_id = request.form.get("cancha_id", "").strip()
    fecha = request.form.get("fecha", "").strip()
    actor_rol = session.get("tipo_usuario", "administrador")
    ok, msg, _datos = marcar_no_asistio(reserva_id, actor_rol, session["usuario_id"])
    flash(msg, "exito" if ok else "error")
    return redirect(_volver_agenda(cancha_id, fecha))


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

    error_fecha = _error_turno_futuro(fecha, hora, cancha_id=int(cancha_id))
    if error_fecha:
        flash(error_fecha, "error")
        return redirect(_volver_agenda(int(cancha_id), fecha))

    motivo = request.form.get("motivo", "").strip()[:60]
    ok, msg = alternar_bloqueo_turno(int(cancha_id), fecha, hora, dueno_id, motivo=motivo)
    flash(msg, "exito" if ok else "error")
    return redirect(_volver_agenda(int(cancha_id), fecha))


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

    destino = _volver_agenda(cancha_id_raw, fecha_desde)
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
    # Horas a bloquear en cada cancha, en el orden de su día operativo: si el negocio
    # cierra de madrugada, "de 10 PM a 2 AM" incluye 22, 23, 00 y 01.
    horas_por_cancha = {}
    for cancha_id_c in ids_canchas:
        apertura, cierre = negocio_horario(cancha_id=cancha_id_c)
        op_desde = minutos_operativos(hora_desde, apertura, cierre)
        op_hasta = minutos_operativos(hora_hasta, apertura, cierre)
        if op_hasta < op_desde:
            op_desde, op_hasta = op_hasta, op_desde
        horas_por_cancha[cancha_id_c] = [
            h for h in horas_del_horario(apertura, cierre, HORAS_POR_DEFECTO)
            if op_desde <= minutos_operativos(h, apertura, cierre) <= op_hasta
        ]
    horas = []
    for lista in horas_por_cancha.values():
        horas.extend(h for h in lista if h not in horas)
    if not horas:
        flash("Esas horas están fuera del horario de atención.", "error")
        return redirect(destino)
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
                for hora in horas_por_cancha[cancha_id_c]:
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
            SELECT reservas.id, reservas.cancha_id, reservas.fecha, reservas.hora,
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
              AND reservas.estado IN ('confirmada','pendiente')
            ORDER BY reservas.fecha ASC, reservas.hora ASC
            """,
            ids_canchas + [desde_dt.isoformat(), hasta_dt.isoformat()],
        ).fetchall()
        afectadas = [r for r in afectadas if r["hora"] in horas_por_cancha.get(r["cancha_id"], ())]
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
        complejo = reserva["negocio_nombre"] or reserva["cancha_nombre"] or "Golero"
        texto = (
            f"Hola {nombre}, te escribimos de {complejo}. "
            f"Por {motivo.lower()} tu turno del {reserva['fecha']} a las {formato_12h(reserva['hora'])} "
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
    return redirect(_volver_agenda(canchas[0]["id"], desde_dt.isoformat()))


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

    try:
        inicio_dt = date.fromisoformat(fecha_inicio)
    except ValueError:
        flash("La fecha de inicio de la reserva fija no es válida.", "error")
        return redirect(url_for("admin.panel_administrador", cancha_id=int(cancha_id)))
    # Una fija no puede empezar en el pasado: arranca hoy como muy pronto.
    fecha_inicio = max(inicio_dt, hoy_colombia()).isoformat()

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
