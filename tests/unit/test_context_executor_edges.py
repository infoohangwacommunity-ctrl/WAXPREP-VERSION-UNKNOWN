"""Coverage for executor registration and request-scoped reporting branches."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import BaseModel, ConfigDict

from waxprep.context.intelligence import (
    CapabilityDescriptor,
    Evidence,
    EvidenceKind,
    InvestigationController,
    InvestigationRequest,
    InvestigationStatus,
    PlanCall,
    PlannerPlan,
    StaticPlanner,
    ToolResult,
)
from waxprep.security import SecurityContext


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    value: str


class Read:
    argument_model = Args

    def __init__(self):
        self.descriptor = CapabilityDescriptor(
            name="read",
            purpose="read",
            input_schema=Args.model_json_schema(),
            max_result_bytes=10_000,
            read_only=True,
        )
        self.calls = []

    def validate_context(self, arguments, request, evidence):
        return None

    async def execute(self, context, arguments):
        self.calls.append(arguments)
        return ToolResult(evidence=())


@pytest.mark.asyncio
async def test_search_metadata_list_reports_capability_once_across_multiple_calls():
    capability = Read()
    planner = StaticPlanner([
        PlannerPlan(
            calls=(
                PlanCall(capability="read", arguments={"value": "first"}, purpose="first"),
                PlanCall(capability="read", arguments={"value": "second"}, purpose="second"),
            ),
            sufficient=False,
        ),
        PlannerPlan(calls=(), sufficient=True),
    ])
    result = await InvestigationController(planner, [capability]).investigate(
        InvestigationRequest(task="Inspect"), SecurityContext(uuid4(), uuid4())
    )
    assert result.operations_executed == 2
    assert result.packet.searched_capabilities == ("read",)
    assert len(capability.calls) == 2


@pytest.mark.asyncio
async def test_repeated_unavailable_capability_is_recorded_once_but_failures_are_counted():
    planner = StaticPlanner([
        PlannerPlan(
            calls=(
                PlanCall(capability="missing", arguments={"x": 1}, purpose="first"),
                PlanCall(capability="missing", arguments={"x": 2}, purpose="second"),
            ),
            sufficient=False,
        ),
        PlannerPlan(calls=(), sufficient=True),
    ])
    result = await InvestigationController(planner, []).investigate(
        InvestigationRequest(task="Inspect"), SecurityContext(uuid4(), uuid4())
    )
    assert result.packet.unavailable_capabilities == ("missing",)
    assert result.failures == ("capability_unavailable", "capability_unavailable")


def test_executor_requires_pydantic_arguments_and_controller_exposes_descriptors():
    class Invalid:
        descriptor = CapabilityDescriptor(
            name="bad", purpose="bad", input_schema={}, max_result_bytes=10, read_only=True
        )
        argument_model = object

        def validate_context(self, arguments, request, evidence):
            return None

        async def execute(self, context, arguments):
            return ToolResult(evidence=())

    with pytest.raises(TypeError, match="Pydantic model"):
        InvestigationController(
            StaticPlanner([PlannerPlan(calls=(), sufficient=True)]), [Invalid()]
        )

    reader = Read()
    controller = InvestigationController(
        StaticPlanner([PlannerPlan(calls=(), sufficient=True)]), [reader]
    )
    assert controller.capabilities == (reader.descriptor,)


def test_static_planner_rejects_empty_plan_sequence():
    with pytest.raises(ValueError, match="must not be empty"):
        StaticPlanner([])


@pytest.mark.asyncio
async def test_oversized_evidence_and_unresolved_lines_are_omitted_as_complete_items():
    item = Evidence(
        evidence_id="large",
        source_system="s",
        source_id="r",
        kind=EvidenceKind.ORIGINAL,
        content="x" * 500,
        retrieved_at=datetime.now(UTC).isoformat(),
    )

    class Cap(Read):
        async def execute(self, context, arguments):
            return ToolResult(evidence=(item,))

    plan = StaticPlanner([
        PlannerPlan(
            calls=(PlanCall(capability="read", arguments={"value": "x"}, purpose="read"),),
            sufficient=False,
        ),
        PlannerPlan(
            calls=(),
            sufficient=True,
            selected_evidence_ids=(item.evidence_id,),
            unresolved_questions=("u" * 200,),
        ),
    ])
    result = await InvestigationController(
        plan,
        [Cap()],
        max_context_characters=128,
    ).investigate(InvestigationRequest(task="x"), SecurityContext(uuid4(), uuid4()))
    assert result.packet.omitted_evidence_ids == (item.evidence_id,)
    assert item.evidence_id not in result.packet.rendered
    assert "Unresolved:" not in result.packet.rendered


@pytest.mark.asyncio
async def test_round_with_only_repeated_calls_stops_partial_and_tool_notes_are_preserved():
    note_item = Evidence(
        evidence_id="note-evidence",
        source_system="s",
        source_id="r",
        kind=EvidenceKind.METADATA,
        content="x",
        retrieved_at=datetime.now(UTC).isoformat(),
    )

    class Noted(Read):
        async def execute(self, context, arguments):
            return ToolResult(evidence=(note_item,), notes=("source is incomplete",))

    same_call = PlanCall(capability="read", arguments={"value": "v"}, purpose="read")
    planner = StaticPlanner([
        PlannerPlan(calls=(same_call,), sufficient=False),
        PlannerPlan(calls=(same_call,), sufficient=False),
    ])
    result = await InvestigationController(planner, [Noted()]).investigate(
        InvestigationRequest(task="Inspect"), SecurityContext(uuid4(), uuid4())
    )
    assert result.status is InvestigationStatus.PARTIAL
    assert result.failures == ("duplicate_operation",)
    assert result.packet.unresolved_questions == ("source is incomplete",)
