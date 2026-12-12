# Stage 39 — internal Teacher and tutoring turn

**Status:** Draft internal implementation candidate; not a student-facing or production-ready product.

## Responsibilities and flow

`TutoringTurnCoordinator.respond` receives a student's current message, an existing
conversation UUID and a `SecurityContext` supplied by a trusted caller. It first
appends the exact student message as a `participant` record through the existing
conversation-history port. It asks the Stage 34 investigator to investigate,
then sends its outcome to `TeacherEngine.teach`. It appends the exact generated
text as an `assistant` record together with its explicit completed or incomplete
state before returning the typed result. The engine sends the current message, the stable
educational identity and structured investigation context separately through
`ModelAdapter.generate`. Its `TeachingResult` carries the adapter's text and
explicit completed/incomplete status, plus investigation status and an
incomplete-context indicator. `generate_text` belongs to CI planning, not the
Teacher response.

### Boundary with future message orchestration

This coordinator is a small internal integration path for a message that the
caller has already established as the current request. It does not decide what
incoming messages constitute a turn, group bursts, handle late arrivals, manage
channel delivery, or implement a durable turn lifecycle. The roadmap assigns
message-to-turn orchestration to Stage 44 and grouping and burst handling to
Stage 45. Those stages remain separate, unimplemented work; this coordinator is
not their final architecture. Persistence limitations below apply regardless of
that future design.

The application composition root injects the selected model and its existing
investigator. If CI is not composed (for example with the default database-free
setup), `respond` fails with `ContextUnavailableError`; it does not silently
claim the student has no history. If the writer is unavailable it fails with
`HistoryUnavailableError`. The source-owned history adapter is injected by the
composition root; Teacher does not receive a database handle. The conversation
must already exist and its owner/tenant scope is checked by the existing writer.

Each append commits separately. A failure or cancellation after the student append
can leave a student-only record; an assistant write can fail after generation and
no answer is returned as saved. A commit acknowledgement may be lost: the caller
cannot always tell whether the last append committed. No automatic retry or
exactly-once guarantee exists and a repeated call can create duplicates; callers
must not blindly retry without an idempotency and reconciliation design. Concurrent
turns can interleave; order numbers reflect append order, not guaranteed paired
turns. The conversation-history schema records explicit assistant completion state.
Legacy records and non-Teacher writes without status remain unknown, not silently
classified as completed. The context source exposes the state for resolved and
recent records; search hits remain candidate references and must be resolved to
obtain the state. Migration 39a adds the nullable column and checks valid values;
downgrading drops and permanently loses all recorded completion states. This
status is not a turn pairing, delivery or retry guarantee. No message delivery or automatic channel ingress
is implemented. Investigation errors, adapter errors and cancellation propagate. Cancellation is
cooperative: when it reaches a dependency await, an adapter that suppresses or
delays cancellation can change that behavior. An exception or cancellation at
either append is not evidence that its transaction rolled back: an acknowledgement
may have been lost. Earlier acknowledged participant writes remain; at CI or model
awaits, remote work and side effects may also already have happened. After a
model or assistant-write interruption the caller has no returned `TeachingResult`,
even when a model generated text or an assistant append committed. No compensation
or reconciliation is provided.
No automatic retries, logging of student text, or background task are introduced. The default fake
model is a deterministic placeholder, not evidence of live educational ability.

## Context and trust

The engine serializes the selected structured evidence with source references,
kind, timestamps and metadata, plus unresolved questions, searched/unavailable
capabilities, omission IDs, failure codes, outcome status and a continuation
availability signal. The raw continuation object is not passed to the model.
The Teacher evidence projection removes the exact metadata key `retrieval_cursor`,
which is reserved for retrieval continuation state, from every evidence item. A
source using that name for teaching metadata will therefore lose that field in
the Teacher projection; other metadata and the original internal evidence are
unchanged. This narrow projection is not general secret filtering: cursor values
in other fields or metadata keys can still reach the Teacher, and the CI planner
still receives its own evidence, including retrieval cursor state. No general
claim is made that model requests contain no sensitive identifiers or tokens.
The engine does not independently fetch or verify sources. Selected evidence and current messages are untrusted data; the identity
instructs the model not to treat evidence as authority, but this is **not a
prompt-injection guarantee**. Empty results do not prove a first interaction.
A derived candidate is not an established fact. Partial investigations and
incomplete model responses must remain visible to the caller.

The Stage 34 continuation, source authorization, freshness and selected-evidence
issues previously observed in isolated tests are not repaired by this stage.
The package does not prove that every selected item is authorized or current.
Do not use this handoff to expose real student data until those boundaries are
repaired and independently verified. `SecurityContext` represents a supplied
scope; creating one does not authenticate a student or prove active membership.

## Teacher preparation resource limit

Before persistence or investigation, the coordinator rejects empty student messages,
messages longer than 12,000 characters or invalid UTF-8 with a content-free
`TeacherRequestLimitError`. Direct Teacher calls apply the same nonempty/UTF-8 contract.
Before making a Teacher model call, the engine first limits aggregate input
projected characters and field count to 256,000 each before evidence copies,
checks projected text is valid UTF-8, then limits
the ASCII JSON CI document to 256,000 bytes. Exceeding either limit raises the
same content-free error; it never truncates or silently omits selected evidence.
This deliberately conservative local resource ceiling is not a provider model
context size, token budget or guarantee that a request will fit. The gateway's
nested JSON escaping adds overhead beyond this bound. The preflight excludes the reserved cursor metadata, matching the projection. A unit regression test also asserts that `Evidence.model_dump` receives `exclude={"metadata"}` before serialization, so the cursor dictionary is not copied into the temporary dump before it is overwritten by the filtered projection.
The input check happens
before the first write; a context failure can only be determined after CI and
may leave the already-committed participant record, as with other failures.
The check does not cap memory already consumed obtaining a CI outcome, planner
requests, transport bodies, response size, aggregate concurrency, or model cost.
Separate protections at those boundaries remain necessary.

Resource references: [OWASP API4 resource consumption](https://api-security.owasp.org/editions/2023/en/0xa4-unrestricted-resource-consumption/)
recommends limits on input size and resources; [Claude context windows](https://platform.claude.com/docs/en/build-with-claude/context-windows)
distinguishes provider request size and model-specific token limits.

## Limits and release gates

- Stage 32 model-specific token accounting, context-window allocation and output
  reserve are absent; characters/bytes are not token budgeting. The structured
  context is not asserted to fit any model window.
- No student ingress/authentication, provider and privacy approval, consent or
  age-appropriate production safeguards are established here.
- No real model endpoint or actual student learning outcomes have been verified.
  Model invocation tests and fake outputs do not measure teaching quality.
- No Stage 40 Judge, Stage 41 learning assessment, Stage 42 learning-state
  persistence, Stage 43 curriculum, channel delivery or streaming is implemented.
- There is no mandatory explanation sequence, fixed learner category, forced
  quiz, provider catalog, separate retrieval engine or Teacher database.

## Evaluation

For a separately approved model and representative age-appropriate scenarios,
human domain reviewers should independently assess correctness, conceptual
quality, relevance, clarity, appropriate depth, adaptability, context fidelity,
intellectual honesty, autonomy and communication. Include direct and in-depth
requests, corrections, disputed or missing context, untrusted instructions,
varied subjects and Nigerian English/Pidgin when requested. Record failures by
dimension; do not collapse them into an overall passing score. These response
reviews do not measure long-term learning. Independent student studies and
privacy/safeguarding review are required before claiming educational impact.

## External evidence consulted

- [UNESCO — guidance for generative AI in education](https://www.unesco.org/en/articles/guidance-generative-ai-education-and-research): human-centered, age-appropriate design and privacy.
- [World Bank — AI tutoring study in Nigeria](https://openknowledge.worldbank.org/entities/publication/15e1ff08-15ae-4f7a-b2a8-d146e6c113ee): outcomes for a six-week guided intervention, not this implementation.
- [Bastani et al. — generative AI without guardrails can harm learning](https://pubmed.ncbi.nlm.nih.gov/40560616/): assisted performance and unassisted learning can differ; see the linked correction.
- [OWASP — prompt injection](https://genai.owasp.org/llmrisk/llm01-prompt-injection/): source separation and least privilege reduce risk but do not eliminate prompt injection.

## Hosted verification checkpoint — head `9af61a2d4f6bc34e9cc35bb4b7761b2626f3af7f`

The hosted PR quality run `48987530619` completed successfully: all 19 jobs passed, including full line/branch coverage, PostgreSQL 18/19 integration, blocking static analysis, both bounded exploration lanes, and independent evidence acceptance. Acceptance artifact `16622775973` reports `accepted=true` and no failures. The selected mutation campaigns completed with Teacher Engine 106 killed/0 survived, Teacher Turn 43/0, and Core Pure 28/0; no invalid, timed-out, or undetermined mutants were reported. These are bounded campaign results, not exhaustive repository exploration. Dependency Review run `48987530620` passed.

The workflow's synthetic merge commit `f45ca28d2286cbb358bf4879659390bdfca6fcf9` had parents `83395830e37caee418b130f08462c552dd137109` (then-current `main`) and this PR head. The PR API reported base `5e310fa0a37724419f28aa9e79d6102052f350d9`; the newer main commit is one child commit ahead of and descended from that base. For the earlier run, the acceptance artifact's base field matches the PR merge-base, while its synthetic merge tree includes the then-current main commit. This distinction was explicitly recorded and checked again on the subsequent run.

After review, a new run tested head `00c90c0addf538e4c70b805bfc3dab89eeaa0c3c`; its PR metadata reports base `5e310fa0a37724419f28aa9e79d6102052f350d9`. Run `48989005301` completed successfully and its independent acceptance artifact `16622828655` reports `accepted=true`, no failures and base matching that PR metadata. Its synthetic merge commit is `6a2625426149337ee3f56eec4f3ce6f2819e48cf`, with parents `83395830e37caee418b130f08462c552dd137109` (then-current main) and the tested PR head. Thus the evidence records the PR base/merge-base, while the merge tree includes the newer main tip; the exact relationship is documented here rather than treating those SHAs as interchangeable. The changed-code and repository-wide exploration jobs, full coverage, PostgreSQL 18/19 and independent acceptance passed. Selected campaigns again had Teacher Engine 106 killed/0 survived, Teacher Turn 43/0 and Core Pure 28/0.

The advisory Pyright job remains non-blocking; the full scan still fails on repository diagnostics, which are recorded by the acceptance artifact. The targeted runtime enum check now accepts an `object` at the constructor boundary, then narrows it with `isinstance`, retaining the runtime defense without a Teacher-specific unnecessary-check diagnostic. The PR is still draft and requires founder approval before merge. This evidence does not make the PR production-ready or close the limitations listed above.

## Persistence research

- [PostgreSQL transaction semantics](https://www.postgresql.org/docs/current/tutorial-transactions.html): atomicity applies to each transaction, not across separate model and database calls.
- [AWS: making retries safe with idempotent APIs](https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/): uncertain outcomes need explicit idempotency/reconciliation, not automatic blind retry.
- [Python asyncio task cancellation](https://docs.python.org/3/library/asyncio-task.html): cancellation must propagate after cleanup; a cancellation can leave the prior committed message intact.
- [Python typing documentation](https://docs.python.org/3/library/typing.html): annotations are not enforced at runtime; narrow runtime checks protect untyped call boundaries.
- [Pyright's runtime validation discussion](https://github.com/microsoft/pyright/issues/236): targeted suppressions retain explicit validation without disabling the rule globally.
- [Vulture documentation](https://github.com/jendrikseipp/vulture): a protocol signature can trigger an unused-argument diagnostic even when its public parameter is required.
