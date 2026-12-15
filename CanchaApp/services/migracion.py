"""Importación explícita SQLite → PostgreSQL, con destino vacío y verificación."""

import sqlite3
from pathlib import Path

from sqlalchemy import MetaData, select, func, text


def importar_sqlite(engine, origen):
    if engine.dialect.name != "postgresql":
        raise ValueError("La importación requiere un destino PostgreSQL.")
    source = sqlite3.connect(Path(origen).resolve().as_uri() + "?mode=ro", uri=True)
    source.row_factory = sqlite3.Row
    try:
        source.execute("BEGIN")
        if source.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("La base de origen no supera la comprobación de integridad.")
        if source.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("La base de origen contiene referencias inválidas.")
        names = [r[0] for r in source.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' AND name != 'alembic_version' ORDER BY name"
        )]
        counts = {}
        with engine.begin() as target:
            metadata = MetaData()
            metadata.reflect(bind=target, only=names)
            quote = target.dialect.identifier_preparer.quote
            tables = [metadata.tables[n] for n in names]
            target.exec_driver_sql("LOCK TABLE " + ",".join(quote(n) for n in names) + " IN ACCESS EXCLUSIVE MODE")
            for table in tables:
                if target.scalar(select(func.count()).select_from(table)):
                    raise ValueError(f"El destino debe estar vacío: {table.name} contiene registros.")
            target.exec_driver_sql("SET CONSTRAINTS ALL DEFERRED")
            for table in tables:
                source_name = '"' + table.name.replace('"', '""') + '"'
                rows = source.execute("SELECT * FROM " + source_name)
                total = 0
                while batch := rows.fetchmany(500):
                    target.execute(table.insert(), [dict(r) for r in batch])
                    total += len(batch)
                counts[table.name] = total
                if target.scalar(select(func.count()).select_from(table)) != total:
                    raise ValueError(f"No coincide el número de registros en {table.name}.")
                if total:
                    target.execute(text(
                        "SELECT setval(pg_get_serial_sequence(:table, 'id'), "
                        f"(SELECT MAX(id) FROM {quote(table.name)}), true)"
                    ), {"table": table.name})
            target.exec_driver_sql("SET CONSTRAINTS ALL IMMEDIATE")
        return counts
    finally:
        source.close()
