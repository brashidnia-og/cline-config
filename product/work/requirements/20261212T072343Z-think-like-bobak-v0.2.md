---
requirements_schema_version: 1
kind: feature
id: FEATURE-THINK-LIKE-BOBAK
requirements_status: READY
delivery_status: "READY FOR REVIEW"
parent_product: none
---

# Feature: `think-like-bobak` v0.2 (calibrated rules, delegated context gathering, small-model support)

## Objective and users

**Users:** Bobak and the agents acting for him (Hermes, Claude Code, Codex, Cursor, OpenCode, Cline), on strong hosted models and on smaller local models (e.g. local Qwen).

**Problem:** v0.1 holds the 5-step flow, the W1–W5 scale and the table formats, but (a) the calibrated preferences live only in `references/calibration.md`, (b) step 1's code deep dive floods the main thread, and (c) a small model is likely to get the scoring, gates and table rules wrong.

**Success:** `/think-like-bobak` produces the map + 3 tables + recommendations with the calibrated defaults applied. Step 1 can be delegated to workers that return dependency-map rows. Scores, gates, tie-breaks and completeness checks come from a deterministic script, so a small model only has to classify and fill in fields.

**Verified current state:**

- v0.1 exists byte-identical in `full/` and `lite/.cline/skills/think-like-bobak/` (SKILL.md, `references/calibration.md`, `references/calibration-scenarios.md`, `evals/evals.json`). Expected skill counts were updated to 54/37 in `tests/test_design_guidance.py` and `tests/test_multitool.py`. 263/263 tests passed at v0.1.
- Calibration: all 8 scenarios answered (C1–C8; CP1–CP27; AV1–AV10).
- An installed copy exists in `~/.hermes/skills/cline-config/think-like-bobak` (managed marker), but it predates the step-1 and calibration edits.
- Delegation modes come from `full/.clinerules/00-core-global.md:39-51` (Delegated / Research-assist / Solo; unavailable roles fall back to Solo). Roles: `agents/full.list`, `agents/lite.list` (`explore`, `scout` exist in both).
- Skill scripts precedent: `android-wireless-adb/scripts/discover_wireless_devices.py` (stdlib; tested by `tests/test_android_wireless_adb.py`; `py_compile` step in `.github/workflows/validate.yml`).
- `.gitignore` does not ignore `.ai/`.
- Other, uncommitted work in the main checkout (README.md, install-common.sh, multitool.py, requirements/build skills) belongs to other efforts. This feature is built in a separate worktree (`../cline-config-think-like-bobak`, branch `feat/think-like-bobak` from `origin/main` 9f645b9) so the shared checkout's HEAD is untouched.

## Scope and non-goals

- **In scope:** SKILL.md rules from calibration; a Subagent fan-out section; `scripts/decide.py` + tests; templates/weights references; step checkpoint files; evals; README entry; install + discoverability check.
- **Non-goals:** changing other skills; the installer unification from C6 (separate effort); automatic model switching; claiming small-model quality gains without a measured `agent-skill-evaluation` run.

## Phased plan (stop and report after each phase)

### Phase 1: Promote calibration into SKILL.md

1. Add a **"Bobak's defaults"** block (≤ 15 lines), each line citing its CP/C: vendor/platform boundary interface shaped by our concepts (CP1); no closed small-vendor dependency for core capabilities, big cloud providers OK, peripheral features exempt behind an interface (CP11, CP25); portable formats for long-lived data (CP3); dependency weight proportional to the problem (CP6); fix every future path through one choke point plus defensive recovery tuned to UX (CP19, CP20, CP17); quality first, debt only for business-critical immovable deadlines, proper fix in parallel (CP12, CP13, CP23); schedule margin counts (CP21); incremental delivery (CP22); upgrade proactively unless under deadline (CP24); usage-priced/scale-to-zero (CP26); phase features before unification (CP15); Python over Bash (CP16); cheap MVP behind an interface (CP9).
2. Weight table updates: closed small-vendor core dependency = W5 gate; schedule-margin impact explicit at W2–W4 by deadline criticality.
3. Step 1/2 rules: every option states the deciding context (data size, traffic, business stakes, deadline/margin, platform limits). Ask when stakes are unknown; conditional recommendations are allowed. Options may be **combinations** (C8 hybrid). Spell out "known instances only" vs "every future path".
4. Step 5 rules: for a less familiar pattern add "better when / worse when" (CP2). When a premise depends on an unverified capability (e.g. BLE latency), Next step = spike.
5. Tag calibration entries by tension (`#wrapper #format #bug-class #build-vs-buy #deadline #generalize #upgrade #infra`).
6. (Added 2026-12-12, D7) **Context-modifiers table**: deciding context adjusts specific weights, each row citing its calibration ID; applied modifiers listed under table A.

**Status:** done (commit cd4b364 + modifiers commit).

**Acceptance:** each new rule cites its calibration ID; SKILL.md ≤ ~220 lines; full and lite identical; `python3 -m unittest discover -s tests` passes.

### Phase 2: Delegated context gathering

1. Add a `## Subagent fan-out` section that follows `00-core-global` modes. Under Delegated: `@explore` × 2 (upstream, downstream) and `@scout` (library/version facts) when external dependencies matter. Under Research-assist: read-only search fan-out only. Solo fallback.
2. **Size gate:** delegate only when the touch point spans more than 1 module or crosses a boundary; otherwise the primary reads the code itself.
3. **Worker brief** (fixed): entry symbol(s), searches to run, max files, output schema, stop rules. **Edge-row schema:** `from, to, kind, break_risk, evidence (file:line), verified|inferred`. Workers return rows only, no prose.
4. The primary merges the rows, re-verifies the 2–3 riskiest edges itself, and owns steps 2–5.
5. (D8) **Disagreement loop:** log each run's recommendation (`.ai/think-like-bobak/decisions.md`: date, decision, R1, modifiers applied). When Bobak's actual pick differs, ask why-this / why-not-the-others and propose a calibration entry for approval. When it matches, note which modifier decided it. Never edit calibration without approval.
6. (D9) **Helper fallback:** if a referenced skill or role (evidence-driven-research, blast-radius, define-task-requirements, adapter-pattern, design-for-change, reflect, @explore, @scout) is unavailable, perform that step inline.
7. (D10) **Overlapping skills:** when another installed skill covers the same decision (e.g. `engineering-decision-analysis` or a repo-level/project skill), name it to Bobak. Repo-level skills are preferred by default. An explicit `/think-like-bobak` invocation wins for that decision. Offer a side-by-side comparison when the two would recommend differently.

**Acceptance:** section matches the shape of existing fan-out sections; the brief and schema are in `templates/`; evals assert that delegation is skipped for a single-module decision, that an overlapping skill is named, and that a disagreement triggers why/why-not questions.

**Status:** done (commit 5eb5395). Evals 4–7 added; installer dry-runs (full, lite) include the skill and `templates/`; test suite passes. The evals are structural scenarios, not measured model results.

### Phase 3: Small-model support

1. `scripts/decide.py` (stdlib, Python ≥ 3.11). Input: JSON options (name, door, simplicity, blast radius, effort, pros/cons with W and a `?` flag, scenario beats). Output: Markdown tables A and B plus a score line. It applies the W5 gate, tie-break (≤ 2 points → door, then simplicity) and **completeness checks** (≥ 3 options or a stated reason, every claim weighted, every option in every scenario beat, every recommendation has why/give-up/exit/flip). Non-zero exit with actionable messages.
2. `templates/output.md` (fill-in skeleton) and `templates/options.example.json`.
3. `references/weights.md`: common claims → fixed weights (e.g. "more LOC" ▼2, "swappable behind interface" ▲4, "deletes data" ▼5, "closed small-vendor core SDK" ▼5).
4. Step checkpoints: write each step's output to `.ai/think-like-bobak/<slug>/step-N.md`; the next step reads only that file. Never commit.
5. Slim SKILL.md: move table examples to `templates/`; load at step 4.
6. Skill still works without Python (the manual rules stay in SKILL.md).
7. Tests: `tests/test_think_like_bobak.py`: scoring, gate, tie-break, each validation error, render snapshot; full/lite parity covered by existing tests. Add `py_compile` lines for both script copies to `validate.yml`.

**Acceptance:** new tests pass and the full suite passes; installer dry-runs list the scripts/templates.

**Status:** done. `scripts/decide.py` (modifiers, scoring, W5 gate, tie-break, ranking, act/wait verdict, completeness checks; exit 0/1/2), `templates/options.example.json`, `templates/output.md`, `references/weights.md`, working-files section, SKILL.md slimmed to 167 lines. `tests/test_think_like_bobak.py`: 21 tests, including parity between the script, the SKILL.md modifier slugs and weights.md. Mutation check: breaking the tie-break or the clamp fails tests. `.ai/` gitignored; `py_compile` added to CI.

### Phase 4: Evals, docs, install

1. Extend `evals/evals.json`: core-vendor veto, schedule-margin flip, combination option, unknown-stakes question, spike-first.
2. README: one row/section for the skill (after coordinating with the uncommitted README edits).
3. Install with `./bin/install-full.sh --skip-mcp`; verify `/think-like-bobak` loads in a new Hermes session and the installed copy matches the source.
4. Optional: `agent-skill-evaluation` baseline vs skill on the local small model; report measured results only.

**Acceptance:** suite and dry-runs pass; installed copy diff-clean apart from the Hermes header; PR opened, not merged.

**Status:** done.
- Evals 8–12 added (12 total); Cursor allowlist + test counts (46 full / 36 lite Cursor skills); README section.
- **Targeted install** of only `think-like-bobak` into all six tool destinations, reusing `multitool.sync_skills`' transformation without its stale-skill pass. A full profile install from this branch would have reverted other efforts' in-progress Hermes installs (build-from-requirements, define-* skills from the main checkout's uncommitted work). Installed copies differ from the source only by the tool adaptation header; `hermes skills list` shows the skill enabled. Rerun the normal installer after merge.
- Small-model eval (`qwen3.8-27b-nvidia`, n = 6 per variant): all checks pass for 0/6 baseline, 0/6 skill-manual (scores wrong in every run), 5/6 skill+script (arithmetic 6/6). See [`EVAL.md`](../build-runs/FEATURE-THINK-LIKE-BOBAK/EVAL.md). Eval-driven fixes: effort accepts `size · duration`; a clearer gated-recommendation error.

**Review follow-up (gpt-6.2-sol review of PR #5, request-changes, 10 findings; all 10 accepted with Bobak's chosen options):**
- Gate: weight never lowered below 5 for a critical claim; a multi-tag claim takes the highest tag weight; mitigation needs a literal `true` plus `mitigation` text; errors name the blocking con.
- Ranking: deterministic tie cohort (all options within 2 points of the top), independent of input order; an R1 that isn't top-ranked needs `override_reason` and means Wait.
- Verdict: missing `product_visible` → Wait; structural `next_step_kind` (implement/spike/research/ask); spike/research → "act on the next step only"; an unverified W4+ premise on R1 → Wait.
- Validation: full type checks, `--check` renders in memory so it always agrees with rendering, table cells escaped, `map` required, duplicate recommendations rejected, "no viable option" result when every option is gated.
- Modifiers: optional per-option scope, duplicates rejected, no-op modifiers still reported; example fixed (scope to B/C) with a rollback beat.
- Working files carry the step-1 map forward; Cursor cleanup script covers the skill.
- Tests: 49 skill tests, including a per-modifier effect table, input-order permutations, and a wrong-type sweep over every example field. A mutation run (15 mutants, including the reviewer's 2 that survived before) is all killed.
- Eval re-run with a section-anchored grader that checks every option: skill+script 5/6 (10 calls), skill-manual 0/6, baseline 0/6. See `EVAL.md` for history.

**Second review follow-up (gpt-6.2-sol, request-changes, 6 new findings; Bobak chose "fix all 6, then one more review"):**
- Modifiers adjust only their own tag's weight and the claim takes the maximum, so modifier order can never change a weight or a gate.
- A spike or research step needs `next_step_timebox`; the verdict says to act only if it is a time-boxed experiment within authorized scope that ships no product change.
- The timing rule applies only when R1 has an unresearched-timing claim (and allows `ask`); `"options": null` is rejected.
- Model text is flattened to one line (no CR/LF/U+2028), so it cannot break a table row or open/close a fence; map fences are neutralized; invalid Unicode is rejected in validation; a test proves `--check` runs the renderer.
- Grader moved to `eval/grader.py` with regression tests for the reviewer's adversarial outputs; `eval/regrade.py` re-grades archived runs (run 4 unchanged: 0/6, 0/6, 5/6).
- `mutation_check.py` committed: 24/24 mutants killed.

**Third review follow-up (request-changes, 2 major + 5 minor; Bobak chose "go + review"):**
- A con with a critical tag is floored at W5 even with an explicit lower `w`.
- Option ids are short single-line labels; the time-box needs a number and unit; invalid UTF-8 input and non-UTF-8 terminals no longer crash.
- `templates/output.md` uses a consistent example and the script's exact verdict lines and precedence.
- EVAL.md and the PR description state the grader's limits and describe the mutation check as script-only (29/29).

## Risks

- **README conflict** with other uncommitted work → stage only this feature's hunks.
- **Hard-coded skill counts** in two test files → already updated; recheck if other skills land first.
- **Calibration growth** raises token cost → keep SKILL.md defaults compact and calibration.md as evidence loaded on demand.
- **Persona drift:** the agent applies a rule outside its scope → each rule cites its scenario context.
- **Small-model gain unmeasured** until Phase 4.4.

## Owner decisions (resolved 2026-12-12: Bobak accepted all recommendations)

| ID | Decision | Recommendation | Blocks |
|---|---|---|---|
| D1 | Also install to Cursor (add to the shared allowlist in `bin/lib/game-skills-common.sh`)? | Yes | Phase 4 |
| D2 | Script language | Python stdlib (CP16) | Phase 3 |
| D3 | Checkpoint location `.ai/think-like-bobak/` (add `.ai/` to `.gitignore`?) | Yes, use `.ai/` and ignore it | Phase 3 |
| D4 | Keep the name `think-like-bobak` in this public repo | Yes | Phase 4 |
| D5 | Branch `feat/think-like-bobak` from `main`, one PR per phase or one PR total? | One branch, one PR, commit per phase | Phase 1 |
| D6 | Run Phase 4.4 small-model eval (local Qwen) | Yes, after Phase 3 | Phase 4 |
| D7 | Context-modifiers table | Yes (accepted) | Phase 1 |
| D8 | Disagreement loop | Yes (accepted) | Phase 2 |
| D9 | Helper fallback | Yes (accepted) | Phase 2 |
| D10 | Name overlapping skills; repo-level preferred unless /think-like-bobak invoked; offer comparison | Yes (accepted, with Bobak's nuance) | Phase 2 |

## Open calibration follow-ups (non-blocking)

- C3: timeout value to be researched (real-world connectivity loss, best practice): CP28. Resolved as a rule; the value itself is project work, not skill work.
- C5: resolved (CP23 conditions).
- C8: resolved (Postgres).
