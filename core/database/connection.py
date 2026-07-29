"""Single source of truth for SQLite connections.

Replaces both memory.py:conectar_sqlite() and
database/sqlite/connection.py:get_connection().

All existing code continues to work via adapters that delegate here.
"""

from __future__ import annotations

import os
import sqlite3
import threading
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

load_dotenv(override=True)

BASE_DIR = Path(__file__).resolve().parent.parent.parent
DEFAULT_DATABASE_PATH = str(BASE_DIR / "ryo.sqlite3")
MEMORY_DB = ":memory:"

_local = threading.local()


def get_database_path() -> str:
    configured = (os.getenv("SQLITE_DB_PATH") or os.getenv("RYO_DB_PATH") or "").strip()
    if not configured:
        return DEFAULT_DATABASE_PATH
    if configured == MEMORY_DB:
        return MEMORY_DB
    path = Path(configured).expanduser()
    if path.is_absolute():
        return str(path)
    return str(BASE_DIR / path)


def get_connection() -> sqlite3.Connection:
    database_path = get_database_path()

    if database_path != MEMORY_DB:
        Path(database_path).parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(
        database_path,
        detect_types=sqlite3.PARSE_DECLTYPES | sqlite3.PARSE_COLNAMES,
        timeout=30,
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if database_path != MEMORY_DB:
        conn.execute("PRAGMA journal_mode = WAL")
    return conn


def release_connection(conn: Optional[sqlite3.Connection]) -> None:
    if conn is not None:
        conn.close()
