from __future__ import annotations

from contextlib import asynccontextmanager
from hashlib import sha256
from uuid import uuid4

import pytest

from waxprep.database.lifecycle_dependencies import PostgresLifecycleDependencyRepository
from waxprep.relationship_discovery import RelationshipSource
from waxprep.relationship_discovery_infrastructure import (
    DiscoveryInfrastructureError,
    SourceRevision,
)
from waxprep.security import SecurityContext


class Result:
    def __init__(self, values):
        self.values = values

    def scalars(self):
        return self

    def mappings(self):
        return self

    def all(self):
        return self.values


class Session:
    def __init__(self, results):
        self.results = list(results)
        self.statements = []

    async def execute(self, statement):
        self.statements.append(statement)
        return Result(self.results.pop(0))


class Database:
    def __init__(self, session):
        self.session = session
        self.contexts = []

    @asynccontextmanager
    async def authorized_transaction(self, context):
        self.contexts.append(context)
        yield self.session


def revision():
    return SourceRevision(
        RelationshipSource("conversation_history", uuid4(), "record:source"),
        "revision-1",
        sha256(b"source body").hexdigest(),
        "conversation_record",
    )


@pytest.mark.asyncio
async def test_lifecycle_impact_enumerates_all_derived_dependents_in_scope():
    context = SecurityContext(uuid4(), uuid4())
    source_revision = revision()
    run_id, discovery_id, assertion_id = uuid4(), uuid4(), uuid4()
    link_id, mention_id, match_id, evidence_id, claim_id = (uuid4() for _ in range(5))
    session = Session([
        [run_id],
        [uuid4()],
        [{"id": discovery_id, "source_revision_id": "revision-1", "discovery_run_id": run_id}],
        [{"id": assertion_id, "discovery_id": discovery_id}],
        [{"id": link_id, "discovery_run_id": run_id}],
        [mention_id],
        [{"id": evidence_id, "claim_id": claim_id, "source_id": str(assertion_id)}],
        [match_id],
    ])
    database = Database(session)
    dependencies = await PostgresLifecycleDependencyRepository(database).find_dependencies(
        context, source_revision
    )
    assert len(dependencies) == 9
    assert {item.dependent_kind for item in dependencies} == {
        "discovery_run",
        "source_event",
        "discovery_record",
        "relationship_assertion",
        "relationship_link",
        "entity_mention",
        "entity_match_candidate",
        "notebook_knowledge_evidence",
        "notebook_knowledge_claim",
    }
    assert all(item.source_revision == source_revision for item in dependencies)
    assert all(item.tenant_id == context.tenant_id for item in dependencies)
    assert database.contexts == [context]
    assert len(session.statements) == 8


@pytest.mark.asyncio
async def test_lifecycle_impact_reports_legacy_unversioned_records():
    context = SecurityContext(uuid4(), uuid4())
    source_revision = revision()
    discovery_id = uuid4()
    session = Session([
        [],
        [],
        [{"id": discovery_id, "source_revision_id": None, "discovery_run_id": None}],
        [{"id": uuid4(), "discovery_id": discovery_id}],
        [],
        [],
        [],
    ])
    dependencies = await PostgresLifecycleDependencyRepository(Database(session)).find_dependencies(
        context, source_revision
    )
    assert "unversioned_discovery_record" in {item.dependent_kind for item in dependencies}


@pytest.mark.asyncio
async def test_lifecycle_impact_is_bounded_and_rejects_bad_inputs():
    context = SecurityContext(uuid4(), uuid4())
    source_revision = revision()
    session = Session([
        [uuid4()] * 5_001,
        [],
        [],
    ])
    repository = PostgresLifecycleDependencyRepository(Database(session))
    with pytest.raises(DiscoveryInfrastructureError, match="bounded enumeration"):
        await repository.find_dependencies(context, source_revision)
    with pytest.raises(TypeError, match="SecurityContext"):
        await repository.find_dependencies(object(), source_revision)
    with pytest.raises(TypeError, match="SourceRevision"):
        await repository.find_dependencies(context, object())
