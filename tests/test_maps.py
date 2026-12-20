"""Enlace de Google Maps obligatorio al crear/editar negocio y extracción de coordenadas."""

import CanchaApp.maps_util as maps_util
from CanchaApp.db.connection import obtener_conexion
from CanchaApp.maps_util import es_enlace_google_maps, extraer_coordenadas_google_maps


def test_valida_solo_enlaces_de_google_maps():
    assert es_enlace_google_maps("https://maps.app.goo.gl/AbC123")
    assert es_enlace_google_maps("https://www.google.com/maps/place/X/@4.6,-74.1,17z")
    assert es_enlace_google_maps("https://www.google.com.co/maps?q=4.6,-74.1")
    assert es_enlace_google_maps("https://goo.gl/maps/AbC")
    assert not es_enlace_google_maps("https://evil.example/maps/@4.6,-74.1")
    assert not es_enlace_google_maps("https://maps.app.goo.gl.evil.example/a")
    assert not es_enlace_google_maps("https://www.google.com/search?q=cancha")
    assert not es_enlace_google_maps("javascript:alert(1)")


def test_extrae_pin_exacto_antes_que_la_vista():
    url = "https://www.google.com/maps/place/X/@4.60,-74.10,17z/data=!3m1!4b1!3d4.6123!4d-74.0712"
    assert extraer_coordenadas_google_maps(url) == (4.6123, -74.0712)


def test_enlace_corto_se_resuelve_en_el_servidor(monkeypatch):
    llamadas = []

    def falso(url):
        llamadas.append(url)
        return "https://www.google.com/maps/place/Cancha/@4.70,-74.05,17z/data=!3d4.7011!4d-74.0533", ""

    monkeypatch.setattr(maps_util, "_seguir_redireccion", falso)
    assert extraer_coordenadas_google_maps("https://maps.app.goo.gl/AbC123") == (4.7011, -74.0533)
    assert llamadas == ["https://maps.app.goo.gl/AbC123"]


def test_lee_estado_inicial_de_la_pagina(monkeypatch):
    html = ";window.APP_INITIALIZATION_STATE=[[[2500.1,-74.0533,4.7011],[0,0,0]]"
    monkeypatch.setattr(maps_util, "_seguir_redireccion", lambda url: ("https://www.google.com/maps?cid=1", html))
    assert extraer_coordenadas_google_maps("https://maps.app.goo.gl/X") == (4.7011, -74.0533)


def test_no_pide_paginas_a_sitios_que_no_son_google(monkeypatch):
    def prohibido(url):
        raise AssertionError("no debe hacer peticiones")

    monkeypatch.setattr(maps_util, "_seguir_redireccion", prohibido)
    assert extraer_coordenadas_google_maps("https://evil.example/algo") == (None, None)


def _cliente_dueno(app):
    client = app.test_client()
    with client.session_transaction() as session:
        session.update(usuario_id=1, tipo_usuario="administrador", nombre="Dueño", _csrf_token="t")
    return client


def _form(**extra):
    datos = {"csrf_token": "t", "nombre": "Mi Cancha", "direccion": "Calle 1", "telefono": "3001234567"}
    datos.update(extra)
    return datos


def _negocio(app, nombre):
    with app.app_context():
        c = obtener_conexion()
        fila = c.execute("SELECT maps_url, latitud, longitud FROM negocios WHERE nombre = ?", (nombre,)).fetchone()
        c.close()
        return fila


def test_crear_negocio_exige_enlace_de_maps(app):
    client = _cliente_dueno(app)
    r = client.post("/administrador/negocios/crear", data=_form(), follow_redirects=True)
    assert "Pega el enlace de Google Maps".encode() in r.data
    assert _negocio(app, "Mi Cancha") is None

    r = client.post("/administrador/negocios/crear", data=_form(maps_url="https://evil.example/x"), follow_redirects=True)
    assert "no es de Google Maps".encode() in r.data
    assert _negocio(app, "Mi Cancha") is None


def test_crear_negocio_con_enlace_corto_guarda_coordenadas(app, monkeypatch):
    monkeypatch.setattr(
        maps_util, "_seguir_redireccion",
        lambda url: ("https://www.google.com/maps/place/C/@4.7,-74.0,17z/data=!3d4.7011!4d-74.0533", ""),
    )
    client = _cliente_dueno(app)
    client.post("/administrador/negocios/crear", data=_form(maps_url="https://maps.app.goo.gl/AbC"))
    fila = _negocio(app, "Mi Cancha")
    assert fila["maps_url"] == "https://maps.app.goo.gl/AbC"
    assert (float(fila["latitud"]), float(fila["longitud"])) == (4.7011, -74.0533)


def test_editar_negocio_muestra_error_si_no_hay_ubicacion(app, monkeypatch):
    monkeypatch.setattr(maps_util, "_seguir_redireccion", lambda url: (url, ""))
    client = _cliente_dueno(app)
    r = client.post("/administrador/negocio/1/editar",
                    data=_form(nombre="Negocio de prueba", maps_url="https://maps.app.goo.gl/Roto",
                               hora_apertura="07:00", hora_cierre="22:00"))
    assert r.status_code == 200
    assert "No pudimos leer la ubicación".encode() in r.data
    assert 'id="error-negocio-maps" role="alert">'.encode() in r.data

    r = client.post("/administrador/negocio/1/editar",
                    data=_form(nombre="Negocio de prueba", hora_apertura="07:00", hora_cierre="22:00",
                               maps_url="https://www.google.com/maps/place/X/@4.6,-74.1,17z"))
    assert r.status_code == 302
    fila = _negocio(app, "Negocio de prueba")
    assert (float(fila["latitud"]), float(fila["longitud"])) == (4.6, -74.1)
