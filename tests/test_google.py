import time
from urllib.parse import parse_qs, urlparse

import pytest

from CanchaApp import google_auth
from CanchaApp.db.usuarios import buscar_usuario_por_correo


@pytest.fixture
def google(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cliente-prueba")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secreto-prueba")
    monkeypatch.setenv("CODIGO_ADMIN_RM", "codigo-negocio")
    perfil = {"correo": "nuevo@gmail.test", "nombre": "Nuevo Jugador"}

    def falso(code, redirect_uri, nonce):
        assert code == "codigo-ok"
        assert redirect_uri.endswith("/auth/google/callback")
        return dict(perfil)

    monkeypatch.setattr("CanchaApp.routes.auth.perfil_desde_codigo", falso)
    return perfil


def _volver_de_google(client):
    inicio = client.get("/auth/google")
    assert inicio.status_code == 302
    destino = urlparse(inicio.headers["Location"])
    assert destino.netloc == "accounts.google.com"
    state = parse_qs(destino.query)["state"][0]
    return client.get(f"/auth/google/callback?state={state}&code=codigo-ok")


def _csrf(client):
    with client.session_transaction() as s:
        s["_csrf_token"] = "t"
    return "t"


def test_boton_solo_si_configurado(app, monkeypatch):
    client = app.test_client()
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    assert b"Continuar con Google" not in client.get("/login").data
    assert client.get("/auth/google").status_code == 302
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "x")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "y")
    assert b"Continuar con Google" in client.get("/login").data
    assert b"Continuar con Google" in client.get("/registro").data


def test_state_invalido_rechazado(app, google):
    client = app.test_client()
    client.get("/auth/google")
    r = client.get("/auth/google/callback?state=otro&code=codigo-ok")
    assert r.headers["Location"].endswith("/login")
    with client.session_transaction() as s:
        assert "usuario_id" not in s


def test_primera_vez_elige_jugador(app, google):
    client = app.test_client()
    r = _volver_de_google(client)
    assert r.headers["Location"].endswith("/registro/google")
    assert b"nuevo@gmail.test" in client.get("/registro/google").data
    r = client.post("/registro/google", data={
        "csrf_token": _csrf(client), "tipo_usuario": "jugador", "nombre": "Nuevo Jugador", "telefono": "",
    })
    assert r.status_code == 302
    with app.app_context():
        u = buscar_usuario_por_correo("nuevo@gmail.test")
        assert u["tipo_usuario"] == "jugador"
    with client.session_transaction() as s:
        assert s["usuario_id"] == u["id"] and s["tipo_usuario"] == "jugador"
        assert "google_pendiente" not in s


def test_negocio_requiere_codigo(app, google):
    client = app.test_client()
    _volver_de_google(client)
    r = client.post("/registro/google", data={
        "csrf_token": _csrf(client), "tipo_usuario": "administrador", "nombre": "Mi Cancha", "codigo_admin": "mal",
    })
    assert r.status_code == 200 and "Código de negocio incorrecto".encode() in r.data
    r = client.post("/registro/google", data={
        "csrf_token": _csrf(client), "tipo_usuario": "administrador", "nombre": "Mi Cancha",
        "codigo_admin": "codigo-negocio",
    })
    assert r.status_code == 302
    with app.app_context():
        assert buscar_usuario_por_correo("nuevo@gmail.test")["tipo_usuario"] == "administrador"


def test_cuenta_existente_entra_directo(app, google):
    google["correo"] = "Jugador@test.invalid"
    client = app.test_client()
    r = _volver_de_google(client)
    assert r.status_code == 302 and "/registro/google" not in r.headers["Location"]
    with client.session_transaction() as s:
        assert s["usuario_id"] == 2


def test_validacion_del_token(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cliente-prueba")
    bueno = {"iss": "https://accounts.google.com", "aud": "cliente-prueba", "exp": time.time() + 60,
             "nonce": "n", "email": "A@Gmail.com", "email_verified": True, "name": "Ana"}
    assert google_auth.validar_datos_token(bueno, "n") == {"correo": "a@gmail.com", "nombre": "Ana"}
    for cambio in ({"aud": "otro"}, {"iss": "malo.com"}, {"exp": time.time() - 1},
                   {"nonce": "x"}, {"email_verified": False}):
        with pytest.raises(google_auth.ErrorGoogle):
            google_auth.validar_datos_token({**bueno, **cambio}, "n")
