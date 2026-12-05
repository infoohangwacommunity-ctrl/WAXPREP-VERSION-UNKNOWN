"""Unit tests for Stage 33B contracts, extraction boundary, and PG adapter."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from waxprep.contracts.models.model_interaction import ModelCompletion
from waxprep.contracts.models.text_generation import (
    ModelTextGenerationRequest,
    ModelTextGenerationResponse,
)
from waxprep.database.relationship_discovery import PostgresRelationshipDiscoveryRepository
from waxprep.relationship_discovery import (
    DEFAULT_RELATED_ASSERTIONS,
    MAX_ASSERTIONS_PER_SOURCE,
    MAX_RELATED_ASSERTIONS,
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
    def __init__(self, response: ModelTextGenerationResponse) -> None:
        self.response = response
        self.requests: list[ModelTextGenerationRequest] = []

    async def generate_text(
        self, request: ModelTextGenerationRequest
    ) -> ModelTextGenerationResponse:
        self.requests.append(request)
        return self.response


class FakeRepository:
    def __init__(self) -> None:
        self.saved: list[
            tuple[SecurityContext, RelationshipSource, tuple[RelationshipCandidate, ...]]
        ] = []
        self.lookups: list[tuple[SecurityContext, tuple[str, ...], int]] = []
        self.page = RelationshipAssertionPage(())

    async def save_candidates(self, context, source, candidates):
        self.saved.append((context, source, candidates))
        discovery_id = uuid4()
        assertions = tuple(
            make_assertion(
                candidate,
                source,
                discovery_id=discovery_id,
                tenant_id=context.tenant_id,
                owner_principal_id=context.principal_id,
            )
            for candidate in candidates
        )
        return RelationshipDiscoveryResult(discovery_id, source, NOW, assertions)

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
    generated_ids = iter((discovery_id, assertion_a, assertion_b, empty_discovery))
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
