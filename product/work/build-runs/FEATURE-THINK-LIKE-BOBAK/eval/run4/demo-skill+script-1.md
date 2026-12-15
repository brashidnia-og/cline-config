**Decision:** What to ship for the business-critical publisher demo in 5 days: full clean spectator refactor, reduced clean live-view, or a flagged hack?

```text
publisher demo (5 days, immovable) ─▶ [spectator mode] ─▶ player experience ⚠ (demo is the product moment)
  upstream: 5-day deadline (business-critical, cannot move)
  downstream: publisher perception of the product ⚠; future spectator codebase (refactor debt vs clean path)
```

**A. At a glance**

| | Option | Door | Simplicity | Blast radius | Effort | Score |
|---|---|---|---|---|---|---|
| A | Flagged hack (1-2 days) + 3 days testing | ↔ | ●●●●● | Low · 1 feature, behind a flag | S · 1-2 days | +4 |
| B | Reduced clean version (live view only, 4-5 days) | ↔ | ●●●●○ | Med · spectator feature, clean subset | M · 4-5 days | +0 |
| C | Full clean spectator refactor (2 weeks) | ↔ | ●●●○○ | High · full spectator feature | L · 2 weeks | -1 |

Modifiers: business-critical-deadline: leaves 3 days of testing buffer before the demo ▲2→▲4; 4-5 of 5 days leaves little or no testing buffer ▼2→▼4; 2 weeks exceeds the 5-day immovable deadline ▼2→▼4

**B. Pros / cons**

| Option | Pros | Cons | Edges touched | Key trade-off |
|---|---|---|---|---|
| A | ▲4 behind a flag, reversible within days · ▲4 leaves 3 days of testing buffer before the demo | ▼3 hack may look rough to the publisher if the flag is on? · ▼1 introduces temporary tech debt that compounds | spectator code + flag | max testing margin now; temporary debt that must be deleted when the clean fix lands |
| B | ▲4 two-way door; reduced scope is a clean increment · ▲3 no tech debt; clean subset ships in the newest pattern | ▼4 4-5 of 5 days leaves little or no testing buffer · ▼3 reduced scope may be perceived as less impressive? | spectator feature (clean subset) | clean, no debt, but razor-thin or zero testing margin against a 5-day immovable deadline |
| C | ▲3 complete clean feature, no debt, full scope | ▼4 2 weeks exceeds the 5-day immovable deadline | entire spectator feature | the complete clean feature, but infeasible for a 5-day immovable deadline |

Scores: A +8 −4 = +4 · B +7 −7 = +0 · C +3 −4 = -1

**C. Scenario walkthrough:** Publisher sits down on day 5 to try spectator mode

| Beat | A | B | C |
|---|---|---|---|
| Happy path: publisher watches a live match | ✅ works, may look rough | ✅ clean live view | ❌ not ready in 5 days |
| Edge case: a spectator bug surfaces during the demo | ✅ 3 days of testing caught it | ⚠️ little/no buffer to catch it | ❌ no time to test |
| Publisher asks for the full spectator feature | ⚠️ only live view, flag on | ⚠️ live view only, clean | ✅ full feature |
| 12 months later: spectator codebase is extended | ⚠️ hack must be deleted first | ✅ clean base to extend | ✅ full clean base |
| Roll back the demo change | ✅ flip the flag off | ⚠️ revert the feature | ❌ no time to roll back |

**Recommendations**

```text
R1 — A. Flagged hack (1-2 days) + 3 days testing   (+4, two-way)
  Why:         ▲4 schedule-margin (3 days of testing) + ▲4 reversible (flag) vs ▼1 deferral; business-critical immovable deadline makes testing buffer decisive
  Give up:     temporary tech debt; the hack must be deleted when the clean fix lands
  Exit path:   build the reduced clean version (B) in parallel on a branch off main, then migrate to B and delete the hack + flag when it lands
  Flip if:     the hack would visibly embarrass the product in the demo, or the reduced clean version (B) can be done in 3-4 days leaving real testing margin
  Better when: deadline is immovable and testing margin is the deciding factor
  Worse when:  the reduced clean version fits with comfortable buffer, or the hack looks bad to the publisher
R2 — B. Reduced clean version (live view only, 4-5 days)   (+0, two-way)
  When:        the reduced clean live-view can be completed in 3-4 days, leaving real testing margin
  Why:         ▲4 simpler (no debt) + ▲4 reversible; ships the clean subset in the newest pattern
  Give up:     full spectator scope deferred to a later phase
  Exit path:   extend the clean live-view into the full feature in a separate phase
  Flip if:     it actually needs the full 5 days, leaving no testing buffer
```

**Next step (implement):** Ship the flagged hack now, and immediately start the reduced clean live-view (B) in parallel on a branch off main so the hack's debt is temporary by design

**Wait for Bobak: product-visible behavior change**
