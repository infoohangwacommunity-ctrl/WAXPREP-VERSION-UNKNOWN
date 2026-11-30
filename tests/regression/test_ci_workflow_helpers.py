"""Direct branch-coverage proofs for the Stage 10 workflow helpers.

The main workflow-audit suite runs the real ``quality-gate.yml`` through the
public ``audit_workflows`` entrypoint. These tests call the small parsing
helpers directly so the false arms of their guards are exercised against
synthetic job blocks rather than the single shape of the real workflow.
"""

from __future__ import annotations

from waxprep.ci.workflows import (
    DOWNLOAD_ARTIFACT_ACTION,
    UPLOAD_ARTIFACT_ACTION,
    _action_with_blocks,
    _downloads,
    _steps,
    _uploads,
)


def test_steps_ignores_non_mapping_and_non_list_steps() -> None:
    job = {"steps": ["not-a-mapping", {"run": "echo ok"}]}
    assert _steps(job) == ({"run": "echo ok"},)
    assert _steps({}) == ()
    assert _steps({"steps": "not-a-list"}) == ()


def test_action_with_blocks_skips_steps_without_a_block() -> None:
    job = {
        "steps": [
            {"uses": f"{UPLOAD_ARTIFACT_ACTION}@sha", "with": {"name": "a", "path": "a/"}},
            {"uses": f"{UPLOAD_ARTIFACT_ACTION}@sha"},
            {"uses": "actions/checkout@sha", "with": {"name": "ignored"}},
            {"uses": 123, "with": {"name": "ignored"}},
            {"run": "echo", "with": {"name": "ignored"}},
        ]
    }
    assert _action_with_blocks(job, UPLOAD_ARTIFACT_ACTION) == ({"name": "a", "path": "a/"},)


def test_uploads_and_downloads_ignore_blank_names() -> None:
    upload = {
        "steps": [
            {"uses": f"{UPLOAD_ARTIFACT_ACTION}@sha", "with": {"path": "x/"}},
            {"uses": f"{UPLOAD_ARTIFACT_ACTION}@sha", "with": {"name": "named", "path": "y/"}},
        ]
    }
    download = {
        "steps": [
            {"uses": f"{DOWNLOAD_ARTIFACT_ACTION}@sha", "with": {"path": "z/"}},
            {"uses": f"{DOWNLOAD_ARTIFACT_ACTION}@sha", "with": {"pattern": "p-*", "path": "w/"}},
        ]
    }
    assert _uploads(upload) == {"named": "y/"}
    assert _downloads(download) == {"p-*": "w/"}
