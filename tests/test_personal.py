"""Nómina (fase 1): ficha del personal, sincronización con Equipo y horarios de empleados."""

from sqlalchemy import text

from CanchaApp.cli import upgrade_database
from CanchaApp.db.connection import obtener_conexion
from CanchaApp.db.personal import asignar_horario, calcular_horas, crear_personal, crear_turno_plantilla

FECHA = "2099-03-02"  # lunes


def _sql(app, consulta, params=()):
    with app.app_context():
        c = obtener_conexion()
        cursor = c.execute(consulta, params)
        filas = cursor.fetchall() if consulta.lstrip().upper().startswith("SELECT") else None
        c.commit()
        c.close()
        return filas


def _cliente(app, **sesion):
    client = app.test_client()
    with client.session_transaction() as s:
        s.update(_csrf_token="t", **sesion)
    return client


def _dueno(app):
    return _cliente(app, usuario_id=1, tipo_usuario="administrador")


def _crear_empleado(app, correo="ana@test.invalid", telefono="300 123 4567"):
    r = _dueno(app).post("/administrador/equipo/crear", data={
        "csrf_token": "t", "nombre": "Ana Pérez", "correo": correo, "cedula": "10203040",
        "telefono": telefono, "contrasena": "secreta1", "negocio_id": "1",
    })
    assert r.status_code == 302
    return _sql(app, "SELECT id FROM usuarios WHERE tipo_usuario='empleado' ORDER BY id DESC")[0]["id"]


def _ficha(app, usuario_id):
    return _sql(app, "SELECT * FROM personal_negocio WHERE usuario_id = ?", (usuario_id,))[0]


def _segunda_sede(app):
    _sql(app, "INSERT INTO negocios (administrador_id,nombre,direccion,hora_apertura,hora_cierre) "
              "VALUES (1,'Sede Norte','Calle 2','07:00','22:00')")
    return _sql(app, "SELECT id FROM negocios WHERE nombre='Sede Norte'")[0]["id"]


def test_migracion_idempotente_y_backfill_de_empleados_existentes(app):
    _sql(app, "INSERT INTO usuarios (nombre,correo,contrasena,tipo_usuario,telefono,negocio_id,activo) "
              "VALUES ('Viejo','viejo@test.invalid','x','empleado','3001112233',1,0)")
    engine = app.extensions["database"]
    for _ in range(2):  # re-ejecutar la migración no duplica tablas, índices ni fichas
        with engine.begin() as conn:
            conn.execute(text("UPDATE alembic_version SET version_num = '0008'"))
        upgrade_database(engine)
    filas = _sql(app, "SELECT * FROM personal_negocio WHERE nombre = 'Viejo'")
    assert len(filas) == 1
    f = filas[0]
    assert (f["administrador_id"], f["negocio_id"], f["correo"]) == (1, 1, "viejo@test.invalid")
    assert f["telefono"] == f["whatsapp"] == "3001112233"
    assert f["activo"] == 0 and f["valor_base"] == 0


def test_crear_empleado_en_equipo_aparece_en_nomina(app):
    uid = _crear_empleado(app)
    f = _ficha(app, uid)
    assert f["nombre"] == "Ana Pérez" and f["correo"] == "ana@test.invalid"
    assert f["telefono"] == "3001234567" and f["whatsapp"] == "3001234567"
    assert f["negocio_id"] == 1 and f["administrador_id"] == 1 and f["valor_base"] == 0
    html = _dueno(app).get("/administrador/nomina").get_data(as_text=True)
    assert "Ana Pérez" in html and "Faltan datos de pago" in html
    assert "wa.me/573001234567" in html


def test_editar_ficha_no_toca_correo_de_login(app):
    uid = _crear_empleado(app)
    pid = _ficha(app, uid)["id"]
    r = _dueno(app).post(f"/administrador/nomina/personal/{pid}/editar", data={
        "csrf_token": "t", "nombre": "Ana Pérez", "correo": "pagos.ana@test.invalid", "whatsapp": "+57 310 555 6677",
        "telefono": "3105556677", "tipo_documento": "CC", "documento": "10203040", "cargo": "Recepción",
        "tipo_contrato": "fijo", "valor_base": "1.300.000", "metodo_pago": "Transferencia",
        "banco": "Bancolombia", "tipo_cuenta": "Ahorros", "numero_cuenta": "123-456789-00",
        "aplica_seguridad_social": "1", "fecha_ingreso": "2026-12-01", "notas": "Mamá: 3001234567",
    })
    assert r.status_code == 302
    f = _ficha(app, uid)
    assert f["correo"] == "pagos.ana@test.invalid" and f["whatsapp"] == "3105556677"
    assert (f["banco"], f["tipo_cuenta"], f["numero_cuenta"]) == ("Bancolombia", "Ahorros", "123-456789-00")
    assert f["documento"] == "10203040" and f["notas"] == "Mamá: 3001234567"
    assert f["valor_base"] == 1300000 and f["aplica_seguridad_social"] == 1
    login = _sql(app, "SELECT correo FROM usuarios WHERE id = ?", (uid,))[0]["correo"]
    assert login == "ana@test.invalid"
    assert "Faltan datos de pago" not in _dueno(app).get("/administrador/nomina").get_data(as_text=True)


def test_correo_invalido_se_rechaza(app):
    uid = _crear_empleado(app)
    pid = _ficha(app, uid)["id"]
    _dueno(app).post(f"/administrador/nomina/personal/{pid}/editar",
                     data={"csrf_token": "t", "nombre": "Ana", "correo": "no-es-correo"})
    assert _ficha(app, uid)["correo"] == "ana@test.invalid"


def test_toggle_activo_sincronizado_equipo_y_nomina(app):
    uid = _crear_empleado(app)
    pid = _ficha(app, uid)["id"]
    dueno = _dueno(app)
    dueno.post(f"/administrador/equipo/{uid}/toggle", data={"csrf_token": "t"})
    assert _ficha(app, uid)["activo"] == 0
    assert _sql(app, "SELECT activo FROM usuarios WHERE id=?", (uid,))[0]["activo"] == 0
    dueno.post(f"/administrador/nomina/personal/{pid}/toggle", data={"csrf_token": "t"})
    assert _ficha(app, uid)["activo"] == 1
    assert _sql(app, "SELECT activo FROM usuarios WHERE id=?", (uid,))[0]["activo"] == 1


def test_crear_personal_sin_login(app):
    r = _dueno(app).post("/administrador/nomina/personal/crear", data={
        "csrf_token": "t", "negocio_id": "1", "nombre": "Don Jorge", "cargo": "Celador",
        "tipo_contrato": "por_turno", "valor_base": "60000", "metodo_pago": "Efectivo",
    })
    assert r.status_code == 302
    f = _sql(app, "SELECT * FROM personal_negocio WHERE nombre='Don Jorge'")[0]
    assert f["usuario_id"] is None and f["valor_base"] == 60000 and f["activo"] == 1
    # Toggle de alguien sin login no toca usuarios.
    _dueno(app).post(f"/administrador/nomina/personal/{f['id']}/toggle", data={"csrf_token": "t"})
    assert _sql(app, "SELECT activo FROM personal_negocio WHERE id=?", (f["id"],))[0]["activo"] == 0


def test_cruce_de_turnos_incluye_medianoche_y_otras_sedes(app):
    assert calcular_horas("22:00", "06:00") == 8
    assert calcular_horas("08:00", "14:30") == 6.5
    uid = _crear_empleado(app)
    pid = _ficha(app, uid)["id"]
    norte = _segunda_sede(app)
    with app.app_context():
        noche, err = crear_turno_plantilla(1, 1, "Noche", "22:00", "06:00")
        assert err is None
        _hid, err = asignar_horario(1, pid, FECHA, turno_id=noche)
        assert err is None
        # Al día siguiente a las 05:00 sigue en el turno de noche (cruce de medianoche).
        _hid, err = asignar_horario(1, pid, "2099-03-03", "05:00", "09:00")
        assert err and "cruza" in err
        # Misma noche en la otra sede del mismo dueño: también se rechaza.
        _hid, err = asignar_horario(1, pid, FECHA, "23:00", "23:30", negocio_id=norte)
        assert err and "cruza" in err
        # Misma persona registrada sin login en la otra sede (mismo documento): también.
        otra, _ = crear_personal(1, norte, {"nombre": "Ana Pérez", "documento": "10203040"})
        _sql(app, "UPDATE personal_negocio SET documento='10203040' WHERE id=?", (pid,))
        _hid, err = asignar_horario(1, otra, FECHA, "21:00", "23:00")
        assert err and "cruza" in err
        # Después del turno sí se puede.
        _hid, err = asignar_horario(1, pid, "2099-03-03", "06:00", "10:00")
        assert err is None


def test_modo_brocha_json_con_csrf(app):
    uid = _crear_empleado(app)
    pid = _ficha(app, uid)["id"]
    with app.app_context():
        manana, _ = crear_turno_plantilla(1, 1, "Mañana", "06:00", "14:00")
    cuerpo = {"personal_id": pid, "fecha": FECHA, "negocio_id": 1, "accion": "turno", "turno_id": manana}
    sin_csrf = _dueno(app).post("/administrador/horarios/asignar", json=cuerpo)
    assert sin_csrf.status_code == 403
    dueno = _dueno(app)
    r = dueno.post("/administrador/horarios/asignar", json=cuerpo, headers={"X-CSRF-Token": "t"})
    assert r.status_code == 200 and r.get_json()["ok"]
    assert r.get_json()["celda"][0]["turno_nombre"] == "Mañana"
    # Repintar la misma celda reemplaza (no se cruza consigo mismo).
    r = dueno.post("/administrador/horarios/asignar", json=cuerpo, headers={"X-CSRF-Token": "t"})
    assert r.status_code == 200
    r = dueno.post("/administrador/horarios/asignar", headers={"X-CSRF-Token": "t"},
                   json={**cuerpo, "accion": "cumplido", "turno_id": None})
    assert r.get_json()["celda"][0]["estado"] == "cumplido"
    filas = _sql(app, "SELECT estado, horas FROM horarios_empleados WHERE personal_id=?", (pid,))
    assert len(filas) == 1 and filas[0]["estado"] == "cumplido" and filas[0]["horas"] == 8
    html = dueno.get(f"/administrador/horarios?inicio={FECHA}").get_data(as_text=True)
    assert "Ana Pérez" in html and "Mañana" in html
    r = dueno.post("/administrador/horarios/asignar", headers={"X-CSRF-Token": "t"},
                   json={**cuerpo, "accion": "borrar"})
    assert r.get_json()["celda"] == []


def test_aislamiento_entre_duenos(app):
    uid = _crear_empleado(app)
    pid = _ficha(app, uid)["id"]
    otro = _cliente(app, usuario_id=3, tipo_usuario="administrador")
    assert "Ana Pérez" not in otro.get("/administrador/nomina").get_data(as_text=True)
    otro.post(f"/administrador/nomina/personal/{pid}/editar",
              data={"csrf_token": "t", "nombre": "Hackeado", "banco": "X"})
    otro.post(f"/administrador/nomina/personal/{pid}/toggle", data={"csrf_token": "t"})
    f = _ficha(app, uid)
    assert f["nombre"] == "Ana Pérez" and f["banco"] == "" and f["activo"] == 1
    r = otro.post("/administrador/horarios/asignar", headers={"X-CSRF-Token": "t"},
                  json={"personal_id": pid, "fecha": FECHA, "negocio_id": 1, "accion": "descanso"})
    assert r.status_code == 400
    otro.post("/administrador/nomina/personal/crear",
              data={"csrf_token": "t", "negocio_id": "1", "nombre": "Intruso"})
    assert _sql(app, "SELECT COUNT(*) AS n FROM personal_negocio WHERE nombre='Intruso'")[0]["n"] == 0
    assert _sql(app, "SELECT COUNT(*) AS n FROM horarios_empleados")[0]["n"] == 0


def test_empleado_solo_ve_su_horario_sin_datos_de_pago(app):
    uid = _crear_empleado(app)
    pid = _ficha(app, uid)["id"]
    _dueno(app).post(f"/administrador/nomina/personal/{pid}/editar", data={
        "csrf_token": "t", "nombre": "Ana Pérez", "banco": "BancoSecreto", "numero_cuenta": "99887766",
        "valor_base": "777777", "documento": "10203040", "correo": "pagos.ana@test.invalid",
    })
    with app.app_context():
        jorge, _ = crear_personal(1, 1, {"nombre": "Jorge Otro", "valor_base": "55555"})
        _hid, err = asignar_horario(1, pid, FECHA, "08:00", "16:00")
        assert err is None
        _hid, err = asignar_horario(1, jorge, FECHA, "16:00", "22:00")
        assert err is None
    emp = _cliente(app, usuario_id=uid, tipo_usuario="empleado", dueno_id=1, negocio_id=1)
    r = emp.get(f"/administrador/mi-horario?inicio={FECHA}")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "08:00" in html and "16:00 – 22:00" not in html
    for secreto in ("Jorge Otro", "BancoSecreto", "99887766", "777", "555", "10203040", "pagos.ana"):
        assert secreto not in html
    assert emp.get("/administrador/nomina").status_code == 302
    assert emp.get("/administrador/horarios").status_code == 302


def test_empleado_solo_con_cedula_llena_documento_sin_correo_de_relleno(app):
    uid = _crear_empleado(app, correo="")
    f = _ficha(app, uid)
    assert f["documento"] == "10203040" and f["correo"] == ""
