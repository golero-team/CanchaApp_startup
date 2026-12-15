"""Adaptador del SQL parametrizado histórico sobre SQLAlchemy.

Conserva el contrato de los repositorios (filas por clave/índice y lastrowid).
Las diferencias de dialecto están aquí, nunca en las rutas HTTP.
"""

import re
import hashlib

from sqlalchemy import text

_LITERAL = re.compile(r"('(?:''|[^'])*'|\"(?:\"\"|[^\"])*\")")


def prepare_sql(sql, parameters, postgres=False):
    sql = sql.strip().rstrip(";")
    if postgres:
        ignore = bool(re.match(r"INSERT\s+OR\s+IGNORE\b", sql, re.I))
        sql = re.sub(r"INSERT\s+OR\s+IGNORE\b", "INSERT", sql, flags=re.I)
        sql = re.sub(r"GROUP_CONCAT\(DISTINCT\s+(\w+)\)", r"string_agg(DISTINCT \1, ',')", sql, flags=re.I)
        if ignore:
            sql += " ON CONFLICT DO NOTHING"
        if re.match(r"INSERT\s+INTO\b", sql, re.I) and not re.search(r"\bRETURNING\b", sql, re.I):
            sql += " RETURNING id"
    values = iter(enumerate(parameters))
    bindings = {}

    def bind(_match):
        index, value = next(values)
        key = f"p{index}"
        bindings[key] = value
        return ":" + key

    parts = _LITERAL.split(sql)
    for i in range(0, len(parts), 2):
        parts[i] = re.sub(r"\?", bind, parts[i])
    for i in range(1, len(parts), 2):
        parts[i] = parts[i].replace(":", r"\:")
    if next(values, None) is not None:
        raise ValueError("Más parámetros que marcadores SQL.")
    return "".join(parts), bindings


class Row(dict):
    def __getitem__(self, key):
        if isinstance(key, int):
            return tuple(self.values())[key]
        return super().__getitem__(key)


class Cursor:
    def __init__(self, connection):
        self.connection = connection
        self.result = None
        self.lastrowid = None
        self.rowcount = -1

    def execute(self, sql, parameters=()):
        connection = self.connection.raw
        postgres = connection.dialect.name == "postgresql"
        if sql.strip().upper() == "BEGIN IMMEDIATE":
            self.connection.begin_atomic()
            return self
        statement, bindings = prepare_sql(sql, parameters, postgres)
        self.result = connection.execute(text(statement), bindings)
        self.rowcount = self.result.rowcount
        self.lastrowid = None
        if postgres and re.match(r"INSERT\s+INTO\b", statement, re.I):
            row = self.result.fetchone()
            self.lastrowid = row[0] if row else None
        elif not postgres:
            self.lastrowid = self.result.lastrowid
        return self

    def fetchone(self):
        row = self.result.fetchone()
        return Row(row._mapping) if row is not None else None

    def fetchall(self):
        return [Row(row._mapping) for row in self.result.fetchall()]

    def __iter__(self):
        while (row := self.fetchone()) is not None:
            yield row


class Connection:
    def __init__(self, raw):
        self.raw = raw

    def cursor(self):
        return Cursor(self)

    def begin_atomic(self, resource=None):
        """Bloqueo por cancha; las operaciones multirrecurso usan exclusión global.

        El bloqueo compartido global permite canchas independientes en paralelo
        y coordina estas operaciones con aceptación de duelos y bloqueos de rango.
        """
        if self.raw.dialect.name == "sqlite":
            self.raw.exec_driver_sql("BEGIN IMMEDIATE")
            return
        global_key = 72623859790382856
        if resource is None:
            self.raw.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": global_key})
        else:
            self.raw.execute(text("SELECT pg_advisory_xact_lock_shared(:key)"), {"key": global_key})
            key = int.from_bytes(hashlib.blake2b(resource.encode(), digest_size=8).digest(), "big", signed=True)
            self.raw.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})

    def execute(self, sql, parameters=()):
        return self.cursor().execute(sql, parameters)

    def commit(self):
        self.raw.commit()

    def rollback(self):
        self.raw.rollback()

    def close(self):
        self.raw.close()
