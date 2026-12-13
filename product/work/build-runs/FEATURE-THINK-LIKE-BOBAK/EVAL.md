# think-like-bobak small-model evaluation

**Date:** 2026-12-12 · **Model:** `qwen3.8-27b-nvidia` through the local LiteLLM gateway (`localhost:8000/v1`), temperature 0.3, thinking disabled · **Runs:** 2 per task × 3 tasks × 3 variants (n = 6 per variant) · **Harness:** [`eval/run_eval.py`](eval/run_eval.py), [`eval/summarize.py`](eval/summarize.py)

## What was measured

This evaluation measures structural compliance and arithmetic correctness. It does **not** measure decision quality. Each variant got the same three decision prompts (push notifications, global leaderboard, business-critical demo deadline). The facts were stated in the prompt, no codebase was available, and no tools were offered.

| Variant | Setup |
|---|---|
| baseline | generic "senior engineer advising Bobak" system prompt, no skill |
| skill-manual | SKILL.md + calibration + weights + `templates/output.md`; told Python is unavailable, so it fills the tables by hand |
| skill+script | SKILL.md + calibration + weights + `templates/options.example.json`; outputs options JSON only; `scripts/decide.py` renders it; up to 2 repair turns using the script's error list |

Automatic grades on the final Markdown: ≥ 3 options in table A; ≥ 6 weighted claims; scenario table with ≥ 3 beats; Why/Give up/Exit path/Flip if; Next step; act/wait verdict; the expected context modifier named; table A scores equal Σ▲ − Σ▼ from table B for every scored option.

## Results (run 2, valid harness)

| Variant | n | All checks pass | Structure (tables, fields, verdict) | Expected modifier | Arithmetic correct | Median time |
|---|---|---|---|---|---|---|
| baseline | 6 | **0/6** | 0/6 (prose plan, no tables) | 0/6 | 0/6 | 8 s |
| skill-manual | 6 | **0/6** | 6/6 | 6/6 | **0/6** | 9 s |
| skill+script | 6 | **5/6** | 6/6 | 5/6 | **6/6** | 13 s |

- skill+script: decide.py accepted 6/6 after 8 model calls total (2 runs needed one repair turn each). One run omitted the expected modifier slug.
- skill-manual failure mode: the tables look right, but the scores are wrong. Example (`push`, run 0): table A shows B = +3 and C = −1, while the claims sum to −1 and +1. The "Scores:" line contradicts table A. A `user-breakage` con was weighted ▼3 instead of its ▼5 default, so a W5 gate was missed.
- The structure comes from the skill; correct arithmetic, gating and ranking come only from the script.

## Changes made because of the evaluation

- Effort accepts a size plus a duration (`M · 4-5 days`). In an earlier pass the model wrote durations, which the skill's own step 2 asks for, and the script rejected them. SKILL.md, the template, the example and the tests were updated.
- The gated-recommendation error now says to remove the recommendation or recommend another option. The model had kept re-recommending a gated alternative.

## Invalid run (kept for transparency)

`results-run1.json` came from a harness that gave no "no tools in this reply" instruction. The skill variants answered "let me check the files first" and stopped (~100–200 characters), so that run measured the harness, not the skill. Run 2 added the instruction to all three variants.

## Caveats

- n = 6 per variant, one model, one temperature; no holdout set; prompts written by the skill's author.
- Structural grading only; decision quality versus Bobak's real picks is unmeasured. The disagreement loop (SKILL.md) is the intended source of that signal.
- The `qwen3.8-27b-intel` route in the gateway currently returns 404 (its backend `qwen3.8-27b-b70` no longer exists), so the `-nvidia` route was used.
