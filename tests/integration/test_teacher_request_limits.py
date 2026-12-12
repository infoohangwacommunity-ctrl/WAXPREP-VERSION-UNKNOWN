"""Size limits on the real coordinator, investigation and mocked gateway path."""

import json
from uuid import uuid4

import httpx
import pytest
from pydantic import BaseModel, ConfigDict, SecretStr

from waxprep.adapters.gateway_model import GatewayModelAdapter
from waxprep.context.intelligence import (
    CapabilityDescriptor,
    ContextPacket,
    Evidence,
    EvidenceKind,
    InvestigationController,
    InvestigationOutcome,
    InvestigationStatus,
    PlanCall,
    PlannerPlan,
    StaticPlanner,
    ToolResult,
)
from waxprep.security import SecurityContext
from waxprep.teacher import (
    TeacherEngine,
    TeacherRequestLimitCode,
    TeacherRequestLimitError,
    TutoringTurnCoordinator,
)
from waxprep.teacher import engine as teacher_engine
from waxprep.teacher.engine import MAX_TEACHER_CONTEXT_BYTES, MAX_TEACHER_INPUT_CHARACTERS

pytestmark = pytest.mark.integration


class History:
    def __init__(self):
        self.items = []

    async def append_record(self, context, conversation_id, speaker, content, *, completion=None):
        self.items.append((speaker, content))


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Capability:
    argument_model = Arguments
    descriptor = CapabilityDescriptor(
        name="test.read", purpose="read", input_schema={}, max_result_bytes=200_000, read_only=True
    )

    def __init__(self, value):
        self.value = value
        self.calls = 0

    def validate_context(self, arguments, request, evidence):
        pass

    async def execute(self, context, arguments):
        self.calls += 1
        return ToolResult(
            evidence=(
                Evidence(
                    evidence_id="e",
                    source_system="test",
                    source_id="s",
                    kind=EvidenceKind.ORIGINAL,
                    content="x",
                    retrieved_at="now",
                    metadata={"note": self.value},
                ),
            )
        )


def controller(capability):
    return InvestigationController(
        StaticPlanner([
            PlannerPlan(
                calls=(PlanCall(capability="test.read", arguments={}, purpose="read"),),
                sufficient=False,
            ),
            PlannerPlan(calls=(), sufficient=True, selected_evidence_ids=("e",)),
        ]),
        [capability],
    )


def gateway(sent):
    def handler(request):
        sent.append(request.content)
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}
        )

    return GatewayModelAdapter(
        base_url="https://gateway.example.test",
        model="test-route",
        api_key=SecretStr("test-secret"),
        transport=httpx.MockTransport(handler),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "value,should_fail", [("😀" * 10000, False), ("😀" * 1000, False), ('\\"' * 1000, False)]
)
async def test_reachable_capability_metadata_through_gateway(value, should_fail):
    cap = Capability(value)
    result_bytes = len((await cap.execute(None, None)).model_dump_json().encode())
    assert result_bytes < 200_000  # passes the real CI executor ceiling
    cap.calls = 0
    sent, history = [], History()
    adapter = gateway(sent)
    await adapter.start()
    try:
        coordinator = TutoringTurnCoordinator(controller(cap), TeacherEngine(adapter), history)
        if should_fail:
            with pytest.raises(TeacherRequestLimitError) as error:
                await coordinator.respond(
                    "explain", SecurityContext(uuid4(), uuid4()), conversation_id=uuid4()
                )
            assert value not in str(error.value)
            assert not sent and len(history.items) == 1
        else:
            result = await coordinator.respond(
                "explain", SecurityContext(uuid4(), uuid4()), conversation_id=uuid4()
            )
            assert result.investigation_status is InvestigationStatus.COMPLETED
            body = json.loads(sent[0])
            wrapped = json.loads(body["messages"][1]["content"])
            evidence = json.loads(wrapped["ci_context"])["evidence"]
            assert evidence[0]["metadata"]["note"] == value
            assert len(sent[0]) > len(wrapped["ci_context"].encode())
            assert len(history.items) == 2
        assert cap.calls == 1
    finally:
        await adapter.stop()


@pytest.mark.asyncio
async def test_student_rejection_precedes_all_side_effects():
    cap = Capability("ok")
    sent, history = [], History()
    adapter = gateway(sent)
    coordinator = TutoringTurnCoordinator(controller(cap), TeacherEngine(adapter), history)
    expected_codes = (
        TeacherRequestLimitCode.STUDENT_MESSAGE_TOO_LONG,
        TeacherRequestLimitCode.INVALID_STUDENT_UTF8,
        TeacherRequestLimitCode.INVALID_STUDENT_MESSAGE,
    )
    for bad, expected_code in zip(
        ("x" * (MAX_TEACHER_INPUT_CHARACTERS + 1), "private\ud800", None),
        expected_codes,
        strict=True,
    ):
        with pytest.raises(TeacherRequestLimitError) as error:
            await coordinator.respond(
                bad, SecurityContext(uuid4(), uuid4()), conversation_id=uuid4()
            )
        assert error.value.code is expected_code
        assert bad is None or bad not in str(error.value)
    with pytest.raises(TeacherRequestLimitError) as invalid:
        await coordinator.respond("", SecurityContext(uuid4(), uuid4()), conversation_id=uuid4())
    assert invalid.value.code is TeacherRequestLimitCode.INVALID_STUDENT_MESSAGE
    assert cap.calls == 0 and not history.items and not sent


def make_outcome(value):
    return InvestigationOutcome(
        status=InvestigationStatus.NO_RETRIEVAL,
        packet=ContextPacket(
            objective="x", evidence=(), unresolved_questions=(value,), rendered=""
        ),
        operations_executed=0,
        rounds=0,
        failures=(),
    )


class Capture:
    def __init__(self):
        self.requests = []

    async def generate(self, request):
        from waxprep.contracts.models.model_interaction import (
            ModelCompletion,
            ModelInteractionResponse,
        )

        self.requests.append(request)
        return ModelInteractionResponse(text="ok", completion=ModelCompletion.COMPLETED)


@pytest.mark.parametrize("metadata_fields,should_fail", [(5, False), (6, True)])
def test_preflight_field_count_limit_independent_of_character_limit(
    metadata_fields, should_fail, monkeypatch
):
    from waxprep.context.intelligence import Evidence, EvidenceKind

    class EmptyMetadata(dict):
        # Simulate repeated empty metadata strings to isolate the traversal
        # count from the independent projected-character ceiling.
        def items(self):
            return iter(("", "") for _ in range(metadata_fields))

    base = make_outcome("")
    evidence = Evidence(
        evidence_id="e",
        source_system="s",
        source_id="i",
        kind=EvidenceKind.ORIGINAL,
        content="x",
        retrieved_at="now",
    ).model_copy(update={"metadata": EmptyMetadata()})
    investigation = base.model_copy(
        update={"packet": base.packet.model_copy(update={"evidence": (evidence,)})}
    )
    monkeypatch.setattr(teacher_engine, "MAX_TEACHER_CONTEXT_BYTES", 20)
    if should_fail:
        with pytest.raises(TeacherRequestLimitError) as error:
            teacher_engine._preflight_context(investigation)
        assert error.value.code is TeacherRequestLimitCode.CONTEXT_PREPARATION_LIMIT
    else:
        teacher_engine._preflight_context(investigation)


def test_preflight_optional_evidence_fields_are_empty_when_absent(monkeypatch):
    """Absent provenance strings contribute no placeholder characters to the bound."""
    base = make_outcome("")
    item = Evidence(
        evidence_id="e",
        source_system="test",
        source_id="source",
        kind=EvidenceKind.ORIGINAL,
        content="x",
        retrieved_at="now",
        source_locator=None,
        recorded_at=None,
    )
    investigation = base.model_copy(
        update={"packet": base.packet.model_copy(update={"evidence": (item,)})}
    )

    # Projected strings total 24 characters here. The threshold isolates the
    # optional fallbacks: substituting a non-empty placeholder must be rejected.
    monkeypatch.setattr(teacher_engine, "MAX_TEACHER_CONTEXT_BYTES", 24)
    teacher_engine._preflight_context(investigation)


def test_preflight_cumulative_projected_characters_and_exact_threshold(monkeypatch):
    """Each projected field contributes to the work budget; exact ceiling is allowed."""
    base = make_outcome("")
    # The objective and unresolved question are both projected. Their combined
    # size is tested, rather than a single oversize field, to protect cumulative
    # accounting from regression.
    packet = base.packet.model_copy(
        update={"objective": "a" * 6, "unresolved_questions": ("b" * 5,)}
    )
    investigation = base.model_copy(update={"packet": packet})
    monkeypatch.setattr(teacher_engine, "MAX_TEACHER_CONTEXT_BYTES", 11)
    teacher_engine._preflight_context(investigation)
    monkeypatch.setattr(teacher_engine, "MAX_TEACHER_CONTEXT_BYTES", 10)
    with pytest.raises(TeacherRequestLimitError) as error:
        teacher_engine._preflight_context(investigation)
    assert error.value.code is TeacherRequestLimitCode.CONTEXT_PREPARATION_LIMIT


@pytest.mark.asyncio
async def test_exact_serialized_limit_on_non_evidence_and_overflow():
    model = Capture()
    engine = TeacherEngine(model)
    await engine.teach("x", make_outcome(""))
    base = len(model.requests[-1].ci_context.encode())
    await engine.teach("x", make_outcome("a" * (MAX_TEACHER_CONTEXT_BYTES - base)))
    assert len(model.requests[-1].ci_context.encode()) == MAX_TEACHER_CONTEXT_BYTES
    before = len(model.requests)
    with pytest.raises(TeacherRequestLimitError) as error:
        await engine.teach("x", make_outcome("a" * (MAX_TEACHER_CONTEXT_BYTES - base + 1)))
    assert error.value.code is TeacherRequestLimitCode.SERIALIZED_CONTEXT_LIMIT
    assert len(model.requests) == before
    with pytest.raises(TeacherRequestLimitError) as error:
        await engine.teach("x", make_outcome("a" * (MAX_TEACHER_CONTEXT_BYTES + 1)))
    assert error.value.code is TeacherRequestLimitCode.CONTEXT_PREPARATION_LIMIT
    assert len(model.requests) == before


@pytest.mark.asyncio
async def test_serialized_json_byte_limit_counts_utf8_not_unicode_codepoints(monkeypatch):
    """Escaping keeps the size guard a byte bound even for multibyte context text."""
    model = Capture()
    engine = TeacherEngine(model)
    outcome = make_outcome("😀")
    await engine.teach("x", outcome)
    context_json = model.requests[-1].ci_context
    decoded = json.loads(context_json)
    compact_ascii_json = json.dumps(decoded, ensure_ascii=True, separators=(",", ":"))
    assert context_json == compact_ascii_json
    assert context_json.isascii()
    escaped_wire_bytes = len(context_json.encode("utf-8"))

    # The byte bound applies to the exact compact JSON representation sent over
    # the wire, including JSON's ASCII escapes for non-ASCII context text.
    monkeypatch.setattr(teacher_engine, "MAX_TEACHER_CONTEXT_BYTES", escaped_wire_bytes - 1)
    with pytest.raises(TeacherRequestLimitError) as error:
        await engine.teach("x", outcome)
    assert error.value.code is TeacherRequestLimitCode.SERIALIZED_CONTEXT_LIMIT
    assert len(model.requests) == 1


@pytest.mark.asyncio
async def test_compact_serialization_exact_byte_threshold(monkeypatch):
    """The compact wire representation at the byte ceiling is accepted."""
    model = Capture()
    engine = TeacherEngine(model)
    outcome = make_outcome("question")
    await engine.teach("x", outcome)
    exact_bytes = len(model.requests[-1].ci_context.encode("utf-8"))

    monkeypatch.setattr(teacher_engine, "MAX_TEACHER_CONTEXT_BYTES", exact_bytes)
    await engine.teach("x", outcome)
    assert len(model.requests[-1].ci_context.encode("utf-8")) == exact_bytes


@pytest.mark.asyncio
async def test_valid_unicode_input_boundary():
    model = Capture()
    await TeacherEngine(model).teach("😀" * MAX_TEACHER_INPUT_CHARACTERS, make_outcome(""))
    assert len(model.requests) == 1


@pytest.mark.asyncio
async def test_invalid_projected_unicode_is_rejected_without_private_content():
    model = Capture()
    bad = "private\ud800"
    with pytest.raises(TeacherRequestLimitError) as error:
        await TeacherEngine(model).teach("x", make_outcome(bad))
    assert error.value.code is TeacherRequestLimitCode.INVALID_CONTEXT_UTF8
    assert bad not in str(error.value)
    assert model.requests == []


@pytest.mark.asyncio
async def test_omitted_cursor_does_not_consume_preflight_budget():
    cap = Capability("ok")
    sent = []
    adapter = gateway(sent)
    await adapter.start()
    try:
        original = await cap.execute(None, None)
        item = original.evidence[0].model_copy(
            update={
                "metadata": {"retrieval_cursor": "x" * (MAX_TEACHER_CONTEXT_BYTES + 1) + "\ud800"}
            }
        )
        outcome = InvestigationOutcome(
            status=InvestigationStatus.COMPLETED,
            packet=ContextPacket(objective="x", evidence=(item,), rendered=""),
            operations_executed=1,
            rounds=1,
            failures=(),
        )
        await TeacherEngine(adapter).teach("x", outcome)
        body = json.loads(sent[0])
        context = json.loads(json.loads(body["messages"][1]["content"])["ci_context"])
        assert context["evidence"][0]["metadata"] == {}
        assert item.metadata["retrieval_cursor"].startswith("x")
    finally:
        await adapter.stop()
