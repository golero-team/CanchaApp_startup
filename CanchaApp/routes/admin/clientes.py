"""Vistas administrativas: clientes."""

from flask import flash, redirect, render_template, request, session, url_for
from werkzeug.security import generate_password_hash

from CanchaApp.config import normalizar_celular_colombiano
from CanchaApp.db.agenda import (
    generar_reservas_fijas_pendientes,
    marcar_recordatorio_enviado,
    obtener_clientes_frecuentes,
    obtener_detalle_cliente,
    obtener_recordatorios_admin,
)
from CanchaApp.db.canchas import perdonar_red_flag
from CanchaApp.db.personal import crear_ficha_para_empleado, reflejar_activo_de_usuario
from CanchaApp.db.usuarios import alternar_activo_empleado, crear_empleado, normalizar_cedula
from CanchaApp.security import requiere_dueno, requiere_rol

from .common import _contexto_operador, admin_bp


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
    # Un empleado solo ve el historial del cliente en su propio negocio.
    info, reservas = obtener_detalle_cliente(dueno_id, clave, negocio_id=negocio_empleado_id)
    if not info:
        flash("Cliente no encontrado en tus canchas.", "error")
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


@admin_bp.route("/administrador/equipo/crear", methods=["POST"])
@requiere_dueno(destino_error="inicio.inicio")
def crear_empleado_admin():
    """Crea una cuenta de empleado vinculada a uno de los negocios del dueño."""
    nombre = request.form.get("nombre", "").strip()
    cedula = normalizar_cedula(request.form.get("cedula", ""))
    correo = request.form.get("correo", "").strip().lower()
    telefono_raw = request.form.get("telefono", "").strip()
    contrasena = request.form.get("contrasena", "")
    negocio_id = request.form.get("negocio_id", "").strip()

    volver = redirect(url_for("admin.panel_administrador", tab="equipo"))
    if len(nombre) < 2:
        flash("Escribe el nombre del empleado.", "error")
        return volver
    if not cedula:
        flash("Ingresa la cédula del empleado (solo números, entre 5 y 12 dígitos).", "error")
        return volver
    if correo and ("@" not in correo or "." not in correo):
        flash("El correo del empleado no es válido. Corrígelo o déjalo vacío.", "error")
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

    empleado_id, error = crear_empleado(
        int(negocio_id),
        session["usuario_id"],
        nombre,
        cedula,
        generate_password_hash(contrasena),
        telefono,
        correo,
    )
    if error:
        flash(error, "error")
    else:
        # Aparece de una vez en Nómina; los datos de pago se completan allá.
        crear_ficha_para_empleado(empleado_id, session["usuario_id"])
        flash(f"Empleado '{nombre}' creado. Ya puede iniciar sesión con su cédula y contraseña. "
              "Completa sus datos de pago en Nómina (Equipo > Nómina).", "exito")
    return volver


@admin_bp.route("/administrador/equipo/<int:empleado_id>/toggle", methods=["POST"])
@requiere_dueno(destino_error="inicio.inicio")
def alternar_empleado_admin(empleado_id):
    """Activa o desactiva una cuenta de empleado del dueño."""
    ok, estado, msg = alternar_activo_empleado(empleado_id, session["usuario_id"])
    if ok:
        reflejar_activo_de_usuario(empleado_id, session["usuario_id"], estado)
    flash(msg, "exito" if ok else "error")
    return redirect(url_for("admin.panel_administrador", tab="equipo"))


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
