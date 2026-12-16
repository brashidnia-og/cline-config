**Decision:** What to ship for the business-critical publisher demo in 5 days?

```text
publisher demo (5 days, immovable) ─▶ [spectator mode] ─▶ clean 2-week refactor / reduced 4-5 days / flagged hack 1-2 days
                                                       └─▶ 3 days testing margin ⚠ (razor-thin if reduced)
```

**A. At a glance**

| | Option | Door | Simplicity | Blast radius | Effort | Score |
|---|---|---|---|---|---|---|
| A | Flagged hack (1-2 days) + 3 days testing | ↔ | ●●●●○ | Low · 1 feature, behind a flag | S · 1-2 days | +2 |
| B | Clean 2-week refactor | ↔ | ●●●○○ | Med · full spectator mode | L · 2 weeks | ⛔ |
| C | Reduced clean version (live view only, 4-5 days) | ↔ | ●●●●○ | Low · live view only | M · 4-5 days | ⛔ |

Modifiers: business-critical-deadline: leaves 3 days of testing margin ▲2→▲4; 2 weeks exceeds the 5-day immovable deadline ▼2→▼4; 4-5 days leaves ~0 testing buffer ▼2→▼4

**B. Pros / cons**

| Option | Pros | Cons | Edges touched | Key trade-off |
|---|---|---|---|---|
| A | ▲4 flagged, reversible within days · ▲4 leaves 3 days of testing margin | ▼4 introduces tech debt that compounds · ▼2 1-2 days to build | spectator feature + flag | fastest, leaves 3 days testing; debt must be deleted when proper fix lands |
| B | ▲4 no debt, done right first time | ▼5 misses the business-critical demo · ▼4 2 weeks exceeds the 5-day immovable deadline | full spectator refactor | no debt, but misses the immovable demo |
| C | ▲4 no debt, clean subset ships now | ▼5 reduced scope may be perceived as a gap · ▼4 4-5 days leaves ~0 testing buffer | spectator live view | no debt but razor-thin margin, little/no testing buffer |

Scores: A +8 −6 = +2 · B +4 −9 = -5 ⛔ · C +4 −9 = -5 ⛔

**C. Scenario walkthrough:** Publisher plays the demo on day 5 and tries spectator mode

| Beat | A | B | C |
|---|---|---|---|
| Happy path: spectator joins a live match | ✅ works, flagged | ❌ not done in 5 days | ✅ live view works |
| Spectator hits an edge case during the demo | ✅ 3 days testing caught it | ❌ no build to demo | ⚠️ no buffer, may surface live |
| 12 months: full spectator mode needed | ⚠️ delete hack, ship B | ✅ already done | ✅ extend live view to full |
| Roll back the spectator change | ✅ flip the flag off | ✅ revert refactor | ✅ revert live view |

**Recommendations**

```text
R1 — A. Flagged hack (1-2 days) + 3 days testing   (+2, two-way)
  Why:         ▲4 schedule margin (3 days testing) + ▲4 reversible flag; business-critical immovable deadline justifies a flagged hack
  Give up:     accepts temporary tech debt that must be deleted when the proper fix lands
  Exit path:   proper fix (B) runs in parallel on a branch off main, rebased daily; hack + flag deleted when B lands
  Flip if:     the demo can move without consequence, or the hack would be perceived as a broken feature by the publisher
  Better when: immovable business-critical deadline with no testing buffer otherwise
  Worse when:  the deadline can slip, or the reduced clean version is perceived as equally good
```

**Next step (implement):** Ship the flagged hack (A) now, and start the clean refactor (B) in parallel on a branch off main so the hack's debt is temporary by construction

**Wait for Bobak: product-visible behavior change**
