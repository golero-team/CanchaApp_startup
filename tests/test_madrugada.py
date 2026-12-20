"""Negocios que cierran de madrugada (p. ej. 4:00 PM a 3:00 AM)."""

import re
from datetime import timedelta

from CanchaApp.config import fecha_hora_colombia
from CanchaApp.db.canchas import crear_reserva_atomica, obtener_agenda_dia, obtener_cancha_por_id
from CanchaApp.db.connection import obtener_conexion
from CanchaApp.horas import horas_del_horario, turno_dentro_horario
from CanchaApp.routes.admin.common import _validar_franjas, _validar_horario_negocio
from CanchaApp.services.reservas import crear_reserva_web_dos_horas

FECHA = "2099-01-10"


def _horario(app, apertura="16:00", cierre="03:00"):
    with app.app_context():
        c = obtener_conexion()
        c.execute("UPDATE negocios SET hora_apertura=?, hora_cierre=? WHERE id=1", (apertura, cierre))
        c.commit()
        c.close()


def _cliente(app):
    client = app.test_client()
    with client.session_transaction() as s:
        s.update(_csrf_token="t", usuario_id=1, tipo_usuario="administrador", nombre="Dueño")
    return client


def _fijar_ahora(monkeypatch, fecha, hora):
    from CanchaApp import config
    from CanchaApp.db.canchas import agenda as agenda_db
    from CanchaApp.routes.admin import negocios as rutas_negocios
    momento = config.fecha_hora_colombia(fecha, hora)
    monkeypatch.setattr(config, "ahora_colombia", lambda: momento)
    monkeypatch.setattr(config, "hoy_colombia", lambda: momento.date())
    monkeypatch.setattr(agenda_db, "ahora_colombia", lambda: momento)
    monkeypatch.setattr(rutas_negocios, "ahora_colombia", lambda: momento)
    monkeypatch.setattr(rutas_negocios, "hoy_colombia", lambda: momento.date())


def _horas_reservadas(app):
    with app.app_context():
        c = obtener_conexion()
        filas = c.execute("SELECT fecha, hora FROM reservas WHERE estado='confirmada' ORDER BY id").fetchall()
        c.close()
    return [(f["fecha"], f["hora"]) for f in filas]


def test_horas_del_dia_operativo():
    assert horas_del_horario("16:00", "03:00", []) == [
        "16:00", "17:00", "18:00", "19:00", "20:00", "21:00", "22:00", "23:00", "00:00", "01:00", "02:00",
    ]
    assert turno_dentro_horario("02:00", "16:00", "03:00")
    assert not turno_dentro_horario("03:00", "16:00", "03:00")
    assert not turno_dentro_horario("10:00", "16:00", "03:00")
    # La 1 AM del día operativo ocurre el día calendario siguiente.
    assert fecha_hora_colombia(FECHA, "01:00", "16:00", "03:00") == (
        fecha_hora_colombia(FECHA, "01:00") + timedelta(days=1)
    )
    assert fecha_hora_colombia(FECHA, "20:00", "16:00", "03:00") == fecha_hora_colombia(FECHA, "20:00")


def test_validacion_permite_cerrar_de_madrugada():
    assert _validar_horario_negocio("16:00", "03:00") is None
    assert _validar_horario_negocio("16:00", "16:00")
    # Cancha dentro de un negocio de 4 PM a 3 AM.
    assert _validar_franjas("16:00", "03:00", "16:00", "03:00", "", "", "") is None
    assert _validar_franjas("16:00", "03:00", "16:00", "20:00", "20:00", "02:00", "90000") is None
    assert "dentro del horario" in _validar_franjas("16:00", "03:00", "15:00", "03:00", "", "", "")
    assert "dentro del horario" in _validar_franjas("16:00", "03:00", "16:00", "04:00", "", "", "")
    # Negocio que cierra a las 10 PM: la cancha no puede ir hasta las 3 AM.
    assert "cambia la hora de cierre del negocio" in _validar_franjas("08:00", "22:00", "08:00", "03:00", "", "", "")
    # Sin horario del negocio, la franja también puede cruzar medianoche.
    assert _validar_franjas("", "", "18:00", "02:00", "", "", "") is None


def test_agenda_y_reserva_de_madrugada(app, monkeypatch):
    _horario(app)
    with app.app_context():
        horas = [f["hora"] for f in obtener_agenda_dia(1, FECHA)]
        assert horas[0] == "16:00" and horas[-3:] == ["00:00", "01:00", "02:00"]
        assert "03:00" not in horas and "10:00" not in horas

    # A las 11:30 PM el turno de la 1 AM del mismo día operativo aún no ha pasado.
    _fijar_ahora(monkeypatch, FECHA, "23:30")
    client = _cliente(app)
    base = {"csrf_token": "t", "cancha_id": "1", "fecha": FECHA, "nombre_cliente": "Los de la noche"}
    client.post("/administrador/agendar", data={**base, "hora": "01:00"})
    assert _horas_reservadas(app) == [(FECHA, "01:00")]

    # Fuera del horario no se puede.
    client.post("/administrador/agendar", data={**base, "hora": "03:00"})
    assert _horas_reservadas(app) == [(FECHA, "01:00")]

    with app.app_context():
        agenda = {f["hora"]: f for f in obtener_agenda_dia(1, FECHA)}
        assert agenda["01:00"]["estado"] == "reservado"
        assert agenda["00:00"]["estado"] == "libre"


def test_mas_una_hora_y_dos_horas_cruzan_medianoche(app, monkeypatch):
    _horario(app)
    _fijar_ahora(monkeypatch, FECHA, "20:00")
    client = _cliente(app)
    client.post("/administrador/agendar", data={
        "csrf_token": "t", "cancha_id": "1", "fecha": FECHA, "hora": "23:00", "nombre_cliente": "Tarde",
    })
    with app.app_context():
        c = obtener_conexion()
        reserva_id = c.execute("SELECT id FROM reservas WHERE hora='23:00'").fetchone()[0]
        c.close()
    client.post(f"/administrador/reserva/{reserva_id}/extender", data={"csrf_token": "t", "fecha": FECHA})
    assert _horas_reservadas(app) == [(FECHA, "23:00"), (FECHA, "00:00")]

    with app.app_context():
        cancha = obtener_cancha_por_id(1)
        ok = crear_reserva_web_dos_horas(2, cancha, FECHA, "01:00", "Equipo", "3001234567", "Fútbol", "Fútbol 5")
        assert ok[0], ok
    assert (FECHA, "01:00") in _horas_reservadas(app) and (FECHA, "02:00") in _horas_reservadas(app)


def test_panel_a_la_1am_sigue_en_el_dia_operativo(app, monkeypatch):
    _horario(app)
    with app.app_context():
        assert crear_reserva_atomica(2, 1, FECHA, "01:00")[0]
    siguiente = "2099-01-11"
    _fijar_ahora(monkeypatch, siguiente, "01:30")
    client = _cliente(app)
    html = client.get("/administrador?cancha_id=1").get_data(as_text=True)
    # Sin fecha, el panel abre la agenda del 10 (el día que abrió el negocio), editable.
    assert re.search(r'data-fecha="2099-01-10"\s+data-hora="02:00"', html)
