"""Excepciones comunes durante la transición de repositorios SQL."""

import sqlite3
from sqlalchemy import exc

IntegrityError = (sqlite3.IntegrityError, exc.IntegrityError)
OperationalError = (sqlite3.OperationalError, exc.OperationalError, exc.TimeoutError)
