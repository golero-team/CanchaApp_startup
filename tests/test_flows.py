from concurrent.futures import ThreadPoolExecutor

import pytest

from CanchaApp import create_app
from CanchaApp.cli import upgrade_database
from CanchaApp.db.connection import obtener_conexion
from CanchaApp.db.canchas import (
    crear_reserva_atomica, obtener_cancha_por_id, cancelar_reserva,
    alternar_bloqueo_turno, obtener_agenda_dia, registrar_pago_reserva,
)
from CanchaApp.services.reservas import crear_reserva_web_dos_horas, crear_reservas_agenda

FECHA = "2099-01-10"


def test_public_pages_and_roles(app):
    client = app.test_client()
    for path in ("/", "/canchas", "/cancha/1", "/negocio/1", "/rivales", "/login", "/registro", "/sw.js", "/manifest.json"):
        assert client.get(path).status_code == 200, path
    for role, uid in (("jugador", 2), ("administrador", 1)):
        with client.session_transaction() as session:
            session.update(usuario_id=uid, tipo_usuario=role, nombre="Prueba")
        for rule in app.url_map.iter_rules():
            if "GET" not in rule.methods or rule.arguments or rule.endpoint == "auth.cerrar_sesion":
                continue
            response = client.get(rule.rule)
            assert response.status_code < 500, (role, rule.rule)


def test_two_hours_rollback_if_second_taken(app):
    with app.app_context():
        assert crear_reserva_atomica(2, 1, FECHA, "11:00")[0]
        cancha = obtener_cancha_por_id(1)
        result = crear_reserva_web_dos_horas(2, cancha, FECHA, "10:00", "Equipo", "3001234567", "Fútbol", "Fútbol 5")
        assert not result[0]
        c = obtener_conexion()
        assert c.execute("SELECT COUNT(*) FROM reservas WHERE hora='10:00'").fetchone()[0] == 0
        c.close()


def test_admin_two_hours_payment_distribution(app):
    with app.app_context():
        result = crear_reservas_agenda(1, obtener_cancha_por_id(1), FECHA, "10:00", 2,
                                      "Cliente", "3001234567", None, "abonado", 150000, "Nequi", 1)
        assert result[0] and result[3] == 200000
        c = obtener_conexion()
        rows = c.execute("SELECT monto_abonado,estado_pago FROM reservas ORDER BY hora").fetchall()
        assert [(r[0], r[1]) for r in rows] == [(100000, "pagado"), (50000, "abonado")]
        assert c.execute("SELECT SUM(monto) FROM reserva_pagos").fetchone()[0] == 150000
        c.close()
        assert len(obtener_agenda_dia(1, FECHA)) > 0


def test_one_winner_for_concurrent_booking(app):
    def attempt(_):
        with app.app_context():
            return crear_reserva_atomica(2, 1, FECHA, "12:00")[0]
    with ThreadPoolExecutor(max_workers=8) as executor:
        assert sum(executor.map(attempt, range(8))) == 1


def test_permissions_and_cancel(app):
    with app.app_context():
        ok, _, reserva_id, _ = crear_reserva_atomica(2, 1, FECHA, "12:00")
        assert ok
        assert not cancelar_reserva(reserva_id, "administrador", 3)[0]
        assert not registrar_pago_reserva(reserva_id, 3, 50000)[0]
        assert cancelar_reserva(reserva_id, "jugador", 2)[0]
        assert crear_reserva_atomica(2, 1, FECHA, "12:00")[0]


def test_block_and_booking_race(app):
    def book():
        with app.app_context():
            return crear_reserva_atomica(2, 1, FECHA, "13:00")
    def block():
        with app.app_context():
            return alternar_bloqueo_turno(1, FECHA, "13:00", 1)
    with ThreadPoolExecutor(max_workers=2) as executor:
        booking = executor.submit(book)
        blocking = executor.submit(block)
        booking.result()
        blocking.result()
    with app.app_context():
        c = obtener_conexion()
        booked = c.execute("SELECT COUNT(*) FROM reservas WHERE hora='13:00' AND estado='confirmada'").fetchone()[0]
        blocked = c.execute("SELECT COUNT(*) FROM horarios WHERE hora='13:00' AND bloqueado=1").fetchone()[0]
        c.close()
        assert booked + blocked == 1


def test_migrations_preserve_rows_on_repeat(app):
    upgrade_database(app.extensions["database"])
    with app.app_context():
        c = obtener_conexion()
        assert c.execute("SELECT COUNT(*) FROM usuarios").fetchone()[0] == 3
        assert c.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0003"
        c.close()


def test_csrf_is_required(app):
    response = app.test_client().post("/api/notificaciones/marcar_enviadas", json={})
    assert response.status_code == 403


def test_duplicate_registration_is_reported(app):
    client = app.test_client()
    with client.session_transaction() as session:
        session["_csrf_token"] = "test-token"
    response = client.post("/registro", data={
        "csrf_token": "test-token", "nombre": "Otra", "correo": "Jugador@test.invalid",
        "contrasena": "secreto123", "tipo_usuario": "jugador",
    })
    assert response.status_code == 200
    assert "ya está registrado".encode() in response.data


def test_missing_sqlite_file_is_not_created_silently(tmp_path, monkeypatch):
    ruta = tmp_path / "no-existe.db"
    monkeypatch.delenv("INICIALIZAR_BD", raising=False)
    with pytest.raises(FileNotFoundError, match="No se encontró la base de datos"):
        create_app({"SECRET_KEY": "test-only", "DATABASE_URL": "sqlite:///" + ruta.as_posix()})
    assert not ruta.exists()

    monkeypatch.setenv("INICIALIZAR_BD", "1")
    aplicacion = create_app({"SECRET_KEY": "test-only", "DATABASE_URL": "sqlite:///" + ruta.as_posix()})
    aplicacion.extensions["database"].dispose()

