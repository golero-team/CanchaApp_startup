"""Fábrica de la aplicación Golero."""

import os

from flask import Flask, flash, jsonify, redirect, request, url_for

from CanchaApp.config import TAMANO_MAX_ARCHIVO, cargar_archivo_env, obtener_secret_key
from CanchaApp.media import clase_deporte, formatear_precio, partes_fecha_calendario
from CanchaApp.horas import formato_12h
from CanchaApp.security import campo_csrf_html, obtener_token_csrf, validar_csrf_peticion



def create_app(config=None):
    """Construye la app sin abrir conexiones ni modificar el esquema al importar."""
    cargar_archivo_env()
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=obtener_secret_key(),
        MAX_CONTENT_LENGTH=TAMANO_MAX_ARCHIVO,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE", "0") == "1",
    )
    if config:
        app.config.update(config)
    if os.environ.get("DETRAS_DE_PROXY", "0") == "1":
        # En Render la app recibe las peticiones a través de un proxy HTTPS.
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    from CanchaApp.db.engine import init_db
    from CanchaApp.cli import registrar_comandos
    from CanchaApp.routes import registrar_rutas

    init_db(app)
    registrar_comandos(app)
    registrar_rutas(app)
    app.jinja_env.filters.update(
        precio_cop=formatear_precio, clase_deporte=clase_deporte,
        fecha_cal=partes_fecha_calendario, formato_12h=formato_12h,
    )
    app.jinja_env.globals.update(csrf_input=campo_csrf_html, csrf_token=obtener_token_csrf)
    app.before_request(proteger_csrf)
    app.after_request(encabezados_seguridad)
    app.register_error_handler(404, pagina_no_encontrada)
    app.register_error_handler(413, archivo_demasiado_grande)
    return app


def proteger_csrf():
    """Valida el token CSRF en toda solicitud POST."""
    if request.method == "POST" and not validar_csrf_peticion():
        if request.path.startswith("/api/") or request.is_json:
            return jsonify({"ok": False, "error": "Token CSRF inválido"}), 403
        flash("La sesión del formulario expiró. Inténtalo de nuevo.", "error")
        return redirect(request.referrer or url_for("inicio.inicio"))
    return None


def encabezados_seguridad(respuesta):
    """Agrega cabeceras HTTP de protección básica."""
    respuesta.headers.setdefault("X-Content-Type-Options", "nosniff")
    respuesta.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    respuesta.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return respuesta


def pagina_no_encontrada(_error):
    flash("La pantalla solicitada no existe.", "error")
    return redirect(url_for("inicio.inicio"))


def archivo_demasiado_grande(_error):
    flash("La imagen supera el límite permitido de 5 MB.", "error")
    return redirect(request.referrer or url_for("inicio.inicio"))


