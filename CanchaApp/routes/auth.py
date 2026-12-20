"""Blueprint de autenticación: registro (con celular), login, recuperación y cierre de sesión."""

from datetime import timedelta
import secrets
from CanchaApp.db import errors as sqlite3

from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from CanchaApp.config import ahora_colombia, normalizar_celular_colombiano, obtener_codigo_admin
from CanchaApp.db.agenda import generar_reservas_fijas_pendientes
from CanchaApp.db.usuarios import (
    actualizar_contrasena_usuario,
    buscar_usuario_por_cedula,
    buscar_usuario_por_correo,
    es_correo_interno,
    guardar_codigo_recuperacion,
    verificar_codigo_recuperacion,
    registrar_usuario,
)
from CanchaApp.google_auth import ErrorGoogle, google_configurado, perfil_desde_codigo, url_autorizacion
from CanchaApp.mailer import enviar_correo_recuperacion

auth_bp = Blueprint("auth", __name__)


@auth_bp.context_processor
def _datos_google():
    """El botón "Continuar con Google" solo aparece si hay credenciales configuradas."""
    return {"google_activo": google_configurado()}


def _render_registro(campo_error=None, mensaje_error=None):
    """Re-renderiza el registro conservando los valores no sensibles ya escritos.

    No se vuelven a pintar contraseñas ni códigos de administrador en el HTML
    por seguridad; el foco y el aviso se colocan en el campo que falló.
    """
    return render_template(
        "registro.html",
        datos=request.form,
        campo_error=campo_error,
        mensaje_error=mensaje_error,
    )


def _empleado_desactivado(usuario):
    activo = usuario["activo"] if usuario["activo"] is not None else 1
    return usuario["tipo_usuario"] == "empleado" and not activo


def _iniciar_sesion(usuario):
    """Abre la sesión del usuario (correo/contraseña o Google) y lo lleva a su inicio."""
    tipo = usuario["tipo_usuario"]
    csrf_actual = session.get("_csrf_token")
    session.clear()
    if csrf_actual:
        session["_csrf_token"] = csrf_actual

    session["usuario_id"] = usuario["id"]
    session["usuario_nombre"] = usuario["nombre"]
    session["tipo_usuario"] = tipo
    session["usuario_foto"] = usuario["foto"]

    flash(f"Hola, {usuario['nombre']}.", "exito")
    if tipo == "administrador":
        # Genera reservas fijas pendientes al iniciar sesión (idempotente)
        generar_reservas_fijas_pendientes(administrador_id=usuario["id"])
        return redirect(url_for("admin.panel_administrador"))
    if tipo == "empleado":
        # El empleado opera la agenda del negocio, no administra el negocio.
        from CanchaApp.db.usuarios import obtener_dueno_y_negocio_empleado

        dueno_id, negocio_id = obtener_dueno_y_negocio_empleado(usuario["id"])
        session["negocio_id"] = negocio_id
        session["dueno_id"] = dueno_id
        return redirect(url_for("admin.panel_administrador"))
    return redirect(url_for("inicio.inicio"))


@auth_bp.route("/registro", methods=["GET", "POST"])
def registro():
    if request.method == "POST":
        nombre = request.form.get("nombre", "").strip()
        correo = request.form.get("correo", "").strip().lower()
        telefono_raw = request.form.get("telefono", "").strip()
        contrasena = request.form.get("contrasena", "")
        tipo_usuario = request.form.get("tipo_usuario", "")
        codigo_admin = request.form.get("codigo_admin", "").strip()

        if not nombre:
            return _render_registro("nombre", "Escribe tu nombre completo.")
        if len(nombre) < 2:
            return _render_registro("nombre", "El nombre debe tener al menos 2 caracteres.")
        if not correo:
            return _render_registro("correo", "Escribe tu correo electrónico.")
        if "@" not in correo or "." not in correo:
            return _render_registro("correo", "Ingresa un correo electrónico válido.")
        if not contrasena:
            return _render_registro("contrasena", "Escribe una contraseña.")
        if len(contrasena) < 6:
            return _render_registro("contrasena", "La contraseña debe tener al menos 6 caracteres.")
        if not tipo_usuario:
            return _render_registro("tipo_usuario", "Selecciona el tipo de cuenta.")
        if tipo_usuario not in ("jugador", "administrador"):
            return _render_registro("tipo_usuario", "Tipo de usuario no válido.")

        telefono = ""
        if telefono_raw:
            telefono = normalizar_celular_colombiano(telefono_raw)
            if not telefono:
                return _render_registro(
                    "telefono",
                    "Ingresa un celular colombiano válido (10 dígitos, empieza por 3).",
                )

        if tipo_usuario == "administrador":
            codigo_esperado = obtener_codigo_admin()
            if not codigo_esperado:
                return _render_registro(
                    "codigo_admin",
                    "El registro de administradores no está habilitado en el servidor (.env).",
                )
            if not codigo_admin:
                return _render_registro("codigo_admin", "Ingresa el código de administrador.")
            if not secrets.compare_digest(codigo_admin, codigo_esperado):
                return _render_registro("codigo_admin", "Código de administrador incorrecto.")

        if buscar_usuario_por_correo(correo):
            return _render_registro(
                "correo",
                "Este correo electrónico ya está registrado. Inicia sesión o utiliza otro.",
            )

        try:
            registrar_usuario(nombre, correo, generate_password_hash(contrasena), tipo_usuario, telefono)
        except sqlite3.IntegrityError:
            # Carrera: otro registro creó el correo entre la verificación y el INSERT
            return _render_registro(
                "correo",
                "Este correo electrónico ya está registrado. Inicia sesión o utiliza otro.",
            )

        flash("Cuenta creada con éxito. Inicia sesión para entrar.", "exito")
        return redirect(url_for("auth.login"))

    return _render_registro()


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        correo = request.form.get("correo", "").strip().lower()
        contrasena = request.form.get("contrasena", "")

        if not correo:
            return render_template(
                "login.html", datos=request.form, campo_error="correo",
                mensaje_error="Ingresa tu correo o tu cédula.",
            )
        if not contrasena:
            return render_template(
                "login.html", datos=request.form, campo_error="contrasena",
                mensaje_error="Ingresa tu contraseña.",
            )

        # Sin "@" se toma como cédula (empleados que entran con cédula y contraseña).
        if "@" in correo:
            usuario = buscar_usuario_por_correo(correo)
        else:
            usuario = buscar_usuario_por_cedula(correo)
        if usuario and check_password_hash(usuario["contrasena"], contrasena):
            # Cuenta de empleado desactivada por el dueño: no puede iniciar sesión.
            if _empleado_desactivado(usuario):
                return render_template(
                    "login.html", datos=request.form, campo_error="correo",
                    mensaje_error="Tu cuenta de empleado está desactivada. Contacta al dueño del negocio.",
                )

            return _iniciar_sesion(usuario)

        return render_template(
            "login.html", datos=request.form, campo_error="contrasena",
            mensaje_error="Correo/cédula o contraseña incorrectos.",
        )

    return render_template("login.html")


SEGUNDOS_ENTRE_CODIGOS = 60
MINUTOS_VIGENCIA_CODIGO = 15


def _fecha_expira(usuario):
    from datetime import datetime

    try:
        expira = datetime.fromisoformat(usuario["codigo_expira"] or "")
    except (TypeError, ValueError):
        return None
    ahora = ahora_colombia()
    return expira if expira.tzinfo else expira.replace(tzinfo=ahora.tzinfo)


def _codigo_vencido(usuario):
    expira = _fecha_expira(usuario)
    return expira is None or ahora_colombia() > expira


def _codigo_pedido_hace_poco(usuario):
    """Evita reenviar códigos sin parar: uno nuevo solo cada SEGUNDOS_ENTRE_CODIGOS."""
    if not usuario["codigo_recuperacion"]:
        return False
    expira = _fecha_expira(usuario)
    if expira is None:
        return False
    emitido = expira - timedelta(minutes=MINUTOS_VIGENCIA_CODIGO)
    return (ahora_colombia() - emitido).total_seconds() < SEGUNDOS_ENTRE_CODIGOS


@auth_bp.route("/olvide_contrasena", methods=["GET", "POST"])
def olvide_contrasena():
    if request.method == "POST":
        correo = request.form.get("correo", "").strip().lower()
        if not correo or "@" not in correo or "." not in correo:
            flash("Ingresa un correo electrónico válido.", "error")
            return render_template("olvide_contrasena.html")

        # El correo de relleno de un empleado sin correo nunca recibe códigos:
        # ese empleado debe pedirle ayuda al dueño del negocio.
        usuario = None if es_correo_interno(correo) else buscar_usuario_por_correo(correo)
        if usuario and not _codigo_pedido_hace_poco(usuario):
            codigo = str(secrets.randbelow(900000) + 100000)
            fecha_expira = (ahora_colombia() + timedelta(minutes=MINUTOS_VIGENCIA_CODIGO)).isoformat()
            guardar_codigo_recuperacion(usuario["id"], codigo, fecha_expira)
            enviar_correo_recuperacion(correo, codigo)

        session["correo_recuperacion"] = correo
        flash("Si el correo está registrado, enviamos un código de 6 dígitos.", "exito")
        return redirect(url_for("auth.restablecer_contrasena"))

    return render_template("olvide_contrasena.html")


@auth_bp.route("/restablecer_contrasena", methods=["GET", "POST"])
def restablecer_contrasena():
    correo_sugerido = session.get("correo_recuperacion", "")

    if request.method == "POST":
        correo = request.form.get("correo", "").strip().lower()
        codigo = request.form.get("codigo", "").strip()
        nueva = request.form.get("nueva_contrasena", "")
        confirmar = request.form.get("confirmar_contrasena", "")

        if not correo or not codigo or not nueva or not confirmar:
            flash("Completa todos los campos.", "error")
            return render_template("restablecer_contrasena.html", correo=correo)

        if len(nueva) < 6:
            flash("La nueva contraseña debe tener al menos 6 caracteres.", "error")
            return render_template("restablecer_contrasena.html", correo=correo)

        if nueva != confirmar:
            flash("Las contraseñas no coinciden.", "error")
            return render_template("restablecer_contrasena.html", correo=correo)

        usuario = buscar_usuario_por_correo(correo)
        if not usuario or not usuario["codigo_recuperacion"]:
            flash("Correo o código incorrecto.", "error")
            return render_template("restablecer_contrasena.html", correo=correo)

        if _codigo_vencido(usuario):
            flash("El código ha vencido. Solicita uno nuevo.", "error")
            return redirect(url_for("auth.olvide_contrasena"))

        resultado = verificar_codigo_recuperacion(usuario["id"], codigo)
        if resultado == "bloqueado":
            flash("Demasiados intentos con ese código. Solicita uno nuevo.", "error")
            return redirect(url_for("auth.olvide_contrasena"))
        if resultado != "ok":
            flash("Correo o código incorrecto.", "error")
            return render_template("restablecer_contrasena.html", correo=correo)

        actualizar_contrasena_usuario(usuario["id"], generate_password_hash(nueva))
        session.pop("correo_recuperacion", None)
        flash("Contraseña actualizada. Ya puedes iniciar sesión.", "exito")
        return redirect(url_for("auth.login"))

    return render_template("restablecer_contrasena.html", correo=correo_sugerido)


# ---------------------------------------------------------------------------
# Inicio de sesión con Google
# ---------------------------------------------------------------------------

def _url_retorno_google():
    return url_for("auth.google_callback", _external=True)


@auth_bp.route("/auth/google")
def google_inicio():
    if not google_configurado():
        flash("El inicio de sesión con Google no está disponible por ahora.", "error")
        return redirect(url_for("auth.login"))
    session["google_state"] = secrets.token_urlsafe(24)
    session["google_nonce"] = secrets.token_urlsafe(24)
    return redirect(url_autorizacion(_url_retorno_google(), session["google_state"], session["google_nonce"]))


@auth_bp.route("/auth/google/callback")
def google_callback():
    state_esperado = session.pop("google_state", None)
    nonce_esperado = session.pop("google_nonce", None)
    if request.args.get("error"):
        flash("Cancelaste el inicio de sesión con Google.", "error")
        return redirect(url_for("auth.login"))
    state = request.args.get("state", "")
    code = request.args.get("code", "")
    if not state_esperado or not code or not secrets.compare_digest(state, state_esperado):
        flash("No pudimos validar el inicio con Google. Inténtalo de nuevo.", "error")
        return redirect(url_for("auth.login"))
    try:
        perfil = perfil_desde_codigo(code, _url_retorno_google(), nonce_esperado)
    except ErrorGoogle as error:
        flash(str(error), "error")
        return redirect(url_for("auth.login"))

    usuario = buscar_usuario_por_correo(perfil["correo"])
    if usuario:
        # Ya tiene cuenta con ese correo (Google lo verificó): entra directo.
        if _empleado_desactivado(usuario):
            flash("Tu cuenta de empleado está desactivada. Contacta al dueño del negocio.", "error")
            return redirect(url_for("auth.login"))
        return _iniciar_sesion(usuario)

    # Primera vez: falta saber si es jugador o negocio.
    session["google_pendiente"] = perfil
    return redirect(url_for("auth.registro_google"))


def _render_registro_google(perfil, campo_error=None, mensaje_error=None):
    return render_template(
        "registro_google.html",
        perfil=perfil,
        datos=request.form,
        campo_error=campo_error,
        mensaje_error=mensaje_error,
    )


@auth_bp.route("/registro/google", methods=["GET", "POST"])
def registro_google():
    perfil = session.get("google_pendiente")
    if not perfil:
        return redirect(url_for("auth.login"))

    if request.method == "POST":
        nombre = request.form.get("nombre", "").strip()
        telefono_raw = request.form.get("telefono", "").strip()
        tipo_usuario = request.form.get("tipo_usuario", "")
        codigo_admin = request.form.get("codigo_admin", "").strip()

        if len(nombre) < 2:
            return _render_registro_google(perfil, "nombre", "Escribe tu nombre completo.")
        if tipo_usuario not in ("jugador", "administrador"):
            return _render_registro_google(perfil, "tipo_usuario", "Elige si eres jugador o negocio.")

        telefono = ""
        if telefono_raw:
            telefono = normalizar_celular_colombiano(telefono_raw)
            if not telefono:
                return _render_registro_google(
                    perfil, "telefono", "Ingresa un celular colombiano válido (10 dígitos, empieza por 3).",
                )

        if tipo_usuario == "administrador":
            codigo_esperado = obtener_codigo_admin()
            if not codigo_esperado:
                return _render_registro_google(
                    perfil, "codigo_admin", "El registro de negocios no está habilitado en el servidor.",
                )
            if not codigo_admin:
                return _render_registro_google(perfil, "codigo_admin", "Ingresa el código de negocio.")
            if not secrets.compare_digest(codigo_admin, codigo_esperado):
                return _render_registro_google(perfil, "codigo_admin", "Código de negocio incorrecto.")

        usuario = buscar_usuario_por_correo(perfil["correo"])
        if not usuario:
            # Contraseña aleatoria que nadie conoce: entra con Google, o la cambia
            # luego con "¿Olvidaste tu contraseña?" si quiere entrar con correo.
            clave_aleatoria = generate_password_hash(secrets.token_urlsafe(32))
            try:
                registrar_usuario(nombre, perfil["correo"], clave_aleatoria, tipo_usuario, telefono)
            except sqlite3.IntegrityError:
                pass  # Otro registro con el mismo correo terminó primero.
            usuario = buscar_usuario_por_correo(perfil["correo"])
        session.pop("google_pendiente", None)
        return _iniciar_sesion(usuario)

    return _render_registro_google(perfil)


@auth_bp.route("/cerrar_sesion")
def cerrar_sesion():
    session.clear()
    flash("Sesión cerrada.", "exito")
    return redirect(url_for("inicio.inicio"))
