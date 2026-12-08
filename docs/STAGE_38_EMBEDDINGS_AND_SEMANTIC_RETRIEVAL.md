# Stage 38 — Embeddings and Semantic Retrieval

**Status:** Active — authoritative Stage 38 implementation boundary and verified scope; production activation and retrieval-quality acceptance remain gated.  
**Owner:** Versioned embedding contracts, source-versioned derived vectors, exact owner-scoped semantic retrieval, and integration with Stage 37 and CI.  
**Research checked:** 2026-12-07 against primary provider, pgvector, PostgreSQL, and model documentation.

## Decision in brief

Stage 38 extends WaxPrep's existing Stage 37 retrieval path; it does not replace the federation, create a second corpus of source text, or make semantic matches into facts. The first storage adapter is PostgreSQL with pgvector, using exact cosine-distance search, explicit tenant/principal predicates, forced row-level security, and an active Notebook-owner join. No approximate index is enabled: there is no measured workload to justify its recall/latency trade-off.

The semantic model capability is a separate `EmbeddingProvider` port. It does not reuse the chat/text `generate_text` route. `EmbeddingProfile` pins provider, model/version, dimensions, query/passage handling, input bounds, chunking and profile identity. The profile ID is permanently bound to a canonical compatibility fingerprint in an immutable database manifest; the fingerprint is stamped onto every vector row and enforced by a database trigger, so incompatible vector spaces cannot be mixed by reusing an ID. Provider API shapes differ, so composition selects an adapter factory by a provider ID. An adapter implements the common `embed(texts, purpose)` contract and translates that provider's own endpoint, roles, payload, response, error and lifecycle semantics. The default built-in is an OpenAI-compatible embeddings adapter; additional formats are added at the composition seam, not by changing retrieval, CI, Notebook, or storage.

## Research findings and implications

- [pgvector](https://github.com/pgvector/pgvector) documents exact nearest-neighbour search as the default (perfect recall for the chosen distance metric) and approximate HNSW/IVFFlat indexes as a speed/recall trade-off. The current 0.8.7 release publishes PostgreSQL 18 and 19 Docker images. It supports vector dimensions up to 2,000 for the regular `vector` type and 4,000 for `halfvec`; profile dimensions are therefore bounded to the regular vector capacity. WaxPrep starts exact and will only adopt approximate indexes after representative, filtered recall and performance measurements. This is not a claim that exact scans meet future scale targets.
- PostgreSQL [CREATE EXTENSION](https://www.postgresql.org/docs/current/sql-createextension.html) requires the extension's server-side control/library files and commonly elevated database privileges. The migration explicitly enables `vector`, but production hosting must provide pgvector and a migration identity authorized to install it. An application role must not receive extension-install privileges merely for normal queries.
- PostgreSQL [row security](https://www.postgresql.org/docs/19/ddl-rowsecurity.html) is default-deny when enabled without a matching policy. Table owners normally bypass policies unless `FORCE ROW LEVEL SECURITY` is set; superusers and `BYPASSRLS` roles bypass row security regardless. The new table uses forced RLS, scoped transactions, composite membership references, and query predicates. Live tests on the same restricted role are still required before declaring the implementation accepted.
- OpenAI's [embeddings API](https://developers.openai.com/api/reference/resources/embeddings/methods/create/) uses `/embeddings` and returns indexed `data[].embedding`; its third-generation models support a `dimensions` parameter. Its documented request does not define the `input_type` field, so the generic OpenAI-compatible adapter does not send one. Profiles can apply operator-configured prefixes where a selected model requires them.
- Cohere's [Embed API](https://docs.cohere.com/reference/embed) has a distinct `/v2/embed` contract: `texts`, `input_type` values such as `search_query` and `search_document`, `embedding_types`, and an `embeddings.float` response. Voyage's [text embedding API](https://docs.voyageai.com/reference/embeddings-api) also has its own input contract; its current guide documents `input_type` for `query` and `document`, and dimension options on supported models. These are examples of why provider semantics belong in adapter implementations rather than a universal payload.
- Anthropic's [embedding guide](https://docs.anthropic.com/en/docs/build-with-claude/embeddings) explicitly says Anthropic does not offer its own embedding model and points users to providers such as Voyage. A Claude text-generation adapter is not an embedding adapter. Anthropic's model/API must not be represented as a native embedder unless Anthropic later publishes one.
- [Hugging Face Text Embeddings Inference](https://huggingface.co/docs/text-embeddings-inference/quick_tour) serves embedding endpoints (including an OpenAI-compatible endpoint) and can run locally. `intfloat/multilingual-e5-base`'s [model card](https://huggingface.co/intfloat/multilingual-e5-base) prescribes `query:` / `passage:` input prefixes and warns low-resource languages may perform worse. These are candidate evaluation options, not chosen production models or evidence of Nigerian Pidgin quality.
- The [MMTEB paper](https://arxiv.org/abs/2502.13595) broadens embedding evaluation across languages and tasks. Vendor language-count claims or benchmark scores do not establish performance on WaxPrep's Nigerian English, Pidgin, code-switching, transliteration or student-specific retrieval.

## Architecture and boundaries

```text
Notebook owner --resolve exact active revision--> embedding indexer
                                                  │
                                  separate EmbeddingProvider port
                                                  │
                                                  ▼
                            pgvector row: scope + revision + digest + profile
                                                  │
CI task -> existing Stage 37 federation + Stage 38 coordinator
                 ├── source-owned lexical candidates
                 └── owner-scoped Notebook vector candidates
                                                  │
                       source references only; Notebook owner resolves
```

- Notebook remains authoritative. An embedding row stores a derived vector and a reference to a source revision; it does not store Notebook content. The indexer resolves the revision through `NotebookRepository` and verifies it is still the entry's current active revision before any provider call. Search joins to both an active entry and its current revision, so an older revision is not returned merely because its entry remains active. A typed owner-scoped foreign key from each Notebook vector to its source revision uses `ON DELETE CASCADE`; this makes a concurrent in-flight index write serialize with deletion and prevents an orphan vector from being reinserted after the owner deletes the revision. The pending work item is also revision-FK-cascaded. Semantic queries filter out archived entries; concurrent changes and previously returned or buffered references need separate consideration. Archive-retention/deletion rules remain owned by Stage 28.
- Replaying one revision/profile/chunk upserts the same scoped key. Each profile ID maps permanently to one canonical compatibility fingerprint; a database trigger makes the manifest immutable and validates every vector row against its provider/model/version/dimensions/fingerprint. A changed model, version, dimension, prompt prefix or chunking compatibility setting must use a new profile ID. Pre-manifest vector IDs are reserved with a fail-closed sentinel during migration and cannot be silently adopted. A new profile ID can be backfilled/evaluated while the old profile remains available. Switching the active profile is operator configuration, not an implicit data migration.
- Long text is split by bounded profile-controlled character spans with explicit overlap and half-open offsets. This is deterministic transport preparation, not semantic extraction, language classification, or a fixed vocabulary rule. SQL ranks chunks within each exact source revision and keeps its best chunk before applying the requested page limit, so long entries cannot crowd all distinct revisions out of a bounded result. A caller must resolve the exact revision through its source owner; the returned locator preserves chunk location.
- Stage 37 remains the common lexical federation and source registration. Stage 38 supports bounded, relevance-ordered semantic/hybrid requests, but its current vector index covers active Notebook revisions only. The coordinator is always composed around CI's Stage 37 search source: if no embedding provider is configured, or a request explicitly selects sources without Notebook revisions, semantic or hybrid mode safely returns Stage 37 lexical results with an explicit note and lexical strategy, never a misleading semantic label. Requested sources and filter namespaces are validated against the existing Stage 37 registration before semantic-only search or fallback. In hybrid requests that include Notebook and a provider, other selected families contribute lexical candidates while Notebook may contribute both legs; when both legs find the same Notebook revision, the fused hit preserves the semantic best-chunk locator. Requests using unsupported metadata filters, cursors or non-relevance sort are safely served through Stage 37 lexical mode with an explicit degradation note. Semantic/provider failure in hybrid mode does not discard lexical results; lexical failure likewise leaves semantic matches available. If both fail, the error propagates. Successful semantic-only and fused hybrid pages do not expose cursor continuation; the fused hybrid path reports when the lexical leg has more pages. A request degraded to Stage 37 lexical results can instead return a lexical cursor, including when no semantic provider is configured or the semantic leg fails. That cursor inherits the Stage 37 federator's current integrity and buffered-authorization limits; see `SEARCH_RETRIEVAL.md`. Hybrid uses ordinal reciprocal-rank contributions; it never adds cosine distance to lexical rank and does not count a second chunk/strategy hit for the same owner-local source record as separate evidence. Raw source distance stays a measurement, not confidence.
- CI's existing `retrieval.search` read capability accepts semantic/hybrid requests. Actual semantic matching needs an explicitly composed Stage 38 provider and suitable Notebook vectors; requests can instead degrade to lexical results as described above. The mandatory Notebook overview first-read remains unchanged. CI decides whether to search; callers must separately resolve returned IDs through the source owner. Search can expose reference metadata before that resolution. No automatic semantic call on every message, Teacher behavior, graph edge, identity merge, or truth decision is introduced.
- The same `EmbeddingProvider` contract and `NotebookEmbeddingIndexer` can be reused by later source-owner adapters. Stage 33B and Stage 36 do not get private embedding implementations. Their consumers remain subject to the same source-resolution and evidence boundaries.

## Implemented contracts

- `EmbeddingProfile`, `EmbeddingVector`, query/passage purpose, vector-dimension checks, provider protocol, source-version reference, bounded chunking, idempotent Notebook revision indexing, bounded resumable active-Notebook backfill, and explicit result/partial-failure values.
- Opt-in Notebook indexing writes create a content-free, owner-scoped `notebook_embedding_work` row in the same transaction as each new/revised Notebook revision. After commit, the curator makes a best-effort bounded dispatch through the existing background boundary; a broker failure does not turn a committed Notebook write into a reported failure. The Stage 19-compatible job is registered in both application and independent-worker composition. Its outbox dispatcher uses expiring fenced leases, recovering expired dispatch/enqueue/processing claims; worker contracts carry only identifiers, re-authorize the owner scope, re-resolve the current revision before provider calls, and persist completion/stale/retry outcomes. Retries use bounded backoff and terminal failure after the configured attempt ceiling; replay remains idempotent. Deleting a Notebook entry removes its vectors and cascades queued work. A later authenticated caller can drain the pending page through `NotebookCurator.dispatch_pending_embedding_work(context)` after a process crash between commit and submit; no unscoped cross-owner poller is introduced.
- Open provider-factory composition seam: register `provider_id -> factory(Settings, EmbeddingProfile) -> EmbeddingProvider`. A provider adapter owns API-specific endpoint/payload, role labels, dimension controls, batching/response validation, safe error mapping, and optional client lifecycle. The default generic HTTP adapter is OpenAI-compatible; it is not advertised as Cohere-, Voyage-, or Anthropic-native. A custom factory can supply those formats without changing the shared semantic core.
- Separate optional embedding endpoint configuration and lifecycle from the selected text-generation adapter. No API calls occur at startup. Provider calls are bounded and prompt/vector content is not logged.
- PostgreSQL pgvector persistence with owner scope, forced RLS policies, immutable profile manifest/fingerprint enforcement, source digest and chunk locators, unique idempotency key, owner/profile/revision indexes, exact cosine-distance ordering and best-chunk-per-revision ranking, and active Notebook status check.
- CI and Stage 37 integration through one search capability, reference-only hits, and rank-based hybrid fusion. No raw text is placed in vector rows or search results.
- A pinned pgvector PostgreSQL service image in CI is required because ordinary PostgreSQL containers do not include the extension's server files.

## Limits, safety and acceptance gates

This implementation is not production-ready and must not be used with real student information yet. No model was called in this task; no embedding output, cost, latency, semantic quality, or relevance judgment is claimed. The repository still lacks an approved authenticated student-data producer, production worker/broker configuration, live data authorization/privacy approval, and complete Stage 28 lifecycle policy. The transactional outbox and worker job contribution are implemented, but deployment must configure an authorized caller to dispatch owner-scoped work and a durable broker/worker. Vectors are student-derived data and remain protected data. External providers must be explicitly reviewed/approved before sensitive text is sent to them. The `SecurityContext` is trusted scope after authentication, not authentication proof.

Hosted verification is required for every updated PR head. Separate product-quality and production-activation gates remain:

1. Maintain the exact-head CI evidence as changes continue: provider contract/API-format tests, pgvector migration + PostgreSQL 18/19 restricted-role integration, owner isolation, archive/delete suppression, immutable profile isolation, repeat indexing, failure/retry/cancellation, best-chunk-per-revision ranking and hybrid degradation. The current reviewed head has passed these hosted gates; subsequent commits must pass them again.
2. Deploy an authorized Notebook producer to call the owner-scoped outbox dispatcher and configure a durable production broker/worker. The atomic revision-to-work handoff, lease-fenced dispatcher, typed worker job, retry state, and stale-revision checks are now implemented; production event ingress and broker deployment are not established here.
3. Supply human-reviewed relevance judgments covering exact queries, paraphrases, contradictions, obsolete revisions, no-answer cases, Nigerian English, Pidgin, code-switching, spelling variation and source families. Evaluate Stage 37 lexical baseline against semantic and hybrid metrics; do not fabricate judgments.
4. Benchmark PostgreSQL exact search under representative data volume, owner-filter selectivity and realistic concurrent queries. Evaluate filtered approximate recall against exact results before proposing HNSW/IVFFlat.
5. Review provider data handling, residency, retention, deletion propagation, model versions, dimensions, monetary cost and supported-language quality; approve the chosen route/profile. A second call to the same provider/model is not independent evaluation.
6. Coordinate archival, correction, retention and erasure with Stage 28/source owners. Notebook deletion transactionally removes its derived vectors and cascades pending work; semantic queries filter archived entries, but concurrent operations and buffered references require separate review. Cross-system retention, correction and erasure policy remains unimplemented and must not be inferred from this local hook.

## Primary references

- [pgvector](https://github.com/pgvector/pgvector), [pgvector Python/SQLAlchemy integration](https://github.com/pgvector/pgvector-python), and [pgvector GitHub Actions setup](https://github.com/pgvector/setup-pgvector).
- PostgreSQL [`CREATE EXTENSION`](https://www.postgresql.org/docs/current/sql-createextension.html), [Row Security Policies](https://www.postgresql.org/docs/19/ddl-rowsecurity.html), and [foreign-key delete actions](https://www.postgresql.org/docs/current/ddl-constraints.html#DDL-CONSTRAINTS-FK).
- [OpenAI embeddings create API](https://developers.openai.com/api/reference/resources/embeddings/methods/create/), [Cohere Embed v2](https://docs.cohere.com/reference/embed), [Voyage embeddings](https://docs.voyageai.com/reference/embeddings-api), and [Anthropic's embedding guidance](https://docs.anthropic.com/en/docs/build-with-claude/embeddings).
- [Hugging Face Text Embeddings Inference](https://huggingface.co/docs/text-embeddings-inference/quick_tour), [multilingual E5 base model card](https://huggingface.co/intfloat/multilingual-e5-base), and [MMTEB](https://arxiv.org/abs/2502.13595).

### Worker outcome and provider-boundary limits

The worker reports `success` only after the fenced completion/stale transition
succeeds. A lost finish or retry fence is `deferred`, not an assertion about the
winning owner's state. A successfully persisted nonterminal retry is also
`deferred`; a retry transition persisted at the attempt ceiling is `failed`
(`WAX-7006`, non-retryable). These are handler observations, not delivery or
alert guarantees. `WAX-7006` is reserved for this terminal state as documented
in `ERROR_HANDLING.md`. Cancellation still propagates after a best-effort
retry transition; even a successful transition does not guarantee dispatch.
The PostgreSQL transition predicates compare leases with `now()`, which is the
transaction start time; a lock wait can outlast a lease. A successful update is
not proof the lease remained unexpired at lock acquisition or commit. Stronger
lease-expiry fencing needs a separate design and real PostgreSQL concurrency tests.

`JobRegistry` serializes these outcomes normally; the Taskiq dispatcher returns
that serialization. Neither `deferred` nor `failed` itself schedules a broker
retry. With Taskiq 0.13.0's default receiver and an acknowledgement-capable
message, an executed task is acknowledged at its default `WHEN_SAVED` point,
including task exceptions, after result-backend handling; `Receiver.callback`
with `raise_err=False` also acknowledges after a result-backend save error.
Broker implementation, middleware, task labels and crashes can change actual
delivery. Deployment must explicitly arrange an authorized owner-scoped drain,
monitor terminal rows and lost work, and configure/verify broker recovery,
result observation, bounded middleware retry and dead-letter policies. This code
does not do so. There is no guarantee of no silent acknowledgement, no poison
message loop, exactly-once effects, or eventual recovery.

An owner adapter must positively provide a boolean current-revision check before
text is sent to an embedding provider. Missing or non-boolean checks are contract
errors rather than false stale results; a definitive false means unavailable.
The PostgreSQL owner checks active entry, version, tenant and principal, but reads
and provider calls do not share an atomic authorization fence. Revision change,
archive, deletion or membership revocation can race between the check and
transmission or subsequent per-chunk upserts; a check cannot retract transmitted
bytes and chunk writes can be partially visible. Provider data-use policy,
lifecycle semantics, and concurrent restricted-role PostgreSQL/provider tests
are prerequisites for any stronger privacy or atomicity claim.

Vector validation converts arithmetic overflow in finite checks or norm
computation into a bounded `EmbeddingContractError`; the gateway converts that
to a bounded provider rejection without including numeric values. Malformed JSON
(including parser integer-length limits) is also rejected without displaying the
provider document in the normal chained traceback. Python exceptions can retain
an internal `__context__` even when traceback chaining is suppressed, so this is
not a claim that arbitrary exception introspection erases response data. The
existing squared-norm test can underflow for extremely small non-zero vectors,
and finite values may still exceed a particular backend's representable format;
no universal float32/storage or cosine numerical stability guarantee is claimed.
