---
name: test-engineering
description: Design, improve, or diagnose complex automated tests and validation strategy. Use for integration tests, Testcontainers, browser/E2E tests, concurrency stress tests, property-based tests, flaky tests, test architecture, coverage of risky behavior, or when the user explicitly asks for a comprehensive test plan. Skip for trivial typos/renames/one-line copy fixes.
---

# Test engineering

Goal: build tests that meaningfully falsify incorrect implementations and remain deterministic, maintainable, and proportional to risk.

## Subagent fan-out

**Standalone fallback:** If `00-core-global` is unavailable, use Solo unless the user allows delegation and the harness exposes the needed role/tools. Keep decisions and durable state on the primary; delegate only independent read-only work, preserve user changes, honor permissions and explicit model selection. Perform unavailable roles inline; never invent tools or bypass read-only mode.

When loaded, follow `00-core-global` Skill execution modes. Under **Delegated**: `@test-runner` / `@bash` for suite runs (failure digests); `@debugger` for flake causal sketches; `@browser-tester` for E2E evidence; `@db-reader` / `@explore` for schema and writers under test. Primary chooses test level, “don’t mock the SUT,” and the prove/unverified report. Under **Solo**/Research-assist, stay on the primary (Cline: search only).

## 1. Start from behavior/invariants

Identify:
- acceptance criteria,
- observable contracts,
- critical invariants,
- likely regression/failure modes,
- boundaries that require real integration rather than mocks.

Do not start from “achieve N% coverage”.

## 2. Choose the right test level

Prefer the lowest level that proves the behavior without hiding the relevant mechanism:
- **Unit:** pure/business logic and isolated policy.
- **Integration:** DB constraints/queries/transactions, serialization, actual adapters, framework wiring.
- **Contract:** producer/consumer or external API compatibility.
- **Browser/E2E:** critical user flow across real boundaries.
- **Property-based:** broad invariants over large input spaces, especially parsers/math/financial logic.
- **Concurrency stress:** races/locking/ordering/visibility.

Do not mock the behavior under test.

## 3. Test quality

Tests should:
- fail for the intended defect,
- assert outcomes/invariants rather than internal call sequences,
- use descriptive behavior names,
- make setup/inputs intentional,
- isolate external nondeterminism,
- avoid arbitrary sleeps,
- avoid order dependence/shared mutable fixtures,
- preserve useful failure diagnostics.

Use repository-established frameworks before adding dependencies.

### Independent oracles and negative controls

- Capture deep before-state snapshots before invoking the action; a snapshot taken afterward cannot prove preservation. Distinguish empty-state tests from preservation of populated state.
- Assert the actual adapter-projected inputs and identity/capability sets, not only synthetic source rows. Otherwise an overwrite or normalization bug can invalidate the scenario before the tested operation begins.
- For extraction/refactoring, compare against a preserved pre-refactor oracle where practical. Two entry points sharing one new implementation can agree while sharing a regression. Drive real producer behavior; label synthetic states that the producer cannot emit separately.
- For mutation/negative-control experiments, retain the intentional mutation, source/mutant hashes, exact commands, process results, and logs in task scratch. Distinguish a bad-input control from removing a production guard and from end-to-end integration proof. Preserve the real checkout.

## Shared implementation contracts

When multiple implementations/adapters intentionally satisfy one contract, run the same meaningful behavioral cases against each implementation. Then add implementation-specific tests for its distinct failure, invalid-input, cancellation, lifecycle, or integration-wiring behavior. Keep producer/consumer API compatibility tests distinct from tests that prove the implementations share runtime behavior. A new implementation should extend the contract suite without weakening existing assertions; assess a sixth variant to expose assumptions hidden by the current set.

## 4. Database integration

When DB semantics matter, use the real DB engine/version as closely as practical (e.g. existing Testcontainers).
Test:
- constraints and null/default behavior,
- transaction commit/rollback,
- isolation/locking when relevant,
- indexes/query semantics where correctness/performance depends on them,
- migrations against realistic old schema/data.

Do not replace a DB integration test with repository mocks when the defect is in SQL/constraints/transactions.

## 5. Concurrency tests

Avoid “spawn 20 threads and sleep”. Prefer:
- controlled barriers/latches,
- deterministic scheduling hooks where available,
- repeated execution with bounded deadlines,
- invariant checks against final durable state,
- independent worker errors captured and asserted,
- test clocks for time-based behavior.

A stress test can complement but not replace a deterministic reproduction when one is possible.

## 6. Browser tests

Use local-playwright to explore/reproduce a flow before encoding it in repository-owned tests. Prefer semantic roles/labels and stable user-facing behavior over CSS/XPath implementation details.

Use local-chrome-devtools for network/console/runtime evidence when a browser test fails for reasons not visible in the DOM.

MCP interaction is diagnostic evidence; durable regressions should live in repository tests when appropriate.

For screenshot evidence, assert the actual screen/state immediately before capture and wait for rendering. Configuration changes may invalidate readiness. Successful image writes or different filenames alone do not prove correct states; inspect images and check for accidental duplicates.

## 7. Language/toolchain guidance

### TypeScript/JavaScript
Use the existing Vitest/Jest/Testing Library/MSW stack if present. Prefer user-visible assertions for components. Avoid globally mocking `fetch` when the repository uses MSW or an equivalent boundary abstraction.

### Kotlin/JVM
Use the repository's JUnit/MockK/Mockito/AssertJ/etc. conventions. For coroutines use the repository's coroutine-test utilities and virtual/test time where possible. Use Testcontainers for DB semantics when already established.

### Rust
Keep unit tests near modules when conventional and integration tests under `tests/` when appropriate. Prefer real structures over unnecessary trait mocks. Use property tests when invariants benefit from generated inputs and the repo already supports or justifiably needs them.

### Native adapters and Godot
For native crypto/session/transport boundaries, use the [native fault-injection reference](references/native-fault-injection.md) when exceptional exits, backpressure, event ordering, ABI, or ownership are under test. Keep platform-specific injection out of production behavior.

For Godot headless gates, imports, lifecycle checks, screenshots, and persisted settings, use [Godot validation and resource safety](../godot-game-development/references/validation-and-resource-safety.md). Keep engine-specific procedures there rather than applying them to unrelated suites.

## 8. Flaky-test diagnosis

Classify flakiness: time, concurrency, environment, ordering, external service, shared state, random seed, resource pressure, or test isolation.
Capture the actual failure distribution and remove nondeterminism instead of increasing timeouts blindly.

Do not infer CPU contention from isolated-versus-normal-profile pass differences without a causal experiment. Standalone retries do not turn a failed full-suite gate into a passing one. Isolate persisted fixture settings between runs in task scratch and verify the actual storage path; never delete user settings to reset a test.

## 9. Validation strategy

Order tests to discover risk cheaply:
- regression/targeted test,
- affected unit/integration tests,
- compiler/type checker/static analysis,
- module suite,
- broader suite/E2E when warranted.

For bug fixes, when feasible run the focused regression against the old behavior before changing production code, confirm it fails for the intended reason, then rerun the same assertion after the fix. Record revision, exact commands and meaningful failure/pass output. If a pre-fix run is unavailable, use a safe isolated old revision or negative control when practical, otherwise label missing failing-before evidence. Prefer the closest executable check over brittle tests or invented harnesses; never weaken assertions to manufacture a pass.

## 10. Final gate

Apply the universal quality gate from `00-core-global` when loaded. Otherwise check requested acceptance criteria, actual test commands/results, regression assertions, safety and remaining untested behavior. Confirm tests would fail on incorrect implementations, mocks do not hide the behavior under test, and coverage was not weakened to pass.

Report exactly what the tests prove and what remains unverified.
