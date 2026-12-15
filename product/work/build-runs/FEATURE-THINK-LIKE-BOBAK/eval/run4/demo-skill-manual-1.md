**Map** (facts treated as verified; no codebase to trace)

```text
Publisher (external, 5-day hard deadline) ─▶ [Spectator mode] ─▶ Player session state (read-only)
                                              └─▶ Demo credibility / business outcome ⚠ (immovable date)
```

**A. At a glance** (ranked: C > B > A; all within 2 pts → ordered by door, then simplicity)

| | Option | Door | Simplicity | Blast radius | Effort | Score |
|---|---|---|---|---|---|---|
| C | Reduced clean (live view only) | ↔ | ●●●●○ | Low · 1 feature | M · 4-5 days | +1 |
| B | Full clean refactor | ⇢ | ●●●○○ | Med · 2 modules | L · 2 weeks | +1 |
| A | Flagged hack | ↔ | ●●●●● | Low · 1 feature | S · 1-2 days | +1 |

Modifiers: business-critical-deadline: schedule-margin → W4 (all) · time-available: deferral ▼1→▼2 (B)

**B. Pros / cons**

| Option | Pros | Cons | Edges touched | Key trade-off |
|---|---|---|---|---|
| C | ▲4 reversible · ▲4 margin (3 days test) · ▲3 fits-pattern · ▲3 simpler | ▼2 effort (4-5d) · ▼2 deferral (full mode) | demo, session state | clean + buffer, but ships reduced scope |
| B | ▲4 upgrade-path · ▲4 reversible · ▲3 fits-pattern | ▼4 no margin (2wk > 5d) · ▼2 effort | demo, session state | cleanest, but misses the immovable date |
| A | ▲4 reversible (flag) · ▲4 margin (3 days test) · ▲3 simpler · ▲3 fits-pattern | ▼2 more-code (hack) · ▼2 deferral (proper fix) | demo, session state | fastest + buffer, but adds flagged debt |

Scores: C +11 −10 = +1 · B +11 −10 = +1 · A +13 −12 = +1

**C. Scenario walkthrough** (publisher demo, day 5)

| Beat | C | B | A |
|---|---|---|---|
| Demo day: live view works | ✅ clean, tested | ❌ not done in 5d | ✅ works, flag on |
| Edge: session ends mid-view | ✅ handled cleanly | ❌ n/a | ⚠️ hack path, may glitch |
| 6-12 mo: full mode needed | ⚠️ build on reduced base | ✅ already complete | ⚠️ hack still in tree |
| Rollback | ✅ drop feature | ✅ drop feature | ✅ flip flag off |

**Recommendations**

```text
R1 — C (reduced clean, live view only)   (+1, ↔)
  Why:       business-critical-deadline → schedule-margin is W4; C leaves 3 days
             of testing (▲4 margin) while staying clean and reversible (▲4).
             B's clean refactor (▲4 upgrade-path) is identical in score but has
             zero margin (▼4) against an immovable date, so C wins the tie-break.
  Give up:   full spectator mode is deferred; demo shows live view only.
  Exit path: two-way door — build full mode on the same reduced base; no migration.
  Flip if:   the reduced scope would visibly hurt how the project is perceived
             by the publisher (CP22) — then A.

R2 — A (flagged hack)   (+1, ↔)
  When:      if C's 4-5 days leaves no real test buffer, or reduced scope would
             damage demo perception. Ship A now; run the proper fix (B) in
             parallel on a branch (CP23), rebase daily, delete the flag when B lands.
  Give up:   temporary flagged debt in the tree until B merges.
  Exit path: flag off + delete hack once B is ready.
  Flip if:   B can be compressed to fit 5 days with margin — then B.

R3 — B (full clean refactor)   (+1, ⇢)
  When:      only if the deadline can move — it cannot here, so B is not viable
             for this demo. Preferred as the follow-up phase after C or A.
  Give up:   misses the immovable date (▼4 no margin).
  Exit path: n/a for this deadline; becomes the phase-2 target.
```

**Next step (implement):** Start C now (live view only) on the main branch; in parallel open a branch for B (full refactor) so the proper fix runs alongside (CP23).

**Verdict:** Wait for Bobak. Reasons: (1) C, B and A are a three-way tie (all +1) with different doors (C/A ↔, B ⇢) — a mixed-door close call; (2) the deciding factor is product perception of a reduced-scope demo, which is product-visible and not classified here. Per CP22, weigh how the reduced scope will be perceived before committing.