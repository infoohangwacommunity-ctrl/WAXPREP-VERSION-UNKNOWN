"""PostgreSQL schema for private original conversation text history."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    Computed,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import TSVECTOR

from waxprep.database.schema import APPLICATION_SCHEMA, metadata

conversations = Table(
    "conversations",
    metadata,
    Column("id", Uuid(as_uuid=True), primary_key=True),
    Column(
        "tenant_id",
        Uuid(as_uuid=True),
        ForeignKey(f"{APPLICATION_SCHEMA}.tenants.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column(
        "owner_principal_id",
        Uuid(as_uuid=True),
        ForeignKey(f"{APPLICATION_SCHEMA}.principals.id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column("last_record_order", BigInteger, nullable=False, server_default="0"),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("last_record_order >= 0", name="last_record_order_nonnegative"),
    UniqueConstraint("id", "tenant_id", "owner_principal_id", name="uq_conversations_scope"),
    schema=APPLICATION_SCHEMA,
)
Index(
    "ix_conversations_owner_recent",
    conversations.c.tenant_id,
    conversations.c.owner_principal_id,
    conversations.c.created_at,
    conversations.c.id,
)

conversation_records = Table(
    "conversation_records",
    metadata,
    Column("id", Uuid(as_uuid=True), primary_key=True),
    Column("conversation_id", Uuid(as_uuid=True), nullable=False),
    Column("tenant_id", Uuid(as_uuid=True), nullable=False),
    Column("owner_principal_id", Uuid(as_uuid=True), nullable=False),
    Column("order_number", BigInteger, nullable=False),
    Column("speaker", String(16), nullable=False),
    Column("content", Text, nullable=False),
    Column("completion", String(16), nullable=True),
    Column(
        "search_vector",
        TSVECTOR(),
        Computed("to_tsvector('simple'::regconfig, content)", persisted=True),
        nullable=False,
    ),
    Column("search_text", Text, Computed("content", persisted=True), nullable=False),
    Column("recorded_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    ForeignKeyConstraint(
        ["conversation_id", "tenant_id", "owner_principal_id"],
        [
            f"{APPLICATION_SCHEMA}.conversations.id",
            f"{APPLICATION_SCHEMA}.conversations.tenant_id",
            f"{APPLICATION_SCHEMA}.conversations.owner_principal_id",
        ],
        name="fk_conversation_records_conversation_scope_conversations",
        ondelete="RESTRICT",
    ),
    CheckConstraint("order_number > 0", name="order_number_positive"),
    CheckConstraint("speaker IN ('participant', 'assistant')", name="speaker_supported"),
    CheckConstraint(
        "completion IS NULL OR (speaker = 'assistant' "
        "AND completion IN ('completed', 'incomplete'))",
        name="completion_supported",
    ),
    UniqueConstraint(
        "conversation_id",
        "order_number",
        name="uq_conversation_records_conversation_order",
    ),
    schema=APPLICATION_SCHEMA,
)
Index(
    "ix_conversation_records_owner_recent",
    conversation_records.c.tenant_id,
    conversation_records.c.owner_principal_id,
    conversation_records.c.conversation_id,
    conversation_records.c.order_number,
)
Index(
    "ix_conversation_records_search_text_trgm",
    conversation_records.c.search_text,
    postgresql_using="gin",
    postgresql_ops={"search_text": "gin_trgm_ops"},
)
Index(
    "ix_conversation_records_search_vector",
    conversation_records.c.search_vector,
    postgresql_using="gin",
)
