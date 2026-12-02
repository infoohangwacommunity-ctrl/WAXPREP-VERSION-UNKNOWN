"""Stage 10 CI CLI.

Usage:
    python -m waxprep.ci.cli record --job quality-gate --class blocking \
        --status failure --commit <sha> --run-id <id> --output ci-evidence
    python -m waxprep.ci.cli accept --evidence-dir ci-evidence --commit <sha> \
        --coverage coverage.xml --sbom sbom.json --report acceptance.json
    python -m waxprep.ci.cli audit [--root .]

``record`` writes one job's evidence. ``accept`` validates evidence and
required reports, writes a machine-readable decision and fails the job unless
the commit is accepted. ``audit`` checks the workflow definitions themselves.
No subcommand installs, upgrades or deploys anything.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path

from waxprep.ci.acceptance import evaluate_acceptance
from waxprep.ci.evidence import (
    EvidenceError,
    build_record,
    load_evidence,
    validate_coverage_xml,
    validate_sbom_json,
    write_record,
)
from waxprep.ci.impact import ImpactAnalysisError, build_impact_report, write_impact_report
from waxprep.ci.inventory import InventoryError, build_report, write_report
from waxprep.ci.protection import (
    POLICY_FILENAME,
    ProtectionPolicyError,
    compare_policy,
    load_policy,
)
from waxprep.ci.report import decision_to_dict, render_markdown
from waxprep.ci.workflows import audit_workflows

#: Seconds to wait for a ``gh api`` call before failing the command.
_GH_TIMEOUT_SECONDS = 60


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="WaxPrep continuous integration (Stage 10)")
    subparsers = parser.add_subparsers(dest="command", required=True)

    record = subparsers.add_parser("record", help="Record one job's evidence")
    record.add_argument("--job", required=True, help="Stable job identifier")
    record.add_argument(
        "--class",
        dest="check_class",
        required=True,
        choices=["blocking", "advisory"],
        help="Whether this job blocks acceptance",
    )
    record.add_argument("--status", required=True, help="Job outcome (success, failure, ...)")
    record.add_argument("--commit", required=True, help="Commit SHA the job assessed")
    record.add_argument("--run-id", required=True, help="Workflow run identifier")
    record.add_argument("--exit-code", type=int, help="Exit code of the executed check")
    record.add_argument(
        "--phase",
        default="check",
        choices=["check", "setup"],
        help="Stage that produced the status: the check itself, or environment preparation",
    )
    record.add_argument("--output", required=True, help="Evidence output directory")

    accept = subparsers.add_parser("accept", help="Decide acceptance from recorded evidence")
    accept.add_argument("--evidence-dir", required=True, help="Directory of evidence records")
    accept.add_argument("--commit", required=True, help="Commit SHA under assessment")
    accept.add_argument("--coverage", required=True, help="Required coverage XML report")
    accept.add_argument("--sbom", required=True, help="Required CycloneDX SBOM")
    accept.add_argument("--report", required=True, help="Machine-readable decision output path")
    accept.add_argument("--summary", help="Append the Markdown report to this file")
    accept.add_argument(
        "--minimum-coverage",
        type=float,
        default=1.0,
        help="Required coverage line rate (default: 1.0)",
    )
    accept.add_argument(
        "--minimum-branch-coverage",
        type=float,
        default=1.0,
        help=(
            "Required coverage branch rate (default: 1.0). A report without a "
            "branch-rate is rejected while this policy is active."
        ),
    )

    audit = subparsers.add_parser("audit", help="Audit workflow definitions")
    audit.add_argument("--root", default=".", help="Project root (default: .)")

    inventory = subparsers.add_parser(
        "inventory", help="Inventory tracked files and their verification methods"
    )
    inventory.add_argument("--root", default=".", help="Project root (default: .)")
    inventory.add_argument(
        "--output",
        help="Write the machine-readable inventory JSON to this path",
    )

    impact = subparsers.add_parser(
        "impact", help="Compare committed trees and report changed-code dependencies"
    )
    impact.add_argument("--root", default=".", help="Project repository root (default: .)")
    impact.add_argument("--base", required=True, help="Full base commit SHA")
    impact.add_argument("--head", required=True, help="Full head commit SHA")
    impact.add_argument("--output", help="Write the machine-readable impact report JSON")

    protection = subparsers.add_parser(
        "protection", help="Verify or apply the declared branch protection"
    )
    protection.add_argument("--root", default=".", help="Project root (default: .)")
    protection.add_argument(
        "--repository",
        required=True,
        help="GitHub repository as owner/name (required; no implicit network)",
    )
    protection.add_argument(
        "--branch",
        help="Branch to check (default: the policy's branch)",
    )
    protection.add_argument(
        "--apply",
        action="store_true",
        help="Write the policy to GitHub (needs a token with admin on the repository)",
    )
    protection.add_argument(
        "--dry-run",
        action="store_true",
        help="With --apply, print the request body instead of sending it",
    )
    return parser


def _record(args: argparse.Namespace) -> int:
    try:
        record = build_record(
            job=args.job,
            check_class=args.check_class,
            status=args.status,
            commit=args.commit,
            workflow_run_id=args.run_id,
            exit_code=args.exit_code,
            phase=args.phase,
        )
    except EvidenceError as exc:
        print(f"CI evidence error: {exc}", file=sys.stderr)
        return 1

    path = write_record(Path(args.output), record)
    print(f"Recorded {record.job} evidence as {record.status.value} in {path}")
    return 0


def _collect_report_failures(args: argparse.Namespace) -> list[str]:
    try:
        validate_coverage_xml(
            Path(args.coverage),
            minimum=args.minimum_coverage,
            minimum_branch=args.minimum_branch_coverage,
        )
    except EvidenceError as exc:
        coverage_failure = str(exc)
        failures = [coverage_failure]
    else:
        failures = []

    try:
        validate_sbom_json(Path(args.sbom))
    except EvidenceError as exc:
        failures.append(str(exc))
    return failures


def _write_summary(path: str, markdown: str) -> None:
    with Path(path).open("a", encoding="utf-8") as handle:
        handle.write(markdown)


def _accept(args: argparse.Namespace) -> int:
    try:
        records = load_evidence(Path(args.evidence_dir))
    except EvidenceError as exc:
        print(f"CI evidence error: {exc}", file=sys.stderr)
        return 1

    decision = evaluate_acceptance(records, args.commit)
    report_failures = _collect_report_failures(args)
    if report_failures:
        decision = replace(
            decision,
            accepted=False,
            failures=(*decision.failures, *report_failures),
        )

    markdown = render_markdown(decision)
    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(decision_to_dict(decision), indent=2) + "\n", encoding="utf-8"
    )
    if args.summary:
        _write_summary(args.summary, markdown)

    print(markdown)
    if not decision.accepted:
        for failure in decision.failures:
            print(f"REJECTED: {failure}", file=sys.stderr)
        return 1
    return 0


def _audit(args: argparse.Namespace) -> int:
    findings = audit_workflows(Path(args.root))
    for finding in findings:
        print(f"{finding.workflow}: {finding.rule}: {finding.message}")
    if findings:
        print(f"Workflow audit FAILED with {len(findings)} finding(s)", file=sys.stderr)
        return 1
    print("Workflow audit PASSED")
    return 0


def _inventory(args: argparse.Namespace) -> int:
    try:
        report = build_report(Path(args.root))
    except InventoryError as exc:
        print(f"Repository inventory error: {exc}", file=sys.stderr)
        return 1

    for line in report.summary_lines():
        print(line)
    if args.output:
        write_report(report, Path(args.output))
        print(f"Inventory written to {args.output}")

    if not report.ok:
        print(
            "Repository inventory FAILED: unclassified or generated tracked files", file=sys.stderr
        )
        return 1
    print("Repository inventory PASSED")
    return 0


def _impact(args: argparse.Namespace) -> int:
    try:
        report = build_impact_report(Path(args.root), args.base, args.head)
    except ImpactAnalysisError as exc:
        print(f"Changed-code impact analysis failed: {exc}", file=sys.stderr)
        return 1

    for line in report.summary_lines():
        print(line)
    if args.output:
        write_impact_report(report, Path(args.output))
        print(f"Impact report written to {args.output}")
    if not report.analysis_complete:
        print(
            "Changed-code impact analysis is incomplete; use the full repository-wide checks.",
            file=sys.stderr,
        )
        return 1
    return 0


def _github_api(
    arguments: Sequence[str], *, stdin: str | None = None
) -> tuple[object | None, str | None]:
    """Run ``gh api`` and return ``(parsed_json, error)``.

    ``gh`` owns the credential; this command never reads a token and never talks
    HTTP itself. Any non-zero exit is returned as an error string so the caller
    can distinguish authentication failure from drift.
    """
    try:
        completed = subprocess.run(
            ["gh", "api", *arguments],
            input=stdin,
            capture_output=True,
            text=True,
            check=False,
            timeout=_GH_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, f"cannot run gh: {exc}"
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout).strip() or "unknown error"
        return None, detail
    if not (completed.stdout or "").strip():
        return None, None
    try:
        return json.loads(completed.stdout), None
    except json.JSONDecodeError as exc:
        return None, f"gh returned invalid JSON: {exc}"


def _protection(args: argparse.Namespace) -> int:
    try:
        policy = load_policy(Path(args.root) / POLICY_FILENAME)
    except ProtectionPolicyError as exc:
        print(f"Branch protection policy error: {exc}", file=sys.stderr)
        return 1
    branch = args.branch or policy.branch
    endpoint = f"repos/{args.repository}/branches/{branch}/protection"

    if args.apply:
        if args.dry_run:
            print(json.dumps(policy.to_github_payload(), indent=2))
            return 0
        _, apply_error = _github_api(
            ["-X", "PUT", endpoint, "--input", "-"],
            stdin=json.dumps(policy.to_github_payload()),
        )
        if apply_error is not None:
            print(f"Branch protection apply FAILED: {apply_error}", file=sys.stderr)
            return 1
        print(f"Branch protection applied to {branch!r}")
        return 0

    actual, error = _github_api([endpoint])
    if error is not None:
        # GitHub answers 404 when no protection is configured. That is drift,
        # not an outage, so it must read as a finding rather than an error.
        if "404" in error or "Not Found" in error:
            actual = None
        else:
            print(f"Branch protection query FAILED: {error}", file=sys.stderr)
            return 1

    if actual is None:
        findings: tuple[str, ...] = (f"branch {branch!r} has no protection configured",)
    elif not isinstance(actual, Mapping):
        print("Branch protection query FAILED: unexpected response shape", file=sys.stderr)
        return 1
    else:
        findings = compare_policy(actual, policy)

    if findings:
        for finding in findings:
            print(f"DRIFT: {finding}", file=sys.stderr)
        print(f"Branch protection FAILED with {len(findings)} finding(s)", file=sys.stderr)
        return 1
    print(f"Branch protection PASSED for {branch!r}")
    return 0


_DISPATCH = {
    "record": _record,
    "accept": _accept,
    "audit": _audit,
    "inventory": _inventory,
    "impact": _impact,
    "protection": _protection,
}


def _run(args: argparse.Namespace) -> int:
    return _DISPATCH[args.command](args)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the Stage 10 CI CLI and return its exit status."""
    return _run(_parser().parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
