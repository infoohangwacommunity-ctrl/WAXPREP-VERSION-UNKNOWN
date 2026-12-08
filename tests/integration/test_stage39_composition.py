"""Stage 39 is assembled from the selected model and CI without a second root."""

from __future__ import annotations

from uuid import uuid4

import pytest
from pydantic import SecretStr

from waxprep.composition import CompositionRoot
from waxprep.config import Environment, Settings
from waxprep.security import SecurityContext
from waxprep.teacher import ContextUnavailableError, TutoringTurnCoordinator

pytestmark = pytest.mark.integration


def test_teacher_coordinator_is_composed_without_database():
    dependencies = CompositionRoot(Settings(_env_file=None, environment=Environment.TEST)).build(
        lifecycle=None, supervisor=None
    )
    assert isinstance(dependencies.tutoring_turn, TutoringTurnCoordinator)
    assert dependencies.context_intelligence is None
    assert dependencies.tutoring_turn._teacher._model is dependencies.adapters.model
    assert dependencies.tutoring_turn._investigator is None
    assert dependencies.tutoring_turn._history is None


def test_teacher_coordinator_receives_actual_composed_ci():
    settings = Settings(
        _env_file=None,
        environment=Environment.TEST,
        database_enabled=True,
        database_url=SecretStr("postgresql://waxprep:password@localhost/waxprep"),
        database_tls_mode="disable",
    )
    dependencies = CompositionRoot(settings).build(lifecycle=None, supervisor=None)
    assert dependencies.context_intelligence is not None
    assert dependencies.tutoring_turn._investigator is dependencies.context_intelligence
    from waxprep.database.conversation_history import PostgresConversationHistoryRepository

    assert isinstance(dependencies.tutoring_turn._history, PostgresConversationHistoryRepository)
    assert dependencies.tutoring_turn._teacher._model is dependencies.adapters.model


@pytest.mark.asyncio
async def test_default_composed_turn_does_not_invent_empty_history():
    dependencies = CompositionRoot(Settings(_env_file=None, environment=Environment.TEST)).build(
        lifecycle=None, supervisor=None
    )
    with pytest.raises(ContextUnavailableError):
        await dependencies.tutoring_turn.respond(
            "Hello", SecurityContext(uuid4(), uuid4()), conversation_id=uuid4()
        )


@pytest.mark.asyncio
async def test_real_gateway_adapter_receives_separate_teacher_and_ci_fields():
    import json

    import httpx

    from waxprep.adapters.gateway_model import GatewayModelAdapter
    from waxprep.context.intelligence import InvestigationController, PlannerPlan, StaticPlanner
    from waxprep.contracts.models.model_interaction import ModelCompletion
    from waxprep.teacher import TeacherEngine

    sent = []

    def handler(request):
        sent.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "unfinished"}, "finish_reason": "length"}]},
        )

    adapter = GatewayModelAdapter(
        base_url="https://gateway.example.test",
        model="test-route",
        api_key=SecretStr("test-key"),
        transport=httpx.MockTransport(handler),
    )
    await adapter.start()
    try:
        controller = InvestigationController(
            StaticPlanner([PlannerPlan(calls=(), sufficient=True)]), []
        )

        class History:
            def __init__(self):
                self.items = []

            async def append_record(
                self, context, conversation_id, speaker, content, *, completion=None
            ):
                self.items.append((speaker, content, completion))

        history = History()
        response = await TutoringTurnCoordinator(
            controller, TeacherEngine(adapter), history
        ).respond("Explain osmosis", SecurityContext(uuid4(), uuid4()), conversation_id=uuid4())
        assert [item[1] for item in history.items] == ["Explain osmosis", "unfinished"]
        assert history.items[-1][2].value == "incomplete"
        assert response.response.text == "unfinished"
    finally:
        await adapter.stop()
    assert response.response.completion is ModelCompletion.INCOMPLETE
    messages = sent[0]["messages"]
    assert messages[0]["role"] == "system"
    assert "educational companion" in messages[0]["content"]
    assert messages[1]["role"] == "user"
    source = json.loads(messages[1]["content"])
    assert source["student_message"] == "Explain osmosis"
    assert json.loads(source["ci_context"])["investigation_status"] == "no_retrieval"
