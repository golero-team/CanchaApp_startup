"""Motores por aplicación, con pool acotado y configuración por entorno."""

import os
from pathlib import Path

from flask import current_app, has_app_context
from sqlalchemy import create_engine, event
from sqlalchemy.engine import make_url

from CanchaApp.config import RUTA_BD


def database_url():
    return os.environ.get("DATABASE_URL") or "sqlite:///" + Path(RUTA_BD).as_posix()


def _verificar_sqlite_existe(app):
    """Impide crear una base vacía en silencio si el archivo esperado no existe.

    Se conserva el comportamiento histórico: solo se permite crear una base nueva
    en pruebas o con INICIALIZAR_BD=1.
    """
    parsed = make_url(app.config["DATABASE_URL"])
    if parsed.get_backend_name() != "sqlite" or parsed.database in (None, "", ":memory:"):
        return
    ruta = Path(parsed.database)
    if ruta.exists() or app.config.get("TESTING") or os.environ.get("INICIALIZAR_BD", "0") == "1":
        return
    raise FileNotFoundError(
        f"[Ready Match] No se encontró la base de datos en la ruta esperada: {ruta}\n"
        "La aplicación se detuvo para evitar crear una base vacía por accidente.\n"
        "Restaura una copia desde backups/ o inicia intencionalmente una base nueva con "
        "INICIALIZAR_BD=1 python app.py."
    )


def build_engine(url, *, pool_size=5, max_overflow=5):
    parsed = make_url(url)
    if parsed.drivername in ("postgres", "postgresql"):
        parsed = parsed.set(drivername="postgresql+psycopg")
    if parsed.get_backend_name() not in ("sqlite", "postgresql"):
        raise ValueError("DATABASE_URL debe ser SQLite o PostgreSQL.")
    options = dict(pool_pre_ping=True)
    if parsed.get_backend_name() == "sqlite":
        options["connect_args"] = {"timeout": 15, "check_same_thread": False}
    else:
        options.update(pool_size=pool_size, max_overflow=max_overflow, pool_timeout=15)
        options["connect_args"] = {"connect_timeout": 10}
        if str(parsed.query.get("port", "")) == "6543" or parsed.port == 6543:
            options["connect_args"]["prepare_threshold"] = None
    engine = create_engine(parsed, **options)
    if parsed.get_backend_name() == "sqlite":
        @event.listens_for(engine, "connect")
        def sqlite_options(dbapi_connection, _record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA journal_mode = WAL")
            cursor.execute("PRAGMA synchronous = NORMAL")
            cursor.execute("PRAGMA foreign_keys = ON")
            cursor.execute("PRAGMA busy_timeout = 15000")
            cursor.close()
    return engine


def init_db(app):
    app.config.setdefault("DATABASE_URL", database_url())
    _verificar_sqlite_existe(app)
    app.extensions["database"] = build_engine(
        app.config["DATABASE_URL"],
        pool_size=int(os.environ.get("DB_POOL_SIZE", "5")),
        max_overflow=int(os.environ.get("DB_MAX_OVERFLOW", "5")),
    )


def get_engine():
    if not has_app_context():
        raise RuntimeError("Usa una petición Flask, un comando CLI o app.app_context().")
    return current_app.extensions["database"]
