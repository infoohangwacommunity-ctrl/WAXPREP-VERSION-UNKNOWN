"""Regression for source cursor state reaching a Teacher model request."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from uuid import UUID

import pytest

from waxprep.context.intelligence import (
    Evidence,
    EvidenceKind,
    InvestigationController,
    InvestigationRequest,
    PlanCall,
    PlannerPlan,
)
from waxprep.context.source_capabilities import LexicalSearchCapability, SearchArguments
from waxprep.contracts.models.model_interaction import ModelCompletion, ModelInteractionResponse
from waxprep.retrieval import RetrievalHit, RetrievalMatchStrategy, RetrievalPage
from waxprep.retrieval.federation import RetrievalFederator
from waxprep.security import SecurityContext
from waxprep.teacher import TeacherEngine
from waxprep.teacher.engine import MAX_TEACHER_CONTEXT_BYTES


class Source:
    source_system = "synthetic_source"

    async def search(self, context, request):
        return RetrievalPage(
            (
                RetrievalHit(
                    self.source_system,
                    "synthetic-record",
                    "revision:7",
                    datetime(2026, 1, 2, tzinfo=UTC),
                    RetrievalMatchStrategy.LEXICAL,
                    1.0,
                ),
            ),
            "source-state-sentinel",
        )


class Planner:
    def __init__(self):
        self.calls = 0

    async def plan(self, request, capabilities, evidence):
        self.calls += 1
        if self.calls == 1:
            return PlannerPlan(
                calls=(
                    PlanCall(
                        capability="retrieval.search",
                        arguments={"query": "osmosis", "page_size": 1},
                        purpose="find material",
                    ),
                ),
                sufficient=False,
            )
        return PlannerPlan(
            calls=(),
            sufficient=True,
            selected_evidence_ids=tuple(item.evidence_id for item in evidence),
        )


class Model:
    async def generate(self, request):
        self.request = request
        return ModelInteractionResponse(text="ok", completion=ModelCompletion.COMPLETED)


@pytest.mark.asyncio
async def test_real_federated_cursor_does_not_enter_teacher_model_request():
    scope = SecurityContext(
        UUID("11111111-1111-1111-1111-111111111111"), UUID("22222222-2222-2222-2222-222222222222")
    )
    federator = RetrievalFederator((Source(),))
    capability = LexicalSearchCapability(federator)
    controller = InvestigationController(Planner(), (capability,))
    investigation = await controller.investigate(InvestigationRequest(task="osmosis"), scope)
    assert len(investigation.packet.evidence) == 2
    cursor_item = next(
        item for item in investigation.packet.evidence if "retrieval_cursor" in item.metadata
    )
    token = cursor_item.metadata["retrieval_cursor"]
    decoded = federator._decode_cursor(token)
    assert decoded.tenant_id == str(scope.tenant_id)
    assert (
        decoded.principal_id
        == hashlib.sha256(f"{scope.principal_id}:{scope.tenant_id}".encode("ascii")).hexdigest()
    )
    assert decoded.sources[0].cursor == "source-state-sentinel"
    # The original internal evidence remains intact, including grounding for continuation.
    capability.validate_context(
        SearchArguments(query="osmosis", page_size=1, cursor=token),
        InvestigationRequest(task="osmosis"),
        investigation.continuation.evidence,
    )
    model = Model()
    await TeacherEngine(model).teach("Explain", investigation)
    serialized = model.request.model_dump_json()
    assert token not in serialized
    context = json.loads(model.request.ci_context)
    projected = next(
        item for item in context["evidence"] if item["evidence_id"] == cursor_item.evidence_id
    )
    assert "retrieval_cursor" not in projected["metadata"]
    assert (
        projected["metadata"]["retrieval_query_fingerprint"]
        == cursor_item.metadata["retrieval_query_fingerprint"]
    )
    assert projected["retrieved_at"] == cursor_item.retrieved_at
    hit = next(item for item in context["evidence"] if item["source_system"] == "synthetic_source")
    assert hit["source_locator"] == "revision:7"
    assert hit["recorded_at"] == "2026-01-02T00:00:00+00:00"
    assert hit["metadata"]["retrieval_method"] == "lexical"
    assert investigation.continuation is not None
    assert (
        next(
            item
            for item in investigation.continuation.evidence
            if item.evidence_id == cursor_item.evidence_id
        ).metadata["retrieval_cursor"]
        == token
    )


@pytest.mark.asyncio
async def test_other_metadata_is_preserved_without_claiming_to_sanitize_it():
    from waxprep.context.intelligence import (
        ContextPacket,
        InvestigationOutcome,
        InvestigationStatus,
    )

    item = Evidence(
        evidence_id="pedagogy",
        source_system="notebook",
        source_id="1",
        source_locator="revision:1",
        kind=EvidenceKind.NOTEBOOK_ENTRY,
        content="content",
        recorded_at="2026-01-01",
        retrieved_at="2026-02-01",
        metadata={
            "valid_from": "2025",
            "learning_goal": "osmosis",
            "retrieval_cursor": "not-operational-but-reserved",
        },
    )
    outcome = InvestigationOutcome(
        status=InvestigationStatus.COMPLETED,
        packet=ContextPacket(objective="explain", evidence=(item,), rendered=""),
        operations_executed=0,
        rounds=0,
    )
    model = Model()
    await TeacherEngine(model).teach("Explain", outcome)
    projection = json.loads(model.request.ci_context)["evidence"][0]
    assert projection["metadata"] == {"valid_from": "2025", "learning_goal": "osmosis"}
    assert item.metadata["retrieval_cursor"] == "not-operational-but-reserved"


@pytest.mark.asyncio
async def test_context_character_limit_is_not_a_serialized_request_byte_limit():
    from waxprep.context.intelligence import (
        ContextPacket,
        InvestigationOutcome,
        InvestigationStatus,
    )

    item = Evidence(
        evidence_id="large-metadata",
        source_system="notebook",
        source_id="1",
        kind=EvidenceKind.NOTEBOOK_ENTRY,
        content="short",
        retrieved_at="2026-02-01",
        metadata={"teaching_detail": "😀" * 20_000},
    )
    outcome = InvestigationOutcome(
        status=InvestigationStatus.COMPLETED,
        packet=ContextPacket(objective="explain", evidence=(item,), rendered="short"),
        operations_executed=0,
        rounds=0,
    )
    model = Model()
    await TeacherEngine(model).teach("Explain", outcome)
    # Rendered text remains short even when the underlying evidence is much
    # larger; the Teacher serializes the structured evidence within its bound.
    assert len(model.request.ci_context.encode("utf-8")) <= MAX_TEACHER_CONTEXT_BYTES
    assert len(outcome.packet.rendered) < 24_000


@pytest.mark.asyncio
async def test_actual_gateway_http_body_size_is_not_bounded_by_rendered_characters():
    import httpx
    from pydantic import SecretStr

    from waxprep.adapters.gateway_model import GatewayModelAdapter
    from waxprep.context.intelligence import (
        ContextPacket,
        InvestigationOutcome,
        InvestigationStatus,
    )

    seen = []

    def handle(request):
        seen.append(request.content)
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}
        )

    item = Evidence(
        evidence_id="large-metadata",
        source_system="notebook",
        source_id="1",
        kind=EvidenceKind.NOTEBOOK_ENTRY,
        content="short",
        retrieved_at="2026-02-01",
        metadata={"teaching_detail": "😀" * 20_000},
    )
    outcome = InvestigationOutcome(
        status=InvestigationStatus.COMPLETED,
        packet=ContextPacket(objective="explain", evidence=(item,), rendered="short"),
        operations_executed=0,
        rounds=0,
    )
    gateway = GatewayModelAdapter(
        base_url="https://example.test",
        model="synthetic",
        api_key=SecretStr("synthetic"),
        transport=httpx.MockTransport(handle),
    )
    await gateway.start()
    try:
        await TeacherEngine(gateway).teach("Explain", outcome)
    finally:
        await gateway.stop()
    assert len(seen) == 1
    payload = json.loads(seen[0])
    ci_context = json.loads(payload["messages"][1]["content"])["ci_context"]
    assert len(ci_context.encode("utf-8")) <= MAX_TEACHER_CONTEXT_BYTES
    assert len(seen[0]) > len(ci_context.encode("utf-8"))
    assert len(outcome.packet.rendered) < 24_000
    context = json.loads(ci_context)
    assert context["evidence"][0]["metadata"]["teaching_detail"] == "😀" * 20_000
