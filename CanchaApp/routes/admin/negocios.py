"""Vistas administrativas: negocios."""

from datetime import date, timedelta

from flask import flash, redirect, render_template, request, session, url_for

from CanchaApp.config import (
    DEPORTES_CATALOGO,
    DIAS_SEMANA,
    HORAS_DISPONIBLES,
    METODOS_PAGO,
    MODALIDADES_POR_DEPORTE,
    TIPOS_CANCHA,
    ahora_colombia,
    hoy_colombia,
)
from CanchaApp.db.agenda import (
    generar_reservas_fijas_pendientes,
    obtener_recordatorios_admin,
    sugerir_clientes_admin,
)
from CanchaApp.db.caja import obtener_cierre_caja, obtener_resumen_operativo
from CanchaApp.db.canchas import obtener_agenda_dia, obtener_parrilla_horaria
from CanchaApp.db.connection import obtener_conexion
from CanchaApp.db.negocios import (
    actualizar_negocio,
    crear_negocio,
    eliminar_negocio,
    obtener_negocio_por_id,
    obtener_negocios_por_administrador,
)
from CanchaApp.db.usuarios import listar_empleados
from CanchaApp.maps_util import extraer_coordenadas_google_maps
from CanchaApp.media import guardar_imagen_subida
from CanchaApp.security import requiere_dueno, requiere_rol

from .common import (
    ABREV_DIA,
    _campo_error_negocio,
    _canchas_activas,
    _canchas_del_operador,
    _construir_canchas_detalle,
    _contexto_operador,
    _contexto_panel_negocio,
    _lat_extraida_o_manual,
    _leer_formulario_negocio,
    _lng_extraida_o_manual,
    _negocio_propio_o_redirect,
    _validar_horario_negocio,
    admin_bp,
)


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

    # Vista General: resumen operativo de HOY visible al entrar (sin submenús).
    vista_general = None
    if tab_activo == "agenda" and not cancha_activa and canchas_activas:
        vista_general = obtener_resumen_operativo(admin_id, fecha_hoy, hora_actual, negocio_id=negocio_empleado_id)
        caja_hoy = obtener_cierre_caja(
            admin_id, fecha_hoy, negocio_id=negocio_empleado_id,
            registrado_por=session["usuario_id"] if es_empleado else None,
        )
        vista_general["recibido_hoy"] = caja_hoy["neto_caja"]
        vista_general["saldo_pendiente"] = caja_hoy["saldo_pendiente"]
        vista_general["movimientos"] = caja_hoy["movimientos"][:5]

    # Choques pendientes de confirmación si el admin intentó crear una reserva fija con fechas ocupadas
    choques_fija = session.pop("choques_fija_pendiente", None)
    bloqueo_masivo_resultado = session.pop("bloqueo_masivo_resultado", None)

    return render_template(
        "administrador.html",
        tab_activo=tab_activo,
        vista=vista,
        vista_general=vista_general,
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
