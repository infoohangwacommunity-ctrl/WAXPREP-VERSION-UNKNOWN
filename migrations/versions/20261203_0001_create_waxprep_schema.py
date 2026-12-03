"""Create the WaxPrep-owned PostgreSQL schema namespace.

Revision ID: 22a000000000
Revises: None
Create Date: 2026-12-03
"""

from __future__ import annotations

from alembic import op
from sqlalchemy.schema import CreateSchema, DropSchema

from waxprep.database.schema import APPLICATION_SCHEMA

revision: str = "22a000000000"
down_revision: str | None = None
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Establish the application namespace; domain tables belong to later stages."""
    op.execute(CreateSchema(APPLICATION_SCHEMA))


def downgrade() -> None:
    """Drop only an empty schema; PostgreSQL refuses to discard contained data."""
    op.execute(DropSchema(APPLICATION_SCHEMA))
