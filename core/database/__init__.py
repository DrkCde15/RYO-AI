"""Unified database layer for RYO platform.

Single source of truth for:
- Connection management (core/database/connection.py)
- Schema definition  (core/database/schema.py)
- Data access        (core/database/repository.py + repositories/)
"""

from core.database.connection import get_connection, get_database_path, release_connection
from core.database.module import DatabaseModule
from core.database.repository import BaseRepository

__all__ = [
    "get_connection",
    "release_connection",
    "get_database_path",
    "BaseRepository",
    "DatabaseModule",
]
