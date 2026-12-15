**Map** (facts given as verified; no code inspected):

```text
GameClient (rank query) ─┐
GameServer (score submit)┼─▶ [Leaderboard] ─▶ Postgres (rank queries) ⚠ (new dep)
Friends list (graph) ────┘                 └─▶ GameClient (display)
```

**A. At a glance**

| | Option | Door | Simplicity | Blast radius | Effort | Score |
|---|---|---|---|---|---|---|
| A | Own server + Postgres (cloud-managed) | ⇢ | ●●●○○ | Low · 1 svc + 1 DB | M · 4-5 days | +10 |
| B | Firebase leaderboard (small-vendor SDK) | ⇢ | ●●●●○ | Low · 1 SDK | S · 1-2 days | ⛔ |
| C | Own server + DynamoDB | ⇢ | ●●●○○ | Low · 1 svc + 1 DB | M · 4-5 days | +6 |

Modifiers: `infrequent-workload`: always-on-cost ▼2→▼3 [A, C] · `core-capability`: closed-vendor → ▼5 [B]

**B. Pros / cons**

| Option | Pros | Cons | Edges touched | Key trade-off |
|---|---|---|---|---|
| A | ▲4 upgrade-path (big provider, Postgres) · ▲4 swappable (behind interface) · ▲3 fits-pattern (own server) · ▲3 operability (rank queries native) | ▼2 more-code (new module) · ▼3 always-on-cost | score submit, rank query, friends graph | best rank queries + trusted provider, for a bit more code |
| B | ▲3 simpler (managed, no server) · ▲2 effort | ▼5 closed-vendor (small vendor, core) ⛔ · ▼4 lock-in · ▼4 upgrade-path (vendor's schedule) | score submit, rank query, friends graph | fastest to ship, but core capability on a small vendor's SDK |
| C | ▲4 upgrade-path (big provider) · ▲4 swappable · ▲3 operability (on-demand, scale-to-zero) | ▼3 heavy-dependency (rank queries awkward) · ▼3 always-on-cost | score submit, rank query, friends graph | cheaper at idle, but rank queries are awkward |

Scores: A +10 −5 = +5 · B ⛔ (W5 gate) · C +6 −6 = 0

**C. Scenario walkthrough** (player "Riley" checks rank after a tournament)

| Beat | A | B | C |
|---|---|---|---|
| Riley submits score, sees top 100 | ✅ instant rank via SQL | ✅ managed, fast | ⚠️ rank needs extra query |
| Riley's phone dies mid-query | ✅ server retries, no data loss | ⚠️ vendor handles, opaque | ⚠️ vendor handles, opaque |
| 6-12 mo: add friends' ranks | ✅ JOIN friends graph in Postgres | ⚠️ vendor API limits | ⚠️ awkward in DynamoDB |
| 12 mo: vendor raises price / deprecates | ✅ swap DB, keep interface | ❌ stuck on vendor SDK | ✅ swap DB, keep interface |
| Rollback to in-memory (pre-launch) | ✅ behind interface, days | ❌ vendor data, costly | ✅ behind interface, days |

**Recommendations**

```text
R1 — A (own server + cloud-managed Postgres)   (+5, ⇢)
  Why:       ▲4 upgrade-path + ▲4 swappable (big provider, behind interface);
             ▲3 operability (native rank queries, friends JOIN) — matches CP27
  Give up:   ▼2 more-code (new module) · ▼3 always-on-cost (mitigated: use
             on-demand/managed Postgres, scale-to-zero where possible)
  Exit path: leaderboard behind a project-owned interface (CP1); swap DB or
             provider in one place, days not weeks
  Flip if:   rank queries prove trivial in DynamoDB, or cost of managed
             Postgres exceeds budget at 5k daily
  Better when: rank/friends queries are central (they are)
  Worse when:  workload is truly near-zero and cost dominates (not the case)

R2 — C (own server + DynamoDB)   (0, ⇢)
  When:      cost is the top constraint and rank queries can be reworked
             (e.g. pre-computed ranks on write); otherwise A wins on operability
  Why:       ▲4 upgrade-path, but ▼3 heavy-dependency (awkward rank queries)
  Exit path: same interface as A; swap to Postgres if rank queries hurt

R3 — B (Firebase leaderboard)   (⛔, ⇢)
  When:      never for a core capability (CP11, AV4, AV10)
  Why:       ▼5 closed-vendor gate — small vendor SDK for core, out of our
             control; not mitigable without leaving Firebase
```

**Next step (research):** confirm the managed-Postgres provider (RDS / Cloud SQL / Supabase) and its on-demand/scale-to-zero pricing for ~5k daily bursty players; then define the `Leaderboard` interface (submit, top-N, my-rank, friends-ranks) before writing code.

**Verdict:** `Wait for Bobak` — R1 is a `⇢` (costly) door (new persisted data + vendor), and the provider choice (RDS vs Cloud SQL vs Supabase) is a real call Bobak should make. No W5 con on R1, but the door type and the provider pick both warrant his sign-off before implementation.