# Requirements contract (schema v1 and v2)

This contract is shared by `define-task-requirements`, `define-product-requirements`, and `build-from-requirements`. The authoring agent writes complete requirements, not code-level implementation instructions disguised as requirements. For tracked file names, delivery lifecycle, timestamps, branch/PR links and audit history see [git-workspace.md](git-workspace.md).

## Required metadata

At the start of each requirements document use this literal, plain YAML frontmatter (no YAML library is required for the companion validator):

```yaml
---
requirements_schema_version: 1
kind: feature
id: FEATURE-001
requirements_status: DRAFT
delivery_status: DEFINING
parent_product: none
---
```

For an umbrella PRD use `kind: product`, `id: PRODUCT-001`, `parent_product: none`. **Requirements** status values are `DRAFT`, `READY`, `SUPERSEDED`; **delivery** status is separately tracked as `DEFINING`, `READY TO BUILD`, `IN PROGRESS`, `READY FOR REVIEW`, `TESTING`, `COMPLETE`, or `BLOCKED`. Follow [git-workspace.md](git-workspace.md) for transitions and the required delivery tracking section. Each feature within a product uses the umbrella product ID for `parent_product`. When READY, preserve a stable ID; an approved changed requirement must update its acceptance, tests, and decision log, and dependent features must be rechecked. No silent scope creep.

## Schema v2 tracked records (optional git-task-tracker)

Standalone v1 authoring above is the default and stays unchanged: without a tracker, documents keep `requirements_schema_version: 1` and the v1 delivery vocabulary. An explicitly invoked `git-task-tracker` may instead track features as schema v2 records; the mediated builder reads both supported versions:

- **v2 feature record:** frontmatter `requirements_schema_version: 2`, `kind: feature`, a unique `FEATURE-…` `id`, `requirements_status: DRAFT`, `delivery_status: BACKLOG`, `parent_product: none`, and — for features only — an explicit `release_required: true` or `release_required: false`; no default is inferred, optional while `DRAFT` and required (an explicit `true`/`false`) once `requirements_status: READY`. `add` creates exactly one such standalone DRAFT/BACKLOG record through preview/apply; a canceled or incomplete authoring conversation leaves no record unless the user explicitly asks to save the draft as a separate deliberate step.
- **Canonical v2 delivery labels:** `BACKLOG`, `READY FOR DEVELOPMENT`, `IN DEVELOPMENT`, `READY FOR REVIEW`, `TESTING`, `READY FOR RELEASE`, `CLOSED`, `BLOCKED`, `COMPLETE`. The v1 spellings are legacy aliases normalized at the read boundary (`DEFINING` → `BACKLOG`, `READY TO BUILD` → `READY FOR DEVELOPMENT`, `IN PROGRESS` → `IN DEVELOPMENT`); never write a v1 spelling into a new v2 record.
- **Dependency declarations:** a standalone v2 feature record MAY declare `depends_on` as an inline list or YAML block list of `FEATURE-` IDs; when the elicited decisions confirm no prerequisites, write the explicit empty `depends_on: []`. Absence is structurally allowed while requirements are unresolved — it is not corruption — but development eligibility is then undecidable: `next` and the board report `undecidable`, and no silent "no dependencies" default is invented. A standalone feature's own declaration is authoritative for its dependencies; once the feature is linked to a parent product PRD the PRD Feature index `Depends on` cell is the authority and any redundant record declaration must match it.
- **Readiness never strengthens the semantic gate:** tracker readiness states and mechanical transitions are state/integrity mechanics. `requirements_status: READY` still requires the semantic gate below in full; no mechanical check replaces, bypasses or strengthens it.

## Required sections and meaning

Both product and feature documents use the headings below; explicitly write `Not applicable — reason` where a heading genuinely does not apply rather than leaving an empty placeholder.

1. `## Objective and users`: who, the problem, expected measurable outcomes, current vs target state.
2. `## Scope and non-goals`: in/out, MVP vs deferred, precise boundary and precedence.
3. `## Behavioral scenarios`: actors, preconditions, actions, outputs, errors/retries/cancel/recovery and state transitions. Include representative examples and edge cases.
4. `## Interfaces and data`: APIs/events/schemas/ownership/authentication, storage/retention, integration contracts, versioning. Product PRDs additionally describe cross-feature seams.
5. `## Quality and constraints`: security/privacy, platform, performance budgets and conditions, accessibility, reliability, operating cost, rollout/rollback and invariants.
6. `## Acceptance criteria`: stable `AC-<ID>` clauses, concrete expected result and negative/failure cases; mapping from each criterion to automated test, integration check, hardware validation, or explicit manual evidence.
7. `## Verification strategy`: required environments, fixtures, evidence, baseline, feature and end-to-end test plan. For changes to existing behavior, document preserved-behavior **regression obligations (RG IDs)**; commands must be inspected if claiming they exist.
8. `## Dependencies and delivery`: gates, cross-feature dependencies, rollout steps, delegated decision boundaries. The product PRD contains a feature index described below. For a v2 feature record, record the explicit `release_required` decision (`true`/`false`; optional at `DRAFT`, required at `READY`, taken at the lifecycle `ready` step; a fresh readiness re-takes it) and its consequence: a release-requiring feature must carry release acceptance evidence bound to the exact candidate revision in the builder's canonical `build-runs/<ID>/ACCEPTANCE.md` ledger — an approval or a PR link is not proof.
9. `## Decisions and defaults`: decision ID, user-authorized vs safe-default vs inferred, alternatives, why and impact; include known constraints and deferred choices.
10. `## Open gaps`: `None blocking` only after reviewing known ambiguities; otherwise gap ID, category, owner, impact and next question/research target.
11. `## Delivery tracking`: owner, current blocker/next action, real branch/PR links or `None yet`, related specs, acceptance evidence and timestamped status history. Frontmatter is authoritative for the current statuses. Release evidence lives only in the builder's canonical acceptance ledger (`build-runs/<ID>/ACCEPTANCE.md`), never in this record: when `release_required: true` that ledger must carry `Release evidence: <candidate OID> — <reference>` for the same candidate revision that completed the work, and this section links the ledger as the acceptance evidence; `READY FOR RELEASE` is not a release.

## Regression contract for existing behavior

For changes to existing systems, **preserve relevant existing observables explicitly**, separate from new/changed acceptance criteria. Identify at-risk callers, shared state and schemas via repository inspection; avoid an exhaustive inventory of unrelated functionality. Assign stable `RG-<ID>` identifiers and write this table under the feature's `## Verification strategy`:

| Regression ID | Existing behavior to preserve | Why affected / inspected path | Existing proof | Required proof |
|---|---|---|---|---|
| RG-001 | <observable invariant> | <shared caller or contract path> | <test or none> | <test or manual evidence> |

If inspection shows no plausible regression surface, record `Not applicable — no shared affected caller/state/contract; inspected <paths>`. Greenfield features may have no existing behavior; explain why. A material RG row with missing verification blocks `COMPLETE` just like an unverified acceptance ID. Do not fabricate tests or treat an absence of test failures as a meaningful regression pass.

## Product feature index

A product document MUST contain exactly one feature index section with a Markdown table:

```markdown
### Feature index
| Feature ID | Requirements path | Depends on | Status |
|---|---|---|---|
| FEATURE-001 | 20261118T024512Z-session-recovery.md | none | READY |
| FEATURE-002 | 20261118T025101Z-lobby-migration.md | FEATURE-001 | READY |
```

Paths are relative to the PRD file's directory and must point to real files. A `READY` umbrella PRD requires every in-scope MVP feature indexed as `READY` and its file `requirements_status: READY`, and defined end-to-end integration acceptance across feature boundaries. Deferred features must be explicitly outside MVP and cannot be advertised as READY. No dependency cycles.

Schema v2 PRDs may group features into epics: the Feature index gains an optional `Epic` column (added only when grouping needs it; adding it gives every other row a `none` Epic cell) plus exactly one optional `### Epic index` section with columns `ID | Title | Goal` and bare positive integer IDs. Duplicate epic or feature IDs are refused, column order is free and unknown/duplicate columns are refused. An epic number is uniquely attributed to exactly one product PRD and a feature has at most one product parent and — within it — at most one epic; a feature's epic membership resolves only from a valid matching Feature index row whose epic is listed in that product's Epic index, so unknown or foreign epic membership blocks the feature. Standalone v1 PRDs stay ungrouped and readable — an `Epic` column or `### Epic index` there is refused — and may still list v2 feature records; the mediated builder reads both supported schema versions.

## READY gate: no product clarification needed by builder

- In-scope choices with materially different product outcomes have an explicit, user-authorized decision. Do not treat default-by-silence as approval.
- Boundaries include error and recovery paths and authorization rules.
- Every important outcome has observable, falsifiable acceptance criteria and a verification plan; affected existing behavior has RG evidence or documented non-applicability after inspecting callers/contracts.
- Known technical uncertainties are classified as bounded build-time research or blockers, rather than unknowingly passed as missing requirements.
- Product PRD features are READY and integrated with consistent interfaces and sequencing.
- No unresolved `BLOCKING_PRODUCT_DECISION` / contradictory requirement in the document or linked in-scope features.
- A reviewer uninvolved in writing it can answer: *What exactly should the builder deliver and how can it prove it?*

## Tracked record operations (installed git-task-tracker)

A verified `git-task-tracker` handoff carries the exact workspace-relative manifest, tracker root and spec path (plus, for a resume, the pinned branch and full commit OID). A brand-new record has no spec path before its preview: the approved destination printed by the `add`/`add-product` preview becomes the spec path after apply. Every companion subcommand takes the explicit canonical workspace-relative `--manifest`/`--tracker-root`/`--spec` values and `--workspace` selects the Git worktree (default: the current directory) — never a fallback to an assumed record or root. The tracker root may be custom (e.g. `init --root product/work`), so the companion context must carry it explicitly; `add-product` takes only `--manifest`/`--tracker-root` because its record does not exist before the preview. Validate an existing record's context with the installed sibling companion CLI and never fall back when an input is missing, mismatched or unsupported:

```bash
python3 "<sibling-skill-dir>/scripts/companion.py" --workspace <worktree-root> \
  check-context --manifest <manifest-path> --tracker-root <tracker-root> --spec <spec-path>
```

Report the scoped refusal and stop; never assume a record or root.

- **Add:** exactly one standalone v2 DRAFT/BACKLOG feature record per approved preview/apply — `cat draft.md | python3 "<tracker-skill-dir>/scripts/tracker.py" add --slug <slug>`, then `--apply <token>` only with the user's explicit approval of the exact previewed plan. **`add-product`** creates one standalone v2 DRAFT/BACKLOG product record through the same draft mechanics; a new product draft requires a parseable (possibly empty) Feature index and an empty or absent Epic index — every epic number is allocated later through the shared sequence in approved edits.
- **Lifecycle:** approved `lifecycle ready|close|reopen` preview/apply through the same companion (`--actor`, `--reason`, `--next-action`, then `--apply <token>`). `ready` only from DRAFT/BACKLOG — a v2 feature requires an explicit `--release-required true|false`; `close` is feature-only unfinished work (a v1 record needs the explicit `--upgrade`); `reopen` returns a CLOSED feature to DRAFT/BACKLOG so readiness must be repeated.
- **Add-epic:** `companion.py add-epic --spec <product> --title … --goal … [--upgrade]` adds one `### Epic index` row to a product PRD; the epic number is allocated from the one shared tracker-number sequence. A schema v1 product record requires the explicit approved `--upgrade` (v1→v2 frontmatter normalization is part of the row; delivery history keeps its original bytes); v2 records refuse `--upgrade`.
- **Link-epic:** `companion.py link-epic --spec <product> --feature <ID> --epic <number|none> [--depends-on …]` links one feature to one epic of one product PRD or explicitly ungroups it (`--epic none`). For the initial link the row's dependencies come from the feature's explicit `depends_on` declaration or an explicit `--depends-on` argument (`none` is an explicit empty set); when the feature declares none the link must supply `--depends-on` — with neither authority the link is refused, so the feature's dependencies are never silently edited, and when both are available their sets must match. An existing same-parent move changes only the Epic cell (Depends on and Status cells are preserved byte-for-byte); record IDs, `depends_on` declarations, delivery history and every other byte stay untouched and no link is implicit — a feature whose `parent_product` names another product is refused. Publication is feature-parent first, PRD second; a partially published link is recovered by replaying the same approval (a stable replay writes nothing) and stays dependency-ineligible until recovered, while an intervening edit refuses and preserves the files.
- **No readiness bypass:** delivery `status` transitions cannot move a record out of `BACKLOG` and no builder may start from it; `COMPLETE` requires the verified acceptance evidence above.
- **Shared numbers:** one tracker-number sequence spans feature records, product records and parsed PRD epic numbers (the maximum existing number plus one, or 1 when none is in use); allocation is refused whenever occupancy cannot be established, and a number referenced by more than one source is withheld as a collision and stays unusable until reconciled.
- **Backfill:** approved tracker-number backfill names existing record IDs only (`companion.py backfill FEATURE-<ID> …`); it never scans or renumbers unnamed records, never upgrades schema version, and allocates from the same shared sequence (an already-recorded number is replayed only while it still resolves uniquely to that record).

## Suggested feature example (abbreviated; expand for real work)

```markdown
---
requirements_schema_version: 1
kind: feature
id: FEATURE-001
requirements_status: READY
delivery_status: "READY TO BUILD"
parent_product: PRODUCT-001
---
## Objective and users
A player can resume a paused local match after a process restart.
## Scope and non-goals
In: same-device resume of last verified snapshot. Out: transfer between devices.
## Behavioral scenarios
Given verified snapshot S, when app restarts, then user sees Resume and restoring S resumes exactly once.
Given truncated snapshot, when app starts, then do not resume it; show safe new-match option.
## Interfaces and data
Snapshot version is validated before state mutation; existing game state remains authoritative.
## Quality and constraints
No corrupted snapshot can update the live game. Recovery writes are atomic.
## Acceptance criteria
- AC-F001: Valid snapshot restores once, asserted by integration test.
- AC-F002: Truncated snapshot is rejected without mutating state, asserted by corruption test.
## Verification strategy
Automated persistence integration tests; manual restart test on target device; record evidence.

### Regression contract
| Regression ID | Existing behavior to preserve | Why affected / inspected path | Existing proof | Required proof |
|---|---|---|---|---|
| RG-001 | An existing match can start without a snapshot | Existing and recovery paths share initialization | Existing match-start test | Run match-start test on this revision; record output |
## Dependencies and delivery
No feature prerequisites.
## Decisions and defaults
DEC-01 (user decision): local-only resume; cross-device transfer deferred.
## Open gaps
None blocking.
## Delivery tracking
The canonical current statuses are in frontmatter.
- **Primary owner:** Feature author
- **Current blocker:** None
- **Next action:** implement FEATURE-001
- **Branches:** None yet
- **Pull requests:** None yet
- **Related requirements:** PRODUCT-001
- **Acceptance evidence:** Not started
### Status history
| UTC timestamp | From | To | Actor | Evidence / reason |
|---|---|---|---|---|
| 2026-11-18T02:45:12Z | DEFINING | READY TO BUILD | Feature author | Requirements READY gate checked |
```

Do not declare the *example* READY in actual work without verifying it is complete for the actual product. The companion validator checks structural readiness, not semantic completeness, so the reviewer gate remains essential.
