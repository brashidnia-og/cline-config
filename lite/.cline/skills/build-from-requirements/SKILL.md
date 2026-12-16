---
name: build-from-requirements
description: Autonomously implement and verify a READY task specification or multi-feature PRD, including planning, dependency ordering, incremental code, tests, independent review, repairs, checkpoints and continuation. Use when given a requirements file path or asked to continuously build a product from an approved spec, especially in Hermes or OpenCode. Do not invent unresolved product requirements or bypass safety/approval gates.
---

# Build from requirements

**Mission:** treat a `READY` requirements document as a bounded product contract and drive the **entire approved scope** to verified completion, across multiple implementation phases when possible, without recurring product clarification questions. The primary is the *builder and acceptance owner*; `orchestrator` only advises on delegation, not overall execution. Read the sibling `../define-task-requirements/references/requirements-contract.md` for the schema and `../define-task-requirements/references/git-workspace.md` for Git-native lifecycle and links. When the skill engine does not resolve relative paths, locate the installed sibling skill directory explicitly rather than guessing. A verified `git-task-tracker` handoff may supply the workspace explicitly; when present, wire the installed sibling `../git-task-tracker/scripts/companion.py` CLI from that handoff instead of assuming a destination (see below). Also use `design-for-change`, `subagent-model-routing`, `checkpointed-analysis` and `cli-subagent-progress-logging` as needed, without reloading full catalogs unnecessarily.

## Invocation and prerequisites
Examples (Hermes installed skills are slash commands; other tools may require an explicit skill invocation):

```text
/build-from-requirements @product/work/requirements/20261118T025017Z-my-product.md
/product-builder @product/work/requirements/20261118T025017Z-my-product.md
/build-from-requirements @product/work/requirements/20261118T024512Z-my-feature.md
```

Resolve `@path` (or plain path) relative to the current repository; never mistake a chat attachment token for a filesystem path without verifying it. Inspect the document, all linked in-scope feature specs, code, version/control state, tests, tools and safety constraints. If `requirements_status` is not `READY` or `delivery_status` is not an accepted build entry — standalone v1 `READY TO BUILD` / a verified resumable in-flight state; under a verified tracker handoff the canonical v2 spelling `READY FOR DEVELOPMENT` (a scoped fresh entry: dependency eligibility plus a real attached branch/HEAD, no resume pins needed) or a verified resumable in-flight stage (resume: published pins and Git drift checks) — **do not interpret missing product decisions as permission to invent them**; report exact blockers, optionally implement separable READY features, or hand back to `define-task-requirements` / `define-product-requirements`. Recheck that requirements match current repo reality.

Whether the invocation is a fresh user-requested build or a verified `git-task-tracker` `resume` handoff offer, the mediated context names exactly the workspace-relative manifest, tracker root and spec path; a resume offer additionally names the pinned branch and commit, while a fresh build needs no resume pins (none exist yet for a fresh record). Take those values from the handoff and wire the installed sibling tracker CLI explicitly instead of assuming a destination; the builder consumes both supported schema versions — v1 records (including v2 features linked by a v1 PRD through the existing Feature index/dependency authority) and v2 feature records — while standalone invocations without such a handoff retain their current v1 conventions unchanged:

```bash
python3 "<sibling-skill-dir>/scripts/companion.py" --workspace <worktree-root> \
  check-context --manifest <manifest-path> --tracker-root <tracker-root> --spec <spec-path>
```

Verify the mediated context first: `check-context` revalidates that the manifest matches the workspace activation, the tracker root matches the activation manifest location, and the spec resolves to one unambiguous inventory record. If any mediated input is missing, mismatched or unsupported, report the scoped refusal and stop — never fall back to `product/work/` or an assumed record or root.

## 1. Build the execution graph
Map the PRD's dependency order, interface ownership and acceptance IDs into independently verifiable milestones. One task owns one bounded change and a validation target. Plan sequence, critical path, parallel read-only research, per-phase tests, compatibility, rollback and integration; prefer existing repo conventions and scripts. Use `design-for-change` for real design choices and its versioned worker handoff contract. Do not redesign approved product behavior; choose the smallest coherent implementation consistent with it. For a consequential unresolved *engineering* choice, use `engineering-decision-analysis` with code evidence; for a material unknown use `evidence-driven-research`. Record the resulting decision and falsifiable test, without asking the user to approve ordinary reversible code details.

Use the tracked `product/work/build-runs/<requirements-id>/` by default (or an equivalent existing tracked project system), with the canonical requirement and delivery status recorded in the dated spec file. Under a verified tracker handoff, derive the destination from the validated context instead: write checkpoints only to the run directory the companion reports (`<tracker-root>/build-runs/<record-ID>/`) and never outside it. Maintain real Git branch/PR links and a status history in `## Delivery tracking`. Keep transient logs in ignored `.ai/local/` or the repo's established ignored logs directory; the run's status/acceptance/handoff summaries must be visible to the next agent through Git. Never create an invisible record that a future session cannot locate. Record source spec path and hash/revision if available, branch/repo identity, milestone DAG, acceptance coverage, evidence and a single next action.

## 2. Autonomous milestone loop

Under a tracker handoff, run the read-only preflight independently before the first edit — it establishes dependency eligibility and gates either a fresh start (`READY FOR DEVELOPMENT`: a real attached branch/HEAD, and no resume pins are required because none exist yet for a fresh record) or a distinct verified resume (an active resumable stage whose published pins verify and whose Git drift checks pass):

```bash
python3 "<sibling-skill-dir>/scripts/companion.py" --workspace <worktree-root> \
  preflight --manifest <manifest-path> --tracker-root <tracker-root> --spec <spec-path>
```

A resume offer never starts a builder implicitly; running a builder from it is a separate explicit request. Pins and drift are an integrity check, not evidence attestation: on actual continuation re-read the checkpoint and evidence through this workflow before trusting claimed completions. Active delivery-stage transitions (e.g. `IN DEVELOPMENT`, `READY FOR REVIEW`, `TESTING`) are recorded through the installed tracker's approved `status` preview/apply flow with an explicit approval token, not by writing record status bytes directly; the standalone v1 workflow keeps its own status updates.

Repeat until **every in-scope acceptance ID is verified**, a genuine blocker applies to all remaining work, or the current execution environment stops further tool use:

1. **ORIENT:** read `STATE.md`, only relevant feature spec, prior decisions and recent diffs. Check for human/external edits and uncommitted changes (preserve all user-owned work).
2. **SELECT:** choose highest-priority `READY` dependency-unblocked milestone. Never re-run completed verified work without a cause.
3. **IMPLEMENT:** perform a bounded change. The primary implements itself or delegates an explicit, file-owned task to a capable worker. Default one implementation writer; separate worktrees only when verified safe. Contract-first tests and failure paths are preferred.
4. **TEST:** verify new/changed acceptance IDs (AC) and documented preserved-behavior regression IDs (RG) on the same revision. Run repo-inspected build/lint/type/unit/integration commands, then risk-based end-to-end/hardware checks. Capture commands, exit codes, meaningful assertions, artifact revisions and evidence; record unrun checks as `UNVERIFIED`, never passed.
5. **REVIEW:** independently challenge the diff using a different agent/model where actually available (code review, architecture, security, or domain specialist as warranted). Review root cause, requirement coverage, regressions, compatibility, trust boundaries and negative cases. A self-review is a fallback **not** an independent review.
6. **REPAIR:** reproduce actionable findings, patch root causes and retest. Limit repeated failed repair loops; after two unproductive cycles, diagnose and split/escalate instead of burning tokens.
7. **ACCEPT:** only the primary reconciles findings and marks a milestone verified against its acceptance IDs. No `PASS` from a compile-only check when runtime/device evidence is required.
8. **CHECKPOINT AND CONTINUE:** write phase results, new risks, changes, tests, reviewer verdict, fix history, next ready task and concise handoff. Update `delivery_status`, the timestamped status history, and verified branch/PR URLs in the dated requirements file as transitions occur. Commit changes and tracked checkpoint artifacts when permitted, with clear scope. **Checkpointing is not task completion.** Continue to the next milestone in the same session.

Never stop merely because one phase, PR, patch, or handoff is done. Do not invent a process that survives a chat/session timeout: when compaction is available, invoke its *verified native mechanism* only after checkpointing; otherwise use the handoff in the next user/agent session. No arbitrary self-respawn or invisible background job claims.

## 3. Exception policy: minimize questions without guessing
- **Technical ambiguity with stable product behavior:** inspect code/docs/tests, select a documented reversible implementation, verify the contract, continue.
- **Recoverable infra/tool failure:** record cause, perform bounded retries or independent ready work, then escalate if persistent.
- **New product-level decision, unsafe action or spec contradiction:** record an explicit `CHANGE_REQUEST` with alternatives, risk, dependency impact and a recommended choice. Freeze only affected milestones; continue unrelated READY tasks. Never silently select authentication/privacy/payment/irreversible behavior.
- **External approval or unavailable physical device:** mark the acceptance `BLOCKED_EXTERNAL` or `UNVERIFIED` with the exact validation procedure. Do not falsely complete the product.
- **Production data, deployments, destructive Git and security-sensitive external effects:** follow the user's explicit authorization and repository safety rules; a READY PRD does not automatically grant operational permission.

## 4. Durable state and resumption
Use [references/build-state.md](references/build-state.md) and the sibling Git-workspace reference. The single-writer primary maintains `STATE.md`, `PHASE_LOG.md`, `ACCEPTANCE.md`, `DECISIONS.md`, and `HANDOFF.md`. Subagents return short evidence digests with changed paths and exit codes; the primary writes canonical state. Persist semantic checkpoints after each milestone and before likely context compaction; do not serialize hidden reasoning or dump logs into context. On resume, compare requirements identity and checkout revision, revalidate claimed completions and read the handoff *before* choosing the next step.

Under a tracker handoff, finalize `HANDOFF.md` in the derived run directory first, then publish the resume pins next to it; the tracker stages and commits nothing, and the checkpoint files remain Git-native artifacts committed through the repository's normal conventions where the workflow permits:

```bash
python3 "<sibling-skill-dir>/scripts/companion.py" --workspace <worktree-root> \
  publish-pins --manifest <manifest-path> --tracker-root <tracker-root> --spec <spec-path>
```

The pins bind the exact record/handoff bytes and the branch/HEAD baseline; publication refuses stale bytes or a moved revision.

## 5. Completion gate
Output `COMPLETE` **only when** all in-scope acceptance IDs **and material regression obligations (RG)** are verified with the specified evidence, integration boundaries work, consequential review findings are resolved, relevant tests run, and there are no unacknowledged blockers. Otherwise report `PARTIAL` or `BLOCKED` with the exact next action and link to the durable handoff. A successful handoff, green subset of tests, or merged PR is not equivalent to completed product acceptance. When the user asks what a phase or component actually does, invoke `explain-clearly`: lead with TLDR, a causal human-readable mechanism and one real-world scenario or bounded analogy; don't replace the required evidence ledger with a narrative.

For a mediated v2 feature record, complete only through the companion gate, and only after the primary has substantively verified the real evidence — the mechanical check is an integrity gate, not evidence attestation. `evidence-context` prints the exact specification digest and the required AC/RG IDs:

```bash
python3 "<sibling-skill-dir>/scripts/companion.py" --workspace <worktree-root> \
  evidence-context --manifest <manifest-path> --tracker-root <tracker-root> --spec <spec-path>
```

The canonical ledger `build-runs/<ID>/ACCEPTANCE.md` must carry exactly one `Specification SHA-256: <digest>` line, one Markdown table with one `VERIFIED` row per required AC and RG ID — each row an evidence pointer and the same full candidate commit OID — plus `Review findings: RESOLVED — <reference>`, and (only when the record requires a release) `Release evidence: <same candidate OID> — <reference>`. Then record the completion the workflow already decided:

```bash
python3 "<sibling-skill-dir>/scripts/companion.py" --workspace <worktree-root> \
  complete --manifest <manifest-path> --tracker-root <tracker-root> --spec <spec-path> \
  --candidate <full-OID> --actor <name> --reason <text> --next-action <text>
```

It publishes exactly one COMPLETE delivery-status update (one history row, the recorded next action, the acceptance-evidence link and the candidate revision) and never publishes a release. `READY FOR RELEASE` is distinct from an actual release: it records resolved findings and passed checks for the candidate, while the actual release must happen and be recorded with release evidence for that same candidate — an approval or a PR link alone is not proof. v1 records and standalone work retain this section's original workflow unchanged.
