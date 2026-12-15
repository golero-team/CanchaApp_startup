"""Fábrica de la aplicación Ready Match."""

import os

from flask import Flask, flash, jsonify, redirect, request, url_for

from CanchaApp.config import TAMANO_MAX_ARCHIVO, cargar_archivo_env, obtener_secret_key
from CanchaApp.media import clase_deporte, formatear_precio, partes_fecha_calendario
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


def formato_12h(valor):
    """Convierte una hora interna ``HH:MM`` (24h) a texto legible ``H:MM AM/PM``.

    En la base de datos y en los ``value`` de los formularios se conserva siempre
    el formato de 24 horas. Este filtro se usa únicamente para mostrar la hora
    al usuario. Si el valor no es una hora válida se devuelve tal cual para no
    romper textos ya formateados (por ejemplo ``—``).
    """
    if valor is None:
        return ""
    texto = str(valor).strip()
    if not texto:
        return ""
    partes = texto.split(":")
    if len(partes) < 2:
        return texto
    try:
        hora = int(partes[0])
        minuto = int(str(partes[1])[:2])
    except (TypeError, ValueError):
        return texto
    if not (0 <= hora <= 23 and 0 <= minuto <= 59):
        return texto
    sufijo = "AM" if hora < 12 else "PM"
    hora_12 = hora % 12 or 12
    return f"{hora_12}:{minuto:02d} {sufijo}"


def proteger_csrf():
    """Valida el token CSRF en toda solicitud POST."""
    if request.method == "POST" and not validar_csrf_peticion():
        if request.path.startswith("/api/"):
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


