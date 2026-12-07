# Stage 27 — Object and File Storage Specification

**Status:** Active — approved Stage 27 specification; provider-specific implementation remains gated on provider and deployment decision  
**Document type:** Stage specification  
**Owner:** Provider-neutral object boundary, ownership metadata, transfer finalization, and recovery requirements  
**Research checked:** 2026-12-03 against current `main` `effca4459a4c6fcaa89e9245b6e1d2f067aefd62`, PostgreSQL 19 provider references, AWS S3, Google Cloud Storage, Azure Blob Storage, Cloudflare R2, Ceph, and OWASP upload guidance

## 1. Purpose and decision requested

This specification defines Stage 27's intended boundary following Stage 26: object bytes, ownership metadata, access decisions, short-lived transfer capabilities, integrity, finalization, and recovery of incomplete **upload operations**. Stage 28 defines only lifecycle terminology, decision authority and future integration boundaries; it sets no completed-object retention, correction, expiration, deletion, recovery or archival policy and implements no workflow. Production backup/disaster recovery is a separate Stage 69 / operations concern per the roadmap.

**Review outcome:** the user approved proceeding from the specification to implementation on 2026-12-03. The approved scope is the provider-neutral object contract, private owner-first access model, PostgreSQL control plane/external object data plane, and the transfer-integrity/recovery acceptance rules below. The user has not yet selected a provider account, region, hosting environment, or transfer profile; those remain implementation gates, not assumptions to fill in from a provider comparison.

The implementation change approved after this specification adds the provider-neutral `ObjectMetadataRepository` and `ObjectStorageProvider` contracts, PostgreSQL object metadata/RLS migration, and owner-scoped/idempotent metadata operations with live PostgreSQL tests. It does not add a byte provider, SDK, bucket, credentials, settings, or public upload/download endpoint. This is the first control-plane slice, not completion of Stage 27. Provider-specific adapter/resource work cannot be finalized until deployment/provider requirements are decided.

## 2. Repository baseline and verified current state

- Current `main` at research time: `effca4459a4c6fcaa89e9245b6e1d2f067aefd62`; its Stage 26 parent/merge is `b23876a05b3c54f2e5ae073b8713e3fdf13ce81c` (PR #49, merged). Current main includes the updated Stage 27 assignment.
- The current-main hosted run `47200437446` passed CI Quality Gate, including PostgreSQL 18/19, full 100% coverage, and independent acceptance; the dependency-security run `47200437845` passed too.
- Repository source has no object-storage package, SDK, provider adapter, object metadata table, upload route, file processing, or storage credential. PostgreSQL/Alembic, consumer-owned data-access boundaries, principal/tenant/membership, Stage 26's `SecurityContext` and `PostgresDatabase.authorized_transaction()`, one CompositionRoot, and one lifecycle owner already exist.
- There is no production host/bucket/account, chosen storage region, transfer-size/access pattern, monthly volume, budget, or provider credential in repository configuration. No provider-specific production choice can be justified from source or from the provider feature comparison alone.
- The main SHA and successful runs above were checked now. Older details inside the assignment's summary refer to its earlier main snapshot and are not the current tree identity.

The baseline establishes capability seams and security warnings, not completed student storage. In particular, `SecurityContext` is constructible and is not authentication; no public request path authenticates a user. Any Stage 27 storage operation must be reachable only from a trusted internal caller until a separate approved authentication/channel stage supplies verified principal context. Never accept a client-supplied principal or tenant UUID as proof.

## 3. Goal and product-neutral object model

WaxPrep stores an opaque byte stream without requiring storage to know its semantic category. A future caller may label data for its own feature, but the storage foundation does not require an `ObjectType` enum, classify types, route processors, parse documents, transcribe audio, understand images, or execute uploaded content.

The control plane (PostgreSQL) owns object identity, state, tenant/owner, size, checksum, and an opaque provider-generation reference. The data plane (one independent object-storage service selected later) owns bytes. PostgreSQL is not the default byte store. The object key is generated with secure randomness by WaxPrep, is independent of the user filename and WAX object ID, and is never sent back as authorization.

### Proposed metadata shape (field names illustrative, no migration approved)

| Field | Requirement |
|---|---|
| `object_id` | Internal opaque UUID/WAX identifier; identifier only, never authorization proof |
| `tenant_id` | Explicit ownership scope, FK to existing tenant record |
| `owner_principal_id` | Principal with initial private-object ownership |
| `created_by_principal_id` | Trusted actor that initiated the intent; separate from owner only if an approved use case needs that distinction |
| `state` | Small finite transfer state (at minimum `pending` and `available`; failure/finalization states require explicit transition tests) |
| provider location | Internal opaque bucket/container + server-generated key, held in infrastructure metadata only; no client-controlled key |
| `generation` / version reference | Provider's immutable version/generation token when available; required to retrieve exactly the accepted bytes unless a tested promote-to-final alternative is selected |
| `size_bytes` | Verified nonnegative byte count, checked against configured operation limits |
| checksum | Algorithm + digest + semantics (full object vs provider composite); explicitly distinct from ETag/concurrency token |
| `created_at`, `available_at` | Server timestamps; available timestamp is set only after successful verification/finalization |
| `display_name`, `content_type_hint` | Optional, bounded untrusted descriptive hints; never key material, validation proof, type routing, or authorization input |

Avoid generic JSON blobs or a universal object-category catalogue. If transfer state needs a separate upload-intent record, use one only to support real retry/reconciliation data, keep bearer credentials out of plaintext metadata, and document its independent expiry/security rules. Completed-object retention and erasure are not implemented in Stage 27.

## 4. Authorization and serving rules

1. Create/retrieve/finalize operations require a trusted internal actor and an authorized tenant. Reuse `authorized_transaction()` for the principal/active-membership check and add object-specific authorization in the object metadata repository. Membership by itself does not authorize every object in a school tenant.
2. **Initial scope proposal: private owner-only objects.** The exact authenticated principal must match `owner_principal_id`, and the authorized tenant must match `tenant_id`, for read/download/finalize operations. Do not add teacher, group, sharing, public, or cross-principal grants without a separately approved relationship model.
3. A missing or unauthorized object should not reveal its content, provider key, existence-sensitive details, or bearer URL. Use a stable not-found/denied contract selected in the implementation and tested consistently.
4. No client receives permanent provider credentials. A transfer capability, if used, is restricted to one object location and one operation (upload or download), uses HTTPS, has the shortest practical bounded expiry, and is returned only after application authorization. The capability is a bearer token: possession grants its scoped operation until expiry and it may be copied.
5. Do not log, trace, meter, or store signed URLs, SAS tokens, resumable session URIs, provider credentials, object bytes, full filenames, or full upload requests. Keep only safe issuance metadata (actor/tenant/object/action/expiry/outcome/correlation ID) where a real audit sink exists.
6. For direct retrieval, force safe response disposition (attachment by default), private/no-store caching, and `nosniff` where provider response controls permit. Do not serve arbitrary object bytes as active same-origin content. If the provider cannot safely express required response headers, proxy through an authorized service or defer that retrieval mode.
7. Public bucket/object access, public object ACLs, anonymous listing, permanent download links, content execution/rendering, and user-controlled provider keys are prohibited by default.

These rules provide an internal object boundary, not complete end-to-end account authentication. Any public HTTP/channel endpoint remains out of scope until a trusted identity verifier exists.

## 5. Transfer contract and state machine

The initial code now defines `ObjectMetadataRepository` and `ObjectStorageProvider` in `src/waxprep/storage.py`. These are internal capability contracts, not a public API and not proof of a byte provider. The provider-neutral contract expresses intent and opaque handles; it does not expose AWS/GCS/Azure SDK classes, bucket names, SQLAlchemy sessions, or provider-specific protocol fields to application/domain code. Transfer URL material is wrapped in `TransferCapability` whose representation redacts URL and signed headers.

Required conceptual operations:

- create a pending object/upload intent in the authorized tenant/owner scope, with a server-generated unpredictable storage key and an idempotent operation identity;
- obtain a constrained upload route (short-lived provider capability or application-mediated streaming), according to the provider's verified semantics and upload-size requirements;
- finalize a pending intent idempotently after observing and verifying the actual stored object;
- issue a short-lived download capability or return a bounded stream after object-level authorization;
- abort/reconcile an incomplete upload and remove an orphaned **staging** object/part set where safe;
- expose a narrowly authorized provider delete-by-exact-generation primitive only where needed for failed-upload cleanup or a later authorized consumer. Stage 27 does not supply user-facing completed-object deletion policy; Stage 28 defines architecture boundaries only, and a later data-owning stage must approve any actual workflow;
- retrieve/check metadata for the exact finalized provider generation and report a classified dependency failure without exposing credentials.

### State transition proposal

`pending -> available` is the only success transition. Repeating finalization for the same already-accepted generation and verified metadata is idempotent; trying to finalize a different generation or content for an available object is a conflict and must not replace the stored object. Revision `38e000000000` strengthens the Stage 27 SQL invariant: available rows must have a non-null nonnegative size (zero bytes remain valid) and non-empty generation/checksum fields. This closes a PostgreSQL `CHECK`-with-NULL gap; the migration stops if malformed existing available rows need operator repair. Failure/reconciliation states should be added only if their transitions are clear and tested. Pending transfer intents need a bounded capability/attempt lifetime; that expiry is not a Stage 28 retention policy for completed objects.

### Upload flow

1. A trusted internal consumer authenticates upstream, obtains the security context, checks any operation-specific authorization, and requests an intent.
2. In a PostgreSQL transaction, insert the pending metadata record using the internal object ID, authorized tenant/owner, and an internally generated unique staging location. Commit before external transfer; database and provider work do not share a transaction.
3. The provider adapter issues a narrowly scoped upload capability **only after** its chosen safety mechanism ensures a subsequent upload cannot change the bytes WaxPrep later regards as finalized. A regular presigned `PUT` is reusable on some providers and may overwrite the same key. Therefore the implementation must choose and test at least one: immutable provider generation/version pinned in metadata and all downloads; unique staging key plus safe conditional promotion into a distinct final key; or application-mediated upload to a create-only final location. If none is safely supported by the selected provider, direct reusable upload URLs are not acceptable.
4. Transfer streams in bounded memory and enforces configured byte limits. Never buffer an unbounded object in RAM. Multipart/resumable transfer is optional until actual maximum size, network and recovery needs justify it; its complete/abort semantics must be tested if enabled.
5. Finalization obtains trusted provider metadata for the exact uploaded generation, verifies complete state, expected size, and a genuine full-object integrity checksum, then conditionally commits object metadata as `available`. Provider ETag alone is not an integrity checksum. A server-mediated path must compute checksum while streaming; a direct path must use a provider-validated checksum that covers the accepted full object or a documented equivalent.
6. On provider success followed by DB failure, retry must identify the same upload/generation and finalize idempotently. On DB intent followed by provider failure, metadata must remain non-available and the operation must be safe to retry or explicitly abort. Reconciliation handles pending intents/orphan staging bytes without becoming a completed-object retention or archival scheduler.

### Download flow

Authorize exact owner/resource first using metadata and current trusted principal/tenant context. Bind the transfer to the recorded immutable generation (or exact final location after conditional promotion). Issue a bounded read capability or proxy stream; never return a link merely because a caller knows `object_id`. A signed bearer URL cannot necessarily be revoked after issue; if immediate revocation is a requirement, proxy the stream instead of direct signed download. The selected implementation must enforce a policy maximum TTL, with its actual value justified by threat model and provider constraints rather than copied from a vendor maximum.

## 6. Integrity, concurrency and content safety

- Store the claimed checksum algorithm and value distinctly from the provider generation and ETag. Never infer whole-object MD5 from ETag, especially with multipart transfers.
- The implementation must define one canonical whole-object digest for the metadata record or explicitly record a different provider-validated whole-object algorithm. For direct uploads, ensure checksum headers are included in the signed request where supported; test provider-side mismatch rejection. If only per-part/composite values are available, they cannot be silently labelled as a whole-object SHA/MD5.
- Finalize with a database compare-and-set/state check and provider preconditions/version semantics. Concurrent uploads, duplicate finalization, replayed upload grants, interrupted writes and generation mismatch must not mutate the accepted object.
- Content type and filename are attacker-controlled hints. Storage accepts arbitrary bytes without a closed type allowlist at this stage, but it must apply generic configured size/rate/resource limits, use server-generated keys, store objects outside a public webroot/bucket, avoid inline rendering, and never execute or interpret content. Content-specific format detection, malware scanning, CDR, transcription and parsing need separately approved capabilities and real consumers; storage APIs must not pretend a hint verifies content.
- At-rest encryption and region/data residency depend on the actual provider and deployment. Selection must verify private access, TLS, encryption-at-rest controls and NDPA cross-border processing implications with a qualified privacy professional before handling real student data. This is a design gate, not a legal conclusion or a promise of Nigeria-only storage.

## 7. Provider decision gate — no vendor selected

Research shows credible but non-equivalent candidates:

| Candidate | Verified relevant behavior | Why this is not a selection |
|---|---|---|
| Amazon S3 | Presigned URLs are bearer, reusable until expiry; a PUT to an existing key replaces it. SigV4 supports checksum headers. Conditional `If-None-Match` is available for create-only operations, including multipart completion. Multipart uploads remain billable until completed/aborted; returned completed ETag is not necessarily whole-object MD5. | Mature reference option, but no AWS account, region, budget, data-location choice, or hosting decision exists in WaxPrep. |
| Google Cloud Storage | Signed URLs are bearer and generally use XML API; resumable session URI is itself a bearer token. Generation/metageneration preconditions give strong concurrency controls. CRC32C is recommended; XML multipart checksum support differs and preconditions are not supported for XML API multipart uploads. | Strong native generation model, but no GCP account, region, workload or dependency/operations decision exists. |
| Azure Blob Storage | SAS is scoped by resource, permissions and duration; Microsoft recommends Entra-signed user delegation SAS over account-key SAS where possible. Blob uploads may be stream/block operations; concurrency control must be explicit. | No Azure identity/hosting decision or availability of managed identity in WaxPrep's actual deployment. |
| Cloudflare R2 | S3-compatible API but its current compatibility table lists operation-level gaps/feature differences; its presigned URL docs state reuse is allowed, supported methods are GET/HEAD/PUT/DELETE and HTML multipart POST is unsupported. It documents only selected checksum modes and conditional multipart behavior; inspect exact current operation table for each required call. | Compatibility label does not guarantee AWS semantics; no Cloudflare account/location/egress/cost decision. |
| Ceph RGW | S3-compatible object gateway with multipart and conditional features; documentation explicitly describes compatibility as feature/version-specific. | Self-operated deployment adds substantial infrastructure, monitoring, patching and recovery responsibility that WaxPrep has not approved. |

Before choosing one, record: hosting/platform; available managed identity and secret mechanism; region/data-location and transfer basis review; expected/max object sizes; upload/download volume and concurrency; unreliable-network/resume requirement; monthly storage/operation/egress budget; availability and operational ownership; bucket-private/encryption options; deletion/backup ownership; and capability/version/checksum semantics. Compare costs at an explicit workload rather than headline storage price. The task file's Railway integration mention is infrastructure provisioning, not proof that WaxPrep runs on Railway or that a bucket should be created.

### Mandatory provider conformance checks before selection is implemented

The chosen provider + adapter must demonstrate, against an isolated real test bucket/account or an equivalent provider integration environment:

- create private location, no anonymous listing/read/write, and least-privilege server credentials;
- bounded single-object upload/read capabilities, method/key/expiry constraints, expiration and exact required headers;
- whether a URL/session is reusable and what happens if it writes after successful finalization;
- create-only conditional write or immutable version/generation, stable exact-version HEAD/GET, and concurrent conflict semantics;
- whole-object checksum behavior for selected upload type; mismatch rejection; ETag kept separate;
- stream bounded memory; exercise the supported max size and multipart/resumable path if required;
- finalize only when upload complete; retry/finalize races are idempotent; provider failure/uncertain response recovery;
- abort/cleanup of abandoned multipart/staging data (only temporary incomplete operations, not retention/deletion of completed objects);
- safe disposition, private caching and no exposure of provider credentials;
- operational cost/region/encryption settings and logs do not disclose signed capabilities.

Mocks/unit tests are appropriate for contract branches, but do not count as proof of provider semantics. A skipped provider integration job is not evidence. Do not add long-lived live cloud credentials to ordinary local tests or share a permanent public bucket. If CI uses provider credentials, scope them to a dedicated disposable test bucket with cleanup, least privilege and an explicit required check.

## 8. Ownership of code and data

The initial control-plane slice follows these package responsibilities, reviewed against existing `docs/ARCHITECTURE_BOUNDARIES.md` and `.importlinter`: 

| Responsibility | Owner/boundary |
|---|---|
| `waxprep.storage` | Provider-neutral object values and metadata/provider capability protocols; no provider or SQLAlchemy imports |
| Ownership/state metadata and PostgreSQL persistence | `waxprep.database.object_schema` and `PostgresObjectMetadataRepository`; Alembic remains in the existing single root migration stream |
| Byte transfer, provider generation and signed capability | Deferred until a provider is selected; later one concrete adapter, no SDK leakage into application/domain |
| Adapter selection | Existing `CompositionRoot`; no second container, vendor registry or module scanning |
| Client-facing feature/API/channel | Not in Stage 27 without an existing authorized consumer and approved endpoint/auth design |
| Lifecycle | Existing `ApplicationLifecycle`; no second storage manager/lifecycle system. Add a provider client resource only if it has a real lifecycle to own. |

The first implementation needs a real consumer boundary, not a generic CRUD framework. If no real caller can be identified, stage review must narrow implementation to the metadata/provider capability's genuinely authorized use and document what remains a seam rather than inventing a student upload endpoint.

Metadata tables containing tenant-owned object rows must apply resource-level owner checks plus Stage 26's database scope. The object-owning migration must include applicable table-level RLS/policies and constrained runtime privileges, then test with a non-owner, non-superuser, `NOBYPASSRLS` role on PostgreSQL 18/19. Current Stage 26 GUC limitations still apply: a custom scope setting is not authentication or a boundary against arbitrary SQL/compromised application code.

## 9. Explicit exclusions

- Choosing or provisioning a cloud bucket/account or adding credentials.
- Selecting a provider before deployment/workload/data-location/budget facts are known.
- Student-facing upload/download routes, auth provider, UI, messaging integration, identity verification, quota/billing service, generic admin console, or access-sharing/teacher roles.
- Closed object type catalogues, required MIME/extension lists as storage semantics, parsers, malware engines, CDR, model/AI processing or document interpretation.
- Storing arbitrary bytes in PostgreSQL; a filesystem provider as production durability; a new microservice, broker or provider registry.
- Completed-object retention, deletion/erasure policy, archival, and lifecycle expiration remain undecided by Stage 28's architecture-only deliverable; a later approved data-owning stage must define actual rules. Backup/restore/DR is Stage 69 / operations. Stage 27 may abort incomplete multipart uploads and clean temporary staging left by failed intents as bounded operational recovery only.
- Public download links or immediate revocation claims for already-issued bearer URLs.

## 10. Acceptance criteria for the remaining Stage 27 implementation

The initial control-plane slice is being implemented separately. Remaining Stage 27 work must be separately reviewed after the provider and deployment decisions are approved. At minimum it must:

1. use one real selected provider behind a minimal provider-neutral capability and existing composition/lifecycle boundaries, with no provider SDK imports in application/domain code;
2. introduce only the metadata schema and fields needed for object ownership, pending/available state, location/generation, verified size/checksum and optional untrusted descriptive hints;
3. define and test tenant + owner authorization on every read/modify/finalize/download operation; a known object ID never authorizes access;
4. protect metadata with least-privilege grants and reviewed RLS/row policies using non-owner PostgreSQL 18/19 test credentials, as applicable under Stage 26;
5. enforce unguessable internal storage keys, private provider access, HTTPS, bounded signed grants, secret redaction, safe download disposition, and no permanent client credentials;
6. prove finalized bytes cannot be replaced through a replayed old upload capability; record and fetch the exact provider generation or use an equivalent verified staging/promotion strategy;
7. prove checksum/size validation, ETag distinction, idempotent finalization/retry, concurrency races, missing objects, failed upload/finalize and pending/orphan recovery;
8. stream with bounded memory and enforce a reviewed maximum size; enable multipart/resumable only if workload evidence calls for it and test complete/abort behavior;
9. run contract/unit/adversarial tests, PostgreSQL 18/19 integration, and real selected-provider conformance tests; all line/branch coverage, static/security/docs gates and exact-final-commit hosted acceptance remain mandatory;
10. update authoritative design, migration, settings, tests and README/docs index documents in the same implementation PR. Do not claim product authentication, production role provisioning, legal compliance, at-rest encryption or disaster recovery unless implemented and independently evidenced.

## 11. Review gates still unresolved

Implementation must stop for explicit review on each decision that cannot be derived from the repository:

1. Initial real consumer and initial authorization rule: owner-only is this draft's default; no school/teacher/group sharing.
2. First provider/account/region based on the infrastructure and cost facts in §7.
3. Direct signed transfer versus application-proxied streaming; reusable capability threat, available immutable-generation/promotion semantics, user network constraints and acceptable TTL.
4. Supported object size, streaming and resumable/multipart thresholds; no universal limits invented here.
5. Checksum algorithm/encoding and provider-validated whole-object semantics.
6. Pending-intent/reconciliation command or service cadence; no completed-data policy or lifecycle mechanism is implied by Stage 28.
7. Privacy professional review of region, controller/processor relationship, child-data processing, vendor contracts and transfer basis before real student bytes are accepted.

The specification is approved as the provider-neutral Stage 27 design. The unresolved items in this section still gate the provider-specific adapter and any real bucket/account provisioning. This approval is not an implementation, provider commitment, production design certification, DPIA or legal opinion.

## 12. Research sources (official / primary)

- AWS [presigned URLs](https://docs.aws.amazon.com/AmazonS3/latest/userguide/using-presigned-url.html): time-limited bearer capability, reusable URL, same-key upload replaces object, credential-dependent expiry, SigV4 checksum headers.
- AWS [conditional writes](https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-writes.html): `If-None-Match`/`If-Match`, conditional create/update behavior and multipart completion conditions.
- AWS [object integrity checksums](https://docs.aws.amazon.com/AmazonS3/latest/userguide/checking-object-integrity.html): checksum algorithms and provider validation; ETag is not a general full-object digest.
- AWS [multipart upload](https://docs.aws.amazon.com/AmazonS3/latest/userguide/mpuoverview.html): initiate/parts/complete/abort, checksum type, incomplete parts remain billable until completion or abort, ETag is not necessarily MD5.
- Google Cloud [signed URLs](https://docs.cloud.google.com/storage/docs/access-control/signed-urls): bearer access, URL API scope/expiry, resumable session URI is itself a bearer token.
- Google Cloud [request preconditions](https://docs.cloud.google.com/storage/docs/request-preconditions): generation/metageneration concurrency conditions and limitations by API/multipart operation.
- Google Cloud [checksum validation](https://docs.cloud.google.com/storage/docs/data-validation): CRC32C/MD5 support, server-side validation and upload-type differences.
- Microsoft [user-delegation SAS for Python](https://learn.microsoft.com/en-us/azure/storage/blobs/storage-blob-user-delegation-sas-create-python): resource/permission/time scope, Entra-signed preferred approach, SAS remains bearer and requires revocation plan.
- Microsoft [conditional blob headers](https://learn.microsoft.com/en-us/rest/api/storageservices/specifying-conditional-headers-for-blob-service-operations) and [upload guidance](https://learn.microsoft.com/en-us/azure/storage/blobs/storage-blob-upload): conditional requests, block/stream upload, explicit concurrency handling.
- Cloudflare [R2 presigned URLs](https://developers.cloudflare.com/r2/api/s3/presigned-urls/) and [S3 compatibility matrix](https://developers.cloudflare.com/r2/api/s3/api/): presigned URL reuse/methods/expiry and operation-level feature gaps. Re-check before implementation; provider docs change.
- Ceph [RADOS Gateway S3 Object Operations](https://docs.ceph.com/en/latest/radosgw/s3/objectops/): reference to S3-like operations; `latest` is a moving development doc, not a version-pinned compatibility guarantee.
- [Nigeria Data Protection Act 2023](https://ndpc.gov.ng/wp-content/uploads/2024/03/Nigeria_Data_Protection_Act_2023.pdf), sections 41–43: cross-border transfers require an applicable adequacy or statutory basis and the basis must be recorded; this specification does not decide WaxPrep's legal role or transfer basis.
- OWASP [File Upload Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html): authorization, size controls, generated names, untrusted content type, safe storage and defense-in-depth.
- Repository authorities: [`DATABASE_ARCHITECTURE.md`](DATABASE_ARCHITECTURE.md), [`DATABASE_MIGRATIONS.md`](DATABASE_MIGRATIONS.md), [`DATA_ACCESS.md`](DATA_ACCESS.md), [`IDENTITY_AND_TENANCY.md`](IDENTITY_AND_TENANCY.md), [`DATA_SECURITY_AND_PRIVACY.md`](DATA_SECURITY_AND_PRIVACY.md), [`ARCHITECTURE_BOUNDARIES.md`](ARCHITECTURE_BOUNDARIES.md), [`ENGINEERING-STANDARDS.md`](ENGINEERING-STANDARDS.md).
