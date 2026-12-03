"""Database connection lifecycle and extension protocols.

No database connections, SQLAlchemy imports or model registration occur when
this package is imported. PostgreSQL support is enabled explicitly through
configuration and the optional ``database`` dependency extra.
"""

from waxprep.database.errors import DatabaseConfigurationError, DatabaseConnectionError
from waxprep.database.runtime import DatabaseRuntime

__all__ = ["DatabaseConfigurationError", "DatabaseConnectionError", "DatabaseRuntime"]
