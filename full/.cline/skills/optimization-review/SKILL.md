---
name: optimization-review
description: Review an identified, completed code change for suboptimal-but-correct code — missed reuse of existing code outside the diff, conflicting new abstractions, vocabulary drift, grounded performance issues, and design-principle violations. Use when asked to optimize a change, check whether it reuses existing code, or ask “is this the best way to write this?” about specific changed code. Defect hunting stays with `bugbot-review`; system-level redesigns route to `architecture-review`. Report-only by default. Skip trivial one-line changes, plans, and general “review this code” requests.
---

# Optimization review

Review code that is presumed correct (or whose correctness was just reviewed) for suboptimal form. The mission is what a diff alone cannot show: code that reimplements, conflicts with, or scatters what the rest of the repository already has. Do not edit unless the user explicitly asks to apply fixes.

## Subagent fan-out

**Standalone fallback:** If `00-core-global` is unavailable, use Solo unless the user allows delegation and the harness exposes the needed role/tools. Keep decisions and durable state on the primary; delegate only independent read-only work, preserve user changes, honor permissions and explicit model selection. Perform unavailable roles inline; never invent tools or bypass read-only mode.

When loaded, follow `00-core-global` Skill execution modes. Under **Delegated**:
- `@explore` — the main worker: bounded reuse/consistency search against the repository baseline. Start with **one** search; split into more children only for independent unresolved slices, within the backend's measured capacity.
- `@scout` — on demand only: framework/version idioms or official guidance that could materially improve the change. Sanitized public queries only — never send proprietary source to external endpoints; pin versions from the repository.
- `@bash` — diff/git noise on large changes.
- `@code-reviewer` — only for an explicit convention question; its default is defect review, which belongs to `bugbot-review`.

Under **Research-assist**, use `use_subagents` for search only. Under **Solo**, run the bounded searches on the primary.

## 1. Intake
Establish the review object explicitly: an identifiable set of changed code (working tree, staged, branch, commit range, or PR) with a pinned base/head, using the same diff-source discipline as `bugbot-review`. For PR/branch intake, record the resolved base and head SHAs, not just the moving refs. Reuse a prior `bugbot-review` inventory only when the **diff content is unchanged** — same base/head and the working tree in the identical state (verify, don't assume); otherwise re-derive it (cheap: `git status --short`, `git diff --stat`, then the relevant diffs).
- Correctness is **out of scope, not established**: likely defects are noted and routed back to `bugbot-review`, never chased or fixed here.
- A defect-only request (“find bugs”) is redirected to `bugbot-review` without performing a defect review.
- A mixed request (“bugs and optimization”) shares intake with `bugbot-review`: defect findings stay there; this skill runs the optimization pass only.
- Trivial one-line, typo, or rename-only changes are skipped with a one-line reason.

## 2. Repository baseline
From the `@explore` digest (or a bounded direct read), record a short baseline for the affected modules: established structure, naming, domain vocabulary, and where shared utilities live. Findings are judged against this baseline, not generic textbook taste.

## 3. Finding classes
Look for, in order of importance:
1. **Missed reuse** — new code reimplements a function/class/interface/constant/utility that exists elsewhere in the codebase (the primary mission; the match is usually outside the diff).
2. **Conflicting new abstractions** — the change introduces a second structure that overlaps an established one (a second `RetryPolicy` next to `RetryStrategy`; a new interface duplicating an existing contract).
3. **Vocabulary drift** — names that diverge from the codebase's established terms for the same concept.
4. **Grounded performance** — only with evidence: caller context proving a hot path, or a complexity/allocation/N+1/unbounded-growth analysis of the changed code. No “this could be faster” without a reachable path.
5. **Simplicity** — over-engineering, dead code, or needless indirection introduced by this change.
6. **Design-principle violations** — use the relevant SOLID checks from `design-for-change` when the diff introduces or worsens a costly responsibility, coupling, or interface problem. Cite the affected caller or contract and the smallest correction. Invoke the matching pattern skill for a focused structural judgment; route full redesigns to `architecture-review`.

## 4. Evidence bar
Evidence is scoped to the finding class:
- **Reuse and conflict** stand only with: the candidate's `path:line`, its contract/signature, equivalence of the behavior that matters to the **changed caller** (inputs, policy, side effects, failure behavior), and feasibility — the candidate is reachable from the changed code across the same runtime/deployment boundary, in the right dependency direction, without adding coupling that costs more than the duplication it removes. Name or signature similarity alone never becomes a finding; where two candidates match a name but differ in policy or failure semantics, report the distinction.
- **Performance** requires the changed-path evidence that grounded it: the hot caller, or the complexity/allocation/N+1/unbounded-growth analysis of the changed code.
- **Simplicity and design-principle** findings require the introduced code plus the concrete maintenance cost or risk they remove.
- **Vocabulary** findings require the baseline term they diverge from.

The report must state which scope was **not** searched; do not imply repository-wide coverage.

## 5. Priority and report
Scope-tag every finding: local / module / cross-module. A change that **deepens** an existing repository smell (another copy of the same logic, another method on an already-bloated class) ranks above a fresh local nitpick; a change that **reduces** a smell is a positive finding. Merge findings with the same root cause. Priorities are **advisory** — an optimization ranking, never a correctness blocker: P1 deepen-or-diverge risk and grounded hot-path issues, P2 missed reuse and design violations with a clean fix, P3 vocabulary and minor simplicity.

Use structure: Scope, Summary, Findings (priority, path:line, issue, *why this is better* — the concrete maintenance benefit or risk and the adoption cost, existing alternative with `path:line` evidence where the class has one, suggested change, confidence, effort), Unsearched scope, Validation, Remaining uncertainty. A clean “no material findings” verdict is a valid outcome.

## 6. Applying fixes (only when explicitly requested)
Apply authorized cleanups one bounded change at a time; after each, re-verify affected acceptance/regression obligations (AC/RG IDs where the change came from a tracked spec) and the relevant tests. Report what was changed and what was left, under the same evidence bar.

## 7. Final gate
Apply the universal quality gate from `00-core-global` when loaded. Confirm the review object was identified and pinned, every finding carries the evidence its class requires, unsearched scope is stated, and no defect claim was made as if verified.
