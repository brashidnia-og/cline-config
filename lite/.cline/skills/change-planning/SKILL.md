---
name: change-planning
description: Plan bounded, resolved code changes before editing, review the plan for unresolved questions, and — on request — enrich its tasks for less-capable models. Use for implementation plans of features, fixes, or refactors whose behavior is already resolved, and for reviewing or clarifying an existing implementation plan. Unresolved user-visible behavior routes to `define-task-requirements`; system/service/data-boundary decisions to `architecture-review` (full-only — without it, the primary runs the compact architecture challenge inline); code-level design choices to `design-for-change`. Skip for trivial typos/renames/one-line fixes.
---

# Change planning

Goal: produce an implementation-ready plan grounded in the actual repository, review it until it is decision-complete, and hand off work that does not need redesigning.

## Subagent fan-out

**Standalone fallback:** If `00-core-global` is unavailable, use Solo unless the user allows delegation and the harness exposes the needed role/tools. Keep decisions and durable state on the primary; delegate only independent read-only work, preserve user changes, honor permissions and explicit model selection. Perform unavailable roles inline; never invent tools or bypass read-only mode.

Follow `00-core-global` Skill execution modes. Under **Delegated**: `@explore` for map/paths; `@planner` for the phased plan draft; `@scout` if external deps/docs matter. Primary merges options, risks, and the gate—do not let `@general` own planning. Under **Solo**, do all steps here. Review-phase workers are specified in sections 7–9.

When product intent or acceptance is materially ambiguous, `define-task-requirements` owns the interview and tracked `product/work/` spec. Do not introduce a second `ai-ready-plan` format or `plans/` tracker. This skill sequences implementation **after** product intent is resolved.

## 1. Contract
Objective, acceptance criteria, non-goals, constraints, unknowns.

## 2. Inspect
Read relevant code, tests, config, and dependency versions. Trace current control/data flow. Do not invent APIs or folders.

## 3. Invariants and ownership
State invariants that must hold. Name state owners/sources of truth and trust boundaries.

## 4. Options and variation
Separate shared behavior from independent variation (constants vs algorithms vs capabilities vs lifecycle). For a real design choice, run the `design-for-change` procedure (installed alongside this skill): inspect conventions, name responsibilities/invariants/state owners, compare only genuinely viable options, pick the smallest coherent design, and challenge it with a sixth variant. For genuine algorithm/adapter variation behind a common contract, use `polymorphism-and-strategy`; for lifecycle/event-order rules or scattered transitions, use `state-machine-design` to assess fit and define the transition contract, then return here. Keep each comparison brief and tie the rationale to this repo.

## 5. Sequence
Ordered steps with: files/contracts touched, intended behavior, validation per step, migration/rollback if relevant. No vague “update backend” steps. If implementation follows, emit one bounded task per independently verifiable responsibility using the compact handoff from `design-for-change` (`references/design-handoff.md`): objective, owned files, contracts/invariants, acceptance, escalation. Plain-language briefs are fine for research.

When a SOLID concern changes the sequence, identify the affected caller or contract, the cost of leaving it as-is, and the smallest required step. Put any prerequisite refactor before the feature step that relies on it, and name the check that proves callers still work. Prioritize problems introduced or worsened by the change; leave unrelated cleanup out of the plan.

## 6. Risks
Compatibility, security, concurrency, failure/partial success, operability.

## 7. Review the plan
Adversarial completeness pass over the draft, by a reader independent of its author where available:
- vague or untestable steps,
- unresolved decisions or silently assumed defaults,
- unowned seams (a step consumes a contract that no step owns),
- acceptance criteria with no owning task or test,
- consumed interfaces with no named producer, or a signature that does not match it,
- steps contradicting stated invariants,
- risky steps missing rollback/compat,
- scope drift against non-goals.

`@explore` fact-checks references to **existing** code — symbols, files, and APIs that must already exist; this is how invented APIs are caught. Artifacts the plan intends to create are marked *proposed* and excluded from existence checks. If `@planner` did not author the draft, it may take a findings-only second read (never the author rewriting its own plan). Product-contract gaps route to `define-task-requirements`; system-boundary gaps route to `architecture-review` — where that skill is not installed (for example, the lite profile) the primary runs the compact architecture challenge inline: invariants, ownership, contracts, and the failure/consistency model.

## 8. Iterate and ask
Before asking, triage the open items from §7: answerable from evidence (resolve and record, without asking); safe defaults for reversible choices (record the default, rationale, and how to verify — explicitly not user approval); and owner decisions — user-visible behavior, security/privacy/data, deployment, policy. Batch only the owner decisions, highest impact first, each with a short ID, a recommendation, and what it blocks; user silence is never approval.

After each reply, close only the IDs it clearly answers and keep the rest as blockers. Apply each answer to the draft and **re-run §7 on the steps and seams it affects** — an answer that changes an interface or dependency can reopen other steps — before the plan can be decision-complete. “Looks good” or a blank reply closes nothing. If questions stay unanswered, stop and report the exact unresolved blockers. When no blocking items remain, the plan is **decision-complete** — an outcome of this review, not a delivery status, not build authorization, and not user approval.

## 9. Enrich (only when explicitly requested)
When the user asks for guidance aimed at a less-capable model, add execution detail to each bounded task using the existing `design-for-change` handoff format (`references/design-handoff.md`): exact files, signature skeletons, dependency ordering, test expectations (test name, exact assertions, the verified command, and what success looks like), and stop/escalation rules, following that reference's optional enriched-detail section. Skeletons stay marked *proposed* (distinct from verified symbols); no required field is added, removed, or redefined, and the schema version does not change. Plain-language briefs remain valid for research work.

## 10. Gate
Apply the universal quality gate from `00-core-global` when loaded. Otherwise check: requested scope and non-goals, evidence for each plan claim, labeled assumptions and unresolved decisions, and handoff completeness. Do not edit unless the user asks to implement.
