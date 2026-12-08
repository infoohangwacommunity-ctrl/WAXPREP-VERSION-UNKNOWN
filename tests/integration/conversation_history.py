"""Live PostgreSQL checks for Stage 33 private ordered conversation history."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from secrets import token_hex
from uuid import UUID, uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import create_async_engine

from waxprep.config import Settings
from waxprep.context.intelligence import (
    Evidence,
    EvidenceKind,
    InvestigationRequest,
    PlanRejectedError,
)
from waxprep.context.source_capabilities import (
    ConversationRecordResolutionArguments,
    ConversationRecordResolutionCapability,
)
from waxprep.conversation_history import (
    ConversationCompletion,
    ConversationNotFoundError,
    ConversationSpeaker,
)
from waxprep.database.conversation_history import PostgresConversationHistoryRepository
from waxprep.database.postgres import PostgresDatabase
from waxprep.database.retrieval import PostgresConversationRetrievalSource
from waxprep.retrieval import RetrievalMode, RetrievalRequest
from waxprep.security import SecurityContext


async def exercise_live_conversation_history(url: str) -> None:
    """Prove ordering and owner isolation under forced RLS and a restricted role."""
    admin_engine = create_async_engine(url, connect_args={"ssl": "disable", "timeout": 5})
    role = f"w33_{uuid4().hex[:12]}"
    password = token_hex(32)
    database: PostgresDatabase | None = None
    owner, peer, other = uuid4(), uuid4(), uuid4()
    shared_tenant, other_tenant = uuid4(), uuid4()
    context_owner = SecurityContext(owner, shared_tenant)
    context_peer = SecurityContext(peer, shared_tenant)
    context_other = SecurityContext(other, other_tenant)
    conversation_id = None

    try:
        async with admin_engine.begin() as connection:
            await connection.execute(
                text(
                    f'''CREATE ROLE "{role}" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
                    NOINHERIT NOBYPASSRLS PASSWORD '{password}' '''
                )
            )
            await connection.execute(text(f'GRANT USAGE ON SCHEMA waxprep TO "{role}"'))
            await connection.execute(
                text(f'GRANT SELECT, INSERT ON waxprep.conversations TO "{role}"')
            )
            await connection.execute(
                text(f'GRANT UPDATE (last_record_order) ON waxprep.conversations TO "{role}"')
            )
            await connection.execute(
                text(f'GRANT SELECT, INSERT ON waxprep.conversation_records TO "{role}"')
            )
            await connection.execute(
                text(f'GRANT SELECT (id, status) ON waxprep.principals TO "{role}"')
            )
            await connection.execute(
                text(
                    f'''GRANT SELECT (principal_id, tenant_id, status)
                    ON waxprep.tenant_memberships TO "{role}"'''
                )
            )
            privileges = await connection.execute(
                text(
                    "SELECT rolsuper, rolbypassrls, "
                    "has_column_privilege(:role, 'waxprep.conversations', 'last_record_order', 'UPDATE'), "
                    "has_table_privilege(:role, 'waxprep.conversation_records', 'UPDATE'), "
                    "has_table_privilege(:role, 'waxprep.conversation_records', 'DELETE') "
                    "FROM pg_roles WHERE rolname=:role"
                ),
                {"role": role},
            )
            assert privileges.one() == (False, False, True, False, False)
            security = await connection.execute(
                text(
                    "SELECT relname, relrowsecurity, relforcerowsecurity "
                    "FROM pg_class WHERE oid IN "
                    "('waxprep.conversations'::regclass, 'waxprep.conversation_records'::regclass) "
                    "ORDER BY relname"
                )
            )
            assert security.all() == [
                ("conversation_records", True, True),
                ("conversations", True, True),
            ]
            await connection.execute(
                text("INSERT INTO waxprep.principals (id, status) VALUES (:id, 'active')"),
                [{"id": owner}, {"id": peer}, {"id": other}],
            )
            await connection.execute(
                text("INSERT INTO waxprep.tenants (id) VALUES (:id)"),
                [{"id": shared_tenant}, {"id": other_tenant}],
            )
            await connection.execute(
                text(
                    "INSERT INTO waxprep.tenant_memberships "
                    "(tenant_id, principal_id, role, status) "
                    "VALUES (:tenant, :principal, 'member', 'active')"
                ),
                [
                    {"tenant": shared_tenant, "principal": owner},
                    {"tenant": shared_tenant, "principal": peer},
                    {"tenant": other_tenant, "principal": other},
                ],
            )

        app_url = (
            make_url(url)
            .set(username=role, password=password)
            .render_as_string(hide_password=False)
        )
        database = PostgresDatabase(
            Settings(
                database_enabled=True,
                database_url=SecretStr(app_url),
                database_tls_mode="disable",
                database_pool_size=4,
                database_max_overflow=0,
            )
        )
        await database.start()
        repository = PostgresConversationHistoryRepository(database)
        conversation = await repository.create_conversation(context_owner)
        conversation_id = conversation.conversation_id

        first = await repository.append_record(
            context_owner, conversation_id, ConversationSpeaker.PARTICIPANT, "  original question\n"
        )
        second = await repository.append_record(
            context_owner, conversation_id, ConversationSpeaker.ASSISTANT, "original reply"
        )
        assert first.order_number == 1
        assert first.content == "  original question\n"
        assert second.order_number == 2

        listed = await repository.list_conversations(context_owner, page_size=5)
        assert [item.conversation_id for item in listed.conversations] == [conversation_id]
        assert listed.next_before_conversation_id is None
        resolved = await repository.get_record_by_id(context_owner, first.record_id)
        assert resolved == first
        assert await repository.get_record_by_id(context_peer, first.record_id) is None
        assert (await repository.list_conversations(context_peer)).conversations == ()

        # Live CI source resolver: references must be grounded in prior evidence,
        # and the underlying PostgreSQL read remains scoped to the trusted owner.
        resolver = ConversationRecordResolutionCapability(repository)
        resolver_request = InvestigationRequest(task="Review the earlier question")
        grounded = Evidence(
            evidence_id=f"conversation-record:{first.record_id}",
            source_system="conversation_history",
            source_id=str(first.record_id),
            source_locator=f"conversation:{conversation_id}:record:{first.order_number}",
            kind=EvidenceKind.ORIGINAL,
            content=first.content,
            recorded_at=first.recorded_at.isoformat(),
            retrieved_at=first.recorded_at.isoformat(),
            metadata={},
        )
        resolver_args = ConversationRecordResolutionArguments(record_id=first.record_id)
        resolver.validate_context(resolver_args, resolver_request, (grounded,))
        with pytest.raises(PlanRejectedError, match="not referenced by current evidence"):
            resolver.validate_context(
                ConversationRecordResolutionArguments(record_id=uuid4()),
                resolver_request,
                (grounded,),
            )
        owner_resolution = await resolver.execute(context_owner, resolver_args)
        assert len(owner_resolution.evidence) == 1
        assert owner_resolution.evidence[0].source_id == str(first.record_id)
        peer_resolution = await resolver.execute(context_peer, resolver_args)
        other_resolution = await resolver.execute(context_other, resolver_args)
        assert peer_resolution.evidence == other_resolution.evidence == ()

        # The Stage 39 coordinator must persist both original sides under the
        # same restricted source owner used above, not merely call a fake writer.
        from waxprep.context.intelligence import InvestigationController, PlannerPlan, StaticPlanner
        from waxprep.contracts.models.model_interaction import (
            ModelCompletion,
            ModelInteractionResponse,
        )
        from waxprep.teacher import TeacherEngine, TutoringTurnCoordinator

        class TeacherModel:
            async def generate(self, request):
                return ModelInteractionResponse(
                    text="  original teacher reply\n", completion=ModelCompletion.COMPLETED
                )

        teacher_ci = InvestigationController(
            StaticPlanner([PlannerPlan(calls=(), sufficient=True)]), []
        )
        turn = TutoringTurnCoordinator(teacher_ci, TeacherEngine(TeacherModel()), repository)
        generated = await turn.respond(
            "  original student question\n", context_owner, conversation_id=conversation_id
        )
        assert generated.response.text == "  original teacher reply\n"
        page = await repository.get_recent_records(context_owner, conversation_id)
        assert [(record.speaker, record.content) for record in page.records][-2:] == [
            (ConversationSpeaker.PARTICIPANT, "  original student question\n"),
            (ConversationSpeaker.ASSISTANT, "  original teacher reply\n"),
        ]
        assert page.records[-2].completion is None
        assert page.records[-1].completion is ConversationCompletion.COMPLETED

        class PartialModel:
            async def generate(self, request):
                return ModelInteractionResponse(
                    text="partial", completion=ModelCompletion.INCOMPLETE
                )

        partial = await TutoringTurnCoordinator(
            teacher_ci, TeacherEngine(PartialModel()), repository
        ).respond("question for partial", context_owner, conversation_id=conversation_id)
        assert partial.response.completion is ModelCompletion.INCOMPLETE
        page = await repository.get_recent_records(context_owner, conversation_id)
        assert page.records[-1].content == "partial"
        assert page.records[-1].completion is ConversationCompletion.INCOMPLETE
        resolved = await resolver.execute(
            context_owner,
            ConversationRecordResolutionArguments(record_id=page.records[-1].record_id),
        )
        assert resolved.evidence[0].metadata["completion"] == "incomplete"
        assert (await repository.get_record_by_id(context_peer, page.records[-1].record_id)) is None
        with pytest.raises(ConversationNotFoundError):
            await turn.respond("not allowed", context_peer, conversation_id=conversation_id)
        after_denied = await repository.get_recent_records(context_owner, conversation_id)
        assert after_denied.records == page.records

        async def append(index: int) -> int:
            record = await repository.append_record(
                context_owner,
                conversation_id,
                ConversationSpeaker.PARTICIPANT if index % 2 else ConversationSpeaker.ASSISTANT,
                f"concurrent-{index}",
            )
            return record.order_number

        last_order_before_concurrency = after_denied.records[-1].order_number
        concurrent_orders = await asyncio.wait_for(
            asyncio.gather(*(append(index) for index in range(16))), timeout=20
        )
        assert sorted(concurrent_orders) == list(
            range(last_order_before_concurrency + 1, last_order_before_concurrency + 17)
        )

        latest = await repository.get_recent_records(context_owner, conversation_id, page_size=5)
        expected_latest = list(
            range(last_order_before_concurrency + 12, last_order_before_concurrency + 17)
        )
        assert [record.order_number for record in latest.records] == expected_latest
        assert latest.next_before_order == expected_latest[0]
        earlier = await repository.get_recent_records(
            context_owner,
            conversation_id,
            page_size=5,
            before_order=latest.next_before_order,
        )
        expected_earlier = list(
            range(last_order_before_concurrency + 7, last_order_before_concurrency + 12)
        )
        assert [record.order_number for record in earlier.records] == expected_earlier
        assert earlier.next_before_order == expected_earlier[0]
        assert all(record.conversation_id == conversation_id for record in latest.records)

        # A different principal in the same tenant cannot append to or read the conversation.
        with pytest.raises(ConversationNotFoundError):
            await repository.append_record(
                context_peer, conversation_id, ConversationSpeaker.PARTICIPANT, "unauthorized"
            )
        assert (await repository.get_recent_records(context_peer, conversation_id)).records == ()
        with pytest.raises(ConversationNotFoundError):
            await repository.append_record(
                context_other, conversation_id, ConversationSpeaker.PARTICIPANT, "cross-tenant"
            )
        assert (await repository.get_recent_records(context_other, conversation_id)).records == ()

        # Record tables expose no update/delete privileges to this restricted role.
        async with database.authorized_transaction(context_owner) as session:
            result = await session.execute(
                text("SELECT content FROM waxprep.conversation_records WHERE conversation_id=:id"),
                {"id": conversation_id},
            )
            assert len(result.all()) == last_order_before_concurrency + 16

        # The generated search projection is indexed in the source table; every
        # page still applies its trusted owner/tenant scope and exposes no text.
        shared_terms = "quasar orchid open vocabulary lexical retrieval"
        owner_matches = tuple([
            await repository.append_record(
                context_owner,
                conversation_id,
                ConversationSpeaker.PARTICIPANT,
                f"{shared_terms} owner record {index}",
            )
            for index in range(3)
        ])
        peer_conversation = await repository.create_conversation(context_peer)
        peer_match = await repository.append_record(
            context_peer,
            peer_conversation.conversation_id,
            ConversationSpeaker.PARTICIPANT,
            f"{shared_terms} peer-only record",
        )
        other_conversation = await repository.create_conversation(context_other)
        other_match = await repository.append_record(
            context_other,
            other_conversation.conversation_id,
            ConversationSpeaker.PARTICIPANT,
            f"{shared_terms} other-tenant record",
        )
        retrieval = PostgresConversationRetrievalSource(database)
        search_query = "quasar orchid lexical"
        query_page = await retrieval.search(
            context_owner,
            RetrievalRequest(
                search_query,
                page_size=1,
                recorded_after=owner_matches[0].recorded_at,
                recorded_before=owner_matches[-1].recorded_at,
            ),
        )
        owner_hits = list(query_page.hits)
        while query_page.next_cursor is not None:
            query_page = await retrieval.search(
                context_owner,
                RetrievalRequest(
                    search_query,
                    page_size=1,
                    recorded_after=owner_matches[0].recorded_at,
                    recorded_before=owner_matches[-1].recorded_at,
                    cursor=query_page.next_cursor,
                ),
            )
            owner_hits.extend(query_page.hits)
        assert {item.source_id for item in owner_hits} == {
            str(item.record_id) for item in owner_matches
        }
        assert all(item.source_system == "conversation_history" for item in owner_hits)
        assert all(item.strategy.value == "lexical" for item in owner_hits)
        fuzzy_page = await retrieval.search(
            context_owner,
            RetrievalRequest("quasr orchid lexical", mode=RetrievalMode.FUZZY_LEXICAL),
        )
        assert fuzzy_page.hits
        assert all(item.strategy.value == "fuzzy_lexical" for item in fuzzy_page.hits)
        assert all(
            item.source_id not in {str(peer_match.record_id), str(other_match.record_id)}
            for item in fuzzy_page.hits
        )
        assert await repository.get_record_by_id(context_owner, UUID(owner_hits[0].source_id))
        assert (await retrieval.search(context_peer, RetrievalRequest(search_query))).hits[
            0
        ].source_id == str(peer_match.record_id)
        assert (await retrieval.search(context_other, RetrievalRequest(search_query))).hits[
            0
        ].source_id == str(other_match.record_id)
        assert (
            await retrieval.search(
                context_owner,
                RetrievalRequest(
                    search_query,
                    recorded_after=owner_matches[-1].recorded_at + timedelta(days=1),
                ),
            )
        ).hits == ()
    finally:
        if database is not None:
            await database.stop()
        async with admin_engine.begin() as connection:
            if conversation_id is not None:
                # Delete records first because their foreign key is restrictive.
                await connection.execute(
                    text("DELETE FROM waxprep.conversation_records WHERE conversation_id=:id"),
                    {"id": conversation_id},
                )
                await connection.execute(
                    text("DELETE FROM waxprep.conversations WHERE id=:id"),
                    {"id": conversation_id},
                )
            await connection.execute(
                text(
                    "DELETE FROM waxprep.conversation_records "
                    "WHERE owner_principal_id IN (:a, :b, :c)"
                ),
                {"a": owner, "b": peer, "c": other},
            )
            await connection.execute(
                text("DELETE FROM waxprep.conversations WHERE owner_principal_id IN (:a, :b, :c)"),
                {"a": owner, "b": peer, "c": other},
            )
            await connection.execute(
                text("DELETE FROM waxprep.tenant_memberships WHERE principal_id IN (:a, :b, :c)"),
                {"a": owner, "b": peer, "c": other},
            )
            await connection.execute(
                text("DELETE FROM waxprep.principals WHERE id IN (:a, :b, :c)"),
                {"a": owner, "b": peer, "c": other},
            )
            await connection.execute(
                text("DELETE FROM waxprep.tenants WHERE id IN (:a, :b)"),
                {"a": shared_tenant, "b": other_tenant},
            )
            role_exists = await connection.scalar(
                text("SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname=:role)"),
                {"role": role},
            )
            if role_exists:
                await connection.execute(text(f'DROP OWNED BY "{role}"'))
                await connection.execute(text(f'DROP ROLE "{role}"'))
        await admin_engine.dispose()
