"""Shared migration metadata, schema identity and naming conventions.

Stage-owned table modules register actual metadata; this is the shared owner.
"""

from __future__ import annotations

from sqlalchemy import MetaData

APPLICATION_SCHEMA = "waxprep"
MIGRATION_VERSION_TABLE = "alembic_version"
MIGRATION_VERSION_SCHEMA = "public"

NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

metadata = MetaData(schema=APPLICATION_SCHEMA, naming_convention=NAMING_CONVENTION)
