"""Inicio de sesión con Google (OpenID Connect, flujo con código de autorización).

No usa librerías extra: el código que devuelve Google se cambia por tokens
directamente con Google por HTTPS, así que el id_token recibido en esa respuesta
viene de Google y basta con revisar emisor, audiencia, vencimiento y nonce
(ver https://developers.google.com/identity/openid-connect/openid-connect#obtainuserinfo).

Variables de entorno: GOOGLE_CLIENT_ID y GOOGLE_CLIENT_SECRET. Si falta alguna,
el botón "Continuar con Google" no aparece.
"""

import base64
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

URL_AUTORIZAR = "https://accounts.google.com/o/oauth2/v2/auth"
URL_TOKEN = "https://oauth2.googleapis.com/token"
EMISORES_VALIDOS = {"accounts.google.com", "https://accounts.google.com"}


class ErrorGoogle(Exception):
    """Falla al validar la respuesta de Google."""


def credenciales_google():
    client_id = (os.environ.get("GOOGLE_CLIENT_ID") or "").strip()
    client_secret = (os.environ.get("GOOGLE_CLIENT_SECRET") or "").strip()
    return client_id, client_secret


def google_configurado():
    client_id, client_secret = credenciales_google()
    return bool(client_id and client_secret)


def url_autorizacion(redirect_uri, state, nonce):
    client_id, _ = credenciales_google()
    parametros = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "nonce": nonce,
        "prompt": "select_account",
    }
    return URL_AUTORIZAR + "?" + urllib.parse.urlencode(parametros)


def _pedir_tokens(code, redirect_uri):
    client_id, client_secret = credenciales_google()
    cuerpo = urllib.parse.urlencode({
        "code": code,
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }).encode()
    peticion = urllib.request.Request(
        URL_TOKEN, data=cuerpo, method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    try:
        with urllib.request.urlopen(peticion, timeout=10) as respuesta:
            return json.loads(respuesta.read().decode())
    except (urllib.error.URLError, TimeoutError, ValueError) as error:
        raise ErrorGoogle(f"No se pudo validar con Google: {error}") from error


def _leer_id_token(id_token):
    try:
        carga = id_token.split(".")[1]
        carga += "=" * (-len(carga) % 4)
        return json.loads(base64.urlsafe_b64decode(carga))
    except (AttributeError, IndexError, ValueError) as error:
        raise ErrorGoogle("Respuesta de Google no válida.") from error


def validar_datos_token(datos, nonce_esperado, ahora=None):
    """Revisa el contenido del id_token y devuelve {correo, nombre}."""
    client_id, _ = credenciales_google()
    ahora = time.time() if ahora is None else ahora
    if datos.get("iss") not in EMISORES_VALIDOS:
        raise ErrorGoogle("Emisor no válido.")
    if datos.get("aud") != client_id:
        raise ErrorGoogle("El token no es para esta app.")
    if float(datos.get("exp") or 0) < ahora:
        raise ErrorGoogle("El inicio de sesión con Google venció. Inténtalo de nuevo.")
    if not nonce_esperado or datos.get("nonce") != nonce_esperado:
        raise ErrorGoogle("La sesión de Google no coincide. Inténtalo de nuevo.")
    correo = (datos.get("email") or "").strip().lower()
    if not correo or datos.get("email_verified") not in (True, "true"):
        raise ErrorGoogle("Tu cuenta de Google no tiene un correo verificado.")
    nombre = (datos.get("name") or datos.get("given_name") or correo.split("@")[0]).strip()
    return {"correo": correo, "nombre": nombre[:80]}


def perfil_desde_codigo(code, redirect_uri, nonce_esperado):
    """Cambia el código de Google por el perfil (correo verificado y nombre)."""
    tokens = _pedir_tokens(code, redirect_uri)
    id_token = tokens.get("id_token")
    if not id_token:
        raise ErrorGoogle("Google no devolvió la identidad.")
    return validar_datos_token(_leer_id_token(id_token), nonce_esperado)
