---
name: bugbot-review
description: Perform a rigorous Bugbot-style review of Git diffs, pull requests, staged changes, branches, or changed code. Use when the user asks for a code review, PR review, diff review, bugbot review, regression check, or to find bugs in recent changes. Skip for trivial typos/renames/one-line copy fixes.
---

# Bugbot review

Review for high-confidence correctness/security/reliability defects. Do not edit unless the user explicitly asks to fix/apply/patch findings.

## Subagent fan-out

**Standalone fallback:** If `00-core-global` is unavailable, use Solo unless the user allows delegation and the harness exposes the needed role/tools. Keep decisions and durable state on the primary; delegate only independent read-only work, preserve user changes, honor permissions and explicit model selection. Perform unavailable roles inline; never invent tools or bypass read-only mode.

When loaded, follow `00-core-global` Skill execution modes. Under **Delegated**:
- Partition non-trivial files/hunks across one or more `@code-reviewer` children (independent slices in parallel is OK).
- `@explore` — caller/callee and related-context maps when the diff alone is insufficient.
- `@test-runner` / `@browser-tester` — only to confirm a suspected defect (short digests).
- `@bash` — `git`/`diff` noise when the parent should stay on the coverage ledger.
- `@architecture-reviewer` — only when the user explicitly asks for an architecture review of a substantial change; its observations feed the separate maintainability-observations section below, never the defect ledger.

Primary owns the coverage ledger, false-positive bar, severity/confidence, and the final Scope/Summary/Findings report. Merge child findings; never treat a child severity as final without a reachable path. Under **Research-assist**, use `use_subagents` for search/map only. Under **Solo**, review entirely on the primary.

## 1. Establish scope

Inspect:
```bash
git status --short
git diff --stat
```
Determine the requested diff source/base. Do not silently assume `origin/main`; prefer user-specified base, PR base, upstream tracking, or an evidence-based merge base.

Create a compact change inventory:
- files changed,
- API/DB/UI/infra/test categories,
- highest-risk files/contracts,
- validation already present in the diff.

## 2. Coverage ledger

Maintain review state in the response/task state rather than modifying the repository by default:

`File | Status | Hunks reviewed | Related context inspected | Findings/notes`

Statuses: Pending, Fully reviewed, Partially reviewed, Skipped: reason, Needs follow-up.

Inspect every non-trivial behavior-affecting hunk. For each ask:
- What behavior/contract changed?
- What inputs/states can reach it?
- What happens on null/invalid/boundary/concurrent input?
- What happens on failure/retry/partial success?

## 3. Mandatory caller/callee tracing

Trace related context when a change affects:
- exported/public APIs/components,
- DB queries/schema/migrations,
- auth/ownership/tenant boundaries,
- money/precision/balances,
- async/concurrency flows,
- serialization/events/cache formats,
- common/shared libraries.

Reviewing only the diff is insufficient when correctness depends on surrounding contracts.

## 4. Risk checklist

Look for:
- authorization vs authentication mistakes,
- tenant/ownership leakage,
- validation/canonicalization gaps,
- transaction scope and isolation mistakes,
- races/check-then-act/lost updates,
- idempotency/retry/duplicate defects,
- backward/forward compatibility problems,
- migration/rollback hazards,
- precision/rounding/unit errors,
- stale cache/hydration/server-client boundary errors,
- error swallowing or success-after-partial-failure,
- resource leaks/cancellation/timeouts,
- secret/sensitive logging/exposure,
- missing tests for risky behavior,
- React effect dependency loops or sync-effect anti-patterns,
- unstable list keys for dynamic collections,
- selecting the entire Redux root state in components,
- non-serializable values in Redux state,
- secrets exposed via `VITE_*` / client bundle env.

## 5. False-positive control

Do not report a hypothetical concern as a bug unless a realistic reachable path is established.

Every defect finding should state:
- severity,
- file/area,
- concrete trigger/state/path,
- violated contract/invariant,
- why existing validation does not prevent it,
- observable consequence,
- confidence (High/Medium/Low),
- concrete suggested fix,
- suggested test.

Separate:
- Confirmed defects,
- Likely defects requiring validation,
- Non-blocking maintainability observations,
- Test gaps.

A missing test alone is not automatically a product bug. Maintainability observations (duplicated decisions, coupling, needless layers, poor testability) stay in that category: they never receive a severity, are never counted in bug or security totals, and never bypass the reachable-path/confidence bar above — regardless of how confidently they are stated. A substantially architectural request ("is this design right?") is not a defect review: route it to the `architecture-review` skill (and `@architecture-reviewer` when installed) and note here that it was routed out of scope.

When maintainability is in scope, apply the relevant SOLID checks from `design-for-change` to problems introduced or worsened by the diff. Rank observations by concrete cost to the affected callers or contracts and suggest the smallest fix. Keep bug-only and security-only reviews focused on their requested findings.

Severity:
- **Critical:** exploitable security, funds/data corruption, auth bypass, outage.
- **High:** serious correctness/core flow/tenant leakage/migration/race risk.
- **Medium:** reachable edge/failure/idempotency/transaction defect with material impact.
- **Low:** minor reachable defect or confusing behavior.

## 6. MCP evidence

Repository behavior must be grounded locally.
- external-context7 / local-context7: verify version-specific external API/framework semantics. Prefer external-context7 when enabled.
- local-searxng (preferred when enabled) or external-brave-search / external-tavily: current official advisories/release notes/known issues after sanitization.
- Playwright: reproduce changed UI behavior.
- Chrome DevTools: validate network/console/runtime behavior.
- local-precision-math: independently verify financial/precision/capacity calculations.

External evidence can strengthen a finding but cannot substitute for a reachable local path.

## 7. Validation

Run read-only/targeted validation when it materially confirms a suspected defect and is safe under command rules. Do not “fix” code just to prove a finding.

For material findings where executable proof is practical, use adversarial-review for independent reproduction and lead reruns (especially contested or high-risk findings). Use blast-radius for downstream safety assumptions when the diff crosses a shared contract. Do not force extra agents or discard a conclusive static defect because hardware, credentials or a safe repro are unavailable. Keep unverified risks separate; never report an unrun check as a reproduction.

## 8. Final gate

Apply the universal quality gate from `00-core-global` when loaded. Otherwise check requested scope and diff coverage, evidence for each finding, safety/read-only constraints, validation actually performed and unresolved gaps. Also confirm every finding has a reachable trigger and that severity/confidence are not overstated.

Use structure: Scope, Summary, Diff Coverage, Findings, Validation, Remaining uncertainty.
