"""Adapter that delegates to core.database.connection.

This module exists only for backward compatibility.
All new code should import from core.database.connection directly.
"""

from core.database.connection import get_connection, release_connection  # noqa: F401
from core.database.connection import get_database_path  # noqa: F401
