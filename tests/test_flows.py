import re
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
                                      "Cliente", "3001234567", None, "abonado", 150000, "Transferencia", 1)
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
        assert c.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0007"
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



def _hoy():
    from CanchaApp.config import hoy_colombia
    return hoy_colombia().isoformat()


def _reserva_con_abono(app, hora="20:00", fecha=None):
    with app.app_context():
        ok, _msg, reserva_id = crear_reserva_atomica(2, 1, fecha or FECHA, hora)[:3]
        assert ok
        assert registrar_pago_reserva(reserva_id, 1, 30000, "Efectivo", "Abono", 1)[0]
        return reserva_id


def test_cancel_with_deposit_requires_decision_and_retains(app):
    reserva_id = _reserva_con_abono(app)
    with app.app_context():
        ok, msg, _ = cancelar_reserva(reserva_id, "administrador", 1, "")
        assert not ok and "abono" in msg
        ok, _, _ = cancelar_reserva(reserva_id, "administrador", 1, "Lluvia", destino_abono="retener")
        assert ok
        c = obtener_conexion()
        r = c.execute("SELECT estado, estado_abono, monto_retenido FROM reservas WHERE id=?", (reserva_id,)).fetchone()
        assert (r[0], r[1], r[2]) == ("cancelada", "retenido", 30000)
        c.close()
        # El horario vuelve a quedar libre.
        assert crear_reserva_atomica(2, 1, FECHA, "20:00")[0]


def test_refund_registers_cash_out_and_only_owner_can_refund(app):
    from CanchaApp.db.caja import obtener_cierre_caja
    reserva_id = _reserva_con_abono(app, "19:00", fecha=_hoy())
    with app.app_context():
        c = obtener_conexion()
        c.execute("INSERT INTO usuarios (nombre,correo,contrasena,tipo_usuario,negocio_id,activo) "
                  "VALUES ('Emp','emp@test.invalid','x','empleado',1,1)")
        emp_id = c.execute("SELECT id FROM usuarios WHERE correo='emp@test.invalid'").fetchone()[0]
        c.commit()
        c.close()
        ok, _, _ = cancelar_reserva(reserva_id, "empleado", emp_id, "", destino_abono="devolver")
        assert not ok
        ok, _, _ = cancelar_reserva(reserva_id, "administrador", 1, "", destino_abono="devolver")
        assert ok
        caja = obtener_cierre_caja(1, _hoy())
        assert caja["efectivo_recibido"] == 30000
        assert caja["devoluciones"] == 30000
        assert caja["neto_caja"] == 0
        assert caja["abonos_retenidos"] == 0


def test_cash_close_pending_balance(app):
    from CanchaApp.db.caja import obtener_cierre_caja
    _reserva_con_abono(app, "18:00", fecha=_hoy())
    with app.app_context():
        caja = obtener_cierre_caja(1, _hoy())
        assert caja["saldo_pendiente"] == 100000 - 30000


def test_owner_screens_and_employee_limits(app):
    _reserva_con_abono(app, "18:00", fecha=_hoy())
    client = app.test_client()
    with client.session_transaction() as session:
        session.update(usuario_id=1, tipo_usuario="administrador", nombre="Dueño")
    assert "Resumen de hoy".encode() in client.get("/administrador").data
    assert client.get("/administrador/cancha/1").status_code == 200
    assert "Cierre de caja".encode() in client.get("/administrador/caja").data
    with app.app_context():
        c = obtener_conexion()
        c.execute("INSERT INTO usuarios (nombre,correo,contrasena,tipo_usuario,negocio_id,activo) "
                  "VALUES ('Emp','emp2@test.invalid','x','empleado',1,1)")
        emp_id = c.execute("SELECT id FROM usuarios WHERE correo='emp2@test.invalid'").fetchone()[0]
        c.commit()
        c.close()
    with client.session_transaction() as session:
        session.clear()
        session.update(usuario_id=emp_id, tipo_usuario="empleado", nombre="Emp", dueno_id=1, negocio_id=1)
    assert client.get("/administrador/caja").status_code == 200
    assert client.get("/administrador/reportes").status_code == 302
    assert client.get("/administrador/cancha/1").status_code == 302


# ---------------- Agenda: Vista General (parrilla) y vista de una cancha (lista) ----------------

def _cliente_agenda(app, **sesion):
    client = app.test_client()
    with client.session_transaction() as s:
        s.update(_csrf_token="t", **sesion)
    return client


def _empleado_y_sede_b(app):
    """Crea una segunda sede del mismo dueño con su cancha y un empleado de la sede 1."""
    with app.app_context():
        c = obtener_conexion()
        c.execute("INSERT INTO negocios (administrador_id,nombre,direccion,hora_apertura,hora_cierre) "
                  "VALUES (1,'Sede B','Otra','07:00','22:00')")
        c.execute("INSERT INTO canchas (nombre,direccion,precio,tipo_futbol,imagen,administrador_id,negocio_id) "
                  "VALUES ('Cancha Sede B','Otra',90000,'Fútbol 7','imagenes/cancha1.jpg',1,2)")
        c.execute("INSERT INTO usuarios (nombre,correo,contrasena,tipo_usuario,negocio_id,activo) "
                  "VALUES ('Emp','emp-agenda@test.invalid','x','empleado',1,1)")
        emp_id = c.execute("SELECT id FROM usuarios WHERE correo='emp-agenda@test.invalid'").fetchone()[0]
        c.commit()
        c.close()
    return emp_id


def test_vista_general_muestra_parrilla_y_elige_cancha(app):
    emp_id = _empleado_y_sede_b(app)
    dueno = _cliente_agenda(app, usuario_id=1, tipo_usuario="administrador", nombre="Dueño")
    # Al entrar NO aparece la parrilla: solo el botón "Vista general" y las tarjetas.
    for url in ("/administrador", f"/administrador?fecha={FECHA}"):
        resp = dueno.get(url)
        html = resp.get_data(as_text=True)
        assert resp.status_code == 200, url
        assert 'class="parrilla-horaria"' not in html, url
        assert "Elige una cancha" in html and "selector-canchas-agenda" in html, url
        assert f'href="/administrador?vista=general&fecha=' in html, url
    # Al pulsar "Vista general" (o con el enlace antiguo ?vista=parrilla) sí aparece.
    for url in (f"/administrador?vista=general&fecha={FECHA}", "/administrador?vista=parrilla"):
        resp = dueno.get(url)
        html = resp.get_data(as_text=True)
        assert resp.status_code == 200, url
        assert 'class="parrilla-horaria"' in html, url
        assert "Elige una cancha" in html, url
        assert "segmentado-vista" not in html and "Vista Parrilla Horaria" not in html, url
        assert "Cancha de prueba" in html and "Cancha Sede B" in html, url
    # La tira de días no fuerza una cancha y conserva la vista elegida.
    html = dueno.get(f"/administrador?fecha={FECHA}").get_data(as_text=True)
    assert 'href="/administrador?fecha=2099-01-11"' in html
    html = dueno.get(f"/administrador?vista=general&fecha={FECHA}").get_data(as_text=True)
    assert 'href="/administrador?vista=general&fecha=2099-01-11"' in html
    assert f'href="/administrador?fecha={FECHA}" class="btn btn-borde btn-sm" data-vista-general>Cerrar vista general' in html

    empleado = _cliente_agenda(app, usuario_id=emp_id, tipo_usuario="empleado", nombre="Emp",
                               dueno_id=1, negocio_id=1)
    resp = empleado.get(f"/administrador?vista=general&fecha={FECHA}")
    html = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert 'class="parrilla-horaria"' in html and "Elige una cancha" in html
    assert "Cancha de prueba" in html
    # El empleado de la sede 1 no ve la cancha de la otra sede del mismo dueño.
    assert "Cancha Sede B" not in html and "Sede B" not in html


def test_vista_de_cancha_solo_lista_y_boton_volver(app):
    emp_id = _empleado_y_sede_b(app)
    sesiones = (
        dict(usuario_id=1, tipo_usuario="administrador", nombre="Dueño"),
        dict(usuario_id=emp_id, tipo_usuario="empleado", nombre="Emp", dueno_id=1, negocio_id=1),
    )
    for sesion in sesiones:
        client = _cliente_agenda(app, **sesion)
        for url in (f"/administrador?cancha_id=1&fecha={FECHA}", f"/administrador?cancha_id=1&fecha={FECHA}&vista=parrilla"):
            resp = client.get(url)
            html = resp.get_data(as_text=True)
            assert resp.status_code == 200, url
            assert "agenda-lista-moderna" in html, url
            assert 'class="parrilla-horaria"' not in html, url
            assert "Vista Parrilla Horaria" not in html and "segmentado-vista" not in html, url
            assert "selector-canchas-agenda" not in html, url
            # Botón para volver a la Vista General conservando la fecha y sin cancha_id.
            assert "← Volver a la agenda" in html, url
            assert f'href="/administrador?tab=agenda&fecha={FECHA}" class="btn btn-borde btn-sm" data-volver-agenda' in html
    # El empleado no puede abrir la cancha de otra sede: cae en su Vista General.
    empleado = _cliente_agenda(app, **sesiones[1])
    html = empleado.get(f"/administrador?cancha_id=2&fecha={FECHA}").get_data(as_text=True)
    assert "Cancha Sede B" not in html and "← Volver a la agenda" not in html


def test_post_de_agenda_vuelve_a_la_pantalla_de_origen(app):
    client = _cliente_agenda(app, usuario_id=1, tipo_usuario="administrador", nombre="Dueño")
    base = {"csrf_token": "t", "cancha_id": "1", "fecha": FECHA, "nombre_cliente": "Cliente"}
    # Desde la Vista General: vuelve a la Vista General con la misma fecha.
    resp = client.post("/administrador/agendar", data={**base, "hora": "10:00", "origen_agenda": "general"})
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith(f"/administrador?fecha={FECHA}")
    resp = client.post("/administrador/bloquear_turno", data={**base, "hora": "11:00", "origen_agenda": "general"})
    assert resp.headers["Location"].endswith(f"/administrador?fecha={FECHA}")
    # Desde una cancha: vuelve a esa cancha y fecha.
    resp = client.post("/administrador/agendar", data={**base, "hora": "12:00", "origen_agenda": "cancha"})
    assert resp.headers["Location"].endswith(f"/administrador?cancha_id=1&fecha={FECHA}")
    with app.app_context():
        reserva_id = obtener_conexion().execute(
            "SELECT id FROM reservas WHERE hora='10:00' AND fecha=?", (FECHA,)
        ).fetchone()[0]
    resp = client.post(f"/administrador/pago/{reserva_id}",
                       data={"csrf_token": "t", "monto": "10000", "cancha_id": "1", "fecha": FECHA,
                             "origen_agenda": "general"})
    assert resp.headers["Location"].endswith(f"/administrador?fecha={FECHA}")
    resp = client.post(f"/administrador/cancelar_reserva/{reserva_id}",
                       data={"csrf_token": "t", "cancha_id": "1", "fecha": FECHA, "destino_abono": "retener",
                             "origen_agenda": "cancha"})
    assert resp.headers["Location"].endswith(f"/administrador?cancha_id=1&fecha={FECHA}")
    # Las hojas de la Vista General marcan su origen para que el redirect respete la pantalla.
    html = client.get(f"/administrador?fecha={FECHA}").get_data(as_text=True)
    assert 'name="origen_agenda" value="general"' in html
    html = client.get(f"/administrador?vista=general&fecha={FECHA}").get_data(as_text=True)
    assert 'name="origen_agenda" value="parrilla"' in html
    # Desde la parrilla de la Vista general se vuelve a la parrilla.
    resp = client.post("/administrador/agendar", data={**base, "hora": "14:00", "origen_agenda": "parrilla"})
    assert resp.headers["Location"].endswith(f"/administrador?fecha={FECHA}&vista=general")
    html = client.get(f"/administrador?cancha_id=1&fecha={FECHA}").get_data(as_text=True)
    assert 'name="origen_agenda" value="cancha"' in html


# ---------------- Agenda: cliente sin reserva, +1 hora y media hora ----------------

def _fijar_ahora(monkeypatch, fecha, hora):
    from CanchaApp import config
    from CanchaApp.db.canchas import agenda as agenda_db
    momento = config.fecha_hora_colombia(fecha, hora)
    monkeypatch.setattr(config, "ahora_colombia", lambda: momento)
    monkeypatch.setattr(agenda_db, "ahora_colombia", lambda: momento)


def _reservas(app, consulta="SELECT hora, precio_aplicado, duracion_min, cliente_nombre, estado_pago "
                            "FROM reservas WHERE estado='confirmada' ORDER BY hora"):
    with app.app_context():
        c = obtener_conexion()
        filas = [tuple(r[k] for k in r.keys()) for r in c.execute(consulta).fetchall()]
        c.close()
    return filas


def test_operador_agenda_turno_en_curso_hasta_20_minutos(app, monkeypatch):
    client = _cliente_agenda(app, usuario_id=1, tipo_usuario="administrador", nombre="Dueño")
    base = {"csrf_token": "t", "cancha_id": "1", "fecha": FECHA, "hora": "15:00", "nombre_cliente": "Llegó sin reserva"}
    _fijar_ahora(monkeypatch, FECHA, "15:20")
    html = client.get(f"/administrador?cancha_id=1&fecha={FECHA}").get_data(as_text=True)
    # El botón "+ Agendar aquí" de las 3:00 sigue visible a las 3:20.
    assert re.search(r'data-fecha="2099-01-10"\s+data-hora="15:00"', html)
    client.post("/administrador/agendar", data=base)
    assert [r[0] for r in _reservas(app)] == ["15:00"]
    # A las 4:21 el turno de las 4:00 ya pasó la gracia de 20 minutos.
    _fijar_ahora(monkeypatch, FECHA, "16:21")
    client.post("/administrador/agendar", data={**base, "hora": "16:00"})
    assert [r[0] for r in _reservas(app)] == ["15:00"]
    html = client.get(f"/administrador?cancha_id=1&fecha={FECHA}").get_data(as_text=True)
    assert not re.search(r'data-fecha="2099-01-10"\s+data-hora="16:00"', html)
    assert re.search(r'data-fecha="2099-01-10"\s+data-hora="17:00"', html)


def test_mas_una_hora_y_hora_independiente(app):
    client = _cliente_agenda(app, usuario_id=1, tipo_usuario="administrador", nombre="Dueño")
    base = {"csrf_token": "t", "cancha_id": "1", "fecha": FECHA, "nombre_cliente": "Los Pibes", "telefono_cliente": "3001234567"}
    client.post("/administrador/agendar", data={**base, "hora": "18:00", "monto_abonado": "100000"})
    reserva_id = _reservas(app, "SELECT id FROM reservas")[0][0]
    resp = client.post(f"/administrador/reserva/{reserva_id}/extender",
                       data={"csrf_token": "t", "fecha": FECHA, "origen_agenda": "general"})
    assert resp.headers["Location"].endswith(f"/administrador?fecha={FECHA}")
    filas = _reservas(app)
    assert [(r[0], r[1], r[3], r[4]) for r in filas] == [
        ("18:00", 100000, "Los Pibes", "pagado"),
        ("19:00", 100000, "Los Pibes", "pendiente"),
    ]
    # Si la hora siguiente está ocupada no se duplica nada.
    client.post("/administrador/agendar", data={**base, "hora": "21:00", "nombre_cliente": "Otro"})
    client.post("/administrador/agendar", data={**base, "hora": "20:00", "nombre_cliente": "Otro más"})
    ocupada = _reservas(app, "SELECT id FROM reservas WHERE hora='20:00'")[0][0]
    client.post(f"/administrador/reserva/{ocupada}/extender", data={"csrf_token": "t", "fecha": FECHA})
    assert len(_reservas(app)) == 4
    # Una hora independiente para otro cliente sigue funcionando igual.
    client.post("/administrador/agendar", data={**base, "hora": "10:00", "nombre_cliente": "Suelto"})
    assert len(_reservas(app)) == 5
    # Otro operador no puede extender reservas ajenas.
    otro = _cliente_agenda(app, usuario_id=3, tipo_usuario="administrador", nombre="Otro")
    otro.post(f"/administrador/reserva/{reserva_id}/extender", data={"csrf_token": "t", "fecha": FECHA})
    assert len(_reservas(app)) == 5


def test_media_hora_cobra_la_mitad_y_se_marca(app):
    client = _cliente_agenda(app, usuario_id=1, tipo_usuario="administrador", nombre="Dueño")
    client.post("/administrador/agendar", data={"csrf_token": "t", "cancha_id": "1", "fecha": FECHA,
                                                "hora": "09:00", "nombre_cliente": "Medio", "duracion": "media"})
    assert _reservas(app) == [("09:00", 50000, 30, "Medio", "pendiente")]
    html = client.get(f"/administrador?cancha_id=1&fecha={FECHA}").get_data(as_text=True)
    assert "Media hora</span>" in html
    html = client.get(f"/administrador?vista=general&fecha={FECHA}").get_data(as_text=True)
    assert '<span class="cg-saldo">Media hora</span>' in html
    assert 'value="media"' in html
