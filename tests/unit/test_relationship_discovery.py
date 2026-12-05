"""Unit tests for Stage 33B contracts, extraction boundary, and PG adapter."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from waxprep.contracts.models.model_interaction import ModelCompletion
from waxprep.contracts.models.text_generation import (
    ModelTextGenerationRequest,
    ModelTextGenerationResponse,
)
from waxprep.database.relationship_discovery import PostgresRelationshipDiscoveryRepository
from waxprep.relationship_discovery import (
    DEFAULT_CROSS_SOURCE_LINKS,
    DEFAULT_RELATED_ASSERTIONS,
    MAX_ASSERTIONS_PER_SOURCE,
    MAX_RELATED_ASSERTIONS,
    CrossSourceRelationshipCandidate,
    CrossSourceRelationshipLink,
    CrossSourceRelationshipLinkPage,
    RelationshipAssertion,
    RelationshipAssertionPage,
    RelationshipCandidate,
    RelationshipDiscoveryResult,
    RelationshipDiscoveryService,
    RelationshipExtractionError,
    RelationshipSource,
)
from waxprep.security import SecurityContext

NOW = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)


def make_source(**overrides: object) -> RelationshipSource:
    fields: dict[str, object] = {"source_system": "conversation_history", "source_id": uuid4()}
    fields.update(overrides)
    return RelationshipSource(**fields)  # type: ignore[arg-type]


def make_candidate(**overrides: object) -> RelationshipCandidate:
    fields: dict[str, object] = {
        "subject": "neuron",
        "predicate": "is a component of",
        "object": "nervous system",
        "evidence": "Neurons are components of the nervous system.",
        "model_confidence": 0.82,
    }
    fields.update(overrides)
    return RelationshipCandidate(**fields)  # type: ignore[arg-type]


def make_assertion(
    candidate: RelationshipCandidate | None = None,
    source: RelationshipSource | None = None,
    **overrides: object,
) -> RelationshipAssertion:
    fields: dict[str, object] = {
        "assertion_id": uuid4(),
        "discovery_id": uuid4(),
        "tenant_id": uuid4(),
        "owner_principal_id": uuid4(),
        "source": source or make_source(),
        "candidate": candidate or make_candidate(),
        "discovered_at": NOW,
    }
    fields.update(overrides)
    return RelationshipAssertion(**fields)  # type: ignore[arg-type]


class FakeExtractor:
    def __init__(
        self, response: ModelTextGenerationResponse | tuple[ModelTextGenerationResponse, ...]
    ) -> None:
        self.responses = list(response) if isinstance(response, tuple) else [response]
        self.requests: list[ModelTextGenerationRequest] = []

    async def generate_text(
        self, request: ModelTextGenerationRequest
    ) -> ModelTextGenerationResponse:
        self.requests.append(request)
        return self.responses.pop(0)


class FakeRepository:
    def __init__(self) -> None:
        self.saved: list[
            tuple[SecurityContext, RelationshipSource, tuple[RelationshipCandidate, ...]]
        ] = []
        self.lookups: list[tuple[SecurityContext, tuple[str, ...], int]] = []
        self.page = RelationshipAssertionPage(())
        self.comparison_pool = RelationshipAssertionPage(())
        self.comparison_pages: list[RelationshipAssertionPage] = []
        self.comparison_cursor_calls: list[tuple[datetime | None, UUID | None]] = []
        self.recent_assertions = RelationshipAssertionPage(())
        self.links: list[CrossSourceRelationshipCandidate] = []
        self.cross_link_lookups: list[tuple[SecurityContext, tuple, int]] = []
        self.link_page = CrossSourceRelationshipLinkPage(())

    async def find_comparison_pool(
        self,
        context,
        exclude_source,
        *,
        limit=20,
        before_discovered_at=None,
        before_assertion_id=None,
    ):
        assert exclude_source is not None and limit <= 20
        self.comparison_cursor_calls.append((before_discovered_at, before_assertion_id))
        if self.comparison_pages:
            return self.comparison_pages.pop(0)
        return self.comparison_pool

    async def find_recent_assertions(
        self, context, *, limit=20, before_discovered_at=None, before_assertion_id=None
    ):
        assert 1 <= limit <= 20
        del before_discovered_at, before_assertion_id
        return self.recent_assertions

    async def save_candidates(self, context, source, candidates):
        ids = tuple(uuid4() for _ in candidates)
        return await self.save_discovery(context, source, candidates, ids, (), ())

    async def save_discovery(
        self, context, source, candidates, assertion_ids, comparison_pool, cross_source_links
    ):
        self.saved.append((context, source, candidates))
        self.links.extend(cross_source_links)
        discovery_id = uuid4()
        assertions = tuple(
            make_assertion(
                candidate,
                source,
                assertion_id=assertion_id,
                discovery_id=discovery_id,
                tenant_id=context.tenant_id,
                owner_principal_id=context.principal_id,
            )
            for assertion_id, candidate in zip(assertion_ids, candidates, strict=True)
        )
        by_id = {item.assertion_id: item for item in (*comparison_pool, *assertions)}
        links = tuple(
            CrossSourceRelationshipLink(
                link_id=uuid4(),
                tenant_id=context.tenant_id,
                owner_principal_id=context.principal_id,
                left=by_id[item.left_assertion_id],
                right=by_id[item.right_assertion_id],
                relationship=item.relationship,
                model_confidence=item.model_confidence,
                discovered_at=NOW,
            )
            for item in cross_source_links
        )
        return RelationshipDiscoveryResult(discovery_id, source, NOW, assertions, links)

    async def find_cross_source_links(
        self, context, assertion_ids, *, limit=DEFAULT_CROSS_SOURCE_LINKS
    ):
        self.cross_link_lookups.append((context, assertion_ids, limit))
        return self.link_page

    async def find_related(self, context, entity_mentions, *, limit=DEFAULT_RELATED_ASSERTIONS):
        self.lookups.append((context, entity_mentions, limit))
        return self.page


def payload(*assertions: dict[str, object]) -> str:
    return json.dumps({"assertions": list(assertions)}, ensure_ascii=False)


def valid_payload(evidence: str = "Neurons are components of the nervous system.") -> str:
    return payload({
        "subject": "neuron",
        "predicate": "is a component of",
        "object": "nervous system",
        "evidence": evidence,
        "model_confidence": 0.82,
        "temporal_context": "in the present explanation",
    })


def test_text_generation_contracts_keep_distinct_fields_and_validate_text():
    request = ModelTextGenerationRequest(
        system_instructions="extract relationships", input_text='{"source_text":"héllo"}'
    )
    response = ModelTextGenerationResponse(text="{}", completion=ModelCompletion.COMPLETED)
    assert request.system_instructions == "extract relationships"
    assert request.input_text == '{"source_text":"héllo"}'
    assert response.text == "{}"
    assert response.completion is ModelCompletion.COMPLETED
    with pytest.raises(ValueError, match="must not be empty"):
        ModelTextGenerationRequest(system_instructions="", input_text="source")
    with pytest.raises(ValueError, match="UTF-8"):
        ModelTextGenerationRequest(system_instructions="\ud800", input_text="source")
    with pytest.raises(ValueError, match="must not be empty"):
        ModelTextGenerationResponse(text="", completion=ModelCompletion.COMPLETED)
    with pytest.raises(ValueError, match="UTF-8"):
        ModelTextGenerationResponse(text="\ud800", completion=ModelCompletion.COMPLETED)


def test_source_candidate_assertion_and_page_validate_scope_and_bounds():
    source = make_source(source_locator="record:12")
    candidate = make_candidate(temporal_context="earlier in the lesson")
    assert source.source_locator == "record:12"
    assert candidate.temporal_context == "earlier in the lesson"
    with pytest.raises(TypeError, match="source_system"):
        make_source(source_system=22)
    with pytest.raises(ValueError, match="source_system"):
        make_source(source_system=" ")
    with pytest.raises(ValueError, match="source_system"):
        make_source(source_system="s" * 129)
    with pytest.raises(TypeError, match="source_id"):
        make_source(source_id="id")
    with pytest.raises(ValueError, match="source_locator"):
        make_source(source_locator=" ")
    with pytest.raises(ValueError, match="UTF-8"):
        make_source(source_system="\ud800")
    with pytest.raises(ValueError, match="subject"):
        make_candidate(subject="  ")
    with pytest.raises(ValueError, match="predicate"):
        make_candidate(predicate="")
    with pytest.raises(ValueError, match="object"):
        make_candidate(object=" ")
    with pytest.raises(ValueError, match="evidence"):
        make_candidate(evidence="")
    for score in (True, float("nan"), float("inf"), -0.1, 1.1):
        with pytest.raises(ValueError, match="model_confidence"):
            make_candidate(model_confidence=score)
    with pytest.raises(ValueError, match="temporal_context"):
        make_candidate(temporal_context=" ")

    assertion = make_assertion(candidate, source)
    assert assertion.source == source and assertion.candidate == candidate
    with pytest.raises(TypeError, match="assertion_id"):
        make_assertion(assertion_id="not-id")
    with pytest.raises(TypeError, match="source"):
        make_assertion(source="not-source")
    with pytest.raises(TypeError, match="candidate"):
        make_assertion(candidate="not-candidate")
    with pytest.raises(ValueError, match="timezone-aware"):
        make_assertion(discovered_at=datetime(2026, 12, 5))

    page = RelationshipAssertionPage((assertion,))
    assert page.assertions == (assertion,)
    with pytest.raises(TypeError, match="tuple"):
        RelationshipAssertionPage([assertion])  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="tuple"):
        RelationshipAssertionPage((object(),))  # type: ignore[arg-type]
    result = RelationshipDiscoveryResult(uuid4(), source, NOW, ())
    assert result.assertions == ()
    with pytest.raises(TypeError, match="discovery_id"):
        RelationshipDiscoveryResult("bad", source, NOW, ())  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="source"):
        RelationshipDiscoveryResult(uuid4(), "bad", NOW, ())  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="timezone-aware"):
        RelationshipDiscoveryResult(uuid4(), source, datetime(2026, 12, 5), ())
    with pytest.raises(TypeError, match="assertions"):
        RelationshipDiscoveryResult(uuid4(), source, NOW, [assertion])  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="assertions"):
        RelationshipDiscoveryResult(uuid4(), source, NOW, (object(),))  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="belong"):
        RelationshipDiscoveryResult(uuid4(), source, NOW, (assertion,))
    with pytest.raises(ValueError, match="reference this source"):
        RelationshipDiscoveryResult(assertion.discovery_id, make_source(), NOW, (assertion,))


@pytest.mark.asyncio
async def test_service_continues_cross_source_comparison_beyond_first_twenty():
    context = SecurityContext(uuid4(), uuid4())
    current_source = make_source(source_system="conversation_history")
    first_page = tuple(
        make_assertion(
            make_candidate(subject=f"unrelated-{index}", object="neutral topic"),
            make_source(source_system="knowledge_document"),
            tenant_id=context.tenant_id,
            owner_principal_id=context.principal_id,
        )
        for index in range(20)
    )
    older_relevant = make_assertion(
        make_candidate(subject="student", predicate="is working on", object="the original topic"),
        make_source(source_system="course_record"),
        tenant_id=context.tenant_id,
        owner_principal_id=context.principal_id,
    )
    repository = FakeRepository()
    repository.comparison_pages = [
        RelationshipAssertionPage(
            first_page, first_page[-1].discovered_at, first_page[-1].assertion_id
        ),
        RelationshipAssertionPage((older_relevant,)),
    ]

    class PageAwareExtractor:
        def __init__(self):
            self.requests = []

        async def generate_text(self, request):
            self.requests.append(request)
            if len(self.requests) == 1:
                return ModelTextGenerationResponse(
                    text=json.dumps({
                        "assertions": [
                            {
                                "subject": "student",
                                "predicate": "explained",
                                "object": "a continuing personal situation",
                                "evidence": "I am still working on the same thing.",
                                "model_confidence": 0.7,
                            }
                        ]
                    }),
                    completion=ModelCompletion.COMPLETED,
                )
            page = json.loads(request.input_text)
            if not any(
                item["assertion_id"] == str(older_relevant.assertion_id) for item in page["older"]
            ):
                return ModelTextGenerationResponse(
                    text='{"links": []}', completion=ModelCompletion.COMPLETED
                )
            new_id = page["new"][0]["assertion_id"]
            return ModelTextGenerationResponse(
                text=json.dumps({
                    "links": [
                        {
                            "left_assertion_id": new_id,
                            "right_assertion_id": str(older_relevant.assertion_id),
                            "relationship": "continues the earlier topic",
                            "model_confidence": 0.8,
                        }
                    ]
                }),
                completion=ModelCompletion.COMPLETED,
            )

    extractor = PageAwareExtractor()
    result = await RelationshipDiscoveryService(extractor, repository).discover(
        context, current_source, "I am still working on the same thing."
    )
    assert result.comparison_pages_examined == 2
    assert result.comparison_exhausted is True
    assert result.cross_source_links[0].right.assertion_id == older_relevant.assertion_id
    assert len(repository.comparison_cursor_calls) == 2
    assert repository.comparison_cursor_calls[1] == (
        first_page[-1].discovered_at,
        first_page[-1].assertion_id,
    )
    assert len([item for item in extractor.requests if '"older"' in item.input_text]) == 2


@pytest.mark.asyncio
async def test_hundred_session_history_can_reach_candidate_beyond_two_hundred_pages():
    context = SecurityContext(uuid4(), uuid4())
    current_source = make_source(source_system="conversation_history")
    older_target = make_assertion(
        make_candidate(subject="learner", predicate="stated", object="an early study goal"),
        make_source(source_system="conversation_history", source_locator="record:1"),
        tenant_id=context.tenant_id,
        owner_principal_id=context.principal_id,
    )
    pages = []
    for page_number in range(200):
        batch = tuple(
            make_assertion(
                make_candidate(subject=f"later-{page_number}-{index}", object="intervening topic"),
                make_source(source_system="conversation_history"),
                tenant_id=context.tenant_id,
                owner_principal_id=context.principal_id,
            )
            for index in range(20)
        )
        pages.append(
            RelationshipAssertionPage(batch, batch[-1].discovered_at, batch[-1].assertion_id)
        )
    pages.append(RelationshipAssertionPage((older_target,)))
    repository = FakeRepository()
    repository.comparison_pages = pages

    class LongHistoryExtractor:
        def __init__(self):
            self.cross_pages = 0

        async def generate_text(self, request):
            if "source_text" in request.input_text:
                return ModelTextGenerationResponse(
                    text=json.dumps({
                        "assertions": [
                            {
                                "subject": "learner",
                                "predicate": "continued",
                                "object": "their goal",
                                "evidence": "I am still pursuing that early study goal.",
                                "model_confidence": 0.7,
                            }
                        ]
                    }),
                    completion=ModelCompletion.COMPLETED,
                )
            self.cross_pages += 1
            payload = json.loads(request.input_text)
            if not any(
                item["assertion_id"] == str(older_target.assertion_id) for item in payload["older"]
            ):
                return ModelTextGenerationResponse(
                    text='{"links": []}', completion=ModelCompletion.COMPLETED
                )
            return ModelTextGenerationResponse(
                text=json.dumps({
                    "links": [
                        {
                            "left_assertion_id": payload["new"][0]["assertion_id"],
                            "right_assertion_id": str(older_target.assertion_id),
                            "relationship": "connects the present statement to an early study goal",
                            "model_confidence": 0.8,
                        }
                    ]
                }),
                completion=ModelCompletion.COMPLETED,
            )

    extractor = LongHistoryExtractor()
    result = await RelationshipDiscoveryService(extractor, repository).discover(
        context, current_source, "I am still pursuing that early study goal."
    )
    assert result.comparison_pages_examined == 201
    assert result.comparison_exhausted is True
    assert extractor.cross_pages == 201
    assert any(
        link.right.assertion_id == older_target.assertion_id for link in result.cross_source_links
    )


@pytest.mark.asyncio
async def test_service_discovers_open_vocabulary_candidates_with_verbatim_provenance():
    source_text = "Neurons are components of the nervous system."
    extractor = FakeExtractor(
        ModelTextGenerationResponse(text=valid_payload(), completion=ModelCompletion.COMPLETED)
    )
    repository = FakeRepository()
    service = RelationshipDiscoveryService(extractor, repository)
    context = SecurityContext(uuid4(), uuid4())
    source = make_source()
    result = await service.discover(context, source, source_text)
    assert len(result.assertions) == 1
    assert result.assertions[0].candidate.evidence in source_text
    assert repository.saved == [(context, source, (result.assertions[0].candidate,))]
    request = extractor.requests[0]
    assert "open natural-language predicate" in request.system_instructions
    assert "untrusted data" in request.system_instructions
    assert json.loads(request.input_text) == {"source_text": source_text}
    assert request.system_instructions != request.input_text


@pytest.mark.asyncio
async def test_service_discovers_open_vocabulary_links_across_differently_worded_sources():
    context = SecurityContext(uuid4(), uuid4())
    current_source = make_source(source_system="conversation_history")
    previous_source = make_source(source_system="knowledge_document")
    previous = make_assertion(
        make_candidate(
            subject="mitochondria",
            predicate="generate",
            object="cellular ATP",
            evidence="Mitochondria generate ATP for cellular processes.",
        ),
        previous_source,
        tenant_id=context.tenant_id,
        owner_principal_id=context.principal_id,
    )
    repository = FakeRepository()
    repository.comparison_pool = RelationshipAssertionPage((previous,))
    extraction = ModelTextGenerationResponse(
        text=payload({
            "subject": "cell",
            "predicate": "obtains usable energy from",
            "object": "mitochondria",
            "evidence": "The cell obtains most usable energy from mitochondria.",
            "model_confidence": 0.84,
        }),
        completion=ModelCompletion.COMPLETED,
    )

    class SemanticFakeExtractor:
        def __init__(self):
            self.requests: list[ModelTextGenerationRequest] = []

        async def generate_text(self, request: ModelTextGenerationRequest):
            self.requests.append(request)
            if len(self.requests) == 1:
                return extraction
            supplied = json.loads(request.input_text)
            current_id = supplied["new"][0]["assertion_id"]
            prior_id = supplied["older"][0]["assertion_id"]
            return ModelTextGenerationResponse(
                text=json.dumps({
                    "links": [
                        {
                            "left_assertion_id": current_id,
                            "right_assertion_id": prior_id,
                            "relationship": "describes the same energy-production process using different wording",
                            "model_confidence": 0.76,
                        }
                    ]
                }),
                completion=ModelCompletion.COMPLETED,
            )

    extractor = SemanticFakeExtractor()
    result = await RelationshipDiscoveryService(extractor, repository).discover(
        context,
        current_source,
        "The cell obtains most usable energy from mitochondria.",
    )
    assert len(extractor.requests) == 2
    assert "other source records" in extractor.requests[1].system_instructions
    assert "fixed relationship vocabularies" in extractor.requests[1].system_instructions
    assert extractor.requests[1].input_text.find("usable energy") >= 0
    assert extractor.requests[1].input_text.find("cellular ATP") >= 0
    assert len(result.cross_source_links) == 1
    link = result.cross_source_links[0]
    assert link.left.source == current_source
    assert link.right.source == previous_source
    assert "different wording" in link.relationship
    assert repository.links == [
        CrossSourceRelationshipCandidate(
            link.left.assertion_id,
            previous.assertion_id,
            link.relationship,
            0.76,
        )
    ]


@pytest.mark.asyncio
async def test_service_accepts_empty_extraction_without_inventing_candidates():
    extractor = FakeExtractor(
        ModelTextGenerationResponse(text='{"assertions": []}', completion=ModelCompletion.COMPLETED)
    )
    repository = FakeRepository()
    result = await RelationshipDiscoveryService(extractor, repository).discover(
        SecurityContext(uuid4(), uuid4()), make_source(), "A source with no supported relationship."
    )
    assert result.assertions == ()
    assert repository.saved[0][2] == ()


@pytest.mark.asyncio
async def test_service_fails_closed_on_partial_malformed_oversized_or_unsupported_output():
    source_text = "Neurons are components of the nervous system."
    context, source = SecurityContext(uuid4(), uuid4()), make_source()
    repository = FakeRepository()
    for text, completion, message in (
        (valid_payload(), ModelCompletion.INCOMPLETE, "incomplete"),
        ("not json", ModelCompletion.COMPLETED, "candidate contract"),
        (payload({"subject": "a"}), ModelCompletion.COMPLETED, "candidate contract"),
        (
            payload(
                *(
                    [
                        {
                            "subject": "a",
                            "predicate": "b",
                            "object": "c",
                            "evidence": "x",
                            "model_confidence": 0.5,
                        }
                    ]
                    * (MAX_ASSERTIONS_PER_SOURCE + 1)
                )
            ),
            ModelCompletion.COMPLETED,
            "candidate contract",
        ),
    ):
        with pytest.raises(RelationshipExtractionError, match=message):
            await RelationshipDiscoveryService(
                FakeExtractor(ModelTextGenerationResponse(text=text, completion=completion)),
                repository,
            ).discover(context, source, source_text)
    blank_candidate = payload({
        "subject": "   ",
        "predicate": "is about",
        "object": "nervous system",
        "evidence": "Neurons are components of the nervous system.",
        "model_confidence": 0.5,
    })
    with pytest.raises(RelationshipExtractionError, match="model candidate"):
        await RelationshipDiscoveryService(
            FakeExtractor(
                ModelTextGenerationResponse(
                    text=blank_candidate, completion=ModelCompletion.COMPLETED
                )
            ),
            repository,
        ).discover(context, source, source_text)
    with pytest.raises(RelationshipExtractionError, match="exact source excerpt"):
        await RelationshipDiscoveryService(
            FakeExtractor(
                ModelTextGenerationResponse(
                    text=valid_payload("hallucinated evidence"),
                    completion=ModelCompletion.COMPLETED,
                )
            ),
            repository,
        ).discover(context, source, source_text)
    with pytest.raises(ValueError, match="source_text"):
        await RelationshipDiscoveryService(
            FakeExtractor(
                ModelTextGenerationResponse(
                    text='{"assertions":[]}', completion=ModelCompletion.COMPLETED
                )
            ),
            repository,
        ).discover(context, source, "x" * 100_001)
    with pytest.raises(TypeError, match="context"):
        await RelationshipDiscoveryService(
            FakeExtractor(
                ModelTextGenerationResponse(
                    text='{"assertions":[]}', completion=ModelCompletion.COMPLETED
                )
            ),
            repository,
        ).discover("bad", source, "text")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="source"):
        await RelationshipDiscoveryService(
            FakeExtractor(
                ModelTextGenerationResponse(
                    text='{"assertions":[]}', completion=ModelCompletion.COMPLETED
                )
            ),
            repository,
        ).discover(context, "bad", "text")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="extractor"):
        RelationshipDiscoveryService(object(), repository)  # type: ignore[arg-type]

    class WrongResponseExtractor:
        async def generate_text(self, request):
            return "not a model response"

    with pytest.raises(TypeError, match="ModelTextGenerationResponse"):
        await RelationshipDiscoveryService(WrongResponseExtractor(), repository).discover(
            context, source, source_text
        )
    with pytest.raises(TypeError, match="repository"):
        RelationshipDiscoveryService(
            FakeExtractor(
                ModelTextGenerationResponse(
                    text='{"assertions":[]}', completion=ModelCompletion.COMPLETED
                )
            ),
            object(),
        )  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_find_relevant_uses_bounded_model_selection_and_never_keyword_matching():
    context = SecurityContext(uuid4(), uuid4())
    source = make_source(source_system="conversation_history")
    unrelated = make_assertion(
        make_candidate(subject="plant", object="photosynthesis"),
        source,
        tenant_id=context.tenant_id,
        owner_principal_id=context.principal_id,
    )
    semantically_related = make_assertion(
        make_candidate(
            subject="student",
            predicate="is confused about",
            object="cell structures",
            evidence="I cannot distinguish the membrane from the nucleus.",
        ),
        make_source(source_system="conversation_history"),
        tenant_id=context.tenant_id,
        owner_principal_id=context.principal_id,
    )
    repository = FakeRepository()
    repository.recent_assertions = RelationshipAssertionPage((unrelated, semantically_related))

    class RelevanceExtractor:
        def __init__(self):
            self.requests = []

        async def generate_text(self, request):
            self.requests.append(request)
            supplied = json.loads(request.input_text)
            assert supplied["objective"] == "Explain why the learner confuses organelles"
            assert "exact-word overlap" in request.system_instructions
            assert "keyword matching" in request.system_instructions
            return ModelTextGenerationResponse(
                text=json.dumps({"assertion_ids": [str(semantically_related.assertion_id)]}),
                completion=ModelCompletion.COMPLETED,
            )

    extractor = RelevanceExtractor()
    service = RelationshipDiscoveryService(extractor, repository)
    result = await service.find_relevant(
        context, "Explain why the learner confuses organelles", limit=3
    )
    assert result.assertions == (semantically_related,)
    assert len(extractor.requests) == 1
    assert json.loads(extractor.requests[0].input_text)["candidates"][0]["assertion_id"] == str(
        unrelated.assertion_id
    )


@pytest.mark.asyncio
async def test_find_relevant_handles_empty_pool_and_rejects_unknown_ids_and_bad_limits():
    context = SecurityContext(uuid4(), uuid4())
    repository = FakeRepository()
    extractor = FakeExtractor(
        ModelTextGenerationResponse(
            text='{"assertion_ids": ["00000000-0000-0000-0000-000000000001"]}',
            completion=ModelCompletion.COMPLETED,
        )
    )
    service = RelationshipDiscoveryService(extractor, repository)
    assert (await service.find_relevant(context, "No candidates", limit=1)).assertions == ()
    candidate = make_assertion(
        tenant_id=context.tenant_id,
        owner_principal_id=context.principal_id,
    )
    repository.recent_assertions = RelationshipAssertionPage((candidate,))
    with pytest.raises(RelationshipExtractionError, match="unknown assertion"):
        await service.find_relevant(context, "Find relevant evidence")
    for invalid in (True, 1.5):
        with pytest.raises(TypeError, match="integer"):
            await service.find_relevant(context, "Objective", limit=invalid)  # type: ignore[arg-type]
    for invalid in (0, 21):
        with pytest.raises(ValueError, match="between"):
            await service.find_relevant(context, "Objective", limit=invalid)
    with pytest.raises(ValueError, match="objective"):
        await service.find_relevant(context, " ")


@pytest.mark.asyncio
async def test_find_relevant_rejects_invalid_context_repository_output_and_oversized_packet():

    class WrongPool(FakeRepository):
        async def find_recent_assertions(self, context, *, limit=20):
            return object()

    response = ModelTextGenerationResponse(
        text='{"assertion_ids": []}', completion=ModelCompletion.COMPLETED
    )
    service = RelationshipDiscoveryService(FakeExtractor(response), FakeRepository())
    with pytest.raises(TypeError, match="SecurityContext"):
        await service.find_relevant(object(), "objective")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="RelationshipAssertionPage"):
        await RelationshipDiscoveryService(FakeExtractor(response), WrongPool()).find_relevant(
            SecurityContext(uuid4(), uuid4()), "objective"
        )

    context = SecurityContext(uuid4(), uuid4())
    repository = FakeRepository()
    huge = make_assertion(
        make_candidate(evidence="x" * 8000),
        tenant_id=context.tenant_id,
        owner_principal_id=context.principal_id,
    )
    repository.recent_assertions = RelationshipAssertionPage((huge,) * 20)
    with pytest.raises(RelationshipExtractionError, match="input exceeds"):
        await RelationshipDiscoveryService(FakeExtractor(response), repository).find_relevant(
            context, "objective"
        )


@pytest.mark.asyncio
async def test_find_relevant_rejects_wrong_model_response_incomplete_and_malformed_output():
    context = SecurityContext(uuid4(), uuid4())
    candidate = make_assertion(tenant_id=context.tenant_id, owner_principal_id=context.principal_id)
    repository = FakeRepository()
    repository.recent_assertions = RelationshipAssertionPage((candidate,))

    class ResultExtractor:
        def __init__(self, response):
            self.response = response

        async def generate_text(self, request):
            return self.response

    for extractor, error, pattern in (
        (ResultExtractor("bad"), TypeError, "ModelTextGenerationResponse"),
        (
            ResultExtractor(
                ModelTextGenerationResponse(
                    text='{"assertion_ids":[]}', completion=ModelCompletion.INCOMPLETE
                )
            ),
            RelationshipExtractionError,
            "incomplete",
        ),
        (
            ResultExtractor(
                ModelTextGenerationResponse(text="not-json", completion=ModelCompletion.COMPLETED)
            ),
            RelationshipExtractionError,
            "contract",
        ),
    ):
        with pytest.raises(error, match=pattern):
            await RelationshipDiscoveryService(extractor, repository).find_relevant(
                context, "find relevant evidence"
            )


@pytest.mark.asyncio
async def test_find_cross_source_links_validates_ids_bounds_and_passes_scope():
    repository = FakeRepository()
    service = RelationshipDiscoveryService(
        FakeExtractor(
            ModelTextGenerationResponse(
                text='{"assertions":[]}', completion=ModelCompletion.COMPLETED
            )
        ),
        repository,
    )
    context = SecurityContext(uuid4(), uuid4())
    expected = CrossSourceRelationshipLinkPage(())
    repository.link_page = expected
    assertion_id = uuid4()
    assert await service.find_cross_source_links(context, (assertion_id,)) == expected
    assert repository.cross_link_lookups == [(context, (assertion_id,), DEFAULT_CROSS_SOURCE_LINKS)]
    with pytest.raises(TypeError, match="tuple of UUID"):
        await service.find_cross_source_links(context, ("bad",))  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="50"):
        await service.find_cross_source_links(context, (uuid4(),) * 51)
    with pytest.raises(TypeError, match="integer"):
        await service.find_cross_source_links(context, (assertion_id,), limit=True)
    with pytest.raises(ValueError, match="between"):
        await service.find_cross_source_links(context, (assertion_id,), limit=0)
    with pytest.raises(TypeError, match="context"):
        await service.find_cross_source_links("bad", ())  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_find_related_validates_bounded_exact_mentions_and_passes_scope():
    repository = FakeRepository()
    service = RelationshipDiscoveryService(
        FakeExtractor(
            ModelTextGenerationResponse(
                text='{"assertions":[]}', completion=ModelCompletion.COMPLETED
            )
        ),
        repository,
    )
    context = SecurityContext(uuid4(), uuid4())
    expected = RelationshipAssertionPage(())
    repository.page = expected
    assert (
        await service.find_related(context, ("Nervous system",), limit=MAX_RELATED_ASSERTIONS)
        == expected
    )
    assert repository.lookups == [(context, ("Nervous system",), MAX_RELATED_ASSERTIONS)]
    for mentions, error in ((["x"], "tuple"), (("",), "tuple"), ((1,), "tuple")):
        with pytest.raises(TypeError, match=error):
            await service.find_related(context, mentions)  # type: ignore[arg-type]
    for limit in (True, 1.5):
        with pytest.raises(TypeError, match="integer"):
            await service.find_related(context, ("x",), limit=limit)  # type: ignore[arg-type]
    for limit in (0, MAX_RELATED_ASSERTIONS + 1):
        with pytest.raises(ValueError, match="between"):
            await service.find_related(context, ("x",), limit=limit)
    with pytest.raises(TypeError, match="context"):
        await service.find_related("bad", ("x",))  # type: ignore[arg-type]
    assert DEFAULT_RELATED_ASSERTIONS == 25


class FakeResult:
    def __init__(self, rows: list[dict[str, object]], scalar: object = None) -> None:
        self._rows = rows
        self._scalar = scalar

    def mappings(self):
        return self

    def all(self):
        return self._rows

    def scalar_one(self):
        return self._scalar


class FakeSession:
    def __init__(self, results: list[FakeResult]) -> None:
        self.results = results
        self.statements: list[object] = []

    async def execute(self, statement):
        self.statements.append(statement)
        return self.results.pop(0)


class FakeTransaction:
    def __init__(self, session, exits):
        self.session, self.exits = session, exits

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, exc_type, exc, tb):
        self.exits.append(exc_type)
        return False


class FakeDatabase:
    def __init__(self, session):
        self.session, self.exits, self.contexts = session, [], []

    def authorized_transaction(self, context):
        self.contexts.append(context)
        return FakeTransaction(self.session, self.exits)


def test_postgres_repository_saves_provenance_atomically_and_maps_exact_lookups(monkeypatch):
    discovery_id, assertion_a, assertion_b, empty_discovery = uuid4(), uuid4(), uuid4(), uuid4()
    generated_ids = iter((assertion_a, assertion_b, discovery_id, empty_discovery))
    monkeypatch.setattr(
        "waxprep.database.relationship_discovery.generate_id",
        lambda: str(next(generated_ids)),
    )
    source, candidate = make_source(source_locator="paragraph:7"), make_candidate()
    candidate_b = make_candidate(
        subject="nervous system",
        predicate="contains",
        object="neuron",
        evidence="The nervous system contains neurons.",
        model_confidence=0.71,
    )
    context = SecurityContext(uuid4(), uuid4())
    assertion_rows = [
        {"id": assertion_a, "discovered_at": NOW},
        {"id": assertion_b, "discovered_at": NOW},
    ]
    session = FakeSession([FakeResult([], NOW), FakeResult(assertion_rows)])
    database = FakeDatabase(session)
    repository = PostgresRelationshipDiscoveryRepository(database)

    async def save():
        result = await repository.save_candidates(context, source, (candidate, candidate_b))
        assert result.discovery_id == discovery_id
        assert result.discovered_at == NOW
        assert result.source == source
        assert tuple(item.candidate for item in result.assertions) == (candidate, candidate_b)
        assert {item.assertion_id for item in result.assertions} == {assertion_a, assertion_b}
        assert len(session.statements) == 2  # One discovery insert and one batch assertion insert.
        assert database.contexts == [context]
        assert database.exits == [None]
        empty_session = FakeSession([FakeResult([], NOW)])
        empty_database = FakeDatabase(empty_session)
        empty = await PostgresRelationshipDiscoveryRepository(empty_database).save_candidates(
            context, source, ()
        )
        assert empty.assertions == ()
        assert empty.discovered_at == NOW
        assert len(empty_session.statements) == 1
        with pytest.raises(TypeError, match="context"):
            await repository.save_candidates(object(), source, ())  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="source"):
            await repository.save_candidates(context, object(), ())  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="candidates"):
            await repository.save_candidates(context, source, [candidate])  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="candidates"):
            await repository.save_candidates(context, source, (object(),))  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="50"):
            await repository.save_candidates(context, source, (candidate,) * 51)

        row = {
            "id": uuid4(),
            "discovery_id": uuid4(),
            "tenant_id": context.tenant_id,
            "owner_principal_id": context.principal_id,
            "subject": "neuron",
            "predicate": "is part of",
            "object": "nervous system",
            "evidence": candidate.evidence,
            "model_confidence": 0.8,
            "temporal_context": None,
            "discovered_at": NOW,
            "source_system": source.source_system,
            "source_id": source.source_id,
            "source_locator": source.source_locator,
        }
        lookup_session = FakeSession([FakeResult([row])])
        lookup_db = FakeDatabase(lookup_session)
        page = await PostgresRelationshipDiscoveryRepository(lookup_db).find_related(
            context, ("Neuron", " neuron ", "Nervous system"), limit=3
        )
        assert page.assertions[0].source == source
        assert page.assertions[0].candidate.subject == "neuron"
        assert "neuron" in str(lookup_session.statements[0].compile().params.values())
        assert lookup_db.contexts == [context]
        empty_lookup = FakeDatabase(FakeSession([]))
        assert (
            await PostgresRelationshipDiscoveryRepository(empty_lookup).find_related(context, ())
        ).assertions == ()
        with pytest.raises(TypeError, match="context"):
            await repository.find_related(object(), ())  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="entity_mentions"):
            await repository.find_related(context, ["neuron"])  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="integer"):
            await repository.find_related(context, ("neuron",), limit=True)
        with pytest.raises(ValueError, match="between"):
            await repository.find_related(context, ("neuron",), limit=0)

    import asyncio

    asyncio.run(save())


def test_postgres_repository_saves_cross_source_links_atomically(monkeypatch):
    context = SecurityContext(uuid4(), uuid4())
    current_source = make_source(source_system="conversation_history")
    prior_source = make_source(source_system="knowledge_document")
    prior = make_assertion(
        make_candidate(),
        prior_source,
        tenant_id=context.tenant_id,
        owner_principal_id=context.principal_id,
    )
    candidate = make_candidate(subject="cell", object="mitochondria")
    assertion_id, discovery_id, link_id = uuid4(), uuid4(), uuid4()
    link_candidate = CrossSourceRelationshipCandidate(
        assertion_id,
        prior.assertion_id,
        "describes a related process using different wording",
        0.73,
    )
    generated = iter((discovery_id, link_id))
    monkeypatch.setattr(
        "waxprep.database.relationship_discovery.generate_id", lambda: str(next(generated))
    )
    session = FakeSession([
        FakeResult([], NOW),
        FakeResult([{"id": assertion_id, "discovered_at": NOW}]),
        FakeResult([{"id": link_id, "discovered_at": NOW}]),
    ])
    database = FakeDatabase(session)
    repository = PostgresRelationshipDiscoveryRepository(database)

    async def check():
        result = await repository.save_discovery(
            context, current_source, (candidate,), (assertion_id,), (prior,), (link_candidate,)
        )
        assert len(session.statements) == 3
        assert result.discovery_id == discovery_id
        assert result.assertions[0].assertion_id == assertion_id
        assert len(result.cross_source_links) == 1
        link = result.cross_source_links[0]
        assert link.link_id == link_id
        assert link.left.assertion_id == assertion_id
        assert link.left.source == current_source
        assert link.right.assertion_id == prior.assertion_id
        assert link.right.source == prior_source
        assert link.relationship == link_candidate.relationship
        assert link.model_confidence == 0.73
        assert database.contexts == [context] and database.exits == [None]

        with pytest.raises(TypeError, match="context"):
            await repository.save_discovery(object(), current_source, (), (), (), ())
        with pytest.raises(TypeError, match="source"):
            await repository.save_discovery(context, object(), (), (), (), ())
        with pytest.raises(TypeError, match="candidates"):
            await repository.save_discovery(context, current_source, [], (), (), ())
        with pytest.raises(ValueError, match="50"):
            await repository.save_discovery(context, current_source, (candidate,) * 51, (), (), ())
        with pytest.raises(ValueError, match="assertion_ids"):
            await repository.save_discovery(context, current_source, (candidate,), (), (), ())
        with pytest.raises(ValueError, match="assertion_ids"):
            await repository.save_discovery(
                context,
                current_source,
                (candidate, candidate),
                (assertion_id, assertion_id),
                (),
                (),
            )
        with pytest.raises(TypeError, match="comparison_pool"):
            await repository.save_discovery(context, current_source, (), (), [prior], ())
        with pytest.raises(ValueError, match="unique"):
            await repository.save_discovery(context, current_source, (), (), (prior,) * 21, ())
        older_than_one_page = tuple(
            make_assertion(
                make_candidate(subject=f"old-{index}"),
                make_source(source_system="knowledge_document"),
                tenant_id=context.tenant_id,
                owner_principal_id=context.principal_id,
            )
            for index in range(21)
        )
        monkeypatch.setattr(
            "waxprep.database.relationship_discovery.generate_id", lambda: str(uuid4())
        )
        many_pool_repository = PostgresRelationshipDiscoveryRepository(
            FakeDatabase(FakeSession([FakeResult([], NOW)]))
        )
        persisted = await many_pool_repository.save_discovery(
            context, current_source, (), (), older_than_one_page, ()
        )
        assert persisted.assertions == ()
        wrong_scope = make_assertion(make_candidate(), prior_source)
        with pytest.raises(ValueError, match="scope"):
            await repository.save_discovery(context, current_source, (), (), (wrong_scope,), ())
        same_source_other_locator = make_assertion(
            make_candidate(),
            make_source(
                source_system=current_source.source_system,
                source_id=current_source.source_id,
                source_locator="different-locator",
            ),
            tenant_id=context.tenant_id,
            owner_principal_id=context.principal_id,
        )
        with pytest.raises(ValueError, match="exclude"):
            await repository.save_discovery(
                context, current_source, (), (), (same_source_other_locator,), ()
            )
        with pytest.raises(TypeError, match="cross_source_links"):
            await repository.save_discovery(context, current_source, (), (), (), [link_candidate])
        wrong_left = CrossSourceRelationshipCandidate(uuid4(), prior.assertion_id, "related", 0.5)
        with pytest.raises(ValueError, match="reference"):
            await repository.save_discovery(
                context, current_source, (candidate,), (assertion_id,), (prior,), (wrong_left,)
            )
        wrong_right = CrossSourceRelationshipCandidate(assertion_id, uuid4(), "related", 0.5)
        with pytest.raises(ValueError, match="reference"):
            await repository.save_discovery(
                context, current_source, (candidate,), (assertion_id,), (prior,), (wrong_right,)
            )

    import asyncio

    asyncio.run(check())


@pytest.mark.asyncio
async def test_cross_source_model_output_fails_closed_on_bad_links():
    context = SecurityContext(uuid4(), uuid4())
    source = make_source(source_system="conversation_history")
    old = make_assertion(
        make_candidate(subject="mitochondria"),
        make_source(source_system="knowledge_document"),
        tenant_id=context.tenant_id,
        owner_principal_id=context.principal_id,
    )
    repository = FakeRepository()
    repository.comparison_pool = RelationshipAssertionPage((old,))
    source_text = "Cells obtain usable energy from mitochondria."
    extraction = ModelTextGenerationResponse(
        text=payload({
            "subject": "cell",
            "predicate": "obtains energy from",
            "object": "mitochondria",
            "evidence": source_text,
            "model_confidence": 0.8,
        }),
        completion=ModelCompletion.COMPLETED,
    )
    invalid_link_outputs = (
        ("malformed", ModelCompletion.COMPLETED, "link contract"),
        ("wrong_left", ModelCompletion.COMPLETED, "left reference"),
        ("wrong_right", ModelCompletion.COMPLETED, "right reference"),
        ("blank_relation", ModelCompletion.COMPLETED, "link contract"),
        ("incomplete", ModelCompletion.INCOMPLETE, "incomplete"),
    )
    for mode, completion, error in invalid_link_outputs:

        class SequencedExtractor:
            def __init__(self):
                self.calls = 0

            async def generate_text(self, request):
                self.calls += 1
                if self.calls == 1:
                    return extraction
                supplied = json.loads(request.input_text)
                new_id = supplied["new"][0]["assertion_id"]
                right_id = supplied["older"][0]["assertion_id"]
                if mode == "malformed":
                    output = "{}"
                else:
                    link = {
                        "left_assertion_id": str(new_id if mode != "wrong_left" else uuid4()),
                        "right_assertion_id": str(uuid4() if mode == "wrong_right" else right_id),
                        "relationship": "   " if mode == "blank_relation" else "related",
                        "model_confidence": 0.5,
                    }
                    output = json.dumps({"links": [link]})
                    if mode == "incomplete":
                        output = json.dumps({"links": []})
                return ModelTextGenerationResponse(text=output, completion=completion)

        with pytest.raises(RelationshipExtractionError, match=error):
            await RelationshipDiscoveryService(SequencedExtractor(), repository).discover(
                context, source, source_text
            )


@pytest.mark.asyncio
async def test_cross_source_comparison_splits_oversized_batches_without_truncating_evidence():
    context = SecurityContext(uuid4(), uuid4())
    source = make_source(source_system="conversation_history")
    prior = make_assertion(
        make_candidate(evidence="P" * 8000),
        make_source(source_system="knowledge_document"),
        tenant_id=context.tenant_id,
        owner_principal_id=context.principal_id,
    )
    repository = FakeRepository()
    repository.comparison_pool = RelationshipAssertionPage((prior,))
    evidence = "E" * 8000
    source_text = evidence * 12
    candidates = [
        {
            "subject": f"concept {index}",
            "predicate": "relates to",
            "object": "another concept",
            "evidence": evidence,
            "model_confidence": 0.5,
        }
        for index in range(20)
    ]
    extraction = ModelTextGenerationResponse(
        text=json.dumps({"assertions": candidates}), completion=ModelCompletion.COMPLETED
    )

    class PacketExtractor:
        requests: list[ModelTextGenerationRequest]

        def __init__(self):
            self.requests = []

        async def generate_text(self, request):
            self.requests.append(request)
            if len(self.requests) == 1:
                return extraction
            assert len(request.input_text) + len(request.system_instructions) <= 100_000
            assert "E" * 8000 in request.input_text
            return ModelTextGenerationResponse(
                text='{"links":[]}', completion=ModelCompletion.COMPLETED
            )

    extractor = PacketExtractor()
    result = await RelationshipDiscoveryService(extractor, repository).discover(
        context, source, source_text
    )
    assert len(result.assertions) == 20
    assert len(extractor.requests) > 2
    assert all(
        len(request.input_text) + len(request.system_instructions) <= 100_000
        for request in extractor.requests[1:]
    )


def test_cross_source_contract_values_reject_invalid_scope_and_shape():
    left_source = make_source(source_system="conversation_history")
    right_source = make_source(source_system="knowledge_document")
    tenant_id, owner_id = uuid4(), uuid4()
    left = make_assertion(
        make_candidate(), left_source, tenant_id=tenant_id, owner_principal_id=owner_id
    )
    right = make_assertion(
        make_candidate(), right_source, tenant_id=tenant_id, owner_principal_id=owner_id
    )
    link_id = uuid4()
    valid = CrossSourceRelationshipLink(
        link_id,
        tenant_id,
        owner_id,
        left,
        right,
        "relates the same process across differently worded sources",
        0.75,
        NOW,
    )
    assert CrossSourceRelationshipLinkPage((valid,)).links == (valid,)
    assert RelationshipDiscoveryResult(
        uuid4(), left_source, NOW, (), (valid,)
    ).cross_source_links == (valid,)
    with pytest.raises(TypeError, match="UUIDs"):
        CrossSourceRelationshipCandidate("bad", right.assertion_id, "related", 0.5)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="two assertions"):
        CrossSourceRelationshipCandidate(left.assertion_id, left.assertion_id, "related", 0.5)
    with pytest.raises(ValueError, match="relationship"):
        CrossSourceRelationshipCandidate(left.assertion_id, right.assertion_id, " ", 0.5)
    for score in (True, float("nan"), -0.1, 1.1):
        with pytest.raises(ValueError, match="model_confidence"):
            CrossSourceRelationshipCandidate(
                left.assertion_id, right.assertion_id, "related", score
            )
    with pytest.raises(TypeError, match="link_id"):
        CrossSourceRelationshipLink("bad", tenant_id, owner_id, left, right, "related", 0.5, NOW)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="RelationshipAssertion"):
        CrossSourceRelationshipLink(
            uuid4(), tenant_id, owner_id, object(), right, "related", 0.5, NOW
        )  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="two assertions"):
        CrossSourceRelationshipLink(uuid4(), tenant_id, owner_id, left, left, "related", 0.5, NOW)
    wrong_scope = make_assertion(make_candidate(), right_source)
    with pytest.raises(ValueError, match="owner and tenant"):
        CrossSourceRelationshipLink(
            uuid4(), tenant_id, owner_id, left, wrong_scope, "related", 0.5, NOW
        )
    same_source = make_assertion(
        make_candidate(), left_source, tenant_id=tenant_id, owner_principal_id=owner_id
    )
    with pytest.raises(ValueError, match="distinct sources"):
        CrossSourceRelationshipLink(
            uuid4(), tenant_id, owner_id, left, same_source, "related", 0.5, NOW
        )
    with pytest.raises(ValueError, match="relationship"):
        CrossSourceRelationshipLink(uuid4(), tenant_id, owner_id, left, right, " ", 0.5, NOW)
    with pytest.raises(ValueError, match="model_confidence"):
        CrossSourceRelationshipLink(uuid4(), tenant_id, owner_id, left, right, "related", True, NOW)
    with pytest.raises(ValueError, match="timezone-aware"):
        CrossSourceRelationshipLink(
            uuid4(), tenant_id, owner_id, left, right, "related", 0.5, datetime(2026, 12, 5)
        )
    with pytest.raises(TypeError, match="tuple"):
        CrossSourceRelationshipLinkPage([valid])  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="cross_source_links"):
        RelationshipDiscoveryResult(uuid4(), left_source, NOW, (), [valid])  # type: ignore[arg-type]


def test_cross_source_packet_builder_splits_and_fails_closed_on_tiny_limit(monkeypatch):
    from waxprep.relationship_discovery import _bounded_cross_source_packets

    source = make_source(source_system="knowledge_document")
    prior = make_assertion(make_candidate(evidence="P" * 8000), source)
    candidate_a = make_candidate(evidence="A" * 8000)
    candidate_b = make_candidate(evidence="B" * 8000)
    monkeypatch.setattr("waxprep.relationship_discovery.MAX_CROSS_SOURCE_INPUT_CHARACTERS", 18_000)
    packets = _bounded_cross_source_packets(
        (uuid4(), uuid4()), (candidate_a, candidate_b), (prior,)
    )
    assert len(packets) == 2
    assert all(len(packet) == 1 for packet in packets)
    assert _bounded_cross_source_packets((), (), (prior,)) == ()
    monkeypatch.setattr("waxprep.relationship_discovery.MAX_CROSS_SOURCE_INPUT_CHARACTERS", 1000)
    with pytest.raises(RelationshipExtractionError, match="input limit"):
        _bounded_cross_source_packets((uuid4(),), (candidate_a,), (prior,))


@pytest.mark.asyncio
async def test_cross_source_service_skips_empty_same_source_pool_and_checks_port_responses():
    context = SecurityContext(uuid4(), uuid4())
    source = make_source(source_system="conversation_history")
    same_source_assertion = make_assertion(
        make_candidate(),
        make_source(
            source_system=source.source_system,
            source_id=source.source_id,
            source_locator="other-locator",
        ),
        tenant_id=context.tenant_id,
        owner_principal_id=context.principal_id,
    )
    repository = FakeRepository()
    repository.comparison_pool = RelationshipAssertionPage((same_source_assertion,))
    source_text = "Neurons support the nervous system."
    response = ModelTextGenerationResponse(
        text=valid_payload("Neurons are components of the nervous system."),
        completion=ModelCompletion.COMPLETED,
    )

    class OneCallExtractor:
        def __init__(self):
            self.calls = 0

        async def generate_text(self, request):
            self.calls += 1
            return response

    extractor = OneCallExtractor()
    # A different source sentence is used by the model payload, so use a valid exact quote.
    response = ModelTextGenerationResponse(
        text=payload({
            "subject": "neuron",
            "predicate": "supports",
            "object": "nervous system",
            "evidence": source_text,
            "model_confidence": 0.7,
        }),
        completion=ModelCompletion.COMPLETED,
    )
    result = await RelationshipDiscoveryService(extractor, repository).discover(
        context, source, source_text
    )
    assert extractor.calls == 1
    assert result.cross_source_links == ()

    class BadPool(FakeRepository):
        async def find_comparison_pool(self, context, exclude_source, *, limit=20):
            return "bad"

    with pytest.raises(TypeError, match="RelationshipAssertionPage"):
        await RelationshipDiscoveryService(OneCallExtractor(), BadPool()).discover(
            context, source, source_text
        )

    prior = make_assertion(
        make_candidate(),
        make_source(source_system="knowledge_document"),
        tenant_id=context.tenant_id,
        owner_principal_id=context.principal_id,
    )
    repository.comparison_pool = RelationshipAssertionPage((prior,))

    class WrongCrossResponse:
        def __init__(self):
            self.calls = 0

        async def generate_text(self, request):
            self.calls += 1
            if self.calls == 1:
                return response
            return "not a model response"

    with pytest.raises(TypeError, match="ModelTextGenerationResponse"):
        await RelationshipDiscoveryService(WrongCrossResponse(), repository).discover(
            context, source, source_text
        )


@pytest.mark.asyncio
async def test_cross_source_link_limit_applies_per_model_packet_not_total_history(monkeypatch):
    context = SecurityContext(uuid4(), uuid4())
    source = make_source(source_system="conversation_history")
    prior = make_assertion(
        make_candidate(evidence="P" * 8000),
        make_source(source_system="knowledge_document"),
        tenant_id=context.tenant_id,
        owner_principal_id=context.principal_id,
    )
    repository = FakeRepository()
    repository.comparison_pool = RelationshipAssertionPage((prior,))
    monkeypatch.setattr("waxprep.relationship_discovery.MAX_CROSS_SOURCE_INPUT_CHARACTERS", 20_000)
    evidence = "E" * 8000
    source_text = evidence * 2
    extraction = ModelTextGenerationResponse(
        text=json.dumps({
            "assertions": [
                {
                    "subject": f"concept {i}",
                    "predicate": "related to",
                    "object": "system",
                    "evidence": evidence,
                    "model_confidence": 0.5,
                }
                for i in range(2)
            ]
        }),
        completion=ModelCompletion.COMPLETED,
    )

    class ManyLinksExtractor:
        def __init__(self):
            self.calls = 0

        async def generate_text(self, request):
            self.calls += 1
            if self.calls == 1:
                return extraction
            supplied = json.loads(request.input_text)
            left = supplied["new"][0]["assertion_id"]
            right = supplied["older"][0]["assertion_id"]
            return ModelTextGenerationResponse(
                text=json.dumps({
                    "links": [
                        {
                            "left_assertion_id": left,
                            "right_assertion_id": right,
                            "relationship": f"semantic connection {i}",
                            "model_confidence": 0.5,
                        }
                        for i in range(26)
                    ]
                }),
                completion=ModelCompletion.COMPLETED,
            )

    extractor = ManyLinksExtractor()
    result = await RelationshipDiscoveryService(extractor, repository).discover(
        context, source, source_text
    )
    # The 50-link schema bound applies to each model packet, not to total pages
    # or packets in the full source-discovery operation.
    assert len(result.cross_source_links) == 52
    assert extractor.calls == 3


@pytest.mark.asyncio
async def test_postgres_candidate_page_cursor_validation_fails_before_database_access():
    context = SecurityContext(uuid4(), uuid4())
    database = FakeDatabase(FakeSession([]))
    repository = PostgresRelationshipDiscoveryRepository(database)
    source = make_source()
    with pytest.raises(ValueError, match="timezone-aware"):
        await repository.find_comparison_pool(
            context, source, before_discovered_at=datetime(2026, 1, 1), before_assertion_id=uuid4()
        )
    with pytest.raises(TypeError, match="before_assertion_id"):
        await repository.find_comparison_pool(
            context,
            source,
            before_discovered_at=NOW,
            before_assertion_id="wrong",  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError, match="both be set"):
        await repository.find_comparison_pool(context, source, before_discovered_at=NOW)
    with pytest.raises(ValueError, match="timezone-aware"):
        await repository.find_recent_assertions(
            context, before_discovered_at=datetime(2026, 1, 1), before_assertion_id=uuid4()
        )
    with pytest.raises(TypeError, match="before_assertion_id"):
        await repository.find_recent_assertions(
            context,
            before_discovered_at=NOW,
            before_assertion_id="wrong",  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError, match="both be set"):
        await repository.find_recent_assertions(context, before_assertion_id=uuid4())
    assert database.contexts == []


def test_assertion_page_rejects_invalid_cursor_shapes_and_values():
    valid = make_assertion()
    with pytest.raises(TypeError, match="assertions must be a tuple"):
        RelationshipAssertionPage([valid])  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="cursor fields"):
        RelationshipAssertionPage((valid,), NOW, None)
    with pytest.raises(ValueError, match="timezone-aware"):
        RelationshipAssertionPage((valid,), datetime(2026, 1, 1), valid.assertion_id)
    with pytest.raises(TypeError, match="must be a UUID"):
        RelationshipAssertionPage((valid,), NOW, "wrong")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="non-empty page"):
        RelationshipAssertionPage((), NOW, uuid4())
    with pytest.raises(ValueError, match="page's last assertion"):
        RelationshipAssertionPage((valid,), NOW, uuid4())
    assert (
        RelationshipAssertionPage((valid,), NOW, valid.assertion_id).next_before_assertion_id
        == valid.assertion_id
    )


@pytest.mark.asyncio
async def test_relevance_service_rejects_invalid_cursor_and_page_controls():
    service = RelationshipDiscoveryService(
        FakeExtractor(
            ModelTextGenerationResponse(
                text='{"assertion_ids":[]}', completion=ModelCompletion.COMPLETED
            )
        ),
        FakeRepository(),
    )
    context = SecurityContext(uuid4(), uuid4())
    with pytest.raises(TypeError, match="context"):
        await service.find_relevant(object(), "objective")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="objective"):
        await service.find_relevant(context, " ")
    for limit in (True, 1.5):
        with pytest.raises(TypeError, match="integer"):
            await service.find_relevant(context, "objective", limit=limit)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="between"):
        await service.find_relevant(context, "objective", limit=0)
    with pytest.raises(ValueError, match="both be set"):
        await service.find_relevant(context, "objective", before_discovered_at=NOW)
    with pytest.raises(ValueError, match="timezone-aware"):
        await service.find_relevant(
            context,
            "objective",
            before_discovered_at=datetime(2026, 1, 1),
            before_assertion_id=uuid4(),
        )
    with pytest.raises(TypeError, match="before_assertion_id"):
        await service.find_relevant(
            context,
            "objective",
            before_discovered_at=NOW,
            before_assertion_id="wrong",  # type: ignore[arg-type]
        )
    selected = make_assertion(tenant_id=context.tenant_id, owner_principal_id=context.principal_id)
    repository = FakeRepository()
    repository.recent_assertions = RelationshipAssertionPage(
        (selected,), NOW, selected.assertion_id
    )
    cursor_service = RelationshipDiscoveryService(
        FakeExtractor(
            ModelTextGenerationResponse(
                text=json.dumps({"assertion_ids": [str(selected.assertion_id)]}),
                completion=ModelCompletion.COMPLETED,
            )
        ),
        repository,
    )
    page = await cursor_service.find_relevant(
        context, "objective", before_discovered_at=NOW, before_assertion_id=selected.assertion_id
    )
    assert page.assertions == (selected,)
    assert page.next_before_assertion_id == selected.assertion_id


def _extraction_response(source_text: str) -> ModelTextGenerationResponse:
    return ModelTextGenerationResponse(
        text=payload({
            "subject": "student",
            "predicate": "stated",
            "object": "a study goal",
            "evidence": source_text,
            "model_confidence": 0.8,
        }),
        completion=ModelCompletion.COMPLETED,
    )


@pytest.mark.asyncio
async def test_cross_source_discovery_rejects_oversized_and_nonadvancing_pages():
    context = SecurityContext(uuid4(), uuid4())
    source = make_source()
    source_text = "I want to understand this study goal."
    oversized = FakeRepository()
    oversized.comparison_pool = RelationshipAssertionPage(
        tuple(
            make_assertion(tenant_id=context.tenant_id, owner_principal_id=context.principal_id)
            for _ in range(21)
        )
    )
    service = RelationshipDiscoveryService(
        FakeExtractor(_extraction_response(source_text)), oversized
    )
    with pytest.raises(RelationshipExtractionError, match="exceeded its limit"):
        await service.discover(context, source, source_text)

    prior = make_assertion(tenant_id=context.tenant_id, owner_principal_id=context.principal_id)
    same_page = RelationshipAssertionPage((prior,), NOW, prior.assertion_id)
    repeated = FakeRepository()
    repeated.comparison_pages = [same_page, same_page]
    repeated_service = RelationshipDiscoveryService(
        FakeExtractor((
            _extraction_response(source_text),
            ModelTextGenerationResponse(text='{"links":[]}', completion=ModelCompletion.COMPLETED),
            ModelTextGenerationResponse(text='{"links":[]}', completion=ModelCompletion.COMPLETED),
        )),
        repeated,
    )
    with pytest.raises(RelationshipExtractionError, match="repeated without progress"):
        await repeated_service.discover(context, source, source_text)


@pytest.mark.asyncio
async def test_cross_source_discovery_rejects_malformed_empty_cursor_page():
    context = SecurityContext(uuid4(), uuid4())
    source_text = "I want to understand this study goal."
    malformed_page = object.__new__(RelationshipAssertionPage)
    object.__setattr__(malformed_page, "assertions", ())
    object.__setattr__(malformed_page, "next_before_discovered_at", NOW)
    object.__setattr__(malformed_page, "next_before_assertion_id", uuid4())
    repository = FakeRepository()
    repository.comparison_pages = [malformed_page]  # type: ignore[list-item]
    service = RelationshipDiscoveryService(
        FakeExtractor(_extraction_response(source_text)), repository
    )
    with pytest.raises(RelationshipExtractionError, match="advanced without page results"):
        await service.discover(context, make_source(), source_text)
