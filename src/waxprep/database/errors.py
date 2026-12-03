"""Typed failures for database configuration and lifecycle boundaries."""

from __future__ import annotations

from waxprep.errors.taxonomy import ErrorCategory, WaxPrepError


class DatabaseConfigurationError(WaxPrepError):
    """Database configuration is unusable or the optional driver is missing."""

    code = "WAX-6101"
    category = ErrorCategory.CONFIGURATION
    default_message = "The database configuration is invalid"


class DatabaseConnectionError(WaxPrepError):
    """A configured database could not be reached during startup."""

    code = "WAX-6102"
    category = ErrorCategory.DEPENDENCY_UNAVAILABLE
    default_message = "The database is unavailable"
