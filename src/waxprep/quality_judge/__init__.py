"""Synthetic-only quality evaluation primitives; deliberately not runtime-wired."""

from waxprep.quality_judge.catalogue import (
    CatalogueError,
    catalogue_bytes,
    load_approved_guidance,
)
from waxprep.quality_judge.engine import (
    EvaluationSnapshot,
    Finding,
    FindingOutcome,
    QualityJudge,
    load_synthetic_snapshot,
    evaluate_synthetic_pair,
    SubjectKind,
)

__all__ = [
    "CatalogueError",
    "EvaluationSnapshot",
    "Finding",
    "FindingOutcome",
    "QualityJudge",
    "load_synthetic_snapshot",
    "evaluate_synthetic_pair",
    "SubjectKind",
    "catalogue_bytes",
    "load_approved_guidance",
]
