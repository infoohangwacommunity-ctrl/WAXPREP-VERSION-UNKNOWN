"""Human-judged offline retrieval metric tests."""

from __future__ import annotations

import pytest

from waxprep.retrieval.evaluation import evaluate_dataset, evaluate_ranking


def test_evaluate_ranking_handles_graded_relevance_and_duplicate_hits() -> None:
    metrics = evaluate_ranking(
        ("a", "a", "irrelevant", "b"), {"a": 3, "b": 1, "unseen": 2, "zero": 0}, k=3
    )
    assert metrics.precision_at_k == pytest.approx(2 / 3)
    assert metrics.recall_at_k == pytest.approx(2 / 3)
    assert metrics.reciprocal_rank == 1.0
    assert metrics.ndcg_at_k > 0
    assert metrics.judged_relevant == 3
    assert metrics.retrieved_at_k == 3


def test_evaluate_dataset_returns_macro_metrics_for_reviewer_judgments() -> None:
    report = evaluate_dataset(
        {"q2": ("b",), "q1": ("a", "noise")},
        {"q1": {"a": 1}, "q2": {"b": 2, "unseen": 1}},
        k=2,
    )
    assert report.query_count == 2
    assert [query_id for query_id, _ in report.per_query] == ["q1", "q2"]
    assert report.precision_at_k == pytest.approx(0.5)
    assert report.recall_at_k == pytest.approx(0.75)
    assert report.mean_reciprocal_rank == 1.0
    assert report.ndcg_at_k > 0


def test_evaluate_dataset_rejects_missing_or_mismatched_judgments() -> None:
    with pytest.raises(ValueError, match="same non-empty"):
        evaluate_dataset({}, {})
    with pytest.raises(ValueError, match="same non-empty"):
        evaluate_dataset({"q1": ("a",)}, {})
    with pytest.raises(TypeError, match="dictionaries"):
        evaluate_dataset([], {})  # type: ignore[arg-type]


def test_evaluate_ranking_returns_zero_for_no_judged_relevant_results() -> None:
    metrics = evaluate_ranking(("a",), {"b": 0}, k=5)
    assert (metrics.precision_at_k, metrics.recall_at_k) == (0, 0)
    assert (metrics.reciprocal_rank, metrics.ndcg_at_k) == (0, 0)


@pytest.mark.parametrize(
    ("retrieved", "qrels", "k", "error", "match"),
    [
        (["a"], {}, 1, TypeError, "retrieved_ids"),
        (("",), {}, 1, TypeError, "retrieved_ids"),
        ((), [], 1, TypeError, "relevance"),
        ((), {"": 1}, 1, TypeError, "relevance"),
        ((), {"a": True}, 1, TypeError, "relevance"),
        ((), {"a": -1}, 1, TypeError, "relevance"),
        ((), {}, True, TypeError, "integer"),
        ((), {}, 0, ValueError, "between"),
        ((), {}, 1_001, ValueError, "between"),
    ],
)
def test_evaluate_ranking_rejects_invalid_inputs(retrieved, qrels, k, error, match) -> None:
    with pytest.raises(error, match=match):
        evaluate_ranking(retrieved, qrels, k=k)
