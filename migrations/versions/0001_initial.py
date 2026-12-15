"""Esquema inicial compatible con las bases históricas SQLite.

Revision ID: 0001
"""

import sqlite3
from alembic import op
from sqlalchemy import MetaData, create_engine
from sqlalchemy.pool import StaticPool

from CanchaApp.db.adapter import Connection
from migrations.legacy_sqlite import crear_tablas

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    target = op.get_bind()
    if target.dialect.name == "sqlite":
        crear_tablas(Connection(target))
        return

    # La definición histórica congelada se materializa solo en memoria para
    # obtener metadatos portables, sin leer ni modificar la base local del usuario.
    memory = sqlite3.connect(":memory:")
    memory.row_factory = sqlite3.Row
    crear_tablas(memory)
    memory.commit()
    source = create_engine("sqlite://", creator=lambda: memory, poolclass=StaticPool)
    metadata = MetaData(naming_convention={"fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s"})
    metadata.reflect(bind=source)
    for table in metadata.tables.values():
        table.c.id.nullable = False
        for foreign_key in table.foreign_key_constraints:
            foreign_key.use_alter = True
            foreign_key.deferrable = True
            foreign_key.initially = "IMMEDIATE"
        for index in table.indexes:
            where = index.dialect_options["sqlite"].get("where")
            if where is not None:
                index.dialect_options["postgresql"]["where"] = where
    metadata.create_all(target)
    source.dispose()


def downgrade():
    raise RuntimeError("No se elimina automáticamente el esquema con datos. Restaura un respaldo.")
