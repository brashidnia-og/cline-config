# Parked: feature-lifecycle driver

Status: **parked, not built** (2026-12-02, after two review rounds of the three-skill plan). Recorded so the design is not lost and the un-park conditions are explicit. This is a decision record, not a spec: no `SKILL.md` exists for it.

## What it would be

A thin orchestrator **skill** (not an agent) running on the primary session — it needs the direct user relationship and must own durable state; subagents cannot do either. It *sequences and never re-implements* the stage owners:

1. Requirements → `define-task-requirements` (user gate: "requirements done?")
2. Plan → `change-planning` (author → review → iterate-and-ask → opt-in enrichment; user approves the decision-complete plan)
3. Build → `build-from-requirements` (delegated intact — it already owns plan→build→test→review→repair→resume)
4. Verify → `test-engineering` + `test-runner`/`verifier` as an independent audit (not a second acceptance gate)
5. Optimize → `optimization-review` (user chooses: fix / defer / accept)

## Corrected design constraints (from the review rounds)

- **Explicit entry point only** (`/feature-lifecycle <idea|spec>`); never a generic spec-path trigger.
- **No new delivery statuses.** The existing `DEFINING` / `READY TO BUILD` / `IN PROGRESS` / `READY FOR REVIEW` / `TESTING` / `COMPLETE` / `BLOCKED` machine cannot encode the driver's gates (plan awaiting approval vs approved vs enrichment skipped). The driver records only its own state in an *existing* tracked record: pending gate, disposition, authorization scope, and the spec/plan revision it applies to.
- **One canonical gate location** must be chosen when un-parked: the spec's `## Delivery tracking` section (`define-task-requirements/references/git-workspace.md`) and the builder's run state (`build-from-requirements/references/build-state.md`) serve different purposes; the driver's gate record must live in exactly one of them.
- **Approval binds to the actual plan revision** (plus the spec revision and authorization scope); a material change to the plan invalidates prior approvals.
- **Silence → persist once and stop.** Unanswered gates are recorded and the driver stops; it never infers approval from silence and does not re-ask without changed evidence.
- **The driver enforces its own gate before handing to the builder** — an unchanged builder admits READY specs and will not recognize a driver-only pending approval.
- **The post-build audit must not modify code** and must not carry stale verification after fixes.

## Un-park conditions

1. The chain (`define-task-requirements` → `change-planning` → `build-from-requirements` → `optimization-review`) has been used on a real feature, and cross-session recovery (a fresh session resuming at the right gate with the right authorization) is a demonstrated pain point, not a hypothetical one.
2. A paired fresh-session test (per `agent-skill-evaluation`) shows the driver prevents a failure the manual chain does not: interrupt before plan approval (no unapproved plan executed) and mid-build (no repeated accepted phase), measured on the actual local model/backend.
3. One canonical gate location is chosen and the transition set (approve / change-request / skip / block / drift) is implemented in the existing tracked record.

Until those hold, running the stage skills in sequence (`/define-task-requirements` → `/change-planning` → `/build-from-requirements` → `/optimization-review`) gives the same plan *review* — reviewed until decision-complete, questions batched, enrichment on request — but **not** the driver's durable *approval* gate: `build-from-requirements` starts from a READY spec and does not check whether the plan was approved, so a fresh build session will not know. If you want that gate in the manual workflow, the session that invokes the builder must enforce it *before* calling `build-from-requirements` — pass the decision-complete plan and its revision in the build request. Recording the approval in the spec's delivery tracking is *evidence for resumption*, not enforcement: the builder checks the spec's READY status, not plan approvals.
