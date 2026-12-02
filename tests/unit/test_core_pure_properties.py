"""Phase 3 — pure-function properties (spec §7.1 "pure functions").

``waxprep.core.pure`` is I/O-free by design, which makes it the ideal target
for input-space properties: idempotence, invariants over arbitrary text, and
the algebraic laws ``compose_handlers`` claims.
"""

from __future__ import annotations

import re

import pytest
from hypothesis import given
from hypothesis import strategies as st

from waxprep.core.pure import build_response, compose_handlers, extract_keywords, normalize_text

pytestmark = pytest.mark.unit

TEXT = st.text(max_size=200)


@given(TEXT)
def test_normalize_text_is_idempotent(text: str) -> None:
    once = normalize_text(text)
    assert normalize_text(once) == once


@given(TEXT)
def test_normalized_text_never_leads_or_trails_with_whitespace(text: str) -> None:
    normalised = normalize_text(text)
    assert normalised == normalised.strip()


@given(TEXT)
def test_normalized_text_has_no_repeated_spaces(text: str) -> None:
    assert "  " not in normalize_text(text)


@given(TEXT, st.integers(min_value=1, max_value=10))
def test_keywords_are_lowercase_unique_and_meet_the_minimum_length(text: str, minimum: int) -> None:
    keywords = extract_keywords(text, min_length=minimum)
    assert len(keywords) == len(set(keywords))
    assert keywords == sorted(keywords)
    assert all(len(word) >= minimum for word in keywords)
    assert all(word == word.lower() for word in keywords)


@given(TEXT, st.integers(min_value=1, max_value=10))
def test_keywords_are_a_subset_of_the_alphanumeric_tokens(text: str, minimum: int) -> None:
    tokens = {token.lower() for token in re.findall(r"[a-zA-Z0-9]+", text)}
    assert set(extract_keywords(text, min_length=minimum)) <= tokens


@given(st.text(max_size=80), st.dictionaries(st.text(max_size=8), st.integers(), max_size=4))
def test_build_response_round_trips_content_and_metadata(
    content: str, metadata: dict[str, int]
) -> None:
    response = build_response(content, dict(metadata))
    assert response["content"] == content
    if metadata:
        assert response["metadata"] == metadata
    else:
        # An empty mapping is falsy and therefore omitted.
        assert "metadata" not in response


@given(st.lists(st.integers(), min_size=0, max_size=10), st.integers())
def test_compose_handlers_applies_each_handler_once_in_order(offsets: list[int], seed: int) -> None:
    handlers = [(lambda value, step=step: value + step) for step in offsets]

    result = compose_handlers(handlers)(seed)

    assert result == seed + sum(offsets)


@given(st.integers())
def test_composing_no_handlers_is_the_identity(seed: int) -> None:
    assert compose_handlers([])(seed) == seed
