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
    SubjectKind,
    evaluate_synthetic_pair,
    load_synthetic_snapshot,
)
from waxprep.quality_judge.synthetic_loop import (
    FeedbackLoopError,
    GuidanceRevision,
    LoopRun,
    Observation,
    SyntheticGuidanceLedger,
    ValidationReport,
    validate_guidance_candidate,
)

__all__ = [
    "CatalogueError",
    "FeedbackLoopError",
    "EvaluationSnapshot",
    "Finding",
    "FindingOutcome",
    "GuidanceRevision",
    "LoopRun",
    "Observation",
    "QualityJudge",
    "SubjectKind",
    "SyntheticGuidanceLedger",
    "ValidationReport",
    "catalogue_bytes",
    "evaluate_synthetic_pair",
    "load_approved_guidance",
    "load_synthetic_snapshot",
    "validate_guidance_candidate",
]
