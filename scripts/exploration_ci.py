"""Execute a policy-bounded exploration lane and write verifiable CI evidence."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

if __package__ in {None, ""}:
    # Support the workflow's direct script invocation while keeping the test and
    # package-import path explicit under the scripts namespace.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.exploration.contract import RunRequest
from scripts.exploration.orchestrator import (
    ExplorationOrchestrator,
    current_commit,
    make_builtin_registry,
)
from waxprep.ci.impact import ImpactReport, build_impact_report

POLICY_VERSION = 1
SUPPORTED_PAIRS = (
    ("mutmut", "core-pure"),
    ("atheris-libfuzzer", "contract-validation"),
    ("atheris-libfuzzer", "cron-parser"),
)
REPOSITORY_BUDGETS = {"mutmut": 180, "atheris-libfuzzer": 30}
CHANGED_BUDGETS = {"mutmut": 180, "atheris-libfuzzer": 15}
MAX_TOTAL_ARTIFACT_BYTES = 64 * 1024 * 1024


def _valid_sha(value: str) -> bool:
    return len(value) == 40 and all(char in "0123456789abcdef" for char in value)


def _git(root: Path, *arguments: str) -> bytes:
    completed = subprocess.run(
        ["git", "-C", str(root), *arguments],
        check=True,
        capture_output=True,
        timeout=60,
    )
    return completed.stdout


def _source_inventory(root: Path) -> tuple[int, str]:
    """Hash Git's staged tree inventory after the orchestrator requires a clean tree."""
    raw = _git(root, "ls-files", "--stage", "-z")
    entries = tuple(sorted(part for part in raw.split(b"\0") if part))
    return len(entries), hashlib.sha256(b"\0".join(entries)).hexdigest()


def _target_inventory(registry: Any) -> tuple[dict[str, Any], str]:
    payload: dict[str, Any] = {
        "engines": [
            {
                "name": engine.spec.name,
                "type": engine.spec.engine_type,
                "version": engine.spec.version,
            }
            for engine in registry.engines
        ],
        "targets": [
            {
                "name": target.name,
                "description": target.description,
                "capability_tags": sorted(target.capability_tags),
                "options": target.options,
            }
            for target in registry.targets
        ],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return payload, hashlib.sha256(encoded).hexdigest()


def _module_set(impact: ImpactReport) -> set[str]:
    return set(impact.changed_python_modules) | set(impact.affected_python_modules)


def select_pairs(lane: str, impact: ImpactReport | None) -> tuple[dict[str, Any], ...]:
    """Select registered engine/target pairs and explain every selection decision."""
    if lane not in {"changed-code", "repository-wide"}:
        raise ValueError(f"unknown exploration lane {lane!r}")
    selected: dict[tuple[str, str], str] = {}
    if lane == "repository-wide":
        selected = {pair: "required repository-wide baseline campaign" for pair in SUPPORTED_PAIRS}
    else:
        if impact is None:
            raise ValueError("changed-code lane requires a complete impact report")
        modules = _module_set(impact)
        # A required, stable mutation sentinel ensures the lane never becomes a
        # zero-target pass when the diff contains only docs or unsupported areas.
        selected[("mutmut", "core-pure")] = (
            "affected core.pure module"
            if "waxprep.core.pure" in modules
            else "required baseline sentinel; no other registered target matches this diff"
        )
        if "waxprep.scheduling.recurrence" in modules:
            selected[("atheris-libfuzzer", "cron-parser")] = (
                "changed or reverse-dependent module waxprep.scheduling.recurrence"
            )
        if modules.intersection({
            "waxprep.contracts.validation",
            "waxprep.contracts.models.result",
        }):
            selected[("atheris-libfuzzer", "contract-validation")] = (
                "changed or reverse-dependent contract validation boundary"
            )
    return tuple(
        {
            "engine": engine,
            "target": target,
            "selected": (engine, target) in selected,
            "reason": selected.get((engine, target), "not selected by the declared lane policy"),
            "budget_seconds": (
                REPOSITORY_BUDGETS if lane == "repository-wide" else CHANGED_BUDGETS
            )[engine],
        }
        for engine, target in SUPPORTED_PAIRS
    )


def _copy_campaign_files(
    source: Path, destination: Path, *, artifact_root: Path
) -> list[dict[str, Any]]:
    """Copy regular files from one engine run and return relative integrity records."""
    records: list[dict[str, Any]] = []
    total = 0
    for path in sorted(source.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"engine output contains a symlink: {path.name}")
        if not path.is_file():
            continue
        size = path.stat().st_size
        total += size
        if size > MAX_TOTAL_ARTIFACT_BYTES or total > MAX_TOTAL_ARTIFACT_BYTES:
            raise ValueError("engine output exceeds the per-campaign artifact-size limit")
        relative = path.relative_to(source)
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
        records.append({
            "path": target.relative_to(artifact_root).as_posix(),
            "size_bytes": size,
            "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
        })
    return records


def _parse_timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("timestamps must include a timezone")
    return parsed


def run_lane(
    *,
    repository: Path,
    lane: str,
    commit: str,
    base_commit: str,
    workflow_run_id: str,
    event_name: str,
    output_directory: Path,
) -> dict[str, Any]:
    """Run the lane and emit an immutable, commit-bound envelope plus native reports."""
    root = repository.expanduser().resolve(strict=True)
    if not _valid_sha(commit):
        raise ValueError("head must be a full lowercase 40-character commit ID")
    if set(base_commit) == {"0"} or base_commit == commit:
        try:
            parent = _git(root, "rev-parse", f"{commit}^1").decode().strip()
        except OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired:
            parent = commit
        base_commit = parent if _valid_sha(parent) else commit
    if not _valid_sha(base_commit):
        raise ValueError("base must be a full lowercase 40-character commit ID")
    if not workflow_run_id or not workflow_run_id.replace("-", "").isdigit():
        raise ValueError("workflow run identity must contain numeric run and attempt IDs")
    if event_name not in {"push", "pull_request", "workflow_dispatch"}:
        raise ValueError(f"unsupported event type {event_name!r}")
    if current_commit(root) != commit:
        raise ValueError("checked-out source commit differs from the requested commit")
    destination = output_directory.expanduser().resolve()
    if destination == root or root in destination.parents:
        raise ValueError("exploration artifacts must be outside the source checkout")
    destination.mkdir(parents=True, exist_ok=False)
    started_at = datetime.now(UTC).isoformat()
    registry = make_builtin_registry(root)
    impact: ImpactReport | None = None
    if lane == "changed-code":
        impact = build_impact_report(root, base_commit, commit)
        if not impact.analysis_complete or impact.unclassified_paths:
            raise ValueError("changed-code impact report is incomplete or has unclassified paths")
    decisions = select_pairs(lane, impact)
    selected = [item for item in decisions if item["selected"]]
    if not selected:
        raise ValueError("policy selected zero targets; refusing to create a false-complete report")
    orchestrator = ExplorationOrchestrator(repository=root, registry=registry)
    inventory_count, inventory_digest = _source_inventory(root)
    if inventory_count < 1:
        raise ValueError("source inventory is empty")
    files: list[dict[str, Any]] = []
    runs: list[dict[str, Any]] = []
    seed = int(commit[:8], 16)
    for index, selection in enumerate(selected):
        engine = str(selection["engine"])
        target = str(selection["target"])
        budget = int(selection["budget_seconds"])
        temporary_directory = destination / f".campaign-{index:02d}"
        temporary_directory.mkdir()
        report_path = temporary_directory / "orchestration.json"
        request = RunRequest(
            repository=root,
            output=report_path,
            budget_seconds=budget,
            seed=seed,
            parallelism=1,
        )
        report = orchestrator.run(request, targets=(target,), engines=(engine,))
        report_dict = report.to_dict()
        if len(report_dict["results"]) != 1:
            raise ValueError("single-pair orchestration returned an unexpected result count")
        result = report_dict["results"][0]
        raw_report_path = result.get("report_path")
        native_payload: dict[str, Any] | None = None
        if isinstance(raw_report_path, str):
            raw_path = Path(raw_report_path).resolve(strict=True)
            native_payload_value = json.loads(raw_path.read_text(encoding="utf-8"))
            if not isinstance(native_payload_value, dict):
                raise ValueError(f"{engine}/{target} native report is not a JSON object")
            native_payload = native_payload_value
            raw_destination = temporary_directory / "native.json"
            raw_destination.write_bytes(raw_path.read_bytes())
        else:
            raw_path = None
            if result.get("status") == "completed":
                raise ValueError(f"{engine}/{target} completed without a native report")
        report_dict_path = temporary_directory / "orchestration.json"
        report_dict_path.write_text(
            json.dumps(report_dict, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        artifact_run_path = destination / "runs" / f"{index:02d}-{engine}-{target}"
        artifact_run_path.parent.mkdir(parents=True, exist_ok=True)
        copied_files = _copy_campaign_files(
            temporary_directory, artifact_run_path, artifact_root=destination
        )
        native_run_id = native_payload.get("run_id") if native_payload is not None else None
        if (
            isinstance(native_run_id, str)
            and engine == "atheris-libfuzzer"
            and raw_path is not None
        ):
            auxiliary = raw_path.parent / native_run_id
            if auxiliary.is_dir():
                copied_files.extend(
                    _copy_campaign_files(
                        auxiliary,
                        artifact_run_path / native_run_id,
                        artifact_root=destination,
                    )
                )
        for record in copied_files:
            if record["path"] in {entry["path"] for entry in files}:
                raise ValueError(f"duplicate artifact path {record['path']!r}")
            files.append(record)
        native_relative = (
            (artifact_run_path / "native.json").relative_to(destination).as_posix()
            if raw_path is not None
            else None
        )
        report_relative = (
            (artifact_run_path / "orchestration.json").relative_to(destination).as_posix()
        )
        runs.append({
            "engine": engine,
            "target": target,
            "budget_seconds": budget,
            "seed": seed,
            "reason": selection["reason"],
            "orchestration": report_dict,
            "orchestration_artifact": report_relative,
            "native_artifact": native_relative,
        })
        shutil.rmtree(temporary_directory)
    finished_at = datetime.now(UTC).isoformat()
    target_catalog, target_catalog_digest = _target_inventory(registry)
    envelope: dict[str, Any] = {
        "schema_version": 1,
        "policy_version": POLICY_VERSION,
        "lane": lane,
        "event_name": event_name,
        "workflow_run_id": workflow_run_id,
        "commit": commit,
        "base_commit": base_commit,
        "started_at": started_at,
        "finished_at": finished_at,
        "duration_seconds": round(
            (_parse_timestamp(finished_at) - _parse_timestamp(started_at)).total_seconds(), 3
        ),
        "inventory": {"tracked_files": inventory_count, "sha256": inventory_digest},
        "target_inventory": target_catalog,
        "target_inventory_sha256": target_catalog_digest,
        "runtime": {
            "python": orchestrator.runtime.python_version,
            "operating_system": orchestrator.runtime.operating_system,
            "machine": orchestrator.runtime.machine,
            "executables": sorted(orchestrator.runtime.executables),
            "distributions": orchestrator.runtime.distributions,
        },
        "impact": impact.to_dict() if impact is not None else None,
        "target_decisions": list(decisions),
        "runs": runs,
        "artifacts": sorted(files, key=lambda item: item["path"]),
        "limitations": [
            "Campaign completion is bounded evidence, not exhaustive exploration.",
            "The registry currently covers core-pure, cron-parser, and contract-validation only.",
            "Unmapped affected modules remain listed in the changed-code impact report.",
            "Atheris enforces network-syscall denial and resource limits; the Mutmut pilot runs only reviewed tests against an isolated checkout with no credentials and read-only repository token scope.",
        ],
    }
    envelope_path = destination / "envelope.json"
    encoded = json.dumps(envelope, indent=2, sort_keys=True).encode() + b"\n"
    if len(encoded) > 16 * 1024 * 1024:
        raise ValueError("exploration evidence envelope exceeds 16 MiB")
    envelope_path.write_bytes(encoded)
    return envelope


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lane", choices=("changed-code", "repository-wide"), required=True)
    parser.add_argument("--repository", type=Path, default=Path.cwd())
    parser.add_argument("--commit", required=True)
    parser.add_argument("--base-commit", required=True)
    parser.add_argument("--workflow-run-id", required=True)
    parser.add_argument("--event-name", required=True)
    parser.add_argument("--output-directory", type=Path, required=True)
    arguments = parser.parse_args(argv)
    try:
        result = run_lane(
            repository=arguments.repository,
            lane=arguments.lane,
            commit=arguments.commit,
            base_commit=arguments.base_commit,
            workflow_run_id=arguments.workflow_run_id,
            event_name=arguments.event_name,
            output_directory=arguments.output_directory,
        )
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
        print(f"exploration lane failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(
        json.dumps(
            {
                "lane": result["lane"],
                "commit": result["commit"],
                "targets": len(result["runs"]),
                "artifact": str(arguments.output_directory / "envelope.json"),
            },
            indent=2,
        )
    )
    return (
        0
        if all(item["orchestration"].get("status") == "completed" for item in result["runs"])
        else 1
    )


if __name__ == "__main__":
    raise SystemExit(main())
