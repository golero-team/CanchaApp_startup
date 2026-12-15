"""Operaciones explícitas de mantenimiento; nunca durante el arranque WSGI."""

from pathlib import Path

import click
from alembic import command
from alembic.config import Config

from CanchaApp.db.connection import obtener_conexion
from CanchaApp.db.engine import get_engine
from CanchaApp.maps_util import extraer_coordenadas_google_maps


def upgrade_database(engine):
    config = Config(str(Path(__file__).resolve().parent.parent / "alembic.ini"))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")


def registrar_comandos(app):
    @app.cli.command("importar-sqlite")
    @click.argument("origen", type=click.Path(exists=True, dir_okay=False))
    def importar_sqlite(origen):
        """Importa una copia SQLite en un PostgreSQL migrado y vacío."""
        from CanchaApp.services.migracion import importar_sqlite as importar
        for table, count in importar(get_engine(), origen).items():
            click.echo(f"{table}: {count}")

    @app.cli.command("db-upgrade")
    def db_upgrade():
        """Crea o actualiza el esquema de la DATABASE_URL configurada."""
        upgrade_database(get_engine())
        click.echo("Base de datos actualizada.")

    @app.cli.command("db-check")
    def db_check():
        """Comprueba conexión y revisión sin mostrar credenciales."""
        connection = obtener_conexion()
        try:
            version = connection.execute("SELECT version_num FROM alembic_version").fetchone()
            click.echo(f"Conexión OK. Revisión: {version[0] if version else 'sin migrar'}")
        finally:
            connection.close()

    @app.cli.command("actualizar-coordenadas")
    def actualizar_coordenadas():
        """Completa coordenadas históricas de negocios desde Google Maps."""
        connection = obtener_conexion()
        try:
            rows = connection.execute(
                "SELECT id, maps_url FROM negocios WHERE TRIM(COALESCE(maps_url, '')) != '' "
                "AND (latitud IS NULL OR longitud IS NULL)"
            ).fetchall()
        finally:
            connection.close()
        updated = 0
        for row in rows:
            lat, lng = extraer_coordenadas_google_maps(row["maps_url"])
            if lat is None or lng is None:
                continue
            connection = obtener_conexion()
            try:
                connection.execute(
                    "UPDATE negocios SET latitud=?, longitud=? WHERE id=?", (lat, lng, row["id"])
                )
                connection.commit()
                updated += 1
            finally:
                connection.close()
        click.echo(f"Negocios actualizados: {updated}/{len(rows)}")
