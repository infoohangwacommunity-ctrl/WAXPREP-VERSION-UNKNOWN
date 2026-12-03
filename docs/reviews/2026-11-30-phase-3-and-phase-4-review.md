# Phase 3 and Phase 4 — Independent Team Review

**Status:** Historical review record; non-authoritative.
**Date:** 2026-11-30
**Authority:** This review records assessment and recommendations at the time it was written. It is not an approved specification or current implementation report. Check current design documents, tests and CI before acting on any recommendation.

The original root-level filename was `review from my team`. The review text is preserved below.

---

Worked for 55s

I've now examined the actual GitHub history, the Phase 3 pull request, its implementation plan, the new test files, the existing lifecycle code, the background job registry, the scheduling documentation, and the Phase 4 requirements in your repository.

I also read both screenshots carefully.

There are two big things to discuss:

* What your team actually delivered in Phase 3, and whether it is good enough.

* What Phase 4 should do, particularly now that you've decided to test all three machines rather than defer scheduling.

I'll take them in that order. And I want to make one thing clear from the beginning: we're not trying to build a repository with impressive testing terminology. We're trying to make WaxPrep's foundations dependable enough that we can build a serious open-world tutor on top of them.

### Part 1 — What happened in Phase 3?

Phase 3 implementation committed

30 November 2026

The pull request is:

[PR #22 — One deep Hypothesis profile + four contract-derived property targets](https://github.com/infoohangwacommunity-ctrl/WAXPREP-VERSION-UNKNOWN/pull/22?utm_source=chatgpt.com)

The associated commit is:

[eb7e78e — Phase 3 implementation](https://github.com/infoohangwacommunity-ctrl/WAXPREP-VERSION-UNKNOWN/commit/eb7e78e8eb056cf24fce3af3322745621c52b88b?utm_source=chatgpt.com)

The important thing is that this was not a production-feature change.

Your team did not change how the tutor answers students. It did not change the AI model, conversation handling, or student-facing behaviour.

It strengthened the testing infrastructure used to examine the software underneath WaxPrep.

Think about it this way.

Imagine you're constructing a large building. Before you start installing expensive equipment and allowing people to occupy it, you want to know whether the foundations, electrical connections, plumbing, doors, and structural components behave reliably.

Phase 3 improves the tools you use to examine those foundations.

It does this in two main ways.

First, it makes existing property-based testing more powerful and consistent.

Second, it introduces property-based tests for four architectural mechanisms that previously lacked that type of testing.

Let's look at both.

### 1\. The single deep Hypothesis profile

Your team introduced a file called `tests/hypothesis_profile.py`.

It registers one profile called `deep`.

The profile uses 300 examples and disables the Hypothesis deadline.

What does this mean in ordinary language?

Previously, individual property-based tests had their own settings. Some used 20 examples, others 30, and others 40.

That meant the testing strength was distributed across individual tests.

Your team has now introduced one shared configuration.

When a test uses Hypothesis, it inherits the shared configuration unless that test explicitly overrides it.

The advantage is consistency.

Instead of asking whether each developer remembered to configure their property test correctly, the project has a common default.

And 300 examples is substantially more exploration than the previous maximum of 40.

### Why is 300 useful?

Imagine you have a function that processes a structured contract.

There may be many possible combinations of:

* Text lengths.

* Empty values.

* Optional fields.

* Different valid structures.

* Boundary values.

A developer might manually write five examples.

Hypothesis can generate hundreds of variations and check the same general property against them.

It also tries to simplify failing examples. If a complicated input causes a failure, Hypothesis attempts to find a smaller input that still reproduces the problem.

That is particularly useful because smaller failures are generally easier to understand.

### Why did they choose 300 instead of 1,000 or 10,000?

Because more examples are not automatically better if the testing cost becomes unreasonable.

Your team measured the runtime.

The pull request reports that the full test suite increased from approximately 13.2 seconds to 21.1 seconds.

The three existing property-test files increased from approximately 1.25 seconds to 3.5 seconds.

That is a reasonable increase for substantially more generated examples.

It is not free, but it is not excessive either.

And remember: this is the reported measurement in the PR, not a measurement I independently reproduced.

### What is the long-term advantage?

This is where I think the change becomes particularly valuable.

As WaxPrep grows, developers will introduce new contracts, registries, scheduling behaviour, background operations, and other mechanisms.

They won't have to invent an entirely different testing configuration every time.

The project now has an established default that new property tests can inherit.

That creates consistency across future development.

One important qualification: the profile is a default, not a guarantee that every future test will receive 300 examples. An explicit override can still weaken a test. That is why the review process must continue checking overrides.

### 2\. The existing 15 property tests

Your team migrated the existing property tests away from their individual settings.

The tests are spread across three files:

* Contract properties.

* Detector properties.

* Lifecycle properties.

One detail worth explaining: the earlier terminal output showed seven explicit `@settings` decorators, not 15.

That is because 15 is the number of property-based tests, while seven was the number of explicit settings decorators found. Those are different counts.

The detector property tests did not need their own settings removed. They inherit the newly loaded profile.

The shared profile is loaded through `tests/conftest.py`.

That means the existing detector properties also receive the new default.

This is important because it demonstrates that the change is not limited to the two files where decorators were removed.

### 3\. The four new property-testing targets

This is the second major part of Phase 3.

Your team added new tests for four mechanisms.

First: contract serialization.

This examines whether structured information survives conversion and reconstruction.

Imagine WaxPrep receives an operation result.

It converts the result into a format that can be transmitted or stored, and another component reconstructs it.

You don't want information disappearing silently.

The new tests examine whether valid information is preserved and whether oversized information is rejected rather than silently truncated.

The short-term advantage is that developers can discover serialization problems before they reach other parts of the system.

The long-term advantage is that WaxPrep can introduce more contracts and communication mechanisms with greater confidence that the data crossing those boundaries is preserved correctly.

Second: registry registration and lookup.

This examines whether a registered implementation can be retrieved correctly.

Imagine you introduce a new channel adapter, model adapter, or another registered implementation.

The registry should return the object that was actually registered under the requested identity.

The new tests also examine registration order and duplicate registration.

Why does that matter?

Because WaxPrep is supposed to be extensible.

We don't want the architecture to work only when developers register implementations in one particular order.

We also don't want an unsuccessful duplicate registration to silently replace an existing implementation.

This is particularly relevant to your open-world architecture.

The test uses `ChannelRegistry` as its concrete target. It should not be interpreted as proof that every registry in the repository has received equivalent property coverage.

Third: retry boundaries.

This is about what happens when an operation fails.

Imagine WaxPrep tries to perform an operation and encounters a temporary dependency failure.

The retry system may attempt the operation again, depending on its configured policy.

But it must respect the maximum number of attempts.

The new tests examine two situations:

* A retryable failure should be attempted according to the configured limit.

* A permanent validation failure should not be retried.

This is valuable because retries are easy to get wrong.

An incorrect retry mechanism can waste resources, delay responses, and repeatedly perform operations that will never succeed.

The long-term benefit is that future operations can use a general retry mechanism without each one inventing its own retry behaviour.

Fourth: schedule occurrence identity.

This one connects directly to the scheduling infrastructure you implemented earlier.

Imagine WaxPrep has a recurring scheduled event.

The scheduler needs to identify a particular occurrence.

If two representations describe the same instant, they should identify the same occurrence.

For example, the same moment expressed in UTC and another timezone should not accidentally become two different scheduled events.

But two genuinely different instants should produce different occurrence identities.

The new tests examine those properties, including timezone normalisation and schedule-name separation.

Why is this useful?

Because scheduling systems need to recognise repeated deliveries and distinguish separate occurrences.

If identity is unreliable, the scheduler can mistake one event for another or fail to recognise an event it has already processed.

That can create duplicate work or lost work.

### 4\. Reproducibility

The team also added configuration for retaining Hypothesis examples.

The `.hypothesis/` directory and `repro/` directory are now ignored by Git.

The intention is that failing examples can be retained locally and replayed.

This matters because discovering a bug is only half the job.

You also need to reproduce it.

Imagine Hypothesis discovers an unusual combination of inputs that breaks a property.

If the failure disappears the next time the test runs, the developer could spend a long time trying to rediscover it.

Retaining failing examples makes investigation more reliable.

One qualification: the PR documents automatic replay through Hypothesis's example database and the possibility of saving a minimized case under `repro/`. I have not independently witnessed a deliberately failing test being replayed through the CI environment.

That should remain an acceptance check.

### Part 2 — My actual assessment of Phase 3

I like the direction, and I think the work is valuable.

But I found some things I would not overlook during review.

This is important because I don't want us to confuse a successful test run with a perfectly designed testing system.

### 1\. The serialization rejection test is too broad

In the new serialization test, the oversized-value test uses a general exception assertion.

That is weaker than checking the specific exception the contract promises.

Also, the actual test constructs an oversized `OperationSuccess` model and checks that construction is rejected.

That demonstrates the model's validation boundary. It does not specifically demonstrate that `dump_contract` rejects an oversized value.

Those are related, but they are not the same operation.

I would ask the team to use the precise expected validation exception and make the test name and assertion reflect the exact boundary being tested.

### 2\. One occurrence-identity test is largely redundant

There is a test that calls `derive_occurrence_id` twice with the same name and the exact same datetime, then checks that the results are equal.

That is a very basic determinism check.

It isn't harmful, but the more meaningful tests are the ones that examine timezone-equivalent representations, different instants, and different schedule names.

I would prefer the property suite to concentrate on those meaningful distinctions rather than inflate the number of tests with weak properties.

### 3\. The invalid-domain coverage needs strengthening

This is my more important observation.

The original Phase 3 design and plan explicitly called for valid-domain strategies, invalid or boundary strategies, and negative cases.

The PR contains useful negative cases, particularly for duplicate registry registration and permanent retry failures.

However, not every target has equally convincing invalid-domain exploration.

For example, the registry tests explore valid generated names and duplicate registration, but do not explore malformed registration names.

The retry tests explore valid attempt limits and permanent failures, but don't comprehensively examine invalid policy boundaries.

The scheduling tests explore identity differences, but don't examine invalid schedule names or invalid datetime inputs.

I would ask for these gaps to be assessed against the actual contracts.

We should not add arbitrary invalid cases simply to satisfy a checklist. But where the contracts define invalid domains, those boundaries should be tested.

### 4\. What about the CI evidence?

The PR description reports:

* 1,750 passed.

* 1 skipped.

* 9 xfailed.

* 100% line coverage.

* 100% branch coverage.

* 6,739 statements.

* 1,802 branches.

* Ruff, formatting, strict mypy, and inventory checks passing.

Those are encouraging results.

However, the GitHub connector did not return associated workflow-run records or commit status records when I checked the commit.

So I can confirm what the PR reports, but I cannot independently certify the CI run from those returned records.

I would retain the requirement to verify the actual GitHub Actions evidence before treating the PR as fully audited.

My conclusion: Phase 3 has delivered the right architectural direction. The remaining points are targeted review improvements, not reasons to abandon the design.

### Part 3 — Now let's understand Phase 4

Your chosen scope: all three machines

Your screenshot shows the Phase 4 section of the main behavioural-assurance specification.

It is titled Stateful testing.

And this is a meaningful step beyond Phase 3.

Phase 3 asks:

"Can this component preserve a property across many generated inputs?"

Phase 4 asks something more complicated:

"What happens when the component performs a long sequence of operations, and what happens when those operations interact with one another?"

Let me explain the difference.

Imagine a door.

A property-based test might check that whenever the door is locked, the lock reports that it is locked.

But a stateful test would simulate an entire sequence:

* Open the door.

* Close the door.

* Lock it.

* Attempt to open it.

* Unlock it.

* Open it again.

* Close it.

* Attempt to lock it twice.

* Check whether the system remains consistent.

The important thing is that each operation changes the state of the system.

The next operation depends on what happened before.

That's the central idea of stateful testing.

Hypothesis has a facility called stateful testing that can generate sequences of operations, not just individual input values.

It can discover unusual sequences that a developer may not have manually anticipated.

For example, it might discover that:

* A component is registered.

* Startup begins.

* One dependency fails.

* Rollback starts.

* Shutdown is requested.

* A restart occurs.

And something unexpected happens during that sequence.

A conventional test may examine each operation separately and still miss the interaction.

Stateful testing is designed to explore those interactions.

### 1\. What must every state machine define?

Your specification lists several requirements.

I want to explain each because these are the rules that should govern all three machines.

Operations available to the system.

These are the actions the component can perform.

For example, a lifecycle might register a component, start, shut down, or restart.

Input generation for each operation.

Hypothesis needs to know what values it can supply.

For example, it might generate different component names, dependency relationships, failures, or timing conditions.

The inputs should come from the actual API and its contracts.

Model or reference state.

This is particularly important.

A stateful test needs a way to know what the correct behaviour should be.

It should not simply ask the implementation whether its own behaviour is correct.

That would be circular.

Instead, you create a simpler independent reference model or define independently justified invariants.

Observable system state.

The test needs to inspect what actually happened.

For example, the lifecycle might report `READY`, but the test also needs to know whether resources were acquired, whether cleanup occurred, and whether tasks remain active.

Invariants that must hold after each operation.

An invariant is a rule that should always remain true.

For example:

A failed startup must not report the application as ready.

Or:

A rejected duplicate registration must not replace the original handler.

Preconditions.

Some operations are only valid in particular circumstances.

You cannot meaningfully shut down a component that has never started without first defining what the API promises in that situation.

The test must understand which actions are valid at each point.

Cleanup and isolation.

Every generated sequence must leave behind a properly cleaned-up test environment.

One generated scenario must not poison another.

This is especially important for asynchronous tasks, lifecycle management, and scheduling.

### Part 4 — The three machines we're going to test

Your teammate originally recommended two:

* Application lifecycle.

* Job registry.

The scheduling machine was deferred because it has more complicated time and concurrency behaviour.

You've now decided to include all three.

I agree with including all three, with one condition:

We must treat them as three independent stateful testing targets, not combine them into one enormous machine.

They are related architectural components, but they have different responsibilities and different correctness rules.

Let's take them one at a time.

### Machine 1: ApplicationLifecycle

![Life cycle events and observers | LoopBack Documentation](https://images.openai.com/static-rsc-4/Cgsd0rW-P8fZGpQwHmo-rOd6s3_kuAL3eL2eyJvc44gOGS_HW8lALM36EQ4CVWTSOei_SJ9AEj79-u6-7tSuQmHGBhiOeXMXHE-pA_vFsbPzQf1xWC7hqo9zB8KBIgR3-i_CF-2ZTJHgMCfx3_OPkSh8SKb5PhWzkkxARrpL04gwvsHIz5bxrO-hSKNMgZWs?purpose=fullsize)

This is the most straightforward of the three to explain.

The `ApplicationLifecycle` is responsible for managing the lifecycle of an application instance.

It controls how components are initialized, how failures are handled, and how resources are released.

Your repository already has an explicit lifecycle state model.

It includes states such as:

* New.

* Starting.

* Ready.

* Draining.

* Stopping.

* Stopped.

* Failed.

These are not merely labels.

They represent different stages in the application's existence.

### What does the lifecycle machine actually do?

Imagine WaxPrep is starting.

It needs to initialise its required components.

The lifecycle begins in `NEW`.

It transitions into `STARTING`.

It initializes the registered components in the required order.

If everything succeeds, it reaches `READY`.

At this point, the application can report readiness.

Now imagine the application is shutting down.

It should stop accepting new work, transition through its shutdown states, release resources, and eventually reach `STOPPED`.

But what if something fails during startup?

That's where the system becomes more interesting.

Imagine three components:

* Configuration.

* Registry initialization.

* Telemetry.

Suppose configuration succeeds.

Registry initialization succeeds.

Telemetry fails.

The lifecycle must know what has already been acquired and which resources need to be released.

It should roll back the successful initialization steps in reverse order.

It should also preserve the original failure rather than replacing it with a cleanup error.

These are precisely the kinds of behaviours that stateful testing can explore.

### What should Hypothesis do?

It should generate sequences of lifecycle operations and failure conditions.

For example:

* Register components.

* Start successfully.

* Shut down.

* Attempt another shutdown.

* Restart.

* Cause a component initialization failure.

* Verify rollback.

* Attempt another start.

* Cancel startup.

* Inspect cleanup.

* Restart after a failed execution.

These are examples of possible sequences, not a fixed list of all permitted lifecycle scenarios.

The stateful test should generate variations and check general rules.

### What should the reference model look like?

Your teammate recommended an independent model of the lifecycle contract.

I strongly agree.

The existing implementation has an `ALLOWED_TRANSITIONS` mapping and a `LifecycleStateMachine`.

If the new stateful test simply imports that mapping and uses it as its oracle, the test would be checking the implementation against itself.

That proves very little.

Instead, the reference model should derive its rules from the documented lifecycle contract, including `docs/LIFECYCLE_OPERATIONS.md` and the actual documented lifecycle operations.

Then Hypothesis drives the real `ApplicationLifecycle`, while the independent model predicts what should be allowed and what should remain true.

The two are compared.

### The invariants I would want

For example:

* The application must not report readiness after failed mandatory initialization.

* Resources that were successfully acquired must be released when rollback is required.

* Cleanup must follow reverse acquisition order.

* A component must not be released twice during one lifecycle execution.

* A failed startup must not leave owned resources silently active.

* A repeated shutdown must respect the documented idempotency contract.

* A restart must follow the documented rules for stopped and failed executions.

* Cancellation must not be silently swallowed.

* A leaked background task must not be treated as successful cleanup.

Notice something?

These rules are not about student messages.

They are about whether the application infrastructure behaves correctly regardless of what educational content students eventually send.

### Short-term advantages

The immediate advantage is that you can discover lifecycle problems that ordinary tests might miss.

For example, an individual test may confirm that startup works.

Another test may confirm that shutdown works.

But a sequence involving startup failure, partial cleanup, cancellation, and restart could reveal a defect.

Stateful testing explores the interaction.

### Long-term advantages

This becomes increasingly valuable when WaxPrep has more application components.

Imagine you eventually introduce additional services, model providers, storage components, communication adapters, and background capabilities.

The lifecycle manager should remain reliable as those components change.

You don't want every new component to introduce a new category of lifecycle bug.

A strong lifecycle stateful test provides continuing evidence that the general lifecycle mechanism still works.

My assessment: This should be the first machine implemented in Phase 4.

It has a clear documented contract, meaningful state transitions, and substantial consequences if it fails.

### Machine 2: JobRegistry and background execution

![Smarter Throttling with Distributed Queues in Go: A Performance Evaluation - Part 1 | by Luxshan Thuraisingam | The PickMe Engineering Blog | Medium](https://images.openai.com/static-rsc-4/jvSf3fUO6yYolm11RTWpcGjlEAfDq-GRrQsShfb7P9eXHq_FuZYwV8J3QLYAer0I_0L9jbktOBcxPF-sCKUoA8qqRQA05KeLuVukmYhUFym75jSQM2p9kqupBiSwiEnd7VA5sPmgy0K75pmNiwoiMR1wdRCPie_KOlgz3F3UCjzFv-L-rLWqHTB4zH9nI7St?purpose=fullsize)

This is the second machine, and I want to make a distinction before we go further.

Your repository has a `JobRegistry`.

It also has background execution infrastructure.

Those are related, but they are not exactly the same thing.

The registry is responsible for knowing which handlers are registered under which task identities.

The background execution infrastructure is responsible for accepting and executing work.

We should not accidentally test only the registry and then claim we have fully tested background execution.

### What does JobRegistry do?

Imagine a component wants to register a background task handler.

It registers the handler under a task identity.

The registry stores that association.

When an incoming job arrives, the system uses its task identity to resolve the correct handler.

The registry does not need a permanent list of all business jobs WaxPrep might ever introduce.

That is important.

Your existing implementation describes itself as an open-world registry.

It accepts registered task identities rather than maintaining a hardcoded catalogue of business jobs.

### What could go wrong?

Imagine the following sequence.

A handler is registered.

The system tries to register another handler using the same identity.

The second registration should be rejected.

But suppose the rejection accidentally replaces the original handler.

That is a serious defect.

Or imagine:

A handler is registered.

A task is resolved.

The handler receives an incorrectly validated payload.

Or a task is cancelled while executing.

Or an operation fails and the result is incorrectly recorded.

These are sequence-related behaviours.

### What should the state machine examine?

For the registry itself:

* Register a handler.

* Resolve its identity.

* Attempt duplicate registration.

* Resolve unknown identities.

* Register multiple independent handlers.

* Verify that existing handlers remain unchanged.

* Execute valid and invalid envelopes where the execution API is in scope.

For background execution, the team should inspect the actual runtime API before deciding whether to include submission, cancellation, completion, and result handling in the same stateful model.

I would not automatically assume `JobRegistry` owns all those operations.

The Phase 4 specification mentions background task registration, submission, cancellation, and result handling.

We should preserve that wider architectural objective.

### What should the independent model check?

For example:

If a task identity has been registered successfully, resolving that identity should return its registered handler.

If a duplicate registration is rejected, the original handler must remain intact.

If a task identity has never been registered, resolution must not invent a handler.

If an execution is cancelled, cancellation must be handled according to the execution contract.

If a handler produces a result, the result must be associated with the correct execution.

And if the system encounters an unfamiliar task identity, it should handle it through the general unknown-task boundary. It must not require developers to enumerate all possible future task identities.

### Short-term advantages

This could expose bugs in registration, lookup, execution, cancellation, and result handling.

It can also reveal problems that appear only after a sequence of registrations and failures.

### Long-term advantages

This is extremely relevant to WaxPrep's future extensibility.

As you introduce new capabilities, you may have many different components contributing background tasks.

You want the background infrastructure to remain general.

You do not want to modify the central execution engine every time a new task type appears.

A strong stateful test can help protect that architecture.

My assessment: This is a good second machine. But the plan must distinguish registry state from background execution state so the team doesn't overstate what its tests actually cover.

### Machine 3: ScheduleManager and scheduler execution

![Distributed Job Scheduler Architecture at Meta Hyperscale | by Dilip Kumar | Medium](https://images.openai.com/static-rsc-4/Dt635Jh6JrpCymoXA7KCZ7x7XTFVcrBSDYUKc-5kQOjpX559_qprnxcHZet512ZzFfbNETjI709kLLQqf0s54PWHT8XqpHZ8iWlKzx1Ft0Z-puTMO4Dv7eYTnC0m50O5tKh1ivQV9XRzOJ18-YZiXmSb75hl2nKI-E9KpV15NPW5bu7nHHZ51If-MUnpNQ4E?purpose=fullsize)

Now we come to the most complicated one.

And this is exactly why I understand why your teammate initially wanted to defer it.

But I agree with your decision to include it.

Your scheduling infrastructure has more than a simple collection of functions.

It manages time, recurrence, persisted schedule state, due occurrences, claims, leases, and dispatch to background execution.

That means its correctness depends on sequences of events.

### First, understand what scheduling does

Imagine WaxPrep has a scheduled task that should run every hour.

The scheduler has to determine when the next occurrence is due.

When it becomes due, the scheduler must decide whether it can claim that occurrence.

It then needs to hand the work over to the background execution boundary.

The scheduler itself does not perform the business work.

It decides when work should happen and submits it to the execution infrastructure.

That separation is important.

### What is a schedule occurrence?

Suppose a schedule is supposed to run at 10 AM.

That particular 10 AM execution is one occurrence.

The next execution at 11 AM is a different occurrence.

The scheduler needs to distinguish them.

It also needs to recognise when the same occurrence is encountered again.

This is why Phase 3 tested occurrence identity.

Phase 4 goes further.

It examines the sequence of operations around those occurrences.

### What operations should be explored?

Your screenshot lists:

* Schedule registration.

* Enablement.

* Due-time evaluation.

* Claims.

* Leases.

* Dispatch handoff.

I would also include the existing manager operations where appropriate:

* Materialise contributed schedules.

* Pause.

* Resume.

* Replace.

* Delete.

* Evaluate the next occurrence.

* Claim a due occurrence.

* Finalise or advance the occurrence.

These should be derived from the actual scheduling API, not invented as a hypothetical universal scheduler.

### Let's consider some real scenarios.

Scenario one: the schedule isn't due yet.

A schedule is registered for 10 AM.

The scheduler checks at 9:30 AM.

It should not dispatch the task early.

It checks again at 10 AM.

Now the occurrence may be eligible.

This sounds simple, but it is an important invariant.

Scenario two: the schedule is paused.

A schedule is registered and then paused.

The scheduler reaches its due time.

The paused schedule should not be dispatched according to its contract.

Now the schedule is resumed.

The system should recompute or restore the cursor according to the documented resume behaviour.

A sequence test can explore variations of pause, time advancement, and resume.

Scenario three: two scheduler processes encounter the same occurrence.

This is particularly important.

Imagine two scheduler processes are running.

Both discover that the same occurrence is due.

Both attempt to claim it.

The store must enforce the atomic claim boundary.

Only one should hold the live claim at a time.

This is where stateful and concurrency testing can complement each other.

Scenario four: the lease expires.

Suppose one scheduler claims an occurrence but stops making progress.

Its lease eventually expires.

Another scheduler may be allowed to reclaim the occurrence.

But a stale scheduler must not later overwrite the newer scheduler's progress.

Your scheduling implementation already has concepts such as fencing and compare-and-swap.

Phase 4 should explore sequences involving those mechanisms.

Scenario five: dispatch succeeds, but the scheduler crashes before finalising.

This is one of the most important details in your scheduling architecture.

Your existing documentation explicitly says the system provides at-least-once dispatch, not exactly-once delivery.

Why?

Because a crash can occur after the background boundary accepts the task but before the scheduler records the dispatched state.

The occurrence may then be submitted again.

The test must not incorrectly demand exactly-once delivery.

Instead, it should verify the actual guarantees:

* No two live schedulers simultaneously own the same occurrence.

* Stale finalisation cannot overwrite newer state.

* A crash can result in a repeated submission.

* The system handles that possibility according to its at-least-once contract.

That distinction is very important.

I would not want a test to encode an impossible guarantee and then force the team to distort the implementation to satisfy it.

### What should the independent reference model do?

This is the difficult part.

The scheduler test needs a simpler model of what should happen.

It should track concepts such as:

* Which schedules exist.

* Which are enabled or paused.

* What their due times are.

* Which occurrences have been claimed.

* Whether claims are live or expired.

* Which occurrence has been dispatched or finalised.

* What revision of the schedule state is current.

The test then generates operations and compares the real scheduler with the independent model.

But it must not simply copy `ScheduleManager`'s internal algorithms.

The model should represent the documented guarantees.

### The clock is especially important

Your screenshot mentions a clock and a clock-controlled environment.

I agree.

We should not use real waiting or actual wall-clock delays to test recurring scheduling logic.

A controllable clock allows Hypothesis to explore time advancement without waiting for real minutes or hours.

For example:

* Start at 9 AM.

* Advance to 9:30.

* Check whether the schedule is due.

* Advance to 10 AM.

* Check again.

* Pause the schedule.

* Advance another hour.

* Resume it.

* Examine the resulting state.

This makes tests faster, more deterministic, and easier to reproduce.

### Short-term advantages

This machine could uncover some of the most consequential bugs in the entire foundation.

For example:

* A task dispatched too early.

* A paused schedule still firing.

* A deleted schedule reappearing.

* A stale scheduler overwriting a newer revision.

* An expired lease being treated as live.

* A schedule being dispatched twice concurrently.

* A schedule being incorrectly lost after a failure.

### Long-term advantages

This is particularly important because scheduling is a foundation for future time-triggered behaviour.

You might eventually introduce reminders, periodic checks, recurring learning activities, and other scheduled capabilities.

I am deliberately not saying we should implement those now.

The advantage is that the underlying scheduling machinery becomes better tested before those future features depend on it.

My assessment: This is the most technically demanding machine, but it deserves to be included in Phase 4. It should receive its own reference model, clock control, and concurrency-focused tests.

### Part 5 — Why all three machines together are valuable

Let's look at the bigger picture.

These three machines protect different parts of WaxPrep.

The lifecycle machine protects the existence and health of application components.

The job registry and background execution machine protects the registration and execution of work.

The scheduler machine protects the timing, ownership, and handoff of that work.

They connect to one another.

How the three foundations relate

Application lifecycle

Starts components, manages readiness, handles failures and shutdown

Background job registry and execution

Registers handlers, accepts work and executes tasks

Scheduling infrastructure

Determines when work is due and hands it to background execution

Conceptual relationship, not a claim that these components share one state machine.

Consider a future scheduled operation.

The application starts.

The scheduler starts.

The scheduler identifies a due occurrence.

It claims the occurrence.

It submits the task to the background execution system.

The background system resolves the correct handler.

The handler executes.

The scheduler records the outcome.

Eventually, the application shuts down.

Each of those components has its own responsibilities.

If one fails, the others must respond according to their contracts.

This is why testing them individually matters.

It is also why, after their independent stateful models are established, selected integration tests should eventually examine their interactions.

But I would not combine all three into one giant Hypothesis state machine in Phase 4.

That would make the tests difficult to understand and difficult to debug.

Keep the three machines independent first.

Then consider cross-component sequences where there is a clearly defined architectural contract.

### Part 6 — What are the real short-term and long-term benefits of Phase 4?

Let me separate the benefits clearly.

### Short-term advantages

One: discovering bugs that ordinary tests miss.

A component can pass its individual tests and still fail when operations happen in an unusual order.

Stateful testing explores those sequences.

Two: testing failure recovery.

Failures are not exceptional in the sense that they never happen.

Dependencies can become unavailable. Tasks can be cancelled. Processes can restart. Resources can fail to release.

You want to know what happens after those events.

Three: improving confidence in lifecycle and scheduling.

These are foundational mechanisms. A failure here can affect many unrelated parts of the application.

Four: finding incorrect assumptions.

A developer may assume that an operation can only happen once.

A stateful test might discover that it can happen twice.

A developer may assume that a schedule cannot be modified while a claim exists.

A generated sequence may expose a race.

Five: preserving discoveries.

When Hypothesis discovers a failing sequence, we want to preserve enough information to reproduce it and turn it into a lasting regression case.

### Long-term advantages

One: safer architectural growth.

You can add new components and capabilities while continuing to test the existing foundations.

Two: fewer regressions.

A future change to lifecycle, background execution, or scheduling could accidentally break a behaviour that previously worked.

The stateful suite helps detect those regressions.

Three: stronger open-world extensibility.

You can introduce new task identities, new schedule contributors, and new lifecycle components without hardcoding a permanent catalogue into the testing infrastructure.

Four: better understanding of failure behaviour.

A good system is not one that only works when everything succeeds.

It is one that behaves predictably when something fails.

Five: better evidence for future development.

As WaxPrep grows, developers will have a stronger basis for deciding whether a change is safe.

But I want to be precise: stateful tests cannot prove that every possible sequence has been examined. They provide broader, repeatable evidence, not mathematical proof of correctness.

### Part 7 — How I recommend implementing Phase 4

Since you've chosen all three machines, this is how I would organise the work.

* Machine 1 — ApplicationLifecycle

    Build the independent lifecycle reference model.

    Explore registration, startup, readiness, rollback, cancellation, shutdown, cleanup, and restart behaviour.

    Establish the core invariants and prove that the generated sequences preserve them.

* Machine 2 — JobRegistry and background execution

    Model registration, resolution, duplicate handling, execution, cancellation, and result behaviour according to the actual APIs.

    Keep registry correctness separate from runtime execution guarantees.

* Machine 3 — ScheduleManager and scheduler runtime

    Build a reference model with a controllable clock.

    Explore materialisation, enablement, pause/resume, due-time evaluation, claims, leases, fencing, finalisation, and dispatch handoff.

    Include carefully controlled interleavings between competing schedulers.

I would implement and review them in that order.

Not because scheduling is less important, but because the lifecycle and background execution models establish concepts that will help us understand the scheduler's dependencies.

The three targets can all belong to Phase 4, but each should have a separately reviewable test suite and evidence report.

### What I would insist on before accepting Phase 4

There are some non-negotiable requirements.

* Each machine must have an independent reference model or independently defined invariants.

* The tests must inspect the actual APIs before defining operations.

* The tests must not copy the implementation's own state machine and call that an independent oracle.

* Hypothesis must generate sequences, not just run a few manually written sequences.

* Generated sequences must be isolated and cleaned up.

* Time-dependent behaviour must use controllable clocks.

* Scheduling tests must respect the actual at-least-once delivery guarantee.

* Background and lifecycle cancellation must be tested without silently swallowing cancellation.

* Failing sequences must be reproducible.

* The existing 100% line and branch coverage gates must remain intact.

* No new dependency or speculative testing framework should be introduced without a demonstrated need.

* The team must report what was actually explored, what was not explored, and what the tests cannot establish.

One more point: the Phase 4 screenshot says boundary-value exploration is a separate section, and combinatorial testing is also a separate technique.

We should not silently turn Phase 4 into a massive implementation of every technique mentioned in the wider specification.

Your approval is for all three stateful machines, not permission to implement the entire behavioural-assurance programme in one PR.

### Part 8 — My overall view of the direction

I want to zoom out for a moment.

The testing programme is progressing through increasingly powerful forms of examination.

Phase 1 established branch measurement alongside line coverage.

Phase 2 established repository inventory and verification classification.

Phase 3 strengthened property-based testing and added four new property targets.

Phase 4 introduces stateful testing.

Each phase examines a different kind of uncertainty.

A useful way to understand the progression is:

* Phase 1 asks whether the code's statements and decision paths have been exercised.

* Phase 2 asks whether repository content has an appropriate verification disposition.

* Phase 3 asks whether general properties hold across many generated inputs.

* Phase 4 asks whether the system remains correct across generated sequences of operations.

That is a meaningful progression.

And it is particularly relevant to WaxPrep because you are not building a small application with one simple request-response operation.

You have a modular architecture with separate lifecycle, background execution, scheduling, communication contracts, registries, and other foundations.

Those components interact.

A test suite that only checks isolated functions will not give you the same evidence as one that also explores how those components behave over time.

### One final architectural principle

I want to bring this back to your open-world requirement.

Hypothesis stateful testing must not become a way of enumerating everything a student might do.

The three machines are infrastructure machines.

They are not student-conversation machines.

For example, a lifecycle test should not contain a fixed catalogue of educational subjects.

A background registry test should not contain a permanent catalogue of future business tasks.

A scheduling test should not hardcode every future reminder type.

Instead, the tests should examine general rules governing registration, state changes, ownership, execution, timing, and failure recovery.

That's the distinction we must preserve.

My recommendation is to proceed with all three machines in Phase 4, with ApplicationLifecycle first, JobRegistry and background execution second, and ScheduleManager and scheduler execution third.

I would also have the team address the targeted Phase 3 review gaps separately, rather than quietly carrying them into later work.

The direction is strong. More importantly, it is building the kind of evidence that will help WaxPrep grow without making its foundations increasingly fragile.
