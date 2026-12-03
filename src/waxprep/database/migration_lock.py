"""Serialize online schema changes across deployment processes."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sqlalchemy.engine import Connection

# Reserved for the single WaxPrep migration stream. The two-int PostgreSQL
# advisory-lock namespace avoids relying on a hash function/version for identity.
MIGRATION_LOCK_KEY: tuple[int, int] = (1_463_897_171, 22)


def run_with_migration_lock[T](
    connection: Connection,
    operation: Callable[[], T],
) -> T:
    """Run one operation while holding WaxPrep's session-level PG advisory lock.

    The lock is held on the same connection Alembic uses, across migration
    transactions and any explicitly requested autocommit blocks. If migration
    code fails, clear the aborted transaction before unlocking. Closing the
    connection remains PostgreSQL's final safety net if unlock itself fails.
    """
    from sqlalchemy import text

    namespace, lock = MIGRATION_LOCK_KEY
    connection.execute(
        text("SELECT pg_advisory_lock(:namespace, :lock)"),
        {
            "namespace": namespace,
            "lock": lock,
        },
    )
    connection.commit()

    try:
        result = operation()
    except BaseException as migration_error:
        try:
            _release_lock(connection, namespace=namespace, lock=lock)
        except Exception as unlock_error:
            migration_error.add_note(
                "Migration lock release failed; the database connection will be closed "
                f"to release its session lock: {unlock_error!r}"
            )
        raise
    else:
        _release_lock(connection, namespace=namespace, lock=lock)
        return result


def _release_lock(connection: Connection, *, namespace: int, lock: int) -> None:
    """Release the acquired session lock, preserving connection transaction state."""
    if connection.in_transaction():
        connection.rollback()
    from sqlalchemy import text

    result = connection.execute(
        text("SELECT pg_advisory_unlock(:namespace, :lock)"),
        {"namespace": namespace, "lock": lock},
    )
    released = result.scalar_one()
    connection.commit()
    if not released:
        raise RuntimeError("WaxPrep migration advisory lock was not held at release")
