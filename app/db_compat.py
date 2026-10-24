"""SQLite transaction strategy.

PostgreSQL serialises stock changes with SELECT ... FOR UPDATE (see services/stock.py).
SQLite has no row locks, so every SQLite transaction starts with BEGIN IMMEDIATE: the
first transaction to touch the database takes the write lock and competing writers wait
(busy_timeout) instead of reading a stale quantity. Python's implicit sqlite3 transaction
handling is switched off so SQLAlchemy controls BEGIN/COMMIT.
"""
import sqlite3

from sqlalchemy import event
from sqlalchemy.engine import Engine


@event.listens_for(Engine, "connect")
def _sqlite_connect(dbapi_connection, _record):
    if isinstance(dbapi_connection, sqlite3.Connection):
        dbapi_connection.isolation_level = None
        cur = dbapi_connection.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA busy_timeout=30000")
        cur.execute("PRAGMA journal_mode=WAL")
        cur.close()


@event.listens_for(Engine, "begin")
def _sqlite_begin(conn):
    if conn.dialect.name == "sqlite":
        conn.exec_driver_sql("BEGIN IMMEDIATE")
