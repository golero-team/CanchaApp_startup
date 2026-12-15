"""Seguridad y control de acceso: CSRF, decoradores de sesión/rol y redirecciones seguras."""

from functools import wraps
import secrets
from urllib.parse import urlparse

from flask import flash, redirect, request, session, url_for
from markupsafe import Markup


def obtener_token_csrf():
    """Genera o recupera el token CSRF vinculado a la sesión actual."""
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def campo_csrf_html():
    """Devuelve el campo oculto con el token CSRF para formularios POST."""
    token = obtener_token_csrf()
    return Markup(f'<input type="hidden" name="csrf_token" value="{token}">')


def validar_csrf_peticion():
    """Valida el token CSRF en peticiones POST (formulario o cabecera X-CSRF-Token)."""
    if request.method != "POST":
        return True
    token_sesion = session.get("_csrf_token", "")
    token_enviado = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token") or ""
    if not token_sesion or not token_enviado:
        return False
    return secrets.compare_digest(token_sesion, token_enviado)


def url_retorno_segura(fallback):
    """Permite redirigir a la ruta previa solo si pertenece al mismo host."""
    destino = request.form.get("next") or request.referrer or ""
    if destino:
        parseada = urlparse(destino)
        if not parseada.netloc and parseada.path.startswith("/") and not parseada.path.startswith("//"):
            return parseada.path + (f"?{parseada.query}" if parseada.query else "")
        if parseada.netloc == request.host and parseada.path.startswith("/"):
            return parseada.path + (f"?{parseada.query}" if parseada.query else "")
    return fallback


def requiere_login(mensaje="Debes iniciar sesión para continuar."):
    """Protege rutas privadas que requieren un usuario autenticado."""
    def decorador(vista):
        @wraps(vista)
        def envuelta(*args, **kwargs):
            if "usuario_id" not in session:
                flash(mensaje, "error")
                return redirect(url_for("auth.login"))
            return vista(*args, **kwargs)
        return envuelta
    return decorador


def _empleado_sigue_activo(usuario_id):
    """Verifica en BD que una cuenta de empleado no haya sido desactivada por el dueño."""
    try:
        from CanchaApp.db.connection import obtener_conexion

        conexion = obtener_conexion()
        fila = conexion.execute(
            "SELECT activo FROM usuarios WHERE id = ? AND tipo_usuario = 'empleado'",
            (usuario_id,),
        ).fetchone()
        conexion.close()
        return bool(fila and (fila["activo"] if fila["activo"] is not None else 1))
    except Exception:
        return False


def requiere_rol(rol_esperado, destino_error="inicio.inicio", mensaje=None, permitir_empleado=False):
    """Protege rutas restringidas por rol.

    Con permitir_empleado=True, un empleado activo puede operar las mismas rutas de agenda
    que el administrador, sin heredar la gestión del negocio ni de su equipo.
    """
    texto_error = mensaje or f"Esta sección es solo para perfil de {rol_esperado}."

    def decorador(vista):
        @wraps(vista)
        def envuelta(*args, **kwargs):
            if "usuario_id" not in session:
                flash("Debes iniciar sesión para continuar.", "error")
                return redirect(url_for("auth.login"))
            rol = session.get("tipo_usuario")
            if rol == rol_esperado:
                return vista(*args, **kwargs)
            if rol_esperado == "administrador" and permitir_empleado and rol == "empleado":
                if not _empleado_sigue_activo(session["usuario_id"]):
                    session.clear()
                    flash("Tu cuenta de empleado está desactivada. Contacta al dueño del negocio.", "error")
                    return redirect(url_for("auth.login"))
                return vista(*args, **kwargs)
            flash(texto_error, "error")
            return redirect(url_for(destino_error))
        return envuelta
    return decorador


def requiere_dueno(destino_error="inicio.inicio", mensaje=None):
    """Restringe una ruta al dueño del negocio (nunca a un empleado)."""
    texto_error = mensaje or "Esta acción es exclusiva del dueño del negocio."

    def decorador(vista):
        @wraps(vista)
        def envuelta(*args, **kwargs):
            if "usuario_id" not in session:
                flash("Debes iniciar sesión para continuar.", "error")
                return redirect(url_for("auth.login"))
            if session.get("tipo_usuario") != "administrador":
                flash(texto_error, "error")
                return redirect(url_for(destino_error))
            return vista(*args, **kwargs)
        return envuelta
    return decorador
