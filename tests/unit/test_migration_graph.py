"""The central migration history must remain unambiguous."""

from __future__ import annotations

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


def test_migration_history_has_one_resolved_head() -> None:
    """CI rejects unreconciled revision branches before they reach deployment."""
    config = Config(str(REPOSITORY_ROOT / "alembic.ini"))
    scripts = ScriptDirectory.from_config(config)

    heads = scripts.get_heads()
    assert len(heads) == 1
    assert scripts.get_revision(heads[0]) is not None
