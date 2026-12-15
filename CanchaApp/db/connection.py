"""Punto de acceso compartido por los repositorios."""

from CanchaApp.db.engine import get_engine
from CanchaApp.db.adapter import Connection

SQL_NOMBRE_COMPLETO = (
    "CASE WHEN negocios.nombre IS NULL OR LOWER(TRIM(negocios.nombre)) = LOWER(TRIM(canchas.nombre)) "
    "THEN canchas.nombre ELSE negocios.nombre || ' · ' || canchas.nombre END"
)


def obtener_conexion():
    return Connection(get_engine().connect())
