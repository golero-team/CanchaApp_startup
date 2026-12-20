"""Empleados que inician sesión con cédula y contraseña."""

from werkzeug.security import generate_password_hash

from CanchaApp.db.connection import obtener_conexion
from CanchaApp.db.usuarios import crear_empleado, normalizar_cedula


def _cliente(app, **sesion):
    client = app.test_client()
    with client.session_transaction() as s:
        s.update(_csrf_token="t", **sesion)
    return client


def _dueno(app):
    return _cliente(app, usuario_id=1, usuario_nombre="Dueño", tipo_usuario="administrador")


def _login(app, usuario, contrasena):
    return _cliente(app).post(
        "/login", data={"csrf_token": "t", "correo": usuario, "contrasena": contrasena}
    )


def _fila(app, consulta, params=()):
    with app.app_context():
        c = obtener_conexion()
        fila = c.execute(consulta, params).fetchone()
        c.close()
        return fila


def test_normalizar_cedula():
    assert normalizar_cedula("1.023.456.789") == "1023456789"
    assert normalizar_cedula(" 52 123 456 ") == "52123456"
    assert normalizar_cedula("123") == ""
    assert normalizar_cedula("abc") == ""


def test_dueno_crea_empleado_solo_con_cedula_y_entra_con_ella(app):
    r = _dueno(app).post("/administrador/equipo/crear", data={
        "csrf_token": "t", "nombre": "Ana Pérez", "cedula": "1.023.456.789",
        "correo": "", "telefono": "", "contrasena": "secreta1", "negocio_id": "1",
    })
    assert r.status_code == 302
    fila = _fila(app, "SELECT tipo_usuario, cedula, correo FROM usuarios WHERE nombre='Ana Pérez'")
    assert fila["tipo_usuario"] == "empleado"
    assert fila["cedula"] == "1023456789"
    assert fila["correo"].endswith(".invalid")

    # Entra con la cédula tal cual o con puntos.
    for usuario in ("1023456789", "1.023.456.789"):
        r = _login(app, usuario, "secreta1")
        assert r.status_code == 302
        assert "/administrador" in r.headers["Location"]

    r = _login(app, "1023456789", "otra-clave")
    assert r.status_code == 200
    assert "incorrectos" in r.get_data(as_text=True)


def test_cedula_y_correo_no_se_repiten(app):
    with app.app_context():
        h = generate_password_hash("secreta1")
        assert crear_empleado(1, 1, "Uno", "52123456", h)[1] is None
        assert "cédula" in crear_empleado(1, 1, "Dos", "52.123.456", h)[1]
        assert crear_empleado(1, 1, "Tres", "53123456", h, correo="tres@test.invalid")[1] is None
        assert "correo" in crear_empleado(1, 1, "Cuatro", "54123456", h, correo="tres@test.invalid")[1]
        # No puede vincularse a un negocio de otro dueño.
        assert crear_empleado(1, 3, "Cinco", "55123456", h)[0] is None


def test_empleado_desactivado_no_entra_con_cedula(app):
    with app.app_context():
        emp_id, _ = crear_empleado(1, 1, "Luis", "80123456", generate_password_hash("secreta1"))
        c = obtener_conexion()
        c.execute("UPDATE usuarios SET activo = 0 WHERE id = ?", (emp_id,))
        c.commit()
        c.close()
    r = _login(app, "80123456", "secreta1")
    assert r.status_code == 200
    assert "desactivada" in r.get_data(as_text=True)


def test_correo_sigue_funcionando_y_relleno_no_recibe_codigos(app):
    with app.app_context():
        c = obtener_conexion()
        c.execute("UPDATE usuarios SET contrasena=? WHERE id=2", (generate_password_hash("jugador1"),))
        c.commit()
        c.close()
        crear_empleado(1, 1, "Sin correo", "90123456", generate_password_hash("secreta1"))
    assert _login(app, "Jugador@test.invalid", "jugador1").status_code == 302

    _cliente(app).post("/olvide_contrasena", data={
        "csrf_token": "t", "correo": "90123456@empleado.golero.invalid",
    })
    fila = _fila(app, "SELECT codigo_recuperacion FROM usuarios WHERE cedula='90123456'")
    assert fila["codigo_recuperacion"] == ""
