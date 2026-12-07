"""Regression: SBOM generation must not approve a blocked assessment."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from waxprep.supplychain.checks import Assessment, Finding, Severity
from waxprep.supplychain.cli import main


class SbomGateSecurityTest(unittest.TestCase):
    def test_blocking_assessment_writes_evidence_but_exits_nonzero(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = Assessment(
                root,
                date(2026, 12, 7),
                (),
                (Finding("SC-001", Severity.BLOCKING, "bad lock"),),
            )
            output = root / "sbom.json"
            with patch("waxprep.supplychain.cli.assess", return_value=result):
                self.assertEqual(main(["sbom", "--output", str(output)]), 1)
            self.assertEqual(
                json.loads(output.read_text(encoding="utf-8"))["components"], []
            )

    def test_review_only_assessment_can_exit_zero(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = Assessment(
                root,
                date(2026, 12, 7),
                (),
                (Finding("SC-013", Severity.REVIEW, "offline"),),
            )
            with patch("waxprep.supplychain.cli.assess", return_value=result):
                self.assertEqual(main(["sbom", "--output", str(root / "sbom.json")]), 0)


if __name__ == "__main__":
    unittest.main()


def test_blocked_nonempty_sbom_is_rejected_by_cli_even_if_shape_validator_accepts(
    tmp_path,
):
    from waxprep.ci.evidence import validate_sbom_json
    from waxprep.supplychain.checks import DependencyRecord
    from waxprep.supplychain.policy import LicenseDecision

    record = DependencyRecord(
        name="example",
        version="1.0",
        direct=True,
        source_type="registry",
        source_url="https://pypi.org/simple",
        has_hashes=True,
        hashes=("sha256:ab",),
        license_id="MIT",
        license_decision=LicenseDecision.APPROVED,
        advisories=(),
    )
    assessment = Assessment(
        tmp_path,
        date(2026, 12, 7),
        (record,),
        (Finding("SC-012", Severity.BLOCKING, "synthetic advisory"),),
    )
    output = tmp_path / "sbom.json"
    with patch("waxprep.supplychain.cli.assess", return_value=assessment):
        assert main(["sbom", "--output", str(output)]) == 1
    validate_sbom_json(output)
    assert len(json.loads(output.read_text())["components"]) == 1
