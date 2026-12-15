from alembic import context
from CanchaApp.config import cargar_archivo_env
from CanchaApp.db.engine import build_engine, database_url

cargar_archivo_env()


def run_migrations(connection):
    context.configure(connection=connection, target_metadata=None)
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    raise RuntimeError("Estas migraciones requieren conexión; usa alembic upgrade head.")
else:
    supplied = context.config.attributes.get("connection")
    if supplied is not None:
        run_migrations(supplied)
    else:
        engine = build_engine(database_url())
        with engine.connect() as connection:
            run_migrations(connection)
        engine.dispose()
