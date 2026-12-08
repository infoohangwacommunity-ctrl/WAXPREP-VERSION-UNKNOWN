# Data Lifecycle Management — Stage 28 Architecture

**Status:** Active — authoritative Stage 28 architecture boundary; no data-specific lifecycle policy is set  
**Owner:** Lifecycle terminology, decision authority, component boundaries and future integration requirements  
**Research checked:** 2026-12-04 against the current repository snapshot at `47c2204a3c4b8191879a5591f136ccbca81ecb8a`, official Nigeria Data Protection Commission publications, and PostgreSQL documentation

## 1. Purpose and limits

Stage 28 establishes how future WaxPrep stages should reason about the lifecycle of information and which system responsibilities must remain separate. It is an **architecture contract**, not a retention schedule, data catalogue, deletion workflow, legal opinion, compliance determination, or implementation of lifecycle machinery.

This document deliberately does **not** decide:

- which future information WaxPrep will collect, derive, retain, correct, expire, erase, recover or archive;
- the sensitivity, legal classification, lawful basis, or applicable retention period of any actual or hypothetical information;
- whether a corrected or superseded value is overwritten, retained as history, de-identified, or erased;
- whether a particular future request for access, correction, restriction, deletion, or portability should be granted;
- which hosting, database, object-storage, backup, or archival provider to use;
- how to implement a data-family policy, workflow, state machine, scheduler, registry, or policy engine.

Those decisions require an actual data flow, its purpose and owner, the relevant product stage, operational facts, and where appropriate qualified privacy/legal review. The existence of a lifecycle concept in this document is not permission to build a generic lifecycle framework or to make a data-treatment decision in code.

This is engineering architecture guidance, **not legal advice**. The Nigeria Data Protection Act 2023 and NDPC GAID 2025 are cited as primary research context; how they apply to WaxPrep must be assessed against real processing by a qualified professional. This document neither determines WaxPrep's controller/processor role nor concludes that it is compliant.

## 2. Current repository inventory — schema facts only

The current canonical repository defines identity/tenant tables, the Stage 27 object-metadata table, Stage 33 conversation-history tables and Stage 33B relationship-discovery candidate and cross-source-link tables. Repository code and migrations are not evidence that a production database is deployed or that production records exist. The inventory below names schema facts only. It does not create a new sensitivity classification or imply a retention/deletion rule.

| Current repository record | Schema facts present | What the schema does not establish |
|---|---|---|
| `principals` | Internal UUID, `active` / `suspended` / `deleted` status value, creation timestamp | A `deleted` status value is not a deletion workflow, erasure guarantee, retention period, or account-recovery policy |
| `external_identities` | Issuer, subject type, provider subject, associated principal, creation timestamp | Authentication proof, profile fields, a data-subject classification, or lifecycle for provider-side records |
| `tenants` | Internal UUID and creation timestamp | A student organization or profile by itself, or a tenant-wide data lifecycle policy |
| `tenant_memberships` | Tenant/principal relationship, role, `active` / `revoked` status, creation timestamp | A deletion/retention rule for either linked principal or tenant |
| `stored_objects` | Stage 27 metadata: object/tenant/owner/creator identifiers, idempotency key, internal storage key, `pending` / `available` transfer state, provider generation and integrity metadata fields, optional filename/content-type hints, creation/availability timestamps | Stored bytes, a real provider, completed-object expiration, retention, deletion, archival, legal hold, recovery, or a student-facing file feature |
| Stage 33 conversation history | Conversation and original text-record schema with private ownership, speaker, per-conversation order and database-recorded time; no production rows/caller are configured | A verified identity path, production conversation records, retention period, correction/deletion policy, archive, or lifecycle workflow |
| Stage 33B relationship discovery | Source references, model-derived assertions and owner-scoped candidate links; no production sources/caller are configured | Canonical/verified facts, complete source-text copies, retention/erasure policy, conflict resolution, graph backend or legal classification |
| Stage 35/36 Student Notebook | Internal owner-scoped derived notes, revisions, relationship claims/evidence/decisions, archive and Notebook-owned dependent deletion | Global retention, legal erasure, backup deletion, source-store deletion, production consent/authentication, or general lifecycle authority |
| Stage 38 derived embeddings and work | Owner-scoped pgvector representations of Notebook revisions and revision-linked work; Notebook revision deletion cascades to associated vector and work rows | A general erasure workflow, backup/provider deletion, production deployment or a retention policy |

Current code also has `TransferCapability.expires_at`, which describes a temporary transfer capability value, not the lifecycle of an object or its contents. Scheduling has lease/claim timestamps and an in-memory `ScheduleStore`; those are coordination/operation semantics, not retention or expiration rules for student information.

The repository defines conversation history, internal Stage 35/36 Student Notebook schema/curation boundaries, and Stage 38 derived Notebook-revision vector and work schemas. Repository schema is not proof of production rows or deployment. Notebook-specific deletion explicitly removes associated Stage 36 claims and items; revision deletion cascades to associated Stage 38 vectors and work. Archived Notebook entries are excluded from Notebook-revision semantic search results. These bounded operations are not a complete lifecycle workflow or legal erasure mechanism and do not establish deletion of Stage 33B candidates, source records, provider copies or backups. The repository defines no authenticated production producer, broader learning history or personalized response cache; live processing purposes and provider deployment require separate verification. Stage 26's security/privacy document records the current schema and limits; Stage 28 does not add a classification scheme.

**Inventory rule for future edits:** add a row only to describe a concrete repository entity that actually exists. Do not pre-create a closed taxonomy of hypothetical information families, assign sensitivity labels, or imply that an example is a current data type.

## 3. Lifecycle vocabulary — keep concepts distinct

These definitions provide shared language. They do not prescribe an action or a policy value.

- **Retention:** continuing to hold information for a stated purpose or other reviewed basis. This document sets no duration, default period, review interval, or retention category.
- **Correction:** addressing information that is inaccurate, incomplete, misleading, or out of date for its purpose. The mechanism and effect on prior representations must be decided by the future data-owning feature and any applicable rights process; Stage 28 does not require overwrite or history retention.
- **Supersession:** treating a newer assertion or representation as current for a particular use. Supersession is not proof that the earlier value was false, is not automatically deletion, and does not decide whether any earlier source or evidence may remain.
- **Information validity or usefulness:** whether information is current, relevant, or appropriate for a specific product use. A model or component concluding “not useful for this context” does not itself establish a retention end or authorize erasure.
- **Operational expiration:** time-bounding a capability, lease, retry, or other temporary operation. This is distinct from deciding that underlying information expires or must be erased. Stage 27's capability expiry does not expire the object.
- **Deletion / erasure:** an authorized lifecycle outcome that may involve more than a normal application-level delete. Logical inaccessibility, removal from active use, removal from a database table, provider-byte deletion, derived-copy handling, backup handling, and evidence of completion are different technical facts. No single one of them is assumed to prove the others.
- **Recovery:** a way to restore service or information after a specified failure or mistaken action. Transaction rollback, undoing a completed lifecycle action, recovering an object transfer, and restoring a service from backup are distinct operations with different guarantees.
- **Archival:** a separately governed way of retaining information for an identified record purpose or access pattern. Moving information to a different tier does not by itself remove access, security, retention, or eventual-disposition responsibilities.

These terms are intentionally not a universal status catalogue. A future component may need its own narrowly defined state and transitions; it must not be forced into one cross-product lifecycle state machine.

## 4. Decision authority and separation of duties

Lifecycle decisions and their execution are separate responsibilities:

1. A **data-owning product capability**, once introduced, describes the purpose, meaning, provenance, intended use and technical dependencies of the real information it owns. It may identify a concern or propose a lifecycle action; it cannot silently invent a policy for other capabilities.
2. **AI components**, including future Context Intelligence or Student Notebook components, may assess accuracy, relevance, conflict, uncertainty or usefulness within an approved task and may produce a proposal with evidence. A model result is not authenticated user consent, a legal determination, an authorization grant, a retention schedule, or permission to perform destructive persistence operations.
3. A future **Quality Judge** may evaluate the quality or support for an AI proposal within its approved remit. Passing a quality assessment does not grant legal authority or access to records and does not itself authorize an erase, retention change, or cross-student action.
4. A future, explicitly approved **application policy/authorized decision boundary** must decide whether a proposed or requested operation is permitted for that actual use case. Its identity, inputs, human escalation, legal review, and evidence requirements cannot be chosen until the relevant product processing and organizational roles exist.
5. An **authorized application operation** scopes and enforces the approved action against the right subject/resources. Persistence or provider adapters execute only the bounded operation they are given; they do not decide why information should be kept or removed.

No current Context Intelligence, Student Notebook, Judge, authentication path, or lifecycle authority implements this complete decision chain. Stages 35/36 add Notebook-specific, owner-scoped archive/delete storage operations behind separate typed curation boundaries; deletion explicitly removes associated Stage 36 claims and items, and revision deletion cascades to associated Stage 38 vectors/work. Stage 33B adds bounded dependency enumeration, not a policy or propagation workflow. Do not expand these into general lifecycle authority. In particular:

- “This memory is not useful now” may affect whether it is included in a specific context; it does not automatically authorize deletion of a source message, derived record, file, or other copy.
- “This information should be erased” is not a model relevance judgement. It requires a properly authorized request/decision process when a real feature and governing obligations exist.
- A student or tenant identifier supplied by a client is not authentication or authority. Stage 26's `SecurityContext` and transaction scope are not authentication.

## 5. Cross-cutting design principles for later data-owning stages

These are constraints on future proposals, not a Stage 28 implementation checklist that creates data now.

- **Purpose before duration:** do not set a retention duration or automatic expiry without an actual record, a stated purpose, a responsible owner, relevant processing facts and appropriate review. No arbitrary global timer.
- **No generic categories from examples:** do not create predefined student/profile/conversation/memory/learning/document classes in Stage 28. A future stage may name only the domain concepts needed by its actual consumer.
- **Policy before mechanism:** first make the relevant use-case decision, authority, scope, exception/escalation and completion evidence explicit; then implement only the mechanism approved for that concrete consumer.
- **Correction is not a universal versioning decision:** a future stage must define how a correction changes current use and what, if anything, happens to prior source/derived representations. Stage 28 neither mandates nor forbids retaining history; it decides none of those policies.
- **Deletion scope must follow actual copies and dependencies:** when a future data flow exists, identify the records and processors it actually touches before claiming completion. Do not assume database cascades, one SQL `DELETE`, or an AI-generated request resolves every copy.
- **Access control remains independent:** a lifecycle operation must be authenticated and authorized for its subject/resources, use least privilege, and avoid deleting or disclosing another subject's data. Stage 26 and Stage 27 foundations do not supply a public request path.
- **No universal state machine:** define states, retries, idempotency, concurrency, partial completion and failure handling only for a real operation. No generic lifecycle manager/registry/policy engine without a current consumer.
- **Evidence proportional to the actual action:** future implementations should state what they can verify and what remains pending (for example, a downstream or backup process). Never report stronger deletion/recovery guarantees than the provider and test evidence support.
- **Archival remains governed:** archived copies remain subject to the applicable access, security, purpose and eventual-disposition decisions; archive is not an automatic exception.
- **Restoration must account for later decisions:** a future backup/restore plan must address the risk that restoring an older copy could reintroduce information that was subsequently subject to an approved disposition. Stage 28 defines the concern, not a technical reconciliation mechanism.

## 6. Stage boundaries and future integration points

Stage 28 defines relationships between owners; it does not take ownership of their implementation.

| Roadmap area | Boundary established here | Not implemented or decided by Stage 28 |
|---|---|---|
| Stage 26 — security/privacy | Future lifecycle actions must use real authentication, scoped authorization, resource-level checks, minimization and reviewed privacy design | No Stage 26 foundation proves identity or decides any lifecycle outcome |
| Stage 27 — object/file storage | Transfer-capability expiry and incomplete-upload recovery are operational transfer semantics; completed-object disposition is a distinct future policy | No provider choice, bucket, completed-object retention/deletion, archive tier or object lifecycle worker |
| Stages 33–36 — conversation, relationship discovery, Context Intelligence, Student Notebook knowledge | Stage 33 stores original text; Stage 33B stores derived candidates; Stages 35/36 store versioned Notebook-derived understanding and evidence-linked claims, with Notebook-only dependent cleanup | No conversation/candidate retention period, general erasure, backup policy, cross-store delete cascade or generalized memory lifecycle authority |
| Stage 40 — Quality Judge | Quality evaluation can inform a proposal within an approved remit | No Judge authority over user rights, legal interpretation, retention periods or persistence/deletion execution |
| Stage 69 — Recovery and Disaster Management (per the roadmap discussion in the task) | Lifecycle design must recognize restoration and post-disposition reappearance risks | No backup provider, RPO/RTO, restore procedure, PITR, disaster-recovery system, or claim of logical recovery |
| Current database and scheduler | Existing Alembic, transaction and in-memory scheduling foundations may be used later through the existing boundaries | No lifecycle tables/migration, `expires_at`/`deleted_at`/retention columns, worker, or durable scheduler |

When a future stage introduces a real data flow, that stage must return to this boundary and propose its concrete purpose, owner, actual records/copies, proposed action and authorization, failure/partial-completion semantics, verification, and required privacy/legal/operations review. This does not pre-approve the proposed policy; it makes the decision visible before implementation.

## 7. Deletion, database behavior and recovery cautions

A normal database operation is not a universal erasure guarantee. PostgreSQL documents that `UPDATE` and `DELETE` create obsolete row versions under MVCC; `VACUUM` removes dead row versions and marks space reusable, but ordinary vacuum does not generally return table space to the operating system. This is a database storage-maintenance fact, not a prescription to run special purge commands or a statement that any particular data must be kept or removed.

Therefore, future designs must not equate any one of these with every other outcome:

- no longer returned by an application query;
- no longer used for a model context;
- logically marked or unlinked in the primary database;
- no longer present in active storage;
- physically removed from a provider and relevant copies;
- absent from backup/restore points;
- independently verified as complete.

The correct scope and evidence depend on a real data flow, infrastructure and applicable obligations. Stage 28 does not specify a physical-erasure method, backup retention, purge delay, de-identification standard, legal hold, exception, or verification workflow.

Likewise, this document does not promise undo of a completed erasure. A later system may have transaction rollback, recoverable history, provider versioning, backup restoration, or none of those; each must be explicitly designed and its effect on previously approved disposition considered. Disaster recovery and tested backup restoration remain an operations/Stage 69 concern, not Stage 28 code.

## 8. Explicit Stage 28 exclusions

Stage 28 adds no:

- student-profile, conversation, memory/notebook, assessment, or learning-data records;
- lifecycle migration, new lifecycle fields, `retention_days`, universal `expires_at`, or `deleted_at` columns;
- sensitivity taxonomy, data-family catalogue, legal-basis register, retention schedule, expiry rule, or retention period;
- automatic expiration/deletion/review worker, scheduled job, generic deletion API, soft-delete framework, or deletion workflow;
- archival system, archival tier, storage provider, object deletion, bucket, hosted service, or cloud credentials;
- backup/restore/PITR/DR implementation, RPO/RTO commitment, or recoverability promise;
- AI lifecycle decision agent, Judge permission, autonomous database mutation, global policy engine, lifecycle registry, or universal state machine;
- new authentication, user-rights request, controller/processor determination, privacy notice, DPIA, legal opinion, or compliance claim.

A later stage can authorize a narrowly scoped capability only after identifying its real consumer and making the necessary product, privacy, security and operational decisions. Nothing here prevents that later work; nothing here pre-approves it either.

## 9. Verification criteria for this architecture-only stage

Stage 28's deliverable is this reviewed architecture document and consistent repository references. Acceptance should verify:

1. The document is indexed and internally linked; terminology consistently distinguishes operational expiry, information validity, retention, correction, supersession, deletion, recovery and archival.
2. The current inventory matches actual schemas and repository capabilities and is labelled as schema facts, not a new sensitivity classification or proof that production data exists.
3. No code, migration, configuration, database field, provider resource, lifecycle worker, retention period, data-type taxonomy or delete/archive policy is introduced.
4. Context Intelligence/Judge/application/persistence authority and the Stage 27 / Stage 69 boundaries remain accurate and no AI decision is described as authorization for destructive action.
5. Legal-source references are official, current at research date, caveated as engineering context rather than legal advice, and make no claim about an unassessed WaxPrep processing scenario.

Any later implementation stage still requires the normal exact-head CI, test and review gates; this document alone is not proof that a lifecycle capability exists or is legally sufficient.

## 10. Research basis and primary references

Research checked on 2026-12-04. Primary sources inform general constraints; they do not resolve hypothetical WaxPrep policies.

- Nigeria Data Protection Commission, [Nigeria Data Protection Act 2023](https://ndpc.gov.ng/wp-content/uploads/2024/03/Nigeria_Data_Protection_Act_2023.pdf), especially section 24 (principles including purpose, minimization, storage limitation and accuracy) and section 34 (data-subject access/correction/erasure rights). The Act's rights and obligations must be read with its full text and applicable rules; this document does not decide a request or interpret an exception for a hypothetical case.
- Nigeria Data Protection Commission, [General Application and Implementation Directive (GAID) 2025](https://ndpc.gov.ng/wp-content/uploads/2025/07/NDP-ACT-GAID-2025-MARCH-20TH.pdf), including the data-protection principles, rectification and right-to-be-forgotten guidance, and Schedule 1 retention/storage limitation guidance. The GAID references are not a determination of WaxPrep's controller/processor role, lawful basis, retention schedule, or compliance status.
- PostgreSQL, [Routine Vacuuming — PostgreSQL 19](https://www.postgresql.org/docs/19/routine-vacuuming.html), for MVCC obsolete row-version cleanup and the distinction between reusable database space and returning space to the operating system.
- Repository authorities: [`DATA_SECURITY_AND_PRIVACY.md`](DATA_SECURITY_AND_PRIVACY.md), [`STAGE_27_OBJECT_STORAGE_SPEC.md`](STAGE_27_OBJECT_STORAGE_SPEC.md), [`STAGE_27_IMPLEMENTATION_REPORT.md`](STAGE_27_IMPLEMENTATION_REPORT.md), [`DATA_ACCESS.md`](DATA_ACCESS.md), [`DATABASE_ARCHITECTURE.md`](DATABASE_ARCHITECTURE.md), and the updated task file `the task`.
