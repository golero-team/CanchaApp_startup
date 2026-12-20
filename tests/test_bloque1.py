"""Arreglos urgentes: contraseña, canchas inactivas, horario, empleados, fechas y abonos."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from CanchaApp.config import ahora_colombia, hoy_colombia
from CanchaApp.db.agenda import fechas_ventana_fija, obtener_detalle_cliente
from CanchaApp.db.canchas import (
    cancelar_reserva,
    crear_reserva_atomica,
    marcar_no_asistio,
    obtener_agenda_dia,
    obtener_todas_las_canchas,
    registrar_pago_reserva,
    resolver_abono_cancelado,
)
from CanchaApp.db.connection import obtener_conexion
from CanchaApp.db.usuarios import (
    MAX_INTENTOS_RECUPERACION,
    guardar_codigo_recuperacion,
    verificar_codigo_recuperacion,
)

FECHA = "2099-01-10"


def _sql(app, consulta, params=()):
    with app.app_context():
        c = obtener_conexion()
        c.execute(consulta, params)
        c.commit()
        c.close()


def _cliente(app, **sesion):
    client = app.test_client()
    with client.session_transaction() as s:
        s.update(_csrf_token="t", **sesion)
    return client


def test_codigo_recuperacion_se_anula_tras_intentos_fallidos(app):
    expira = (ahora_colombia() + timedelta(minutes=15)).isoformat()
    with app.app_context():
        guardar_codigo_recuperacion(2, "123456", expira)
        c = obtener_conexion()
        assert c.execute("SELECT codigo_recuperacion FROM usuarios WHERE id=2").fetchone()[0] != "123456"
        c.close()
        for _ in range(MAX_INTENTOS_RECUPERACION - 1):
            assert verificar_codigo_recuperacion(2, "000000") == "incorrecto"
        assert verificar_codigo_recuperacion(2, "000000") == "bloqueado"
        # Ni el código correcto sirve después: hay que pedir uno nuevo.
        assert verificar_codigo_recuperacion(2, "123456") == "bloqueado"
        guardar_codigo_recuperacion(2, "654321", expira)
        assert verificar_codigo_recuperacion(2, "654321") == "ok"


def test_restablecer_por_formulario_limita_intentos(app):
    expira = (ahora_colombia() + timedelta(minutes=15)).isoformat()
    with app.app_context():
        guardar_codigo_recuperacion(2, "123456", expira)
    client = _cliente(app)
    datos = {"csrf_token": "t", "correo": "jugador@test.invalid", "nueva_contrasena": "nueva123",
             "confirmar_contrasena": "nueva123"}
    for _ in range(MAX_INTENTOS_RECUPERACION):
        client.post("/restablecer_contrasena", data={**datos, "codigo": "000000"})
    r = client.post("/restablecer_contrasena", data={**datos, "codigo": "123456"})
    assert "login" not in r.headers.get("Location", "")
    with app.app_context():
        c = obtener_conexion()
        assert c.execute("SELECT contrasena FROM usuarios WHERE id=2").fetchone()[0] == "test-only"
        c.close()


def test_cancha_inactiva_o_negocio_apagado_no_se_lista_ni_reserva(app):
    with app.app_context():
        assert len(obtener_todas_las_canchas()) == 1
    _sql(app, "UPDATE canchas SET activa=0 WHERE id=1")
    with app.app_context():
        assert obtener_todas_las_canchas() == []
        assert not crear_reserva_atomica(2, 1, FECHA, "10:00")[0]
    assert _cliente(app, usuario_id=2, tipo_usuario="jugador").get("/cancha/1").status_code == 302
    _sql(app, "UPDATE canchas SET activa=1 WHERE id=1")
    _sql(app, "UPDATE negocios SET activo=0 WHERE id=1")
    with app.app_context():
        assert obtener_todas_las_canchas() == []
        assert not crear_reserva_atomica(2, 1, FECHA, "10:00")[0]
    assert _cliente(app, usuario_id=2, tipo_usuario="jugador").get("/negocio/1").status_code == 302
    # El dueño sí puede ver su página aunque esté apagada.
    assert _cliente(app, usuario_id=1, tipo_usuario="administrador").get("/negocio/1").status_code == 200


def test_hora_de_cierre_no_se_ofrece_ni_se_reserva(app):
    with app.app_context():
        horas = [f["hora"] for f in obtener_agenda_dia(1, FECHA)]
        assert "21:00" in horas and "22:00" not in horas
        assert not crear_reserva_atomica(2, 1, FECHA, "22:00")[0]
        assert crear_reserva_atomica(2, 1, FECHA, "21:00")[0]


def test_fija_no_crea_turno_de_hoy_si_ya_paso(app):
    with app.app_context():
        hoy = hoy_colombia()
        assert hoy.isoformat() not in fechas_ventana_fija(hoy.weekday(), hoy.isoformat(), hora_hm="00:00")
        assert fechas_ventana_fija(hoy.weekday(), hoy.isoformat(), hora_hm="23:59")[0] == hoy.isoformat()


def test_no_asistio_solo_cuando_el_turno_empezo(app):
    with app.app_context():
        ok, _, futura, _ = crear_reserva_atomica(2, 1, FECHA, "10:00")
        assert ok
        assert not marcar_no_asistio(futura, "administrador", 1)[0]
    pasada = "2020-01-10"
    _sql(app, "INSERT INTO reservas (usuario_id,cancha_id,fecha,hora,estado) VALUES (2,1,?,'10:00','confirmada')",
         (pasada,))
    with app.app_context():
        c = obtener_conexion()
        rid = c.execute("SELECT id FROM reservas WHERE fecha=?", (pasada,)).fetchone()[0]
        c.close()
        assert marcar_no_asistio(rid, "administrador", 1)[0]


def test_panel_rechaza_fechas_pasadas_o_rotas(app):
    client = _cliente(app, usuario_id=1, tipo_usuario="administrador", nombre="Dueño")
    base = {"csrf_token": "t", "cancha_id": "1", "hora": "10:00", "nombre_cliente": "Cliente"}
    for fecha in ("2020-01-10", "no-es-fecha"):
        client.post("/administrador/agendar", data={**base, "fecha": fecha})
        client.post("/administrador/bloquear_turno", data={**base, "fecha": fecha})
    with app.app_context():
        c = obtener_conexion()
        assert c.execute("SELECT COUNT(*) FROM reservas").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM horarios").fetchone()[0] == 0
        c.close()
    client.post("/administrador/agendar", data={**base, "fecha": FECHA})
    with app.app_context():
        c = obtener_conexion()
        assert c.execute("SELECT COUNT(*) FROM reservas").fetchone()[0] == 1
        c.close()


def test_empleado_no_toca_otra_sede_del_mismo_dueno(app):
    _sql(app, "INSERT INTO negocios (administrador_id,nombre,direccion) VALUES (1,'Sede B','Otra')")
    _sql(app, "INSERT INTO canchas (nombre,direccion,precio,tipo_futbol,imagen,administrador_id,negocio_id) "
              "VALUES ('Cancha B','Otra',100000,'Fútbol 5','imagenes/cancha1.jpg',1,2)")
    with app.app_context():
        ok, _, reserva_b, _ = crear_reserva_atomica(2, 2, FECHA, "10:00", nombre_reserva="Jugador")
        assert ok
        # Pago desde la sede A (negocio 1) sobre una reserva de la sede B: rechazado.
        assert not registrar_pago_reserva(reserva_b, 1, 10000, negocio_id=1)[0]
        assert registrar_pago_reserva(reserva_b, 1, 10000)[0]
        info, _ = obtener_detalle_cliente(1, "u:2", negocio_id=1)
        assert info is None
        info, reservas = obtener_detalle_cliente(1, "u:2")
        assert info and len(reservas) == 1


def test_devolucion_de_abono_no_se_duplica(app):
    with app.app_context():
        ok, _, rid, _ = crear_reserva_atomica(2, 1, FECHA, "15:00", estado_pago="abonado", monto_abonado=30000)
        assert ok
        assert cancelar_reserva(rid, "jugador", 2)[0]

    def devolver(_):
        with app.app_context():
            return resolver_abono_cancelado(rid, 1, "devolver")[0]

    with ThreadPoolExecutor(max_workers=4) as executor:
        assert sum(executor.map(devolver, range(4))) == 1
    with app.app_context():
        c = obtener_conexion()
        devoluciones = c.execute(
            "SELECT COUNT(*) FROM reserva_pagos WHERE reserva_id=? AND monto<0", (rid,)
        ).fetchone()[0]
        c.close()
        assert devoluciones == 1


def test_restablecer_con_codigo_correcto(app):
    expira = (ahora_colombia() + timedelta(minutes=15)).isoformat()
    with app.app_context():
        guardar_codigo_recuperacion(2, "123456", expira)
    r = _cliente(app).post("/restablecer_contrasena", data={
        "csrf_token": "t", "correo": "jugador@test.invalid", "codigo": "123456",
        "nueva_contrasena": "nueva123", "confirmar_contrasena": "nueva123"})
    assert r.status_code == 302 and "login" in r.headers["Location"]
