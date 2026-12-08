"""Insufficient investigations must not become complete at the Teacher boundary."""

import json
from uuid import uuid4

import pytest

from tests.unit.test_context_intelligence import Capability, call
from tests.unit.test_stage39_teacher import RecordingModel
from waxprep.context.intelligence import (
    InvestigationController,
    InvestigationRequest,
    InvestigationStatus,
    PlannerPlan,
    StaticPlanner,
)
from waxprep.security import SecurityContext
from waxprep.teacher import TeacherEngine


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize("sufficient", [False, True])
async def test_post_retrieval_sufficiency_reaches_teacher(sufficient):
    planner = StaticPlanner([
        PlannerPlan(calls=(call(),), sufficient=False),
        PlannerPlan(calls=(), sufficient=sufficient),
    ])
    outcome = await InvestigationController(planner, [Capability()]).investigate(
        InvestigationRequest(task="Explain"), SecurityContext(uuid4(), uuid4())
    )
    expected = InvestigationStatus.COMPLETED if sufficient else InvestigationStatus.PARTIAL
    assert outcome.status is expected
    model = RecordingModel()
    result = await TeacherEngine(model).teach("Explain", outcome)
    assert result.context_incomplete is not sufficient
    assert json.loads(model.requests[0].ci_context)["investigation_status"] == expected.value
