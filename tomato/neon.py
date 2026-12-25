"""Managed Neon connections for Vercel. No database settings are required locally."""
from contextlib import contextmanager
import os
from pathlib import Path
from threading import Lock

from psycopg_pool import ConnectionPool


class Row:
    """Support the same column-name and positional reads used with sqlite3.Row."""
    __slots__ = ("_columns", "_values")

    def __init__(self, columns, values):
        self._columns, self._values = columns, values

    def __getitem__(self, column):
        return self._values[self._columns[column] if isinstance(column, str) else column]

    def __iter__(self):
        return iter(self._values)

    def keys(self):
        return self._columns.keys()


def _row_factory(cursor):
    columns = {col.name: i for i, col in enumerate(cursor.description or ())}
    return lambda values: Row(columns, values)


class Database:
    postgres = True

    def __init__(self, raw):
        self.raw = raw

    def execute(self, query, values=()):
        # Domain statements use qmark positional binds. Only the parameter
        # marker changes here. Values remain bound by the driver.
        return self.raw.execute(query.replace("?", "%s"), values)

    def executemany(self, query, values):
        with self.raw.cursor() as cursor:
            cursor.executemany(query.replace("?", "%s"), values)


_pool = None
_lock = Lock()


def pool():
    global _pool
    with _lock:
        if _pool is None:
            url = os.environ.get("DATABASE_URL")
            if not url:
                raise RuntimeError("Connect Neon to this project's production environment.")
            _pool = ConnectionPool(url, min_size=0, max_size=10, max_idle=45, timeout=12,
                                   kwargs={"autocommit": True, "prepare_threshold": None,
                                           "row_factory": _row_factory, "connect_timeout": 8},
                                   check=ConnectionPool.check_connection, open=True)
    return _pool


def migrate():
    """Run explicitly against the dedicated database before first deployment."""
    with pool().connection() as conn, conn.transaction():
        conn.execute(Path(__file__).with_name("neon.sql").read_text(encoding="utf8"), prepare=False)
        check = conn.execute("SELECT distance(0,0,0,1) AS metres").fetchone()
        if not 111000 < check["metres"] < 112000:
            raise RuntimeError("Geographic distance check failed")


@contextmanager
def connection():
    with pool().connection() as conn:
        yield Database(conn)


@contextmanager
def session(mutate=False):
    with connection() as db, db.raw.transaction():
        if not mutate:
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        yield db


if __name__ == "__main__":
    migrate()
    print("Neon migration and distance check passed.")
