"""Punto de entrada principal de Ready Match (Flask + SQLite + PWA)."""

import os

from flask import Flask, flash, jsonify, redirect, request, url_for

from config import TAMANO_MAX_ARCHIVO, cargar_archivo_env, obtener_codigo_admin, obtener_secret_key
from db.connection import crear_tablas, obtener_conexion
from maps_util import extraer_coordenadas_google_maps
from media import clase_deporte, formatear_precio, partes_fecha_calendario
from routes import registrar_rutas
from security import campo_csrf_html, obtener_token_csrf, validar_csrf_peticion

cargar_archivo_env()

app = Flask(__name__)

# Seguridad de sesión y carga de archivos (sin secretos fijos en el código)
app.secret_key = obtener_secret_key()
obtener_codigo_admin()  # Advierte al arrancar si falta CODIGO_ADMIN_RM en .env
app.config["MAX_CONTENT_LENGTH"] = TAMANO_MAX_ARCHIVO
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"



def _migrar_coordenadas_existentes():
    """Al arrancar: revisar negocios con maps_url pero latitud/longitud nulas, extraer coords y actualizar BD."""
    try:
        conexion = obtener_conexion()
        try:
            filas = conexion.execute(
                "SELECT id, maps_url FROM negocios "
                "WHERE maps_url IS NOT NULL AND TRIM(maps_url) != '' AND (latitud IS NULL OR longitud IS NULL)"
            ).fetchall()
            for f in filas:
                lat, lng = extraer_coordenadas_google_maps(f["maps_url"])
                if lat is not None and lng is not None:
                    conexion.execute(
                        "UPDATE negocios SET latitud = ?, longitud = ? WHERE id = ?", (lat, lng, f["id"])
                    )
            conexion.commit()
        finally:
            conexion.close()
    except Exception:
        pass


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


# Inicialización no destructiva de tablas SQLite
crear_tablas()

# Migración segura (app context + try/except): extraer coordenadas de Google Maps para negocios existentes
with app.app_context():
    try:
        _migrar_coordenadas_existentes()
    except Exception:
        pass

# Filtros y utilidades globales para plantillas
app.jinja_env.filters["precio_cop"] = formatear_precio
app.jinja_env.filters["clase_deporte"] = clase_deporte
app.jinja_env.filters["fecha_cal"] = partes_fecha_calendario
app.jinja_env.filters["formato_12h"] = formato_12h
app.jinja_env.globals["csrf_input"] = campo_csrf_html
app.jinja_env.globals["csrf_token"] = obtener_token_csrf
app.extraer_coordenadas_google_maps = extraer_coordenadas_google_maps


@app.before_request
def proteger_csrf():
    """Valida el token CSRF en toda solicitud POST."""
    if request.method == "POST" and not validar_csrf_peticion():
        if request.path.startswith("/api/"):
            return jsonify({"ok": False, "error": "Token CSRF inválido"}), 403
        flash("La sesión del formulario expiró. Inténtalo de nuevo.", "error")
        return redirect(request.referrer or url_for("inicio.inicio"))
    return None


@app.after_request
def encabezados_seguridad(respuesta):
    """Agrega cabeceras HTTP de protección básica."""
    respuesta.headers.setdefault("X-Content-Type-Options", "nosniff")
    respuesta.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    respuesta.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return respuesta


@app.errorhandler(404)
def pagina_no_encontrada(_error):
    flash("La pantalla solicitada no existe.", "error")
    return redirect(url_for("inicio.inicio"))


@app.errorhandler(413)
def archivo_demasiado_grande(_error):
    flash("La imagen supera el límite permitido de 5 MB.", "error")
    return redirect(request.referrer or url_for("inicio.inicio"))


registrar_rutas(app)


if __name__ == "__main__":
    # FLASK_DEBUG desactivado por defecto
    modo_debug = os.environ.get("FLASK_DEBUG", "0") == "1"
    app.run(debug=modo_debug)
