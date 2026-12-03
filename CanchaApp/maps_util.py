"""Extracción de coordenadas (lat,lng) de enlaces de Google Maps (largos y cortos).

Función principal: `extraer_coordenadas_google_maps(url)` -> (latitud, longitud) o (None, None).

Soporta:
- Pin exacto del lugar:   `!3d<lat>!4d<lng>`
- Coordenadas de vista:   `@<lat>,<lng>`
- Query string:           `[?&](q|ll|destination)=<lat>,<lng>`
- Enlaces cortos:         `https://maps.app.goo.gl/...`, `https://goo.gl/maps/...`
    -> se sigue la redirección HTTP con `urllib.request`
       (`User-Agent: Mozilla/5.0`, `timeout=6`),
       se lee `response.geturl()` y se escanean los primeros 50 KB del HTML.
"""

import re
from urllib.request import Request, urlopen

# User-Agent estándar para no ser bloqueado por Google al resolver enlaces cortos.
_USER_AGENT = "Mozilla/5.0"

# Enlaces cortos de Google Maps que requieren resolver la redirección HTTP.
_ENLACES_CORTOS = ("maps.app.goo.gl", "goo.gl/maps", "g.co", "goo.gl")

# Cuántos bytes del HTML escanear en busca de coordenadas (primeros 50 KB).
_LIMITE_HTML = 50000

# --- Patrones de coordenadas, en ORDEN de prioridad ---
# 1) Pin exacto del lugar: !3d<lat>!4d<lng>
_RE_3D4D = re.compile(r"!3d(-?\d+(?:\.\d+)?)!4d(-?\d+(?:\.\d+)?)")
# 2) Coordenadas de vista: @<lat>,<lng>
_RE_AT = re.compile(r"@(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)")
# 3) Query string: [?&](q|ll|destination)=<lat>,<lng>   (también query/center/loc como extra)
_RE_Q = re.compile(
    r"[?&](?:q|query|ll|destination|center|daddr|saddr|loc)="
    r"(-?\d+(?:\.\d+)?)(?:,|%2C|%2c|\s)(-?\d+(?:\.\d+)?)"
)
# Fallback genérico (al final): ...=lat,lng o /lat,lng
_RE_COORDS_GENERIC = re.compile(r"[/=&?](-?\d+\.\d+),\s*(-?\d+\.\d+)")
_RE_PLACE_COORDS = re.compile(r"/place/(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)")


def _coord_valida(lat, lng):
    try:
        lat = float(lat)
        lng = float(lng)
    except (TypeError, ValueError):
        return None
    if -90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0:
        return lat, lng
    return None


def _extraer_de_texto(texto):
    """Aplica los patrones en orden sobre una URL o fragmento de HTML."""
    if not texto:
        return None
    texto = texto.replace("%2C", ",").replace("%2c", ",").replace("%20", " ")
    # 1) !3d!4d (pin exacto) -> 2) @lat,lng -> 3) ?q/ll/destination=lat,lng
    for patron in (_RE_3D4D, _RE_AT, _RE_Q, _RE_PLACE_COORDS, _RE_COORDS_GENERIC):
        m = patron.search(texto)
        if m:
            r = _coord_valida(m.group(1), m.group(2))
            if r:
                return r
    return None


def _es_enlace_corto(url):
    bajo = url.lower()
    return any(d in bajo for d in _ENLACES_CORTOS)


def _seguir_redireccion(url):
    """Sigue redirección HTTP del enlace corto; devuelve (url_final, cuerpo[0:50KB])."""
    try:
        req = Request(url, headers={"User-Agent": _USER_AGENT})
        with urlopen(req, timeout=6) as resp:
            final_url = resp.geturl() or url
            try:
                cuerpo = resp.read(_LIMITE_HTML).decode("utf-8", "ignore")
            except Exception:
                cuerpo = ""
            return final_url, cuerpo
    except Exception:
        return url, ""


def extraer_coordenadas_google_maps(maps_url):
    """
    Recibe cualquier enlace de Google Maps y devuelve (latitud, longitud) o (None, None).

    Orden:
      1. intento directo sobre la URL tal cual,
      2. si es enlace corto / sin coords, seguir redirección HTTP y re-analizar
         la URL final y los primeros 50 KB del HTML.
    """
    if not maps_url or not isinstance(maps_url, str):
        return None, None
    url = maps_url.strip()
    if not url:
        return None, None

    # 1) intento directo sobre la URL tal cual
    directo = _extraer_de_texto(url)
    if directo:
        return directo

    # 2) enlace corto / sin coordenadas: seguir redirección HTTP (timeout=6, UA Mozilla/5.0)
    if url.lower().startswith(("http://", "https://")):
        final_url, cuerpo = _seguir_redireccion(url)
        r = _extraer_de_texto(final_url)
        if r:
            return r
        r = _extraer_de_texto(cuerpo[:_LIMITE_HTML])
        if r:
            return r

    return None, None
