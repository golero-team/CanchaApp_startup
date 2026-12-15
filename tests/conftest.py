import os
import uuid

import pytest
from sqlalchemy import create_engine, text

from CanchaApp import create_app
from CanchaApp.cli import upgrade_database
from CanchaApp.db.connection import obtener_conexion


@pytest.fixture
def app(tmp_path):
    url = os.environ.get("TEST_DATABASE_URL")
    admin = None
    schema = None
    if url:
        admin = create_engine(url)
        schema = "test_" + uuid.uuid4().hex
        with admin.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    else:
        url = "sqlite:///" + (tmp_path / "test.db").as_posix()
    application = create_app({"TESTING": True, "SECRET_KEY": "test-only", "DATABASE_URL": url})
    engine = application.extensions["database"]
    if schema:
        from sqlalchemy import event

        @event.listens_for(engine, "connect")
        def set_schema(connection, _record):
            connection.autocommit = True
            with connection.cursor() as cursor:
                cursor.execute(f'SET search_path TO "{schema}"')
            connection.autocommit = False
    upgrade_database(engine)
    with application.app_context():
        c = obtener_conexion()
        for name, role in [("Dueño", "administrador"), ("Jugador", "jugador"), ("Otro", "administrador")]:
            c.execute(
                "INSERT INTO usuarios (nombre,correo,contrasena,tipo_usuario) VALUES (?,?,?,?)",
                (name, name + "@test.invalid", "test-only", role),
            )
        c.execute("INSERT INTO negocios (administrador_id,nombre,direccion,hora_apertura,hora_cierre) "
                  "VALUES (1,'Negocio de prueba','Dirección','07:00','22:00')")
        c.execute("INSERT INTO canchas (nombre,direccion,precio,tipo_futbol,imagen,administrador_id,negocio_id) "
                  "VALUES ('Cancha de prueba','Dirección',100000,'Fútbol 5','imagenes/cancha1.jpg',1,1)")
        c.commit()
        c.close()
    yield application
    engine.dispose()
    if admin:
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()
