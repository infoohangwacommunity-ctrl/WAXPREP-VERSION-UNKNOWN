# Documentation Integrity Audit — Initial Findings

**Status:** Independent review record; non-authoritative.
**Date:** 2026-12-03
**Authority:** This report records observations and proposed work only. Validate each claim against accepted code, tests and executable configuration; it does not supersede repository policy or subsystem design documents.

The original root-level filename was `the task`. It is preserved below as received, except for this classification note.

---

Worked for 8m 2s

Guy, I understand exactly what you're trying to achieve now. And honestly, I think this is an important point in WaxPrep's development.

You're not simply asking us to arrange some Markdown files or make the README look beautiful.

You're asking us to make the repository understandable, self-explanatory, traceable and maintainable, even when the person entering it knows nothing about the conversations that produced it.

Imagine a new coding agent joins WaxPrep tomorrow. It should be able to enter the repository, understand what has already been built, understand why it was built that way, identify what belongs to its assigned stage, know which documents govern its work, and understand what must be updated before it finishes.

It shouldn't have to guess.

And it shouldn't be able to read an outdated document and confidently implement something that contradicts the actual architecture.

That's the problem we're investigating.

I've started with the canonical repository, `WAXPREP-VERSION-UNKNOWN`, on `main`. I haven't changed anything. This is our discussion and audit, not an implementation task for your team.

I want to explain what I've discovered so far.

### 1\. What I found when I entered the repository

I retrieved the repository's current tree, examined its latest commits and pull requests, inspected the documentation structure, read the main governance documents, examined the Stage 16–20 reports, inspected the latest CI changes, and used the source-code dependency graph to investigate architectural relationships.

Here is the actual scale:

### 322

Tracked repository files

### 214

Python files

### 63

Markdown/text documents

### 105

Production Python files

### 58

Documents under docs/

Commit history

### 186

Commit records retrieved, spanning November 8 to December 3, 2026.

One important distinction: I retrieved the complete 186-entry commit listing, but I haven't individually examined the diff of every historical commit. I've concentrated detailed diff inspection on the latest work and important architectural milestones. I won't pretend that every historical source line has already been audited.

The repository has several documentation locations:

* Root-level documentation.

* `docs/`

* `docs/archive/`

* `docs/security/`

* `docs/superpowers/plans/`

* `docs/superpowers/specs/`

* Documentation inside `tests/` and `contracts/`.

* Documentation embedded inside Python modules, classes and functions.

* Hidden configuration and workflow files that also define actual repository behaviour.

And there are two particularly unusual files sitting directly at the repository root:

`the task`

`review from my team`

These are not ordinary source files. They contain substantial written material, but they aren't properly presented as part of the documentation structure.

We'll return to those.

### 2\. Something important: you already have documentation governance

This surprised me a little.

You may feel that the repository has no proper documentation rules, but that's not entirely true.

Your team has already created several documents intended to solve precisely the problem you're describing.

The problem is that the documents themselves aren't consistently maintained, and the policies aren't adequately enforced.

Let me explain.

First: AGENTS.md

[Read AGENTS.md](https://github.com/infoohangwacommunity-ctrl/WAXPREP-VERSION-UNKNOWN/blob/bb3ef1408c064d8c5fe504614a18e622a9cf9b75/AGENTS.md?utm_source=chatgpt.com)

This is already the repository-wide working agreement.

It tells coding agents:

* Which repository is canonical.

* Which branch is active.

* What documents they must read.

* How to respect architectural boundaries.

* How to avoid implementing future stages.

* How to maintain open-world extensibility.

* How to review documentation.

* How to test and verify their work.

* What their completion report must contain.

And look at something particularly important.

Section F already says documentation is part of the task.

It explicitly includes:

* Markdown documents.

* The root README.

* `tests/README.md`.

* Source-code docstrings.

* Source-code comments.

It also says the documentation-impact statement in the PR template is mandatory.

That's almost exactly what you just described.

Second: ENGINEERING-STANDARDS.md

[Read Engineering Standards](https://github.com/infoohangwacommunity-ctrl/WAXPREP-VERSION-UNKNOWN/blob/bb3ef1408c064d8c5fe504614a18e622a9cf9b75/docs/ENGINEERING-STANDARDS.md?utm_source=chatgpt.com)

This document already contains your open-world philosophy.

It says developers must not assume that the currently known providers, channels, adapters, tools, jobs or recurrence strategies are the permanent universe of the application.

It also explicitly prohibits:

* Hardcoding future providers.

* Creating unnecessary registries.

* Building speculative frameworks.

* Adding unused extension hooks.

* Implementing future providers merely to demonstrate extensibility.

* Creating abstractions without a present requirement.

It even explains that extensibility does not mean creating a registry for everything.

An abstraction must have a present responsibility and a real consumer.

That's important because I don't want us to create another document repeating the same philosophy.

Third: DOCUMENTATION_GOVERNANCE.md

[Read Documentation Governance](https://github.com/infoohangwacommunity-ctrl/WAXPREP-VERSION-UNKNOWN/blob/bb3ef1408c064d8c5fe504614a18e622a9cf9b75/docs/DOCUMENTATION_GOVERNANCE.md?utm_source=chatgpt.com)

This is particularly relevant.

It already establishes:

* Documentation ownership.

* Authoritative versus historical documents.

* Implemented, supported, deferred and planned labels.

* Same-PR documentation updates.

* Source-code comments and docstrings.

* Archive management.

* Internal link requirements.

* Conflict resolution.

* Documentation authority and precedence.

For example, it says an implementation report must not become a second source of truth for current architecture.

Instead, it should preserve what happened historically and link to the current architectural document.

That's exactly how a professional engineering repository should work.

My conclusion so far: We don't need to invent documentation governance from zero. We need to examine why the existing governance isn't consistently reflected in the actual repository.

And I have found evidence of that problem.

### 3\. The first major problem: the documentation index is incomplete

[Open the documentation index](https://github.com/infoohangwacommunity-ctrl/WAXPREP-VERSION-UNKNOWN/blob/bb3ef1408c064d8c5fe504614a18e622a9cf9b75/docs/README.md?utm_source=chatgpt.com)

Your `docs/README.md` is supposed to be the central directory.

Its introduction makes a strong statement:

Every active document under `docs/` should be listed there.

I checked the actual directory against the index.

There are 58 Markdown documents under `docs/`, including the index itself.

However, four documents under `docs/superpowers/` are missing from the index:

* Phase 3 property-based testing implementation plan.

* Phase 4 stateful testing implementation plan.

* Phase 3 property-based testing design.

* Phase 4 stateful testing design.

These aren't insignificant documents.

They contain architectural intentions, implementation decisions, testing requirements and review instructions.

Imagine a coding agent enters the repository and looks at the documentation index.

It won't discover those four documents through the central navigation system.

That's precisely the problem you described.

The interesting thing is that the index's existing links resolve correctly. The issue isn't primarily broken links. It's incomplete document registration.

There is another problem.

The index describes Phase 6 mutation testing as local-only and non-blocking.

It describes Phase 8 fuzzing as non-blocking.

It also describes Phase 9 exploration as non-blocking.

But the latest Phase 10 implementation integrates these exploration mechanisms into required CI acceptance lanes.

The documentation index has not caught up with the actual implementation.

This is not just an arrangement issue.

It's an architectural communication problem.

### 4\. The second major problem: some documents are now contradicting the implementation

This is where things become more interesting.

I examined the latest Phase 10 work because it is the most recent major implementation.

Your team merged PR #38.

[PR #38 — Continuous per-commit exploration acceptance](https://github.com/infoohangwacommunity-ctrl/WAXPREP-VERSION-UNKNOWN/pull/38?utm_source=chatgpt.com)

It implemented continuous exploration in CI.

But some documents were left behind.

Example A: Phase 6 mutation testing

Open:

[PHASE_6_MUTATION_TESTING_PILOT.md](https://github.com/infoohangwacommunity-ctrl/WAXPREP-VERSION-UNKNOWN/blob/bb3ef1408c064d8c5fe504614a18e622a9cf9b75/docs/PHASE_6_MUTATION_TESTING_PILOT.md?utm_source=chatgpt.com)

At the beginning, it still describes mutation testing as:

* Local-only.

* No CI integration.

* No acceptance policy.

Further down, however, it acknowledges that the later CI adoption removes a redundant mutation in `extract_keywords()`.

It also says the CI environment remains unchanged in places where the new workflow now installs and executes the mutation tool.

So the same document contains statements that no longer agree with each other.

This is precisely the type of problem that can confuse a future coding agent.

Example B: Phase 8 fuzzing

[PHASE_8_FUZZING_PILOT.md](https://github.com/infoohangwacommunity-ctrl/WAXPREP-VERSION-UNKNOWN/blob/bb3ef1408c064d8c5fe504614a18e622a9cf9b75/docs/PHASE_8_FUZZING_PILOT.md?utm_source=chatgpt.com)

This one is even clearer.

It still says Atheris does not run in CI.

But Phase 10 now installs the fuzzing extra and runs Atheris in the repository-wide and changed-code exploration lanes.

The distinction should be:

The normal development dependency installation doesn't automatically install Atheris.

However, the dedicated CI exploration jobs install it and execute the reviewed campaigns.

Those are two different things.

The document currently doesn't explain that distinction.

Example C: Phase 10 implementation report

[STAGE_10_PHASE_10_REPORT.md](https://github.com/infoohangwacommunity-ctrl/WAXPREP-VERSION-UNKNOWN/blob/bb3ef1408c064d8c5fe504614a18e622a9cf9b75/docs/STAGE_10_PHASE_10_REPORT.md?utm_source=chatgpt.com)

This is one of my strongest findings.

The report still says:

"Implementation under review."

It also says the exact-commit CI and merge record are not yet available.

But PR #38 has already been merged.

And I checked the actual GitHub results.

Verified on main

The latest main commit is `bb3ef140`.

The post-merge CI run is [CI run 47072468306](https://github.com/infoohangwacommunity-ctrl/WAXPREP-VERSION-UNKNOWN/actions/runs/47072468306?utm_source=chatgpt.com).

Its 20 check runs completed successfully, including:

* Quality Gate.

* Full coverage gate.

* Changed-code exploration.

* Repository-wide exploration.

* Integration tests.

* Architecture tests.

* Independent CI Acceptance.

* Supply-chain verification.

The independent acceptance check succeeded.

Yet the implementation report still says the merge hasn't happened.

That's a documentation defect.

It should contain the actual PR, head commit, merge commit and post-merge CI evidence.

This is exactly why documentation updates must happen immediately after implementation and acceptance.

Otherwise, the implementation is finished, but the repository continues telling people that it isn't.

### 5\. The third major problem: the architecture document needs serious attention

This is probably the most important document I want us to discuss.

[ARCHITECTURE_BOUNDARIES.md](https://github.com/infoohangwacommunity-ctrl/WAXPREP-VERSION-UNKNOWN/blob/bb3ef1408c064d8c5fe504614a18e622a9cf9b75/docs/ARCHITECTURE_BOUNDARIES.md?utm_source=chatgpt.com)

The document is marked authoritative.

That means coding agents are expected to trust it when deciding where code belongs.

However, it still carries substantial material from the original Stage 03 architecture.

It begins with an older architectural picture involving:

* Core.

* Registries.

* Adapters.

* Messaging.

* Composition.

It subsequently adds material for the newer architecture:

* Stage 16 lifecycle.

* Stage 18 composition.

* Stage 19 background execution.

* Stage 20 scheduling.

The problem isn't that historical explanations exist.

The problem is that the document doesn't read like one coherent, current architectural map.

It reads partly like an original architecture proposal that was progressively expanded as the project developed.

Consider what happened to WaxPrep.

Initially, you established the basic package boundaries.

Then you introduced lifecycle ownership.

Then typed contracts.

Then dependency injection and composition.

Then background execution.

Then scheduling.

These additions changed the actual architectural picture.

The architecture document should communicate the resulting system, not force someone to reconstruct it by reading several historical additions.

There are also older examples and explanations that need checking against the current standards.

For instance, `src/waxprep/core/pure.py` still has a module docstring referring to Stage 03 and says the functions can be combined by services or adapters.

But your current engineering standards prohibit adapters from depending on core.

That's a contradiction between documentation inside the code and the current architectural rules.

It may look small, but this is exactly the kind of thing a coding agent can interpret incorrectly.

I would give this document high priority.

It needs to be rewritten around the current architecture, with the old architectural evolution preserved as historical context where useful.

Not simply have another section appended.

### 6\. Another issue: the repository's own documentation numbers don't agree

I checked `.importlinter`.

It currently contains 11 architectural contracts.

However:

* The root README says there are 10 contracts.

* The PR review checklist says there are 10 contracts.

* The latest Phase 10 implementation report records 11 contracts.

That's a small example, but it demonstrates something bigger.

When one document says 10 and another says 11, which one should a new developer believe?

The actual configuration is the evidence.

The documents need to reflect that configuration.

This should become a normal part of documentation review: whenever an executable configuration changes, search for every document that describes its behaviour.

The same applies to:

* Python versions.

* Test counts.

* Coverage requirements.

* CI jobs.

* Import boundaries.

* Dependencies.

* CLI commands.

* Configuration variables.

* Package responsibilities.

### 7\. The root of the problem: documentation governance isn't sufficiently enforced

Now, this is where I think we've identified the underlying weakness.

Your repository has documentation rules.

Your repository has a PR template.

Your repository has a review checklist.

Your repository has a documentation index.

But does the quality gate actually verify that documentation is correct?

I investigated this through the actual CI implementation.

The answer is that the current system does not provide comprehensive documentation verification.

For example, the repository's inventory implementation explicitly says Markdown doesn't receive a documentation-link verification method because there is no Markdown/link checker in the repository.

Even more interestingly, there is a regression test that prevents the repository from claiming that a `DOC_LINK_CHECK` exists when no corresponding command actually runs.

That's good honesty from the engineering perspective.

But it also exposes the missing capability.

Currently, the following things aren't automatically verified by the existing CI:

* Whether every active document is registered in `docs/README.md`.

* Whether documentation links across the entire repository resolve.

* Whether a document marked authoritative actually agrees with current implementation.

* Whether an old stage description has become misleading.

* Whether a source-code docstring describes obsolete behaviour.

* Whether the PR's documentation-impact statement is meaningful.

* Whether an implementation report was updated after merging.

The PR template asks for documentation impact.

The review checklist asks reviewers to inspect documentation.

AGENTS.md tells agents to update affected documentation.

But those are primarily process expectations, not comprehensive automated enforcement.

That's the distinction.

You have a documentation policy. You don't yet have a complete mechanism that protects the policy from being overlooked.

I wouldn't recommend building another giant quality framework just for documentation.

A proportionate approach would be to introduce a small number of useful checks:

* Verify internal documentation links.

* Verify the active documentation index against actual Markdown files.

* Identify documents whose status metadata is missing or inconsistent.

* Make the PR documentation-impact declaration an explicit completion requirement.

* Require a repository-wide reference search for changed architectural concepts.

* Require reviewers to inspect source-code comments and docstrings in the changed area.

The system should catch mechanical mistakes automatically.

Human review should remain responsible for deciding whether the explanation is architecturally truthful.

### 8\. The two unusual files at the repository root

I don't want to overlook these because they illustrate the scattered-documentation problem.

The file called `the task`

It's approximately 84 KB.

It contains a substantial engineering specification for behavioural assurance, testing, exploration and CI.

It is currently presented as a proposed specification.

But significant parts of that proposal have already been implemented through Phases 3–10.

It needs a proper document identity, status and location.

It should be possible to determine:

* What the original proposal required.

* Which parts have been implemented.

* Which requirements were modified.

* Which requirements were deferred.

* Which parts remain future work.

We shouldn't erase the original specification because it provides historical reasoning.

We should make its current status unmistakable.

The file called `review from my team`

It's approximately 45 KB.

It contains a conversational review and explanation of the testing work.

This is valuable source material, but it isn't presented as a formal engineering document.

A future coding agent shouldn't mistake a conversation or review transcript for an authoritative architecture specification.

We need to distinguish between:

* Engineering decisions.

* Approved specifications.

* Implementation reports.

* Independent reviews.

* Historical discussions.

* Raw research material.

They can all be preserved.

They just shouldn't have the same authority.

### 9\. The README needs a different responsibility

[Open the current README](https://github.com/infoohangwacommunity-ctrl/WAXPREP-VERSION-UNKNOWN/blob/bb3ef1408c064d8c5fe504614a18e622a9cf9b75/README.md?utm_source=chatgpt.com)

Your README already does some good things.

It identifies WaxPrep.

It explains that the engineering foundation is implemented while the tutoring product itself isn't.

It links to the documentation index and AGENTS.md.

It has a current implementation status section.

Those are useful.

But it is also carrying too much operational material.

For example, it has a substantial section about main-branch protection, including detailed explanations of administrator access and direct pushes.

You've previously made it clear that branch protection isn't something you want dominating the project's engineering discussions.

I agree that the README should not be dominated by it.

The README should primarily answer:

What is WaxPrep?

What has actually been implemented?

What has deliberately not been implemented?

How is the repository organised?

Where should I go to understand the architecture?

What must I read before contributing?

It should provide direct entry points to the foundational documents.

For example:

* AGENTS.md.

* Engineering Standards.

* Architecture Boundaries.

* Documentation Governance.

* Contributing Guide.

* PR Review Checklist.

* Testing Reference.

* CI Acceptance Policy.

* Documentation Index.

The full technical details belong in their respective documents.

The README should be the entrance to the house, not the entire house.

### 10\. Understanding Stage 20 and the later phases

There is something I want to clarify because the repository now has two different naming systems.

Stage 20 is the final milestone of Phase 2 of the foundational architecture work.

It implements scheduling infrastructure.

It builds on Stage 19 background execution, Stage 18 composition, Stage 17 communication contracts and Stage 16 lifecycle management.

But the repository subsequently progressed through a separate behavioural-assurance and testing programme.

That's where Phases 3–10 come in.

Those phases include:

* Property-based testing.

* Stateful testing.

* Changed-code impact analysis.

* Mutation testing.

* Fault and concurrency exploration.

* Fuzzing.

* Exploration registry and orchestration.

* Continuous CI acceptance.

These are not simply Stages 21–28 of the application foundation.

They're a separate programme strengthening how WaxPrep verifies its engineering foundation.

This distinction needs to be explained clearly in the documentation.

Otherwise, someone entering the repository could confuse the architecture roadmap with the testing-infrastructure roadmap.

And that could lead to incorrect assumptions about what has actually been built.

### 11\. The repository guidelines I think we need

Now let's discuss the actual guidelines you described.

I don't think we should create another enormous document full of restrictions.

You already have a good foundation in AGENTS.md and ENGINEERING-STANDARDS.md.

What I would do is establish a concise repository working agreement that makes documentation maintenance part of implementation completion.

Here is what I believe that agreement should communicate.

First: understand before implementing.

Before changing anything, identify the assigned stage, its scope, the current implementation, the relevant architectural boundaries and the authoritative documents.

Don't assume an old implementation report describes the current system.

Second: implement only the assigned stage.

If the assignment is Stage A, implement Stage A.

Think about future extensibility, but don't start implementing Stage B.

Do not introduce dashboards, cost-control systems, budgeting features, hosting administration or unrelated product capabilities unless explicitly assigned.

Third: preserve open-world extensibility.

Don't hardcode future providers, channels, jobs, tools, failure types or recurrence strategies.

Use the smallest appropriate interface, registry, composition boundary or configuration mechanism required by the current stage.

But don't create speculative abstractions either.

Open-world does not mean over-engineering.

Fourth: documentation is part of implementation.

When implementation is complete, inspect the entire change.

Not just the functions.

Inspect:

* New modules.

* Existing modules modified.

* Class and function docstrings.

* Comments.

* Tests and test descriptions.

* Configuration.

* Architecture boundaries.

* README references.

* Relevant design documents.

* Implementation reports.

* Historical documents that refer to the affected behaviour.

Search the repository for related terms and references.

Don't just update the first document you find.

Fifth: update documentation in the same PR.

If the change affects a contract, configuration, architecture, lifecycle, CI, testing or subsystem behaviour, update the authoritative document in that PR.

Don't merge misleading documentation with a promise to fix it later.

If no documentation update is necessary, explain why.

Sixth: preserve historical information.

Don't delete useful old reports simply because they are old.

Mark them historical.

Identify their successors.

Ensure they cannot be mistaken for current implementation instructions.

Seventh: verify the final result.

Review the complete diff.

Run the relevant checks.

Verify the documentation changes.

Ensure the final commit and CI acceptance correspond to the same implementation.

Then report what changed, what documentation was updated, what was verified and what remains deferred.

One important distinction: I would not force every developer to reread all 58 documents for every small code change. That would become bureaucracy.

Instead, require a repository-wide search for references affected by the change, and inspect all relevant authoritative documents. For an architecture-wide restructuring, a full documentation review is appropriate.

That achieves your objective without unnecessarily slowing down the team.

### 12\. What I think our documentation structure should become

I wouldn't immediately move everything around.

First, we need to establish what each existing document actually represents.

But the eventual organisation should have a clear hierarchy.

### WaxPrep documentation structure

Repository entrance

`README.md`

Project identity, current status, architecture overview and important links.

Working agreement

`AGENTS.md`

How developers and coding agents work in the repository.

Documentation directory

`docs/README.md`

The central directory for all documentation.

Authoritative engineering documents

* Architecture boundaries.

* Engineering standards.

* Documentation governance.

* Configuration reference.

* Lifecycle.

* Composition.

* Contracts.

* Background execution.

* Scheduling.

* Security.

* CI and testing.

Specifications and plans

Approved scope, requirements, design decisions and acceptance criteria.

Implementation reports

What was implemented, why, verification evidence, corrections and limitations.

Historical archive

Superseded architecture, original research, old plans and correction history.

Reviews and research

Independent assessments and supporting research, clearly distinguished from approved decisions.

Code-side documentation

Current module responsibilities, class contracts, function behaviour and important design explanations.

Notice something.

I haven't suggested creating 20 new directories or moving every document.

The objective is clarity, not an impressive folder hierarchy.

A flat directory with properly named documents and a reliable index is better than a complicated hierarchy nobody understands.

### 13\. My assessment of the latest implementation

I want to separate the documentation problems from the actual engineering work.

PR #38 is an important addition.

It introduces two required exploration lanes:

The changed-code lane examines affected areas using the existing impact-analysis infrastructure.

The repository-wide lane executes the currently supported exploration targets.

The acceptance system independently validates the evidence.

The important thing is that the existing deterministic tests and 100% coverage requirements remain in place.

It doesn't replace them.

It also doesn't introduce tutor behaviour, new application services, dashboards or cost-control systems.

That is consistent with your scope philosophy.

The team also reported two local integration failures caused by restrictions in its local execution environment, and its full local test invocation did not complete. Those weren't presented as passing results.

The subsequent GitHub-hosted post-merge CI run succeeded.

So I don't currently have evidence that PR #38 introduced an application architecture violation.

My strongest criticism of this latest work is its documentation completion, particularly the stale Phase 6, Phase 8 and Phase 10 descriptions.

### 14\. Where I want us to go from here

I don't want us to start randomly moving files or rewriting documents.

I think we should approach this in a deliberate order.

First: establish the actual documentation inventory.

Every document should be classified.

Is it an authoritative design document? A specification? An implementation report? A correction report? Historical research? A review transcript?

We should know what every document is doing.

Second: establish the actual architecture authority.

I want the architecture documentation checked against:

* The current source tree.

* All 11 Import Linter contracts.

* Composition.

* Lifecycle.

* Contracts.

* Background execution.

* Scheduling.

* Worker and scheduler entrypoints.

* Actual tests and configuration.

The resulting architecture document must describe the current system accurately.

Third: reconcile the documentation with the implementation.

This includes all the discrepancies I've identified, including the Stage 10 report, Phase 6, Phase 8, Phase 9 index entries, README and contract counts.

Fourth: inspect code-side documentation.

We have 105 production Python files and 14 maintenance scripts.

I want a systematic review of their module docstrings, class docstrings, function descriptions and comments.

The purpose is to identify obsolete stage references, incorrect package ownership, misleading guarantees, unnecessary comments and undocumented architectural decisions.

I've identified some examples already, but I haven't completed that line-by-line pass.

Fifth: establish the repository working agreement and its verification.

We should refine the existing AGENTS.md and review checklist rather than create competing governance documents.

Then we can decide which lightweight documentation checks genuinely deserve a place in the quality gate.

### My overall conclusion

There is something I want you to understand.

WaxPrep isn't suffering from a complete absence of documentation.

In fact, it already has substantial engineering documentation and some good governance decisions.

Its bigger problem is that the documentation has grown alongside the architecture without a sufficiently reliable process for keeping every document consistent with the evolving implementation.

That's why you sometimes have:

* An implemented feature described as unimplemented.

* An authoritative architecture document containing old architectural explanations.

* A README reporting 10 contracts while the actual configuration has 11.

* A testing document claiming no CI integration while CI now runs that testing mechanism.

* An implementation report saying a PR hasn't merged when it has.

* Important specifications sitting outside the documentation index.

* Source-code comments that can mislead future developers.

These aren't cosmetic problems.

They affect how future developers understand the software, how coding agents make decisions and how safely WaxPrep can continue growing.

And I agree with your house analogy.

The documentation is the entrance, the signposts and the building plan. If those are wrong, someone can enter the wrong room even when the building itself is properly constructed.

I recommend that we make documentation integrity a permanent part of WaxPrep's engineering process, not another temporary cleanup exercise.

I haven't edited or rearranged anything yet. The next part of our audit should be the remaining 105 production Python files, the historical specifications and reports, and the actual evolution of the architectural boundaries through their commits. That will let us establish exactly what should remain, what needs correction, what should be archived and what is genuinely missing.

I would rather do that properly than hand you a beautiful documentation structure that still contains incorrect information.
