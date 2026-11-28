"""Database access: PostgreSQL when DATABASE_URL is set, else SQLite.

Follows the proven TenderBD pattern: SQL is written once with
%(name)s placeholders and translated to SQLite :name style
automatically. Datetimes are stored natively in Postgres and as
ISO-8601 text in SQLite.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

from . import config

REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIR = REPO_ROOT / "schema"

_PLACEHOLDER_RE = re.compile(r"%\((\w+)\)s")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def parse_dt(value) -> datetime | None:
    """Parse a stored timestamp (datetime or ISO text) to aware UTC."""
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class Store:
    def __init__(self, database_url: str | None = None,
                 sqlite_path: str | None = None) -> None:
        self.database_url = (database_url if database_url is not None
                             else config.database_url())
        self.sqlite_path = (sqlite_path if sqlite_path is not None
                            else config.sqlite_path())
        self.is_postgres = bool(self.database_url)
        self._conn = None

    def connect(self):
        if self._conn is not None:
            return self._conn
        if self.is_postgres:
            import psycopg
            from psycopg.rows import dict_row
            self._conn = psycopg.connect(self.database_url,
                                         autocommit=True,
                                         row_factory=dict_row)
        else:
            import sqlite3
            path = Path(self.sqlite_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(str(path),
                                         check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
        return self._conn

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def _translate(self, sql: str) -> str:
        if self.is_postgres:
            return sql
        return _PLACEHOLDER_RE.sub(r":\1", sql)

    def _execute(self, sql: str, params: dict | None = None):
        conn = self.connect()
        cur = conn.cursor()
        cur.execute(self._translate(sql), params or {})
        if not self.is_postgres:
            conn.commit()
        return cur

    def init_schema(self) -> None:
        schema_file = ("schema.sql" if self.is_postgres
                       else "schema_sqlite.sql")
        sql = (SCHEMA_DIR / schema_file).read_text()
        conn = self.connect()
        if self.is_postgres:
            with conn.cursor() as cur:
                cur.execute(sql)
        else:
            conn.executescript(sql)
            conn.commit()

    def dt(self, value: datetime | None):
        """Coerce a datetime for storage on this backend."""
        if value is None:
            return None
        return value if self.is_postgres else value.isoformat()

    @staticmethod
    def _row_to_dict(row) -> dict:
        out = dict(row)
        for col in list(out.keys()):
            value = out[col]
            if isinstance(value, datetime):
                out[col] = value.isoformat()
        return out

    def fetchone(self, sql: str, params: dict | None = None) -> dict | None:
        cur = self._execute(sql, params)
        row = cur.fetchone()
        return self._row_to_dict(row) if row else None

    def fetchall(self, sql: str, params: dict | None = None) -> list[dict]:
        cur = self._execute(sql, params)
        return [self._row_to_dict(r) for r in cur.fetchall()]

    def execute(self, sql: str, params: dict | None = None) -> None:
        self._execute(sql, params)

    def insert(self, sql: str, params: dict | None = None) -> int:
        """Run an INSERT and return the new row id."""
        conn = self.connect()
        cur = conn.cursor()
        if self.is_postgres:
            cur.execute(sql + " RETURNING id", params or {})
            return cur.fetchone()["id"]
        cur.execute(self._translate(sql), params or {})
        row_id = cur.lastrowid
        conn.commit()
        return row_id


_store: Store | None = None


def get_store() -> Store:
    global _store
    if _store is None:
        _store = Store()
    return _store


def reset_store() -> None:
    global _store
    if _store is not None:
        _store.close()
        _store = None


def set_store(store: Store | None) -> None:
    global _store
    _store = store
