"""Command-line surface for planning and running the opt-in engine registry."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .contract import RunRequest, RunStatus
from .orchestrator import ExplorationOrchestrator, make_builtin_registry
from .registry import ExplorationRegistry


def _selection(values: list[str] | None, available: tuple[str, ...], label: str) -> tuple[str, ...]:
    selected = values or ["all"]
    if selected == ["all"]:
        return available
    if "all" in selected:
        raise ValueError(f"'all' cannot be combined with explicit {label} names")
    return tuple(dict.fromkeys(selected))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command, help_text in (
        ("plan", "show support and explicit unsupported engine/target pairs"),
        ("run", "execute supported engine/target pairs and preserve native reports"),
    ):
        subparser = subparsers.add_parser(command, help=help_text)
        subparser.add_argument("--repository", type=Path, default=Path.cwd())
        subparser.add_argument(
            "--target", action="append", help="reviewed target name; repeatable, defaults to all"
        )
        subparser.add_argument(
            "--engine", action="append", help="registered engine; repeatable, defaults to all"
        )
        subparser.add_argument(
            "--budget-seconds", type=int, default=30, help="per-engine run budget (1–7200)"
        )
        subparser.add_argument(
            "--parallelism", type=int, default=1, help="engine worker count where supported (1–8)"
        )
    run_parser = subparsers.choices["run"]
    run_parser.add_argument(
        "--output", required=True, type=Path, help="new JSON report path outside the checkout"
    )
    run_parser.add_argument(
        "--seed", type=int, default=20261203, help="unsigned 32-bit deterministic seed"
    )
    return parser


def plan_report(
    orchestrator: ExplorationOrchestrator,
    registry: ExplorationRegistry,
    *,
    targets: tuple[str, ...],
    engines: tuple[str, ...],
    request: RunRequest | None = None,
) -> dict[str, Any]:
    plan = orchestrator.plan(targets=targets, engines=engines, request=request)
    return {
        "schema_version": 1,
        "request_controls": {
            "budget_seconds": request.budget_seconds if request is not None else None,
            "parallelism": request.parallelism if request is not None else None,
        },
        "engines": [
            {
                "name": engine.spec.name,
                "engine_type": engine.spec.engine_type,
                "version": engine.spec.version,
            }
            for engine in registry.engines
            if engine.spec.name in engines
        ],
        "targets": [
            {
                "name": target.name,
                "description": target.description,
                "capability_tags": sorted(target.capability_tags),
            }
            for target in registry.targets
            if target.name in targets
        ],
        "runtime": {
            "python": orchestrator.runtime.python_version,
            "operating_system": orchestrator.runtime.operating_system,
            "machine": orchestrator.runtime.machine,
            "executables": sorted(orchestrator.runtime.executables),
            "distributions": orchestrator.runtime.distributions,
        },
        "plan": [
            {
                "engine": item.engine,
                "target": item.target,
                "supported": item.capability.supported,
                "reasons": list(item.capability.reasons),
            }
            for item in plan
        ],
    }


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        repository = args.repository.expanduser().resolve(strict=True)
        registry = make_builtin_registry(repository)
        orchestrator = ExplorationOrchestrator(repository=repository, registry=registry)
        available_targets = tuple(target.name for target in registry.targets)
        available_engines = tuple(engine.spec.name for engine in registry.engines)
        targets = _selection(args.target, available_targets, "target")
        engines = _selection(args.engine, available_engines, "engine")
        request = RunRequest(
            repository=repository,
            output=(
                Path("/tmp/waxprep-exploration-plan.json")
                if args.command == "plan"
                else args.output
            ),
            budget_seconds=args.budget_seconds,
            seed=getattr(args, "seed", 20261203),
            parallelism=args.parallelism,
        )
        if args.command == "plan":
            print(
                json.dumps(
                    plan_report(
                        orchestrator,
                        registry,
                        targets=targets,
                        engines=engines,
                        request=request,
                    ),
                    indent=2,
                    sort_keys=True,
                )
            )
            return 0
        if args.command != "run":
            raise ValueError(f"unknown exploration command: {args.command!r}")
        report = orchestrator.run(request, targets=targets, engines=engines)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"exploration orchestration failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(
        json.dumps(
            {
                "run_id": report.run_id,
                "source_commit": report.source_commit,
                "status": report.status.value,
                "results": [
                    {
                        "engine": result.engine.name,
                        "target": result.target,
                        "status": result.status.value,
                        "error": result.error,
                    }
                    for result in report.results
                ],
                "report_path": str(request.output.resolve()),
            },
            indent=2,
            sort_keys=True,
        )
    )
    if report.status is RunStatus.COMPLETED:
        return 0
    if report.status is RunStatus.FINDINGS:
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
