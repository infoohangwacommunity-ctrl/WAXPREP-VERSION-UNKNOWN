"""Offline ranking-quality metrics for human-judged retrieval evaluation.

This module computes metrics only; it ships no corpus, labels, or claims about
production retrieval quality. Callers own benchmark provenance and judgments.
"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class RankingMetrics:
    """Standard bounded ranking measures for one query and one cutoff."""

    precision_at_k: float
    recall_at_k: float
    reciprocal_rank: float
    ndcg_at_k: float
    judged_relevant: int
    retrieved_at_k: int


@dataclass(frozen=True, slots=True)
class DatasetRankingMetrics:
    """Macro-averaged retrieval measures over externally judged queries."""

    query_count: int
    precision_at_k: float
    recall_at_k: float
    mean_reciprocal_rank: float
    ndcg_at_k: float
    per_query: tuple[tuple[str, RankingMetrics], ...]


def evaluate_dataset(
    results: dict[str, tuple[str, ...]],
    relevance_judgments: dict[str, dict[str, int]],
    *,
    k: int = 10,
) -> DatasetRankingMetrics:
    """Evaluate an explicitly human-judged dataset; never fabricates qrels."""
    if not isinstance(results, dict) or not isinstance(relevance_judgments, dict):
        raise TypeError("results and relevance_judgments must be dictionaries")
    if not results or set(results) != set(relevance_judgments):
        raise ValueError("results and relevance judgments must have the same non-empty query IDs")
    per_query = tuple(
        (query_id, evaluate_ranking(results[query_id], relevance_judgments[query_id], k=k))
        for query_id in sorted(results)
    )
    count = len(per_query)
    return DatasetRankingMetrics(
        query_count=count,
        precision_at_k=sum(metric.precision_at_k for _, metric in per_query) / count,
        recall_at_k=sum(metric.recall_at_k for _, metric in per_query) / count,
        mean_reciprocal_rank=sum(metric.reciprocal_rank for _, metric in per_query) / count,
        ndcg_at_k=sum(metric.ndcg_at_k for _, metric in per_query) / count,
        per_query=per_query,
    )


def evaluate_ranking(
    retrieved_ids: tuple[str, ...],
    relevance: dict[str, int],
    *,
    k: int = 10,
) -> RankingMetrics:
    """Compute precision@k, recall@k, MRR and nDCG@k from explicit qrels.

    Duplicate results count once at their first rank. Graded relevance is a
    non-negative integer; IDs with a positive grade are relevant to precision
    and recall. Discounted gain uses the conventional 2**grade - 1.
    """
    if not isinstance(retrieved_ids, tuple) or not all(
        isinstance(item, str) and item for item in retrieved_ids
    ):
        raise TypeError("retrieved_ids must be a tuple of non-empty strings")
    if not isinstance(relevance, dict) or not all(
        isinstance(key, str)
        and key
        and isinstance(grade, int)
        and not isinstance(grade, bool)
        and grade >= 0
        for key, grade in relevance.items()
    ):
        raise TypeError("relevance must map non-empty IDs to non-negative integer grades")
    if isinstance(k, bool) or not isinstance(k, int):
        raise TypeError("k must be an integer")
    if not 1 <= k <= 1_000:
        raise ValueError("k must be between 1 and 1000")
    unique: list[str] = []
    seen: set[str] = set()
    for item in retrieved_ids:
        if item not in seen:
            seen.add(item)
            unique.append(item)
    ranked = unique[:k]
    relevant_ids = {item for item, grade in relevance.items() if grade > 0}
    hits = sum(item in relevant_ids for item in ranked)
    precision = hits / k
    recall = hits / len(relevant_ids) if relevant_ids else 0.0
    reciprocal_rank = next(
        (1.0 / rank for rank, item in enumerate(unique, 1) if item in relevant_ids), 0.0
    )
    dcg = sum(
        (2 ** relevance.get(item, 0) - 1) / math.log2(rank + 1)
        for rank, item in enumerate(ranked, 1)
    )
    ideal_grades = sorted(relevance.values(), reverse=True)[:k]
    ideal = sum((2**grade - 1) / math.log2(rank + 1) for rank, grade in enumerate(ideal_grades, 1))
    return RankingMetrics(
        precision_at_k=precision,
        recall_at_k=recall,
        reciprocal_rank=reciprocal_rank,
        ndcg_at_k=dcg / ideal if ideal else 0.0,
        judged_relevant=len(relevant_ids),
        retrieved_at_k=len(ranked),
    )


__all__ = ["DatasetRankingMetrics", "RankingMetrics", "evaluate_dataset", "evaluate_ranking"]
