"""Regression for malformed native evidence status validation."""

import unittest

from waxprep.ci.evidence import (
    EXPLORATION_VERSIONS,
    EvidenceError,
    _validate_native_exploration_result,
)


class ExplorationStatusTests(unittest.TestCase):
    def test_non_string_or_unknown_status_fails_as_evidence_error(self) -> None:
        for status in ([], {}, None, 1, "unexpected"):
            with self.subTest(status=status):
                run = {
                    "engine": "mutmut",
                    "target": "core-pure",
                    "budget_seconds": 180,
                    "orchestration": {
                        "schema_version": 1,
                        "source_commit": "abc",
                        "status": status,
                    },
                }
                with self.assertRaisesRegex(EvidenceError, "unrecognized or unsupported status"):
                    _validate_native_exploration_result(
                        run, expected_commit="abc", lane="repository-wide"
                    )

    def test_valid_status_proceeds_to_plan_validation(self) -> None:
        for status in ("completed", "findings", "failed", "timed_out"):
            with self.subTest(status=status):
                run = {
                    "engine": "mutmut",
                    "target": "core-pure",
                    "budget_seconds": 180,
                    "orchestration": {
                        "schema_version": 1,
                        "source_commit": "abc",
                        "status": status,
                    },
                }
                with self.assertRaisesRegex(EvidenceError, "exactly one explicit plan row"):
                    _validate_native_exploration_result(
                        run, expected_commit="abc", lane="repository-wide"
                    )

    def test_unhashable_finding_kind_is_rejected(self) -> None:
        engine, target, commit = "atheris-libfuzzer", "contract-validation", "abc"
        budget, version = 30, EXPLORATION_VERSIONS[engine]
        timestamp = "2026-12-07T00:00:00+00:00"
        for kind in ([], {}, None, 1, "invalid", "crash", "timeout", "leak"):
            with self.subTest(kind=kind):
                native = {
                    "source": {"commit": commit, "target": target},
                    "engine": {"name": "Atheris/libFuzzer", "version": version},
                    "limits": {"campaign_seconds": budget},
                    "coverage_progress": {
                        "total_runs_reported": 1,
                        "max_edge_coverage_events": 0,
                        "max_feature_count": 0,
                    },
                    "findings": [
                        {
                            "name": "crash",
                            "kind": kind,
                            "size_bytes": 1,
                            "sha256": "0" * 64,
                        }
                    ],
                    "campaign_status": "findings",
                }
                result = {
                    "schema_version": 1,
                    "status": "findings",
                    "engine": {"name": engine, "version": version},
                    "target": target,
                    "source_commit": commit,
                    "error": "findings",
                    "started_at": timestamp,
                    "finished_at": timestamp,
                    "duration_seconds": 0,
                    "summary": {
                        "runs": 1,
                        "max_edge_coverage_events": 0,
                        "max_feature_count": 0,
                        "finding_count": 1,
                    },
                    "engine_evidence": {"report": native},
                }
                run = {
                    "engine": engine,
                    "target": target,
                    "budget_seconds": budget,
                    "orchestration": {
                        "schema_version": 1,
                        "source_commit": commit,
                        "status": "findings",
                        "plan": [{"engine": engine, "target": target, "supported": True}],
                        "results": [result],
                    },
                }
                if kind in ("crash", "timeout", "leak"):
                    summary = _validate_native_exploration_result(
                        run, expected_commit=commit, lane="repository-wide"
                    )
                    self.assertEqual(summary["status"], "findings")
                else:
                    with self.assertRaisesRegex(EvidenceError, "unknown artifact kind"):
                        _validate_native_exploration_result(
                            run, expected_commit=commit, lane="repository-wide"
                        )


if __name__ == "__main__":
    unittest.main()


def test_unhashable_run_pair_is_rejected() -> None:
    for field in ("engine", "target"):
        for value in ([], {}, None, 1, "invalid"):
            run = {"engine": "mutmut", "target": "core-pure", field: value}
            with unittest.TestCase().subTest(field=field, value=value):
                with unittest.TestCase().assertRaisesRegex(
                    EvidenceError, "unregistered engine/target pair"
                ):
                    _validate_native_exploration_result(
                        run, expected_commit="abc", lane="repository-wide"
                    )
