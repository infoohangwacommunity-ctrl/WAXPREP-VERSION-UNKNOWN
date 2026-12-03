"""Explicit Phase 8 fuzz targets; only bounded pure boundaries are registered."""

from __future__ import annotations

from collections.abc import Callable

CRON_TARGET = "cron-parser"
CONTRACT_TARGET = "contract-validation"
TARGETS = {
    CRON_TARGET: {"script": "scripts/fuzz_target.py", "max_len": 128, "corpus": "fuzz/corpus/cron"},
    CONTRACT_TARGET: {
        "script": "scripts/fuzz_target.py",
        "max_len": 4097,
        "corpus": "fuzz/corpus/contract",
    },
}


def target_for(name: str) -> tuple[Callable[[bytes], None], int]:
    """Resolve a reviewed parser/validator; arbitrary module names are rejected."""
    if name == CRON_TARGET:
        from waxprep.scheduling.errors import ScheduleDefinitionError
        from waxprep.scheduling.recurrence import parse_cron

        def cron_input(data: bytes) -> None:
            try:
                parse_cron(data[:128].decode("utf-8", errors="replace"))
            except ScheduleDefinitionError:
                return

        return cron_input, 128
    if name == CONTRACT_TARGET:
        from waxprep.contracts.errors import ContractValidationError
        from waxprep.contracts.models.result import OperationResult
        from waxprep.contracts.validation import ValidationLimits, validate_contract

        limits = ValidationLimits(
            max_payload_bytes=4096,
            max_depth=16,
            max_items=256,
            max_reported_errors=5,
        )

        def contract_input(data: bytes) -> None:
            try:
                validate_contract(OperationResult, data, limits=limits)
            except ContractValidationError as exc:
                # This exact sentinel is seeded in the corpus; if the boundary
                # ever starts echoing untrusted values, coverage-guided mutations
                # must turn that into a reproducible finding.
                if b"FUZZ_SECRET_SENTINEL_7f3a" in data and "FUZZ_SECRET_SENTINEL_7f3a" in (
                    str(exc) + repr(exc.context)
                ):
                    raise AssertionError("contract validation leaked an input value") from exc

        return contract_input, 4097
    raise ValueError(f"unsupported fuzz target: {name!r}")
