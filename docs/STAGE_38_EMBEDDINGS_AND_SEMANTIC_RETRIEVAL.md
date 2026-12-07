# Stage 38 — Embeddings and Semantic Retrieval

**Status:** Active — authoritative Stage 38 implementation boundary and verified scope; production activation and retrieval-quality acceptance remain gated.  
**Owner:** Versioned embedding contracts, source-versioned derived vectors, exact owner-scoped semantic retrieval, and integration with Stage 37 and CI.  
**Research checked:** 2026-12-07 against primary provider, pgvector, PostgreSQL, and model documentation.

## Decision in brief

Stage 38 extends WaxPrep's existing Stage 37 retrieval path; it does not replace the federation, create a second corpus of source text, or make semantic matches into facts. The first storage adapter is PostgreSQL with pgvector, using exact cosine-distance search, explicit tenant/principal predicates, forced row-level security, and an active Notebook-owner join. No approximate index is enabled: there is no measured workload to justify its recall/latency trade-off.

The semantic model capability is a separate `EmbeddingProvider` port. It does not reuse the chat/text `generate_text` route. `EmbeddingProfile` pins provider, model/version, dimensions, query/passage handling, input bounds, chunking and profile identity; incompatible vector spaces cannot be compared. Provider API shapes differ, so composition selects an adapter factory by a provider ID. An adapter implements the common `embed(texts, purpose)` contract and translates that provider's own endpoint, roles, payload, response, error and lifecycle semantics. The default built-in is an OpenAI-compatible embeddings adapter; additional formats are added at the composition seam, not by changing retrieval, CI, Notebook, or storage.

## Research findings and implications

- [pgvector](https://github.com/pgvector/pgvector) documents exact nearest-neighbour search as the default (perfect recall for the chosen distance metric) and approximate HNSW/IVFFlat indexes as a speed/recall trade-off. The current 0.8.7 release publishes PostgreSQL 18 and 19 Docker images. It supports vector dimensions up to 2,000 for the regular `vector` type and 4,000 for `halfvec`; profile dimensions are therefore bounded to the regular vector capacity. WaxPrep starts exact and will only adopt approximate indexes after representative, filtered recall and performance measurements. This is not a claim that exact scans meet future scale targets.
- PostgreSQL [CREATE EXTENSION](https://www.postgresql.org/docs/current/sql-createextension.html) requires the extension's server-side control/library files and commonly elevated database privileges. The migration explicitly enables `vector`, but production hosting must provide pgvector and a migration identity authorized to install it. An application role must not receive extension-install privileges merely for normal queries.
- PostgreSQL [row security](https://www.postgresql.org/docs/19/ddl-rowsecurity.html) is default-deny when enabled without a matching policy, but table owners and `BYPASSRLS` roles ordinarily bypass policies unless `FORCE ROW LEVEL SECURITY` is set. The new table uses forced RLS, scoped transactions, composite membership references, and query predicates. Live tests on the same restricted role are still required before declaring the implementation accepted.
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

- Notebook remains authoritative. An embedding row stores a derived vector and a reference to a source revision; it does not store Notebook content. The indexer resolves the active revision through `NotebookRepository` before generation. Search joins the vector reference back to an active Notebook entry, so archived/deleted entries are not returned from the vector copy. The Notebook revision ID, content digest, profile, model/version, dimensions, locator, and chunk offsets are persisted.
- Replaying one revision/profile/chunk upserts the same scoped key. Profile changes write separate profile rows so a new profile can be backfilled/evaluated while the old profile remains available. Switching the active profile is operator configuration, not an implicit data migration.
- Long text is split by bounded profile-controlled character spans with explicit overlap and half-open offsets. This is deterministic transport preparation, not semantic extraction, language classification, or a fixed vocabulary rule. The owner resolves the exact revision; the returned locator preserves chunk location.
- Stage 37 remains the common lexical federation and source registration. The Stage 38 coordinator accepts only relevance-ordered semantic/hybrid requests without unsupported metadata filters/cursors, and delegates lexical work back to the existing federation. These modes return bounded, non-exhaustive pages and do not yet expose cursor continuation; if lexical federation has more pages, the coordinator reports that limit rather than handing back a misleading Stage 37 cursor. Hybrid uses ordinal reciprocal-rank contributions; it never adds cosine distance to lexical rank and does not count a second chunk/strategy hit for the same owner-local source record as separate evidence. Raw source distance stays a measurement, not confidence.
- CI's existing `retrieval.search` read capability can propose semantic/hybrid modes only when Stage 38 has an explicitly composed provider and Notebook vectors exist. The mandatory Notebook overview first-read remains unchanged. CI still decides whether to search and resolves returned IDs through the source owner. No automatic semantic call on every message, Teacher behavior, graph edge, identity merge, or truth decision is introduced.
- The same `EmbeddingProvider` contract and `NotebookEmbeddingIndexer` can be reused by later source-owner adapters. Stage 33B and Stage 36 do not get private embedding implementations. Their consumers remain subject to the same source-resolution and evidence boundaries.

## Implemented contracts

- `EmbeddingProfile`, `EmbeddingVector`, query/passage purpose, vector-dimension checks, provider protocol, source-version reference, bounded chunking, idempotent Notebook revision indexing, bounded resumable active-Notebook backfill, and explicit result/partial-failure values.
- Open provider-factory composition seam: register `provider_id -> factory(Settings, EmbeddingProfile) -> EmbeddingProvider`. A provider adapter owns API-specific endpoint/payload, role labels, dimension controls, batching/response validation, safe error mapping, and optional client lifecycle. The default generic HTTP adapter is OpenAI-compatible; it is not advertised as Cohere-, Voyage-, or Anthropic-native. A custom factory can supply those formats without changing the shared semantic core.
- Separate optional embedding endpoint configuration and lifecycle from the selected text-generation adapter. No API calls occur at startup. Provider calls are bounded and prompt/vector content is not logged.
- PostgreSQL pgvector persistence with owner scope, forced RLS policies, profile/dimension constraints, source digest and chunk locators, unique idempotency key, owner/profile/revision indexes, exact cosine-distance ordering, and active Notebook status check.
- CI and Stage 37 integration through one search capability, reference-only hits, and rank-based hybrid fusion. No raw text is placed in vector rows or search results.
- A pinned pgvector PostgreSQL service image in CI is required because ordinary PostgreSQL containers do not include the extension's server files.

## Limits, safety and acceptance gates

This implementation is not production-ready and must not be used with real student information yet. No model was called in this task; no embedding output, cost, latency, semantic quality, or relevance judgment is claimed. The repository still lacks an approved authenticated student-data producer, production worker/broker configuration, live data authorization/privacy approval, and complete Stage 28 deletion/erasure policy. Vectors are student-derived data and remain protected data. External providers must be explicitly reviewed/approved before sensitive text is sent to them. The `SecurityContext` is trusted scope after authentication, not authentication proof.

The following are still needed for hosted acceptance and production activation:

1. Add required tests for exact-head CI: provider contract/API-format tests, pgvector migration + PostgreSQL 18/19 restricted-role integration, owner isolation, archive/delete suppression, profile isolation, repeat indexing, failure/retry/cancellation, exact ranking and hybrid deduplication. `uv sync --extra dev --extra database --extra migrations --frozen`, the full 100% line/branch coverage gate, pyright/mypy/ruff, migration `check`/downgrade, static/exploration jobs, and independent acceptance must all pass on the exact final PR head.
2. Connect an authorized Notebook write producer to a durable, bounded indexing work handoff and select/configure a durable production worker. This PR exposes owner-resolving index/backfill operations but does not pretend production event ingress or broker deployment exists.
3. Supply human-reviewed relevance judgments covering exact queries, paraphrases, contradictions, obsolete revisions, no-answer cases, Nigerian English, Pidgin, code-switching, spelling variation and source families. Evaluate Stage 37 lexical baseline against semantic and hybrid metrics; do not fabricate judgments.
4. Benchmark PostgreSQL exact search under representative data volume, owner-filter selectivity and realistic concurrent queries. Evaluate filtered approximate recall against exact results before proposing HNSW/IVFFlat.
5. Review provider data handling, residency, retention, deletion propagation, model versions, dimensions, monetary cost and supported-language quality; approve the chosen route/profile. A second call to the same provider/model is not independent evaluation.
6. Coordinate archival, correction, retention and erasure with Stage 28/source owners. Ensure derived embeddings are removed or invalidated under the future approved lifecycle policy; this implementation does not invent that policy.

## Primary references

- [pgvector](https://github.com/pgvector/pgvector), [pgvector Python/SQLAlchemy integration](https://github.com/pgvector/pgvector-python), and [pgvector GitHub Actions setup](https://github.com/pgvector/setup-pgvector).
- PostgreSQL [`CREATE EXTENSION`](https://www.postgresql.org/docs/current/sql-createextension.html) and [Row Security Policies](https://www.postgresql.org/docs/19/ddl-rowsecurity.html).
- [OpenAI embeddings create API](https://developers.openai.com/api/reference/resources/embeddings/methods/create/), [Cohere Embed v2](https://docs.cohere.com/reference/embed), [Voyage embeddings](https://docs.voyageai.com/reference/embeddings-api), and [Anthropic's embedding guidance](https://docs.anthropic.com/en/docs/build-with-claude/embeddings).
- [Hugging Face Text Embeddings Inference](https://huggingface.co/docs/text-embeddings-inference/quick_tour), [multilingual E5 base model card](https://huggingface.co/intfloat/multilingual-e5-base), and [MMTEB](https://arxiv.org/abs/2502.13595).
