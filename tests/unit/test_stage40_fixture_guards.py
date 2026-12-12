"""Focused trust-boundary tests for digest-pinned Stage 40 fixtures."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from waxprep.contracts.models.text_generation import (
    ModelTextGenerationRequest,
    ModelTextGenerationResponse,
)
from waxprep.quality_judge import QualityJudge, engine, load_synthetic_snapshot


class NeverCall:
    async def generate_text(
        self, request: ModelTextGenerationRequest
    ) -> ModelTextGenerationResponse:
        raise AssertionError("must fail before adapter call")


@pytest.mark.unit
def test_loader_maps_missing_size_malformed_digest_and_synthetic_fixture_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture_name = "ci_partial.json"
    root = tmp_path / "fixtures"
    root.mkdir()
    monkeypatch.setattr(engine, "FIXTURE_ROOT", root)
    with pytest.raises(ValueError, match="unavailable"):
        load_synthetic_snapshot(fixture_name)
    fixture = root / fixture_name
    fixture.write_bytes(b"x" * (engine.MAX_SNAPSHOT_CHARS + 1))
    with pytest.raises(ValueError, match="size"):
        load_synthetic_snapshot(fixture_name)
    fixture.write_bytes(b"{")
    with pytest.raises(ValueError, match="malformed"):
        load_synthetic_snapshot(fixture_name)
    fixture.write_bytes(b'{"synthetic":true}')
    with pytest.raises(ValueError, match="digest"):
        load_synthetic_snapshot(fixture_name)
    fixture.write_bytes(b'{"synthetic":false}')
    manifest = engine.FIXTURE_MANIFEST["fixture-ci-1"]
    monkeypatch.setitem(
        engine.FIXTURE_MANIFEST,
        "fixture-ci-1",
        (fixture_name, *manifest[1:4], hashlib.sha256(fixture.read_bytes()).hexdigest()),
    )
    with pytest.raises(ValueError, match="not explicitly synthetic"):
        load_synthetic_snapshot(fixture_name)


@pytest.mark.unit
def test_loader_rejects_manifest_traversal_and_judge_checks_trusted_fixture_integrity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    trusted = load_synthetic_snapshot("ci_partial.json")
    engine.FIXTURE_MANIFEST["fixture-ci-1"]
    root = tmp_path / "fixtures"
    root.mkdir()
    outside = tmp_path / "outside.json"
    outside.write_bytes((engine.FIXTURE_ROOT / "ci_partial.json").read_bytes())
    (root / "ci_partial.json").symlink_to(outside)
    monkeypatch.setattr(engine, "FIXTURE_ROOT", root)
    with pytest.raises(ValueError, match="escapes"):
        load_synthetic_snapshot("ci_partial.json")
    from waxprep.quality_judge.engine import _assert_registered_snapshot

    with pytest.raises(ValueError, match="escapes"):
        _assert_registered_snapshot(trusted)
    (root / "ci_partial.json").unlink()
    fixture = root / "ci_partial.json"
    fixture.write_bytes(b"x" * (engine.MAX_SNAPSHOT_CHARS + 1))
    with pytest.raises(ValueError, match="unavailable or malformed"):
        _assert_registered_snapshot(trusted)
    fixture.unlink()
    fixture.write_bytes(b'{"synthetic":false}')
    with pytest.raises(ValueError, match="invalid"):
        _assert_registered_snapshot(trusted)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_judge_registered_snapshot_validation_rejects_metadata_and_digest_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    trusted = load_synthetic_snapshot("ci_partial.json")
    root = tmp_path / "fixtures"
    root.mkdir()
    (root / "ci_partial.json").write_bytes((engine.FIXTURE_ROOT / "ci_partial.json").read_bytes())
    monkeypatch.setattr(engine, "FIXTURE_ROOT", root)
    variants = [
        trusted.model_copy(update={"kind": engine.SubjectKind.TEACHING_RESPONSE}),
        trusted.model_copy(update={"rubric_version": "wrong"}),
        trusted.model_copy(update={"available_evidence_ids": ("other",)}),
        trusted.model_copy(update={"fixture_sha256": "0" * 64}),
        trusted.model_copy(update={"payload_json": '{"synthetic":true,"forged":true}'}),
    ]
    for item in variants:
        with pytest.raises(
            ValueError, match="registered synthetic fixture|exact registered fixture"
        ):
            await QualityJudge().evaluate(item, NeverCall())
    (root / "ci_partial.json").write_bytes(b"{")
    with pytest.raises(ValueError, match="unavailable or malformed"):
        await QualityJudge().evaluate(trusted, NeverCall())


@pytest.mark.unit
@pytest.mark.asyncio
async def test_prior_guidance_and_total_request_bounds_reject_before_adapter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snapshot = load_synthetic_snapshot("ci_partial.json")
    for value in ((" ",), ("x" * 801,), tuple("valid" for _ in range(5)), (1,)):
        with pytest.raises(ValueError, match="prior guidance"):
            await QualityJudge().evaluate(snapshot, NeverCall(), prior_guidance=value)  # type: ignore[arg-type]
    monkeypatch.setattr(engine, "MAX_MODEL_INPUT_CHARS", 1)
    with pytest.raises(ValueError, match="input exceeds"):
        await QualityJudge().evaluate(snapshot, NeverCall())
    monkeypatch.setattr(engine, "MAX_MODEL_INPUT_CHARS", 18_000)
    for subject_output in ("x" * 4_001, 12):
        with pytest.raises(ValueError, match="subject output"):
            await QualityJudge().evaluate(
                snapshot,
                NeverCall(),
                subject_output=subject_output,  # type: ignore[arg-type]
            )
