---
name: architecture-review
description: Design or critically review software/system architecture, including phased implementation plans for system-level changes. Use for system design, architecture decisions, major refactors, new components/services, distributed workflows, API/event design, performance/scaling design, or an explicit architecture request. Bounded sequencing of resolved behavior routes to `change-planning`; code-level design choices to `design-for-change`; unresolved user-visible behavior to `define-task-requirements`. Skip for trivial typos/renames/one-line copy fixes.
---

# Architecture review and planning

Goal: produce an implementation-ready design grounded in the actual repository and requirements, not generic pattern matching.

## Subagent fan-out

**Standalone fallback:** If `00-core-global` is unavailable, use Solo unless the user allows delegation and the harness exposes the needed role/tools. Keep decisions and durable state on the primary; delegate only independent read-only work, preserve user changes, honor permissions and explicit model selection. Perform unavailable roles inline; never invent tools or bypass read-only mode.

When loaded, follow `00-core-global` Skill execution modes. Under **Delegated**:
- `@explore` — as-is map of relevant modules/flows.
- `@db-reader` — schema/data-path inventory when persistence matters.
- `@security-auditor` — trust-boundary skim (findings digest only).
- `@scout` — framework/version capability limits.
- `@planner` — phased implementation-plan draft.
- `@architecture-reviewer` — independent challenge for substantial or cross-component designs (dispatch only when the change warrants it; trivial work never gets a second reviewer).

Primary alone chooses among alternatives, owns invariants/ownership decisions, and runs the plan gate/premortem. The reviewer's output is input to the primary's decision, never a substitute for it. Under **Solo**/Research-assist, stay on the primary and run the same compact challenge inline (Cline: search fan-out only).

## 0. Route code-level choices

This skill owns system/service/data/deployment boundaries. When the design touches code-level responsibilities, invariants, state ownership, or independently varying behavior, route those decisions to the `design-for-change` skill (and `polymorphism-and-strategy` for genuine algorithm/adapter/lifecycle variation) instead of restating their procedure here. Bounded implementation tasks then reuse the compact handoff defined in `design-for-change` (`references/design-handoff.md`); do not invent a second handoff format. Bounded implementation sequencing of fully resolved behavior (no system-boundary decision) routes to `change-planning`; if that plan turns out to need system-level decisions, it returns here.

In a design challenge, use the relevant SOLID checks from `design-for-change` to prioritize concrete coupling or caller-contract risks at shared boundaries. Name the impacted callers, compare the smallest correction with the proposed design, and require a way to verify the affected behavior.

## 1. Define the design problem

Establish:
- objective and observable acceptance criteria,
- non-goals,
- current architecture/flow,
- functional and non-functional constraints,
- compatibility and deployment constraints,
- material unknowns.

Inspect relevant code/config/tests/dependencies before proposing repository-specific architecture.

## 2. Identify invariants and ownership

State the invariants that must always remain true.
For each important piece of state identify:
- owner/source of truth,
- readers/writers,
- lifecycle,
- consistency requirement,
- trust boundary.

Trace the end-to-end control/data flow from entry point to durable/external effects.

For cross-boundary contracts, sketch the proposed service/module interfaces, message or data shapes, signatures and representative call flow before implementation. Delegate code-level shape selection to design-for-change; reuse its handoff rather than adding a second design artifact.

## 3. Failure and consistency model

Define as applicable:
- transaction boundaries,
- atomic vs eventual guarantees,
- retries/timeouts/backoff,
- idempotency/duplicate delivery,
- partial failure/crash recovery,
- concurrency/ordering,
- cache invalidation/staleness,
- external dependency failure behavior.

Do not label a system “exactly once”, “atomic”, or “idempotent” without specifying the boundary and mechanism.

## 4. Contracts and evolution

Inventory affected:
- public APIs,
- DB schemas/indexes/constraints,
- event/message formats,
- cache/persisted serialization,
- config/env/CLI contracts,
- client/server boundaries.

Plan mixed-version compatibility. Prefer additive evolution and expand/migrate/contract when needed. Consider rollback after new data/events have been emitted.

## 5. Security and privacy

Identify trust boundaries, authn/authz, ownership/tenant controls, sensitive fields/logs, untrusted inputs, outbound requests, secret handling, and abuse/resource exhaustion relevant to the design.

## 6. Performance and operations

Estimate bottlenecks from the real workload where possible:
- latency/throughput,
- CPU/memory/network/storage,
- query/index behavior,
- fan-out/batching,
- queue/backpressure,
- horizontal/vertical scaling limits.

Use local-precision-math for non-trivial capacity/precision calculations when useful.

Define observability:
- logs with useful identifiers but no secrets,
- metrics/invariants/SLO signals,
- traces where cross-boundary diagnosis matters,
- alerts and operational failure modes.

For consequential technology, data, operational or migration alternatives, use `engineering-decision-analysis` to frame hard constraints, short/long-term consequences, opportunity cost and reversibility. Use `evidence-driven-research` for version-specific or external evidence, not to substitute external docs for repository behavior. Avoid redundant option comparisons if `design-for-change` already documented the decision.

## 7. Compare alternatives

For consequential decisions compare at least two viable options unless one is clearly forced by existing architecture/requirements.

Evaluate:
- correctness/invariants,
- complexity,
- operational burden,
- performance,
- compatibility/migration,
- testability,
- reversibility,
- fit with existing code.

Do not choose the most sophisticated or familiar pattern by default. Select the simplest design that satisfies verified requirements.

## 8. MCP use

- external-context7 / local-context7: verify external library/framework capabilities at the installed/target version. Prefer external-context7 when enabled.
- local-searxng (preferred when enabled) or external-brave-search / external-tavily: verify current official support matrices, release notes, advisories, or standards when freshness matters.
- Browser MCPs: only when architecture depends on actual browser/runtime behavior.
- local-precision-math: capacity, precision, rates, sizing.

External tools resolve external facts; they do not dictate repository architecture.

## 9. Implementation plan

Produce an ordered plan that surfaces risk early. For each phase identify:
- files/components/contracts affected,
- intended behavior/invariant,
- implementation steps,
- tests/validation,
- migration/deployment/rollback considerations.

Avoid vague steps such as “update backend” or “add tests”. Make each step executable by another engineer.

## 10. Final gate

Apply the universal quality gate and additional plan gate from `00-core-global` when loaded. Otherwise check requested scope and acceptance criteria, actual repository evidence, compatibility and validation plan, safety/permissions and unresolved risks; do not claim a plan is implemented. Premortem for hidden dependencies, partial failure, concurrency/rollback, mixed versions, missed trust boundaries, and unnecessary abstractions. Label assumptions and unresolved decisions.
