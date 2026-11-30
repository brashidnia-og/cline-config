---
name: subagent-model-routing
description: Decide what the main-thread model keeps and what it delegates, and pick a sub-agent model from the models the user says are active — typically a strong hosted lead plus smaller, slower local LLM workers. Covers capability tiers, routing rules, concurrency, inference budgets, worker briefs, report schema, stop rules, and lead verification. Use when the user lists available or active models, asks which model should do a sub-task, or delegates work to local models (vLLM, llama.cpp, Ollama, custom endpoints).
---

# Sub-agent model routing

Goal: maximize correct, independently verified work per hour by keeping hard judgment on the main-thread (lead) model and sending bounded, checkable work to cheaper or local workers.

This skill is lead-only guidance. Never paste it into a worker prompt; workers receive only the brief (§5) and return the report (§6).

## 1. Inputs: which models are usable

The user's prompt (or project notes) names the active models. For each, establish before routing:

- **Name and endpoint** — how the harness reaches it (native sub-agent tool with a model setting, custom endpoint, CLI child).
- **Tier** — lead-capable hosted model, or limited worker (local, quantized, small, or slow).
- **Limits** — context window, per-inference reasoning budget, answer/output cap, measured tokens/sec and prefill speed, tool-calling reliability.
- **Concurrency** — how many requests the backend serves at once (one GPU/host usually means one active worker).

If the active set is not stated and cannot be read from configuration, ask once. Do not assume a model from an earlier session is still loaded. Do not assume one local backend is stronger than another — measure.

### OpenCode model-bound agents (opt-in)

OpenCode V2 selects a model through a named agent configuration; **mentioning a model in the task prompt does not switch runtime models**. The opt-in `bin/sync-opencode-model-agents.py` reads `opencode models --verbose` and creates *visible* role/model aliases with an exact `model:` binding and V2 permissions. Only configure this in a `cline-config` checkout when asked, not as a side effect of a coding task.

Run `python3 bin/sync-opencode-model-agents.py --list`, then `python3 bin/sync-opencode-model-agents.py --profile full --role scout --model "provider/exact-model-id"` (or `--profile lite`). Pick the exact installed agent ID for a worker role/model; if missing, report the unavailable binding and do not substitute a different model. `--all-models` is opt-in and creates many visible aliases that may hurt agent discovery. Confirm actual OpenCode V2 agent/model routing and role permissions with a test. This route applies only to OpenCode; Hermes has its own model/profile delegation.

## 2. Default capability assumptions

Treat each model/backend according to measured capability, not a permanent local-versus-hosted label. Local quantized and small inexpensive hosted models may struggle with long cross-file synthesis or tool reliability, **but this must be verified on the deployed model**; some local models may serve as the lead. Route by tested task outcomes, context quality, tool success, throughput and total verified cost. Give narrow, self-contained briefs to any worker likely to benefit from them.

## 3. Routing

**Lead keeps:**
- Architecture, trust boundaries, threat models, defining invariants.
- Cross-module, cross-service, or cross-contract reasoning; economic and concurrency/state-consistency problems.
- Novel or ambiguous scenarios; resolving conflicting evidence.
- Severity, exploitability, and impact judgments; security-sensitive patch design.
- Acceptance decisions, final verification, final report.

**Delegate to a worker when the task is** well-defined, independently executable, and produces a checkable result:
- Summarize or trace named files, call chains, state transitions, data/fund flows.
- Check named code paths against explicit invariants; search the codebase for a known pattern.
- Hunt for unexpected defects within an assigned scope — not only confirm the lead's hypothesis.
- Write focused unit, negative, property, or fuzz tests; implement a clearly specified fix.
- Run and interpret targeted lint/static analysis.
- Independently review another worker's change.

**Do not delegate:** "audit the whole repo", "fix all bugs", open-ended design, or anything whose result the lead cannot verify faster than doing it.

**Picking among workers:** prioritize verified success per unit of total cost/latency, respecting tool reliability and effective context limits. Long prompt → efficient prefill; difficult decisions → demonstrated decision quality; tool-heavy → reliable argument schema and result handling. Use `agent-skill-evaluation` to test routing changes, not to add evaluation overhead during routine builds. If no worker fits, the lead does it. Do not delegate merely to keep workers busy.

**Explicit selection wins.** When the user explicitly selects a model or reasoning effort for a worker (CLI flags, a named worker, or a handoff `model_selection`), that selection overrides the heuristics above. If the harness cannot honor it (no model/effort setting, no delegation tool), report the limitation and keep the work on the lead — never silently run a different model.

Workers may report findings of any severity; never suppress a finding because of which model raised it. Workers escalate on architectural ambiguity, unclear assumptions, conflicting evidence, or work beyond the brief.

## 4. Concurrency, writes, and state

- One active worker per backend unless the backend is measured to serve more without slowdown.
- Investigations are read-only. **Implementation writers are serial by default** (one writer at a time); parallel writers in separate worktrees are an explicitly enabled opt-in experiment, and still never two writers on one file.
- **Single writer for durable state:** only the lead writes analysis stores (`.ai/analysis/`, `STATE.md`), ledgers, and reports. Workers return reports — or proposed content/diffs for implementation work; the lead verifies, then checkpoints.
- The lead keeps working (planning, verifying, integrating) while workers run.

## 5. Inference budgets and the worker brief

- Use each model's supported reasoning mode and its configured per-inference reasoning ceiling — a ceiling, not a target.
- Budget final-answer/tool-call tokens separately from reasoning. If a backend caps total output, reasoning can starve the answer.
- Before first real use of a backend, run one probe: confirm the reasoning budget is enforced and long answers and tool calls are not truncated. Record the result.
- Keep distinct: per-inference reasoning tokens, answer tokens, total task tokens, context size, harness tool iterations, wall-clock limits.
- Never send backend-specific parameters (e.g. vLLM sampling extras) to hosted endpoints.
- Send focused excerpts and paths, not whole repositories or histories. A large context window does not make large prompts cheap on local hardware.

**For implementation work, use the structured, versioned handoff** owned by `design-for-change` (`references/design-handoff.md`): `schema_version` (currently 1; treat an unknown version as a reason to clarify, not to guess) plus `role`, `mode`, `objective`, `depends_on`, `owned_files`, `contracts_and_invariants`, `acceptance`, `validation_commands`, `model_selection {model, reasoning_effort}`, `budgets {tool_iterations, wall_clock_seconds}`, `escalate_if`, and `response`. The text fields below remain the minimum for research briefs; the handoff supersedes them for implementation tasks.

```text
OBJECTIVE:   one sentence
SCOPE:       files / functions / code paths (paths + line ranges)
INVARIANTS:  specific properties to check
NON-GOALS:   what not to touch or investigate
ALSO:        "Report any other defect you find within SCOPE."
MODE:        read-only | write (worktree path)
DELIVERABLE: findings report | tests | patch
ACCEPTANCE:  concrete check (e.g. test fails before fix, passes after; every claim cites file:line)
BUDGET:      tool iterations N; wall clock M minutes
```

Starting iteration budgets for limited workers: simple inspection 4–8, focused analysis or implementation 8–12, complex bounded work 12–20. Target tasks that return useful results in roughly 15–40 minutes; split larger ones. Tune from measured runtimes.

## 6. Worker report schema

```text
STATUS:      done | partial | blocked (reason)
FINDINGS:    per item: claim; file:line; violated invariant; attacker/caller-controlled input
             and prerequisites; reachable path; evidence (code quote / test output);
             confidence: confirmed-by-test | strong | speculative
TESTS:       commands run and the meaningful assertions they check
CHANGED:     files modified (write mode only)
NOT CHECKED: what in scope was not covered
ESCALATE:    questions for the lead
```

## 7. Observability and stopping

- Track per worker: ID, model/backend, objective, elapsed time, current activity, files touched, preliminary findings, tests run, blockers.
- Use the harness's native progress view. For CLI-launched children, follow `cli-subagent-progress-logging`.
- Slow but producing new evidence → let it run.
- **Unproductive** = two consecutive progress checks with no new files, evidence, or findings. Diagnose (prefill, slow decode, tool latency, repeated discovery, missing information, real blocker), preserve output, then narrow the brief and retry once, or escalate. No unbounded retries.
- For long tasks, continue from durable checkpoints (see `checkpointed-analysis`) rather than restarting discovery.

### Parallel coverage and competing proposals

Before fan-out, define the completion predicate, each worker's slice or hypothesis, pinned revision, evidence format and budget. Keep a coverage ledger; reconcile every required slice, deduplicate by root cause, and mark failed/dropped/missing workers as gaps. Retry a missing slice once if useful within budget, otherwise reassign or report it; a gap is not a pass. Do not paste raw worker dumps.

For explicitly authorized competing solutions, use arena: identical task and rubric, isolated read-only proposals by default, primary-owned synthesis. Parallel implementation remains opt-in with distinct worktrees and no shared state writes; never override explicit model choices or infer independence when a harness cannot provide it.

## 8. Lead verification

All worker output is untrusted until the lead verifies it. For each suspected defect:

1. Read the exact code; name the violated invariant.
2. Establish caller/attacker inputs, prerequisites, and the reachable path.
3. Validate the mechanism, preferably with a reproducible test whose assertions are meaningful.
4. Check existing mitigations.
5. Assess realistic impact.

Classify each as confirmed, strongly supported, speculative, or false positive. Contradictory worker results get an independent lead investigation. Accept a patch only after the lead verifies it fixes the root cause and preserves intended behavior. Passing tests or clean scans are not proof of correctness or security. Never run exploit-style tests against live or production systems without explicit authorization. Do not trade correctness for token savings.

## 9. Final report

State which model did what, then: confirmed issues; unconfirmed potential issues; false positives; invariants tested; areas reviewed; areas not adequately reviewed; reproduction evidence; remediations; residual risk.

## Research, decision and context budget

Route bounded source-finding to `evidence-driven-research` with explicit question, priority, source version, maximum useful output and stop condition. The lead retains significant decisions and applies `engineering-decision-analysis` using verified packets; separate evidence collection from authority to decide. Load detailed skills only when triggered and never ship entire research histories or decision matrices in a worker brief. Count redundant calls and context consumption, but prefer an additional targeted verification call to an incorrect cheap result. Maintain actual model/backend eval evidence under the skill-evaluation workflow.
