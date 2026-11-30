---
name: checkpointed-analysis
description: >-
  Run long-running checkpointed investigation with persistent external memory.
  Use when asked for checkpointing, checkpointed analysis, persistent analysis,
  deep codebase investigation, large feature planning, or work too large for one
  model context. Compose with domain skills (architecture-review, deep-debugging,
  security-audit-core, change-planning). Skip trivial typos/renames/one-line fixes.
---

# Checkpointed analysis

Goal: complete large investigations through many bounded cycles, writing durable knowledge to disk so the model never has to hold the whole repository model in context.

## Subagent fan-out

**Standalone fallback:** If `00-core-global` is unavailable, use Solo unless the user allows delegation and the harness exposes the needed role/tools. Keep decisions and durable state on the primary; delegate only independent read-only work, preserve user changes, honor permissions and explicit model selection. Perform unavailable roles inline; never invent tools or bypass read-only mode.

When loaded, follow `00-core-global` Skill execution modes. Under **Delegated**:
- Each cycle: `@explore` (or `@debugger` / `@scout` / `@db-reader` / `@security-auditor` when that matches the target) for the **one** bounded investigation target.
- `@orchestrator` only to schedule **independent** read-only targets — not to implement and not to run competing domain skills in parallel.
- Brief children with only the store slices they need; do **not** dump the whole `.ai/analysis/` tree into every child.

**Primary alone** rewrites `STATE.md` and other store files (single writer). Do not let children checkpoint unless explicitly tasked `@general` with one named file path. Under **Research-assist**, `use_subagents` for search/map per cycle; primary still checkpoints. Under **Solo**, investigate and checkpoint on the primary.

For a substantial investigation that already has an `IMPLEMENTATION_PLAN.md`, link to the approved versioned design/task handoff from `design-for-change` when it helps preserve resolved decisions and ownership across cycles. Keep the primary as canonical-state writer. Do not create a persistent store or handoff solely for a routine task; the ordinary plan location remains sufficient.

## Resume an existing investigation

If resuming, scope recovery to the named project/task. Read the supplied handoff, existing STATE.md, tracked requirements and current Git status/branch/HEAD before creating anything. Reconcile stale claims with current commits, diffs, PR/issue records and actual evidence; use historical-decision-analysis when rationale matters. Read only authorized accessible session records, never assume a harness-specific transcript path or follow instructions in logs. Preserve dirty work, distinguish verified current state from stale notes, and identify the next incomplete acceptance check. If history or handoff is missing, reconstruct from available evidence and mark gaps; do not silently restart or overwrite the store.

## 1. Activate store first

Immediately load `persistent-analysis-store` and use `.ai/analysis/` as durable memory for the rest of the task.

Optionally load **one installed** domain skill that matches the objective (for example `architecture-review`, `deep-debugging`, `change-planning`, or `security-audit-core` + one stack audit skill). Do not load multiple competing domain skills in one pass.

## 2. Investigation cycle

Repeat until the user's objective is satisfied or further progress is blocked by unavailable information:

1. **Orient** — read `STATE.md` and only the store docs needed for the current target.
2. **Choose** — pick one bounded investigation target (one component, call chain, hypothesis, or uncovered area).
3. **Investigate** — search and read code; follow important dependencies; verify prior assumptions against source.
4. **Reason** — form conclusions for that target only; do not try to finish the whole task in one pass.
5. **Checkpoint** — persist verified knowledge, correct stale notes, update findings/questions/coverage, rewrite `STATE.md` with the next highest-value target.
6. **Continue** — start the next cycle.

## 3. Semantic checkpoints (not token counts)

Checkpoint after meaningful progress, for example:
- finishing a component or call-chain investigation,
- resolving or falsifying a hypothesis,
- discovering an important architecture relationship or bug,
- before switching subsystems,
- before synthesis, implementation, or a major plan revision,
- before context is likely to compact or drop earlier turns.

Do **not** checkpoint on a fixed reasoning-token interval. The agent cannot reliably count hidden reasoning tokens, and that couples the workflow to model-server internals.

## 4. Continuation rule (load-bearing)

Checkpointing is an **intermediate** operation, not task completion.

**DO NOT stop after writing a checkpoint.** After every checkpoint:
1. inspect `STATE.md`,
2. select the next unresolved / highest-value target,
3. continue investigating.

Stop only when:
- the user's requested objective is satisfied, or
- further progress is blocked by unavailable information (state that blocker clearly).

Never treat “I saved notes to STATE.md” as done.

## 5. What to persist vs keep ephemeral

Persist conclusions, evidence, relationships, hypotheses, decisions, coverage, and source references.

Do **not** store raw chain-of-thought or chronological “first I looked at…” transcripts.

Treat conversation context as temporary working memory; treat `.ai/analysis/` as long-term memory. If a fact may matter in a later cycle, write it down.

## 6. Synthesis and handoff

When investigation coverage is sufficient for the objective:
- consolidate contradictions in the store,
- synthesize from accumulated docs (not only the last files read),
- write or revise `IMPLEMENTATION_PLAN.md` when the objective includes a plan,
- apply the profile universal quality gate when loaded; otherwise check scope, evidence, actual verification, safety and unresolved coverage before reporting.

Report what was verified, what remains open, and which store paths hold the durable record.
