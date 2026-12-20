"""Vistas administrativas: canchas."""

from flask import flash, redirect, render_template, request, session, url_for

from CanchaApp.config import hoy_colombia
from CanchaApp.db.canchas import (
    actualizar_cancha,
    alternar_cancha_activa,
    crear_cancha,
    crear_tarifa_cancha,
    eliminar_cancha,
    eliminar_foto_cancha,
    eliminar_tarifa_cancha,
    obtener_cancha_por_id,
)
from CanchaApp.db.connection import obtener_conexion
from CanchaApp.db.negocios import obtener_negocio_por_id
from CanchaApp.security import requiere_dueno, requiere_rol

from .common import (
    _construir_canchas_detalle,
    _guardar_fotos_extra,
    _leer_formulario_cancha,
    _negocio_propio_o_redirect,
    admin_bp,
)


def _volver_seguro(defecto):
    """Regresa a la página indicada en el formulario solo si es una ruta interna del panel."""
    volver = (request.form.get("volver") or "").strip()
    if volver.startswith(("/administrador/cancha/", "/owner/negocio/", "/administrador/negocio/")) and "//" not in volver:
        return redirect(volver)
    return redirect(defecto)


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
        return _volver_seguro(url_for("admin.panel_negocio", negocio_id=negocio_id))

    nuevo = alternar_cancha_activa(cancha_id, admin_id)
    flash("Cancha activada." if nuevo else "Cancha desactivada.", "exito")
    return _volver_seguro(url_for("admin.panel_negocio", negocio_id=negocio_id))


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
    return _volver_seguro(url_for("admin.panel_administrador", tab="canchas"))


@admin_bp.route("/administrador/tarifas/eliminar/<int:tarifa_id>", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio")
def eliminar_tarifa_admin(tarifa_id):
    if eliminar_tarifa_cancha(tarifa_id, session["usuario_id"]):
        flash("Tarifa eliminada.", "exito")
    else:
        flash("No se pudo eliminar esa tarifa.", "error")
    return _volver_seguro(url_for("admin.panel_administrador", tab="canchas"))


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
    flash(f"Cancha '{datos['nombre']}' actualizada. Las reservas ya creadas conservan su precio.", "exito")
    return _volver_seguro(url_for("admin.panel_administrador", tab="canchas"))


@admin_bp.route("/administrador/eliminar_cancha/<int:cancha_id>", methods=["POST"])
@requiere_rol("administrador", destino_error="inicio.inicio")
def eliminar_cancha_admin(cancha_id):
    if eliminar_cancha(cancha_id, session["usuario_id"]):
        flash("Cancha eliminada.", "exito")
    else:
        flash("No puedes eliminar una cancha que no te pertenece.", "error")
    return redirect(url_for("admin.panel_administrador", tab="canchas"))


@admin_bp.route("/administrador/cancha/<int:cancha_id>")
@requiere_dueno(destino_error="inicio.inicio")
def perfil_cancha_admin(cancha_id):
    """Perfil de una cancha del dueño: datos, tarifas por franja, fotos y próximas reservas."""
    admin_id = session["usuario_id"]
    cancha = obtener_cancha_por_id(cancha_id)
    if not cancha or cancha["administrador_id"] != admin_id:
        flash("No puedes ver una cancha que no te pertenece.", "error")
        return redirect(url_for("admin.panel_administrador", tab="canchas"))
    item = _construir_canchas_detalle(admin_id, [cancha])[0]
    negocio = obtener_negocio_por_id(cancha["negocio_id"]) if cancha["negocio_id"] else None
    hoy = hoy_colombia().isoformat()
    conexion = obtener_conexion()
    proximas = conexion.execute(
        """
        SELECT id, fecha, hora, estado_pago, precio_aplicado,
               COALESCE(NULLIF(cliente_nombre, ''), NULLIF(nombre_reserva, ''), 'Cliente') AS cliente
        FROM reservas
        WHERE cancha_id = ? AND fecha >= ? AND estado IN ('confirmada', 'pendiente')
          AND COALESCE(es_bloqueo, 0) = 0
        ORDER BY fecha, hora LIMIT 10
        """,
        (cancha_id, hoy),
    ).fetchall()
    conexion.close()
    return render_template(
        "admin_cancha.html",
        item=item,
        c=cancha,
        negocio=negocio,
        proximas=proximas,
        fecha_hoy=hoy,
    )
