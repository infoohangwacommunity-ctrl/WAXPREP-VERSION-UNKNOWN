"""Authorized history source values remain honest and page-shaped at CI boundaries."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from waxprep.context.intelligence import (
    SOURCE_CONTENT_OMITTED_NOTE,
    Evidence,
    EvidenceKind,
    InvestigationController,
    InvestigationRequest,
    InvestigationStatus,
    PlanCall,
    PlannerPlan,
    PlanRejectedError,
    StaticPlanner,
)
from waxprep.context.source_capabilities import (
    ConversationRecordResolutionArguments,
    ConversationRecordResolutionCapability,
    RecentConversationArguments,
    RecentConversationCapability,
)
from waxprep.contracts.models.model_interaction import ModelCompletion, ModelInteractionResponse
from waxprep.conversation_history import (
    ConversationRecord,
    ConversationRecordPage,
    ConversationSpeaker,
)
from waxprep.security import SecurityContext
from waxprep.teacher import TeacherEngine

NOW = datetime(2026, 12, 8, tzinfo=UTC)


def record(conversation, order, content):
    return ConversationRecord(
        uuid4(), conversation, order, ConversationSpeaker.PARTICIPANT, content, NOW
    )


class History:
    def __init__(self, scope, pages, records):
        self.scope, self.pages, self.records = scope, pages, records
        self.calls = []

    async def get_recent_records(self, context, conversation_id, *, page_size, before_order):
        self.calls.append((context, conversation_id, before_order))
        return (
            self.pages.get(before_order, ConversationRecordPage((), None))
            if context == self.scope
            else ConversationRecordPage((), None)
        )

    async def get_record_by_id(self, context, record_id):
        self.calls.append((context, record_id))
        return self.records.get(record_id) if context == self.scope else None


class Model:
    def __init__(self):
        self.request = None

    async def generate(self, request):
        self.request = request
        return ModelInteractionResponse(text="answer", completion=ModelCompletion.COMPLETED)


@pytest.mark.asyncio
@pytest.mark.parametrize("length,omitted", [(0, False), (20_000, False), (20_001, True)])
async def test_exact_boundary_and_authorized_resolution(length, omitted):
    scope, other = SecurityContext(uuid4(), uuid4()), SecurityContext(uuid4(), uuid4())
    cid = uuid4()
    source = record(cid, 5, "x" * length)
    history = History(scope, {}, {source.record_id: source})
    capability = ConversationRecordResolutionCapability(history)
    args = ConversationRecordResolutionArguments(record_id=source.record_id)
    hit = Evidence(
        evidence_id="hit",
        source_system="conversation_history",
        source_id=str(source.record_id),
        kind=EvidenceKind.SEARCH_RESULT,
        content="hit",
        retrieved_at=NOW.isoformat(),
    )
    capability.validate_context(args, InvestigationRequest(task="resolve"), (hit,))
    with pytest.raises(PlanRejectedError):
        capability.validate_context(args, InvestigationRequest(task="resolve"), ())
    result = await capability.execute(scope, args)
    item = result.evidence[0]
    assert item.content_omitted is omitted
    assert item.kind is (EvidenceKind.METADATA if omitted or length == 0 else EvidenceKind.ORIGINAL)
    assert item.source_id == str(source.record_id)
    assert item.source_locator == f"conversation:{cid}:order:5"
    assert item.recorded_at == NOW.isoformat()
    assert item.metadata == {
        "conversation_id": str(cid),
        "order_number": "5",
        "speaker": "participant",
        "completion": "unknown",
    }
    if length == 0:
        assert item.content == "Original conversation record is empty."
    else:
        assert (item.content != source.content) is omitted
    assert (SOURCE_CONTENT_OMITTED_NOTE in result.notes) is omitted
    assert (await capability.execute(other, args)).evidence == ()
    assert history.calls == [(scope, source.record_id), (other, source.record_id)]


@pytest.mark.asyncio
async def test_mixed_page_cursor_and_followup_scope():
    scope = SecurityContext(uuid4(), uuid4())
    cid = uuid4()
    small, large, older = (
        record(cid, 3, "ok"),
        record(cid, 4, "x" * 20_001),
        record(cid, 2, "older"),
    )
    history = History(
        scope,
        {
            None: ConversationRecordPage((small, large), 3),
            3: ConversationRecordPage((older,), None),
        },
        {},
    )
    capability = RecentConversationCapability(history)
    first_args = RecentConversationArguments(conversation_id=cid)
    capability.validate_context(
        first_args, InvestigationRequest(task="t", conversation_id=str(cid)), ()
    )
    first = await capability.execute(scope, first_args)
    assert len(first.evidence) == 3
    assert first.evidence[0].content == "ok"
    assert first.evidence[1].content_omitted
    assert first.continuation_evidence_ids == (first.evidence[2].evidence_id,)
    assert SOURCE_CONTENT_OMITTED_NOTE in first.notes
    next_args = RecentConversationArguments(conversation_id=cid, before_order=3)
    capability.validate_context(
        next_args, InvestigationRequest(task="t", conversation_id=str(cid)), first.evidence
    )
    with pytest.raises(PlanRejectedError):
        capability.validate_context(
            RecentConversationArguments(conversation_id=cid, before_order=2),
            InvestigationRequest(task="t", conversation_id=str(cid)),
            first.evidence,
        )
    second = await capability.execute(scope, next_args)
    assert second.evidence[0].content == "older"
    assert not second.continuation_evidence_ids
    assert history.calls == [(scope, cid, None), (scope, cid, 3)]


@pytest.mark.asyncio
async def test_page_budget_counts_json_escapes_and_keeps_all_records_and_cursor():
    scope, cid = SecurityContext(uuid4(), uuid4()), uuid4()
    records = tuple(record(cid, i + 1, "\n" * 20_000) for i in range(20))
    history = History(scope, {None: ConversationRecordPage(records, 1)}, {})
    result = await RecentConversationCapability(history).execute(
        scope, RecentConversationArguments(conversation_id=cid, page_size=20)
    )
    assert len(result.model_dump_json().encode("utf-8")) <= 110_000
    assert len(result.evidence) == 21
    assert any(e.content_omitted for e in result.evidence[:-1])
    assert all(
        e.content
        in (r.content, "Original conversation-record content omitted due to context source limits.")
        for e, r in zip(result.evidence, records)
    )
    assert result.continuation_evidence_ids == (result.evidence[-1].evidence_id,)


@pytest.mark.asyncio
@pytest.mark.parametrize("selected", [True, False])
async def test_real_controller_handoff_to_teacher_marks_omission_even_when_unselected(selected):
    scope, cid = SecurityContext(uuid4(), uuid4()), uuid4()
    small, large = record(cid, 1, "small"), record(cid, 2, "x" * 20_001)
    history = History(scope, {None: ConversationRecordPage((small, large), None)}, {})
    ids = (f"conversation-record:{small.record_id}",)
    if selected:
        ids += (f"conversation-record:{large.record_id}",)
    planner = StaticPlanner([
        PlannerPlan(
            calls=(
                PlanCall(
                    capability="conversation.read_recent",
                    arguments={"conversation_id": str(cid)},
                    purpose="read",
                ),
            ),
            sufficient=False,
        ),
        PlannerPlan(calls=(), sufficient=True, selected_evidence_ids=ids),
    ])
    result = await InvestigationController(
        planner, [RecentConversationCapability(history)]
    ).investigate(InvestigationRequest(task="explain", conversation_id=str(cid)), scope)
    assert result.status is InvestigationStatus.PARTIAL
    assert SOURCE_CONTENT_OMITTED_NOTE in result.packet.unresolved_questions
    big_id = f"conversation-record:{large.record_id}"
    assert (big_id in result.packet.omitted_evidence_ids) is selected
    assert (any(e.content_omitted for e in result.packet.evidence)) is selected
    model = Model()
    teaching = await TeacherEngine(model).teach("explain", result)
    sent = json.loads(model.request.ci_context)
    assert teaching.context_incomplete
    assert sent["investigation_status"] == "partial"
    assert SOURCE_CONTENT_OMITTED_NOTE in sent["unresolved_questions"]
    if selected:
        omitted = next(item for item in sent["evidence"] if item["evidence_id"] == big_id)
        assert omitted["content_omitted"] is True
        assert omitted["kind"] == "metadata"
        assert big_id in sent["omitted_evidence_ids"]


@pytest.mark.asyncio
async def test_selected_placeholder_cannot_fit_render_reports_omission():
    scope, cid = SecurityContext(uuid4(), uuid4()), uuid4()
    large = record(cid, 1, "x" * 20_001)
    history = History(scope, {None: ConversationRecordPage((large,), None)}, {})
    item_id = f"conversation-record:{large.record_id}"
    planner = StaticPlanner([
        PlannerPlan(
            calls=(
                PlanCall(
                    capability="conversation.read_recent",
                    arguments={"conversation_id": str(cid)},
                    purpose="read",
                ),
            ),
            sufficient=False,
        ),
        PlannerPlan(calls=(), sufficient=True, selected_evidence_ids=(item_id,)),
    ])
    outcome = await InvestigationController(
        planner, [RecentConversationCapability(history)], max_context_characters=40
    ).investigate(InvestigationRequest(task="explain", conversation_id=str(cid)), scope)
    assert outcome.packet.evidence == ()
    assert outcome.packet.omitted_evidence_ids == (item_id,)
    assert outcome.status is InvestigationStatus.PARTIAL


@pytest.mark.asyncio
async def test_continued_omission_note_stays_partial_and_signal_survives():
    scope, cid = SecurityContext(uuid4(), uuid4()), uuid4()
    large = record(cid, 2, "x" * 20_001)
    history = History(
        scope, {None: ConversationRecordPage((large,), 2), 2: ConversationRecordPage((), None)}, {}
    )
    first_planner = StaticPlanner([
        PlannerPlan(
            calls=(
                PlanCall(
                    capability="conversation.read_recent",
                    arguments={"conversation_id": str(cid)},
                    purpose="read",
                ),
            ),
            sufficient=False,
        ),
        PlannerPlan(calls=(), sufficient=True),
    ])
    first = await InvestigationController(
        first_planner, [RecentConversationCapability(history)]
    ).investigate(InvestigationRequest(task="t", conversation_id=str(cid)), scope)
    assert first.continuation is not None
    second_planner = StaticPlanner([
        PlannerPlan(
            calls=(
                PlanCall(
                    capability="conversation.read_recent",
                    arguments={"conversation_id": str(cid), "before_order": 2},
                    purpose="continue",
                ),
            ),
            sufficient=False,
        ),
        PlannerPlan(calls=(), sufficient=True),
    ])
    second = await InvestigationController(
        second_planner, [RecentConversationCapability(history)]
    ).investigate(
        InvestigationRequest(task="t", conversation_id=str(cid)),
        scope,
        continuation=first.continuation,
    )
    assert second.status is InvestigationStatus.PARTIAL
    assert not second.continuation_evidence_ids
    assert SOURCE_CONTENT_OMITTED_NOTE in second.packet.unresolved_questions


@pytest.mark.asyncio
async def test_many_worst_case_placeholders_fit_source_result_budget():
    scope, cid = SecurityContext(uuid4(), uuid4()), uuid4()
    records = tuple(record(cid, index + 1, "x" * 20_001) for index in range(100))
    result = await RecentConversationCapability(
        History(scope, {None: ConversationRecordPage(records, 1)}, {})
    ).execute(scope, RecentConversationArguments(conversation_id=cid, page_size=100))
    assert len(result.evidence) == 101
    assert all(item.content_omitted for item in result.evidence[:-1])
    assert len(result.model_dump_json().encode("utf-8")) <= 110_000
    assert result.continuation_evidence_ids == (result.evidence[-1].evidence_id,)


@pytest.mark.asyncio
async def test_real_model_planner_can_advance_after_large_page():
    from waxprep.context.intelligence import ModelInvestigationPlanner
    from waxprep.contracts.models.text_generation import ModelTextGenerationResponse

    scope, cid = SecurityContext(uuid4(), uuid4()), uuid4()
    records = tuple(record(cid, index + 1, "\n" * 20_000) for index in range(20))
    history = History(scope, {None: ConversationRecordPage(records, 1)}, {})

    class Generator:
        def __init__(self):
            self.requests = []

        async def generate_text(self, request):
            self.requests.append(request)
            calls = (
                [
                    {
                        "capability": "conversation.read_recent",
                        "arguments": {"conversation_id": str(cid), "page_size": 20},
                        "purpose": "read",
                    }
                ]
                if len(self.requests) == 1
                else []
            )
            return ModelTextGenerationResponse(
                text=json.dumps({
                    "calls": calls,
                    "sufficient": not calls,
                    "selected_evidence_ids": [],
                    "unresolved_questions": [],
                }),
                completion=ModelCompletion.COMPLETED,
            )

    generator = Generator()
    outcome = await InvestigationController(
        ModelInvestigationPlanner(generator), [RecentConversationCapability(history)]
    ).investigate(InvestigationRequest(task="t", conversation_id=str(cid)), scope)
    assert len(generator.requests) == 2
    second = json.loads(generator.requests[1].input_text)
    assert len(second["evidence"]) == 21
    assert any(item["content_omitted"] for item in second["evidence"])
    assert outcome.status is InvestigationStatus.PARTIAL
    assert SOURCE_CONTENT_OMITTED_NOTE in outcome.packet.unresolved_questions


@pytest.mark.asyncio
@pytest.mark.parametrize("notebook_status", ["stale", "incomplete"])
async def test_omission_survives_degraded_notebook_and_serialized_continuation(notebook_status):
    from waxprep.context.intelligence import InvestigationContinuation
    from waxprep.notebook import NotebookOverview, NotebookReadStatus

    scope, cid = SecurityContext(uuid4(), uuid4()), uuid4()
    large = record(cid, 2, "x" * 20_001)
    history = History(
        scope, {None: ConversationRecordPage((large,), 2), 2: ConversationRecordPage((), None)}, {}
    )

    class Reader:
        async def read_overview(self, context):
            return NotebookOverview(
                notebook_id=uuid4(),
                version=1,
                status=NotebookReadStatus(notebook_status),
                content="overview",
                entry_ids=(),
                updated_at=NOW,
            )

    first = await InvestigationController(
        StaticPlanner([
            PlannerPlan(
                calls=(
                    PlanCall(
                        capability="conversation.read_recent",
                        arguments={"conversation_id": str(cid)},
                        purpose="read",
                    ),
                ),
                sufficient=False,
            ),
            PlannerPlan(calls=(), sufficient=True),
        ]),
        [RecentConversationCapability(history)],
        notebook_reader=Reader(),
    ).investigate(InvestigationRequest(task="t", conversation_id=str(cid)), scope)
    restored = InvestigationContinuation.model_validate_json(first.continuation.model_dump_json())
    assert restored.source_content_incomplete
    second = await InvestigationController(
        StaticPlanner([
            PlannerPlan(
                calls=(
                    PlanCall(
                        capability="conversation.read_recent",
                        arguments={"conversation_id": str(cid), "before_order": 2},
                        purpose="continue",
                    ),
                ),
                sufficient=False,
            ),
            PlannerPlan(calls=(), sufficient=True),
        ]),
        [RecentConversationCapability(history)],
        notebook_reader=Reader(),
    ).investigate(
        InvestigationRequest(task="t", conversation_id=str(cid)), scope, continuation=restored
    )
    assert second.status is InvestigationStatus.PARTIAL
    assert second.packet.source_content_incomplete
    assert SOURCE_CONTENT_OMITTED_NOTE in second.packet.unresolved_questions
    assert any(notebook_status in q for q in second.packet.unresolved_questions)
    with pytest.raises(PlanRejectedError, match="different trusted scope"):
        await InvestigationController(
            StaticPlanner([PlannerPlan(calls=(), sufficient=True)]), []
        ).investigate(
            InvestigationRequest(task="t", conversation_id=str(cid)),
            SecurityContext(uuid4(), uuid4()),
            continuation=restored,
        )


@pytest.mark.asyncio
async def test_cumulative_pages_that_exceed_planner_bound_return_resumable_limit():
    from waxprep.context.intelligence import ModelInvestigationPlanner
    from waxprep.contracts.models.text_generation import ModelTextGenerationResponse

    scope, cid = SecurityContext(uuid4(), uuid4()), uuid4()
    pages = {
        None: ConversationRecordPage(tuple(record(cid, i, "a" * 19_900) for i in range(7, 13)), 7),
        7: ConversationRecordPage(tuple(record(cid, i, "b" * 9_900) for i in range(1, 7)), 1),
    }
    history = History(scope, pages, {})

    class Generator:
        def __init__(self):
            self.calls = 0

        async def generate_text(self, request):
            self.calls += 1
            args = {"conversation_id": str(cid), "page_size": 6}
            if self.calls == 2:
                args["before_order"] = 7
            return ModelTextGenerationResponse(
                text=json.dumps({
                    "calls": [
                        {
                            "capability": "conversation.read_recent",
                            "arguments": args,
                            "purpose": "read",
                        }
                    ],
                    "sufficient": False,
                    "selected_evidence_ids": [],
                    "unresolved_questions": [],
                }),
                completion=ModelCompletion.COMPLETED,
            )

    generator = Generator()
    outcome = await InvestigationController(
        ModelInvestigationPlanner(generator), [RecentConversationCapability(history)]
    ).investigate(InvestigationRequest(task="read", conversation_id=str(cid)), scope)
    assert generator.calls == 2
    assert outcome.status is InvestigationStatus.LIMIT_REACHED
    assert outcome.failures == ("planner_input_limit",)
    assert outcome.packet.source_content_incomplete
    assert outcome.continuation is not None
    assert outcome.continuation_evidence_ids
    assert "a" * 100 not in str(outcome.failures)


@pytest.mark.asyncio
async def test_omission_note_fits_even_when_planner_fills_questions_contract():
    scope, cid = SecurityContext(uuid4(), uuid4()), uuid4()
    large = record(cid, 1, "x" * 20_001)
    history = History(scope, {None: ConversationRecordPage((large,), None)}, {})
    planner = StaticPlanner([
        PlannerPlan(
            calls=(
                PlanCall(
                    capability="conversation.read_recent",
                    arguments={"conversation_id": str(cid)},
                    purpose="read",
                ),
            ),
            sufficient=False,
            unresolved_questions=tuple(f"q{i}" for i in range(32)),
        ),
        PlannerPlan(calls=(), sufficient=True),
    ])
    result = await InvestigationController(
        planner, [RecentConversationCapability(history)]
    ).investigate(InvestigationRequest(task="read", conversation_id=str(cid)), scope)
    assert len(result.packet.unresolved_questions) == 32
    assert SOURCE_CONTENT_OMITTED_NOTE in result.packet.unresolved_questions
    assert (
        "Additional unresolved questions omitted due to limits."
        in result.packet.unresolved_questions
    )
    assert result.continuation is not None


@pytest.mark.asyncio
async def test_question_cap_without_omitted_source_content():
    scope, cid = SecurityContext(uuid4(), uuid4()), uuid4()
    history = History(scope, {None: ConversationRecordPage((record(cid, 1, "small"),), 1)}, {})
    planner = StaticPlanner([
        PlannerPlan(
            calls=(
                PlanCall(
                    capability="conversation.read_recent",
                    arguments={"conversation_id": str(cid)},
                    purpose="read",
                ),
            ),
            sufficient=False,
            unresolved_questions=tuple(f"q{i}" for i in range(32)),
        ),
        PlannerPlan(calls=(), sufficient=True),
    ])
    result = await InvestigationController(
        planner, [RecentConversationCapability(history)]
    ).investigate(InvestigationRequest(task="read", conversation_id=str(cid)), scope)
    assert not result.packet.source_content_incomplete
    assert SOURCE_CONTENT_OMITTED_NOTE not in result.packet.unresolved_questions
    assert (
        "Additional unresolved questions omitted due to limits."
        in result.packet.unresolved_questions
    )


@pytest.mark.asyncio
async def test_second_page_is_seen_after_overflow():
    from waxprep.context.intelligence import ModelInvestigationPlanner
    from waxprep.contracts.models.text_generation import ModelTextGenerationResponse

    scope, cid = SecurityContext(uuid4(), uuid4()), uuid4()
    newer = tuple(record(cid, i, "a" * 11000) for i in range(9, 17))
    older = tuple(record(cid, i, "b" * 11000) for i in range(1, 9))
    history = History(
        scope, {None: ConversationRecordPage(newer, 9), 9: ConversationRecordPage(older, 1)}, {}
    )

    class Generator:
        def __init__(self):
            self.requests = []

        async def generate_text(self, request):
            self.requests.append(json.loads(request.input_text))
            n = len(self.requests)
            args = {"conversation_id": str(cid), "page_size": 8}
            if n == 2:
                args["before_order"] = 9
            return ModelTextGenerationResponse(
                text=json.dumps({
                    "calls": (
                        [
                            {
                                "capability": "conversation.read_recent",
                                "arguments": args,
                                "purpose": "read",
                            }
                        ]
                        if n <= 2
                        else []
                    ),
                    "sufficient": n > 2,
                    "selected_evidence_ids": [],
                    "unresolved_questions": [],
                }),
                completion=ModelCompletion.COMPLETED,
            )

    generator = Generator()
    controller = InvestigationController(
        ModelInvestigationPlanner(generator), [RecentConversationCapability(history)]
    )
    request = InvestigationRequest(task="read", conversation_id=str(cid))
    first = await controller.investigate(request, scope)
    assert first.status is InvestigationStatus.LIMIT_REACHED
    assert first.continuation is not None
    assert first.failures == ("planner_input_limit",)
    assert first.packet.source_content_incomplete
    resumed = await controller.investigate(request, scope, continuation=first.continuation)
    assert not any(
        e["source_id"] == str(older[0].record_id) for e in generator.requests[-1]["evidence"]
    )
    assert resumed.packet.source_content_incomplete
    assert resumed.status is InvestigationStatus.PARTIAL
