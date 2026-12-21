"""Mapa unificado y ubicación con consentimiento en Inicio, Canchas y detalle del negocio."""

from CanchaApp.db.canchas import obtener_todas_las_canchas
from CanchaApp.db.connection import obtener_conexion


def _poner_ubicacion(app):
    with app.app_context():
        c = obtener_conexion()
        c.execute(
            "UPDATE negocios SET latitud=?, longitud=?, ciudad=?, maps_url=? WHERE id=1",
            (4.65, -74.09, "Bogotá", "https://maps.app.goo.gl/AbC123"),
        )
        c.commit()
        c.close()


def test_inicio_usa_mapa_unificado_sin_pedir_gps_automatico(app):
    _poner_ubicacion(app)
    html = app.test_client().get("/").get_data(as_text=True)

    assert "/static/mapa.js" in html
    assert "GoleroMapa.crear" in html
    assert 'id="mapaCiudad"' in html
    assert 'data-ciudad="Bogotá"' in html
    assert "Usar mi ubicación" in html
    # Ya no se llama a la geolocalización al cargar la página.
    assert "ubicarme();" not in html
    assert "function ubicarme" not in html


def test_canchas_vista_mapa_usa_componente_unificado(app):
    _poner_ubicacion(app)
    r = app.test_client().get("/canchas?vista=mapa")
    html = r.get_data(as_text=True)

    assert r.status_code == 200
    assert 'id="mapaCanchas"' in html
    assert "GoleroMapa.crear" in html
    assert "/static/mapa.js" in html
    assert "maps.google.com" not in html
    assert "iframeMapa" not in html
    assert "4.65" in html and "-74.09" in html


def test_negocio_detalle_muestra_mapa_solo_si_tiene_ubicacion(app):
    client = app.test_client()
    html = client.get("/negocio/1").get_data(as_text=True)
    assert 'id="mapaNegocio"' not in html

    _poner_ubicacion(app)
    html = client.get("/negocio/1").get_data(as_text=True)
    assert 'id="mapaNegocio"' in html
    assert "Cómo llegar" in html
    assert "GoleroMapa.crear" in html
    assert "/static/mapa.js" in html


def test_catalogo_expone_coordenadas_del_negocio_para_el_mapa(app):
    _poner_ubicacion(app)
    with app.app_context():
        filas = obtener_todas_las_canchas()
        assert float(filas[0]["negocio_latitud"]) == 4.65
        assert float(filas[0]["negocio_longitud"]) == -74.09
        assert filas[0]["negocio_ciudad"] == "Bogotá"
