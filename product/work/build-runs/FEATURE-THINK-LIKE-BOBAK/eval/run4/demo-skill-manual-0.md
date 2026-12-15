**Map**

```text
Publisher demo (5d, immovable) ─▶ [Spectator mode] ─▶ Demo audience (business-critical) ⚠
Clean 2-wk refactor ────────────▶ [Spectator mode] ─▶ Codebase (debt)
Reduced clean (4-5d) ───────────▶ [Spectator mode] ─▶ Codebase (clean, smaller scope)
Flagged hack (1-2d) ────────────▶ [Spectator mode] ─▶ Codebase (temporary debt) ⚠
```

**A. At a glance**

| | Option | Door | Simplicity | Blast radius | Effort | Score |
|---|---|---|---|---|---|---|
| A | Flagged hack + parallel proper fix | ↔ | ●●●●○ | Low · 1 module | S · 1-2d | +7 |
| B | Reduced clean (live view only) | ↔ | ●●●●○ | Low · 1 module | M · 4-5d | +5 |
| C | Full clean 2-week refactor | ⇢ | ●●●○○ | Med · 2 modules | L · 10-14d | ⛔ |

Modifiers: business-critical-deadline: schedule-margin → W4

**B. Pros / cons**

| Option | Pros | Cons | Edges touched | Key trade-off |
|---|---|---|---|---|
| A | ▲4 reversible (flag) · ▲4 schedule margin (3d test) · ▲3 fits pattern | ▼2 +hack LOC · ▼2 temporary debt | demo, codebase | debt now for guaranteed demo + test time |
| B | ▲4 clean (no debt) · ▲3 fits pattern · ▲4 reversible | ▼4 razor-thin margin (0-1d test) | demo, codebase | clean but no buffer if anything slips |
| C | ▲4 full clean · ▲4 upgrade path | ▼5 misses deadline (one-way) | demo, codebase | completeness vs. missing the demo |

Scores: A +8 −2 = +6 · B +11 −4 = +7 · C ⛔ (W5 gate: misses immovable deadline)

Wait — re-scoring with modifiers:
- A: ▲4 swappable + ▲4 schedule-margin (W4 via modifier) + ▲3 fits-pattern = +11; ▼2 more-code + ▼2 effort = −2 → **+9**
- B: ▲4 reversible + ▲3 fits-pattern + ▲4 swappable = +11; ▼4 schedule-margin (W4 via modifier, razor-thin) = −4 → **+7**
- C: ⛔ (W5: misses immovable deadline, one-way)

**C. Scenario walkthrough**

| Beat | A (hack + parallel) | B (reduced clean) | C (full refactor) |
|---|---|---|---|
| Day 1-2: build | ✅ hack done, flag on | ⚠️ live view in progress | ⚠️ refactor in progress |
| Day 3-4: test | ✅ 3 days buffer, fix bugs | ⚠️ 0-1 day buffer, risky | ❌ not demo-ready |
| Day 5: demo | ✅ works, flag hidden | ⚠️ works if no surprises | ❌ missed |
| Month 2: proper fix lands | ✅ hack deleted, clean code | ✅ already clean | ✅ clean |
| Rollback | ✅ remove flag, revert | ✅ revert commit | ⚠️ partial refactor state |

**Recommendations**

```text
R1 — A: Flagged hack + parallel proper fix   (+9, ↔)
  Why:         ▲4 schedule margin (3 days testing) + ▲4 reversibility (flag off = revert).
               Business-critical deadline makes margin decisive (CP13, CP21, CP23).
  Give up:     ▼2 temporary hack code; must be deleted when proper fix lands.
  Exit path:   Proper fix built in parallel on a branch (CP23). When it lands,
               delete hack + flag. Two-way door: revert in hours.
  Flip if:     The hack would be so ugly it damages the demo's perception of
               the project (CP15 concern). Then B.

R2 — B: Reduced clean (live view only)   (+7, ↔)
  When:        If the hack would look unprofessional to the publisher, or if
               the 4-5 day estimate is confident and the reduced scope is
               well-received. No debt, but razor-thin margin.
  Give up:     3 days of test buffer; any slip risks the demo.
  Exit path:   Full refactor in a later phase (CP15: ship increment, unify later).
  Flip if:     A slip in the 4-5 day estimate makes B riskier than A.

R3 — C: Full 2-week refactor   (⛔)
  When:        Never for this deadline. Only if the demo could move.
```

**Next step (implement):** Start the flagged hack today (1-2 days). Simultaneously, open a branch for the proper fix (reduced clean or full, per R1 exit path). Rebase the branch daily. The hack ships with a feature flag; the proper fix lands after the demo and deletes the hack.

**Verdict:** **Act on the next step only.** R1 is top-ranked, ↔ door, no W5 con, but it is product-visible (publisher demo) and involves a temporary hack. This matches CP13/CP23: business-critical deadline justifies a flagged stopgap with the proper fix in parallel. Proceed with R1 within the scope Bobak authorized (the demo), but confirm the parallel-fix plan and the hack's visibility to the publisher before merging.