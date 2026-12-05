# Stage 33 — Conversation History Implementation Report

**Status:** Review (non-authoritative) — Stage 33 implementation slice; hosted acceptance and merge status must be checked against the exact PR head  
**Implementation date:** 2026-12-05  
**Base repository commit:** `9f4b0764433c77452231920104bdb0201074f964`

## Scope implemented

Stage 33 adds a narrow, provider-neutral capability for private original text history, using the repository's existing PostgreSQL, Alembic, transaction, identity-scope, RLS, and PostgreSQL 18/19 test foundations.

- Added immutable domain values and the small `ConversationHistoryRepository` contract in `src/waxprep/conversation_history.py`.
- Added `conversations` and `conversation_records` PostgreSQL metadata plus a hand-authored migration `33a000000000`, after `27a000000000`.
- Each conversation is owned by one principal in one tenant. The initial supported record speakers are `participant` and `assistant`; content is stored as supplied, without trimming or normalization.
- Append increments the per-conversation order counter and inserts the original text in the same authorized transaction. A row update serializes concurrent appends to that conversation; unique constraints remain the database integrity guard. The canonical order is this accepted per-conversation order, not source timestamp order.
- Exact reads are bounded (default 50, maximum 100), returned chronologically, with an order-key continuation value for older pages.
- Both tables have enabled and forced RLS. Owner/tenant resource scope is present in conversation rows and record rows; a composite foreign key prevents records from claiming a different owner/tenant than their conversation.
- Added hermetic tests for domain validation and repository operations, and live PostgreSQL integration coverage for constrained-role RLS, concurrent ordered appends, bounded pagination, and cross-owner/cross-tenant denial.
- Updated the conversation-history authority document, repository status, data access/transaction/security/lifecycle/migration documentation, docs index, and test index. Historical review documents were not rewritten.

## Scope explicitly not implemented

No authenticated ingress, channel adapter, public API, application/Teacher consumer, model call, delivery semantics, source event ID, idempotency key, retry, outbox, message grouping, edit/delete operation, attachment bytes, object provider, graph, semantic search, embedding, token/context budget, summary, retention/deletion schedule, legal policy, production runtime-role provisioning, or production database deployment was added.

The repository operation reports durable acceptance only when its database transaction exits successfully. This is not a claim of deployment crash durability, replication, backup, restore, production authentication, legal compliance, or production readiness. `SecurityContext` remains trusted internal scope, not authentication.

The `participant` / `assistant` distinction and single-owner conversation model are deliberately small bounds for the first history slice. They do not establish external channel identity, message delivery, multi-participant conversations, or all possible future conversation item types. The Stage 33B proposal remains separate and no graph/library was adopted.

## Engineering decisions

- Use a per-conversation counter row, rather than a global sequence, because the requirement is stable conversation-local append order. The counter change and record insertion share one transaction and roll back together. Gaps in internal WAX IDs are irrelevant; history order itself does not advance on a rolled-back transaction.
- Do not infer chronology from `recorded_at`. The timestamp is database record time; no external source-time or reconciliation contract exists yet.
- No application retry was added. An uncertain commit or repeat delivery must not be blindly converted into a second append. Source event identity and delivery retry are later concerns requiring a real producer and a separately defined contract.
- Read pages use bounded keyset-style `before_order`; they are separate authorized database reads, not a cross-request MVCC snapshot. Append-only increasing order values keep new writes from shifting older page boundaries.
- Unknown/non-owner reads return an empty page, while append reports the conversation unavailable, avoiding an existence oracle for another owner's conversation ID.
- RLS policies and explicit scope predicates are layered with the existing authorized transaction. This does not make caller-supplied principal IDs trustworthy and does not defend against compromised application code or privileged PostgreSQL roles.

## Verification actually run in the implementation workspace

- Ruff lint and format checks passed for all changed Python modules/tests.
- Strict mypy passed for the four changed production Python modules (domain contract, database schema/adapter, migration).
- Focused unit tests: **11 passed** (`tests/unit/test_conversation_history.py`). Branch and line coverage for `waxprep.conversation_history` and `waxprep.database.conversation_history` was **100%** (127 statements, 52 branches).
- The repository's Markdown documentation integrity check passed against the full extracted repository tree (all local links, index entries and role/status metadata).
- Alembic revision graph inspection passed with the single head `33a000000000` over `27a000000000`. Offline `upgrade head --sql` generation completed; the rendered SQL contains both new tables, `ENABLE` and `FORCE ROW LEVEL SECURITY` for each, and all five owner-scoped policies.
- A local full test suite and PostgreSQL 18/19 live integration run were not completed. This workspace has no configured PostgreSQL service URL. The exact hosted CI result must be checked on the final PR commit; offline SQL generation is not database acceptance.

## Documentation impact

Updated `docs/CONVERSATION_HISTORY.md` as the current capability authority; refreshed database, transaction, access, security/privacy, lifecycle, README, tests index and docs index claims to reflect the new tables while clearly retaining limits. Added this report as a non-authoritative implementation record.

## Outstanding boundaries

- No verified identity/ingress exists to call this repository on behalf of a real participant.
- No production database, database role provisioning, operational durability or recovery configuration exists.
- No real workload or downstream consumer exists to justify wider record categories, source event idempotency, history search, summaries, cursor signing, or graph/context integrations.
- Retention, correction, deletion, archival, privacy/legal applicability, and production processing remain undecided and must follow their owning stages and actual data flow.

## Acceptance record

The first hosted CI run exposed two real integration issues: the pre-existing metadata-registration assertion needed to include the new Stage 33 tables, and the disposable restricted test role needed `DROP OWNED` before it could be removed after table grants. Both were corrected in follow-up commit `89b4eb55cfe3fb264f13637f38adb83acc3d9e28`. The initial independent acceptance run was rejected because exploration evidence used an all-zero base SHA on the newly created branch; after the PR established its real base, fresh exact-head evidence was generated.

**Verified hosted acceptance for implementation head `89b4eb55cfe3fb264f13637f38adb83acc3d9e28` (PR #62): 39/39 check runs succeeded, including the required PostgreSQL 18/19 migration integration, full 100% coverage gate, and independent CI Acceptance evidence.** The verified workflow run is [47508779376](https://github.com/infoohangwacommunity-ctrl/WAXPREP-VERSION-UNKNOWN/actions/runs/47508779376); its independent acceptance job was `145639619532` and PostgreSQL integration job was `145639091072`. A second fresh workflow run on the same exact head also had 39/39 successful checks and independent acceptance. This is CI evidence for the tested repository commit, not production deployment or student-data readiness. Merge status is intentionally not asserted in this historical implementation report.
