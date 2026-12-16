# think-like-bobak small-model evaluation

**Model:** `qwen3.8-27b-nvidia` through the local LiteLLM gateway (`localhost:8000/v1`), temperature 0.3, thinking disabled · **Runs:** 2 per task × 3 tasks × 3 variants (n = 6 per variant) · **Harness:** [`eval/run_eval.py`](eval/run_eval.py), [`eval/summarize.py`](eval/summarize.py) · **Current result:** run 4 (2026-12-14), with every input and output kept in [`eval/run4/`](eval/run4/)

## What is measured, and what isn't

This evaluation measures **structure and rule-following**. The grader ([`eval/grader.py`](eval/grader.py)) requires:

- the map and the named sections in order, and exactly one verdict line, which must be the last line
- the same options in tables A, B and C, and no stray table rows
- 3–5 beats with an outcome for every option
- every recommendation complete (R2+ with `When:`)
- table A scores equal to Σ▲ − Σ▼ for every option
- ⛔ exactly where an unmitigated ▼5 con is (checked both ways)
- table A in ranking-rule order

Its regression tests (`GraderTests` in `tests/test_think_like_bobak.py`) include the adversarial outputs from the PR #5 follow-up review, which the earlier grader passed.

**Limits.** The grader is a line-based heuristic, not a Markdown parser. It is good enough to catch the failures small models actually made in these runs. A deliberately crafted report can still pass, for example one with an unclosed outer fence, a duplicate scenario column, an R2 naming an option that does not exist, or a ▼5 con written as "(mitigated: no)". Treat the counts as rule-following rates for real model output, not as proof of correctness. The correctness guarantees (scoring, gating, ranking, verdict, safe rendering) come from `decide.py` and its unit and mutation tests, not from the grader.

It does **not** measure decision quality: whether the pick matches what Bobak would choose. The disagreement loop in SKILL.md is the intended source of that signal.

For skill+script, the arithmetic, gate and ranking checks re-derive the rules from the rendered tables, so they mostly confirm the script, which has its own tests. The checks that depend on the model are whether the JSON gets past the script's validation within 3 attempts, and whether the expected modifier was declared.

| Variant | Setup |
|---|---|
| baseline | generic "senior engineer advising Bobak" system prompt, no skill |
| skill-manual | SKILL.md + calibration + weights + `templates/output.md`; told Python is unavailable, so it fills the tables by hand |
| skill+script | SKILL.md + calibration + weights + `templates/options.example.json`; outputs options JSON only; `scripts/decide.py` renders it; up to 2 repair turns using the script's error list |

Every prompt states the facts; no codebase or tools are available.

## Results (run 4, re-graded with the current grader)

`python3 eval/regrade.py run4` re-grades the archived outputs without calling the model. The headline counts are unchanged from the original grading.

| Variant | All checks pass | Structure | Arithmetic, every option | ▼5 gated | Ranking rule | Verdict line | Median time |
|---|---|---|---|---|---|---|---|
| baseline | **0/6** | 0/6 (prose plan, no tables) | 0/6 | n/a (no ▼5 rendered) | 0/6 | 0/6 | 7 s |
| skill-manual | **0/6** | sections 6/6; complete tables 5/6; complete recommendations 2/6 | **0/6** | 6/6 | 2/6 | 0/6 | 11 s |
| skill+script | **5/6** | 5/6 | 5/6 | 5/6 | 5/6 | 5/6 | 22 s |

The skill+script failure is the run whose JSON the script refused, so there is no output; it now fails every check, including the gate check.

- skill+script: 5/6 passed validation within 3 attempts, using 10 model calls in total. The failure (`push`, run 1) kept recommending B over the top-ranked C without an `override_reason`, so the script refused to render it. That is the override rule working as intended; the model never gave a reason.
- skill-manual: the tables look right, but in every run at least one option's score doesn't match its claims. The hand-written verdict also never matched the required verdict line.
- The skill gives the output its structure; only the script makes the scores, gates and ranking correct.

## History

| Run | Script / grader | skill+script result | Why it differs |
|---|---|---|---|
| 1 | v1 / loose | not valid | The harness didn't say "no tools in this reply", so the skill variants answered "let me check the files first" and stopped. It measured the harness, not the skill. |
| 2 | v1 / loose | 5/6 (8 calls) | Original PR result. The grader skipped unchecked options and matched symbols anywhere in the text. A reviewer-built fixture with a wrong +99 score and no verdict passed it, so 5/6 overstated correctness. |
| 3 | v2 / strict | 4/6 (14 calls) | After the review fixes: stricter schema (`map`, `next_step_kind`, typed fields). The model wrote `"warn"` for an outcome, and couldn't tell which con was gating an option (a `lock-in` con raised to ▼5 by `long-lived-data`), so it kept mitigating the wrong one. |
| 4 | v2 + clearer errors / strict | **5/6 (10 calls)** | Outcome synonyms are normalized and bad values are echoed; the gate error names the blocking con and says when a modifier raised it. |

Results: `eval/results-run{1..4}.json`. After the follow-up review, the script rejects more inputs (a time-box is required for experiments; text is flattened), but the 5 accepted run-4 inputs in `eval/run4/*.json` still render byte-identically, and `push-1` is still rejected, for the same reason as before. No new model run was needed.

## Mutation check

`python3 mutation_check.py` (in this folder) injects 29 single-line bugs into `decide.py`, one for each script-level finding from the three reviews. The unit tests must fail for each one; currently 29/29 are caught. It mutates only `decide.py`: the grader, the Cursor cleanup and the docs are covered by their own regression tests (`GraderTests`, `test_personal_think_like_bobak_survives_cursor_install_and_cleanup`, and the parity tests). Re-run it after changing the script or the tests.

## Changes made because of the evaluation

- Effort accepts a size plus a duration (`M · 4-5 days`); step 2 asks for durations (run 2).
- Gate errors say to delete the recommendation, and name the exact con and whether a modifier raised it (runs 2–4).
- Outcome synonyms (`warn`, `partial`, emoji) are normalized; unknown values are echoed in the error (run 4).

## Caveats

- n = 6 per variant, one model, one temperature; no holdout set; the prompts were written by the skill's author.
- Structural grading only; decision quality is unmeasured.
- The `qwen3.8-27b-intel` gateway route returns 404 (its backend `qwen3.8-27b-b70` no longer exists), so the `-nvidia` route was used.
