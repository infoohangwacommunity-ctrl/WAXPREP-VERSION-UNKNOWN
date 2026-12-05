"""Reference-bearing CI operations require IDs grounded in current evidence."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from waxprep.context.intelligence import (
    InvestigationController,
    InvestigationRequest,
    InvestigationStatus,
    PlanCall,
    PlannerPlan,
    StaticPlanner,
)
from waxprep.context.source_capabilities import (
    CrossSourceLinksCapability,
    RelevantAssertionsCapability,
)
from waxprep.relationship_discovery import (
    CrossSourceRelationshipLinkPage,
    RelationshipAssertion,
    RelationshipAssertionPage,
    RelationshipCandidate,
    RelationshipSource,
)
from waxprep.security import SecurityContext

NOW = datetime(2026, 12, 5, tzinfo=UTC)


class Reader:
    def __init__(self, assertion):
        self.assertion = assertion
        self.link_calls = []
        self.relevance_calls = []

    async def find_relevant(self, context, objective, *, limit):
        self.relevance_calls.append((objective, limit))
        return RelationshipAssertionPage((self.assertion,))

    async def find_cross_source_links(self, context, assertion_ids, *, limit):
        self.link_calls.append(assertion_ids)
        return CrossSourceRelationshipLinkPage(())


def make_assertion(context):
    return RelationshipAssertion(
        assertion_id=uuid4(),
        discovery_id=uuid4(),
        tenant_id=context.tenant_id,
        owner_principal_id=context.principal_id,
        source=RelationshipSource("conversation_history", uuid4(), "record:1"),
        candidate=RelationshipCandidate(
            subject="student",
            predicate="finds confusing",
            object="cell biology",
            evidence="Cells are difficult to understand.",
            model_confidence=0.8,
        ),
        discovered_at=NOW,
    )


@pytest.mark.asyncio
async def test_link_read_is_allowed_only_after_assertion_id_is_observed_in_scope():
    context = SecurityContext(uuid4(), uuid4())
    assertion = make_assertion(context)
    reader = Reader(assertion)
    links = CrossSourceLinksCapability(reader)
    related = RelevantAssertionsCapability(reader)
    planner = StaticPlanner([
        PlannerPlan(
            calls=(
                PlanCall(
                    capability="relationship_discovery.find_relevant",
                    arguments={"objective": "Review confusion about cell biology"},
                    purpose="Find source-backed candidate information",
                ),
            ),
            sufficient=False,
        ),
        PlannerPlan(
            calls=(
                PlanCall(
                    capability="relationship_discovery.find_cross_source_links",
                    arguments={"assertion_ids": [str(assertion.assertion_id)]},
                    purpose="Check connected candidate evidence",
                ),
            ),
            sufficient=False,
        ),
        PlannerPlan(
            calls=(),
            sufficient=True,
            selected_evidence_ids=(f"relationship-assertion:{assertion.assertion_id}",),
        ),
    ])
    result = await InvestigationController(planner, [related, links]).investigate(
        InvestigationRequest(task="Review evidence"), context
    )
    assert reader.relevance_calls == [("Review confusion about cell biology", 10)]
    assert reader.link_calls == [(assertion.assertion_id,)]
    assert result.status is InvestigationStatus.COMPLETED
    assert result.operations_executed == 2


@pytest.mark.asyncio
async def test_forged_link_reference_is_rejected_before_database_read():
    context = SecurityContext(uuid4(), uuid4())
    reader = Reader(make_assertion(context))
    planner = StaticPlanner([
        PlannerPlan(
            calls=(
                PlanCall(
                    capability="relationship_discovery.find_cross_source_links",
                    arguments={"assertion_ids": [str(uuid4())]},
                    purpose="Attempt an ungrounded read",
                ),
            ),
            sufficient=False,
        ),
        PlannerPlan(calls=(), sufficient=True),
    ])
    result = await InvestigationController(
        planner, [CrossSourceLinksCapability(reader)]
    ).investigate(InvestigationRequest(task="Review evidence"), context)
    assert reader.link_calls == []
    assert result.status is InvestigationStatus.PARTIAL
    assert result.failures == ("invalid_operation",)
