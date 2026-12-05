"""PostgreSQL behind the same small interface the code uses with sqlite3.

db.py is written for SQLite: `conn.execute(sql, params)` with `?` placeholders,
rows read as `row["column"]` / `dict(row)`, and `cursor.lastrowid` after an
INSERT. connect() returns a connection that accepts exactly that and turns each
statement into its PostgreSQL form (see translate), so the queries in db.py
stay the same for both databases.
"""
import re
from functools import lru_cache

import psycopg
from psycopg.rows import dict_row

IntegrityError = psycopg.errors.IntegrityError

# SQLite's datetime('now'): UTC, "YYYY-MM-DD HH:MM:SS". The date columns are
# TEXT in both databases, so values look and compare the same.
_NOW = "to_char(now() AT TIME ZONE 'utc', 'YYYY-MM-DD HH24:MI:SS')"


@lru_cache(maxsize=None)
def translate(sql):
    """One SQLite statement from db.py -> the PostgreSQL statement."""
    sql = sql.strip()
    sql = sql.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY")
    sql = sql.replace("datetime('now')", _NOW)
    sql = re.sub(r"\bBLOB\b", "BYTEA", sql)
    sql = sql.replace("LIKE ? COLLATE NOCASE", "ILIKE ?")
    sql = re.sub(r"\bIS \?", "IS NOT DISTINCT FROM ?", sql)  # "= ?" that also matches NULL
    # PostgreSQL lower-cases unquoted names; quoting keeps this column's
    # capital letter, which the API returns as the JSON key.
    sql = sql.replace("clicks_to_Fixed", '"clicks_to_Fixed"')
    sql = sql.replace("?", "%s")
    if sql.upper().startswith("INSERT"):
        sql += " RETURNING id"  # every table has an id; gives lastrowid
    return sql


class _Result:
    """What execute() returns for statements that produce no rows to read."""
    lastrowid = None
    rowcount = -1

    def __init__(self, lastrowid=None, rowcount=-1):
        self.lastrowid = lastrowid
        self.rowcount = rowcount

    def fetchone(self):
        return None

    def fetchall(self):
        return []

    def __iter__(self):
        return iter(())


class Connection:
    def __init__(self, url):
        self._conn = psycopg.connect(url, row_factory=dict_row, connect_timeout=10)

    def execute(self, sql, params=()):
        if sql.lstrip().upper().startswith("PRAGMA"):
            return _Result()  # SQLite-only switches; foreign keys are always on here
        statement = translate(sql)
        cursor = self._conn.execute(statement, tuple(params))
        if statement.startswith(("INSERT", "insert")):
            row = cursor.fetchone()
            return _Result(row["id"] if row else None, cursor.rowcount)
        return cursor  # fetchone / fetchall / iteration give dict rows

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()  # like sqlite3: anything not committed is discarded


def connect(url):
    return Connection(url)
