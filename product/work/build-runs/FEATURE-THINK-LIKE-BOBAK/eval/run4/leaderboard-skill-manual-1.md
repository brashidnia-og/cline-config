**Map**

```text
Godot client ──▶ [Leaderboard API] ──▶ Score store (rank, top-N, friends)
Game server ───▶ [Leaderboard API] ──▶ Score store
                 └─▶ friends graph (external or in-store)
```
No risky edges: new feature, no existing consumers, no protocol migration.

**A. At a glance**

| | Option | Door | Simplicity | Blast radius | Effort | Score |
|---|---|---|---|---|---|---|
| A | Own server + cloud Postgres | ⇢ | ●●●○○ | Med · 1 svc + 1 DB | M · 3-4 days | +10 |
| B | Own server + DynamoDB | ⇢ | ●●●○○ | Med · 1 svc + 1 DB | M · 4-5 days | +8 |
| C | Firebase leaderboard | ⇢ | ●●●●○ | Low · 1 SDK | S · 1-2 days | ⛔ |
| D | Status quo (no leaderboard) | ↔ | ●●●●● | None | S · 0 | +0 |

Modifiers: infrequent-workload: always-on-cost ▼2→▼3 · small-data: heavy-dependency ▼3→▼4 · core-capability: closed-vendor ▼4→▼5 (gate) [C]

**B. Pros / cons**

| Option | Pros | Cons | Edges touched | Key trade-off |
|---|---|---|---|---|
| A | ▲4 DB swappable · ▲4 rank queries native · ▲3 fits existing server · ▲3 usage-priced | ▼2 +~200 LOC · ▼3 always-on cost | API, store, friends | best rank queries; small always-on cost |
| B | ▲4 DB swappable · ▲3 usage-priced · ▲3 scales horizontally | ▼4 rank queries awkward · ▼2 more code | API, store, friends | cheaper at scale; worse rank queries |
| C | ▲3 simplest · ▲2 fastest to ship | ▼5 closed small-vendor SDK (gate) · ▼4 lock-in | API, store, friends | fast but core capability on vendor |
| D | ▲3 zero cost · ▲3 zero maintenance | ▼4 no feature shipped | none | defer the feature entirely |

Scores: A +10 −5 = +5 · B +8 −6 = +2 · C ⛔ · D +0

**C. Scenario walkthrough**

| Beat | A | B | C | D |
|---|---|---|---|---|
| Player submits tournament score | ✅ stored, rank computed | ✅ stored, rank computed | ✅ stored, rank computed | ❌ no leaderboard |
| Player checks top-100 + friends | ✅ fast rank query | ⚠️ rank query awkward/slow | ✅ fast | ❌ n/a |
| 6-mo: traffic 10× | ✅ scales, Postgres managed | ✅ scales well | ⚠️ vendor pricing/limits | n/a |
| Vendor raises price / changes API | ✅ unaffected | ✅ unaffected | ❌ forced migration | n/a |
| Rollback (remove feature) | ⚠️ drop table, remove API | ⚠️ drop table, remove API | ⚠️ remove SDK, lose data | ✅ trivial |

**Recommendations**

```text
R1 — A (own server + cloud Postgres)   (+5, ⇢)
  Why:       ▲4 rank queries native (Postgres chosen by access pattern, CP27) · ▲4 DB swappable behind interface · ▲3 fits existing server pattern
  Give up:   ▼2 ~200 LOC for API + queries · ▼3 small always-on cost (mitigated by managed scale-to-zero or small instance)
  Exit path: swap Postgres for another DB by changing one adapter; remove feature by dropping table + API routes
  Flip if:   rank queries become the bottleneck at scale, or cost of always-on Postgres exceeds budget → B

R2 — B (own server + DynamoDB)   (+2, ⇢)
  When:      if rank queries are acceptable (e.g. pre-computed ranks on write) and cost savings outweigh query simplicity
  Why:       ▲3 usage-priced, scales horizontally; same swappable interface as A
  Give up:   ▼4 awkward rank queries (need pre-computation or secondary index)
  Exit path: same as A — swap DB behind interface
  Flip if:   pre-computed rank approach works well and cost savings are significant

R3 — D (status quo)   (+0, ↔)
  When:      if the leaderboard is not business-critical and can be deferred to a later milestone
  Why:       ▲3 zero cost, zero maintenance; two-way door
  Give up:   ▼4 no feature shipped; players have no competitive context
  Exit path: trivial — add the feature later
  Flip if:   tournament schedule makes the leaderboard a must-have for player retention
```

**Next step (implement):** Add a `LeaderboardService` interface to the existing Godot server with methods `submit_score(player_id, score)`, `get_top(n)`, `get_rank(player_id)`, `get_friends_ranks(player_ids)`. Implement it against a cloud-managed Postgres instance (e.g. RDS or Cloud SQL) with a single adapter class. Wire the Godot client to call the new API endpoints.

**Verdict:** Wait for Bobak. R1 is the top-ranked option, but the door is `⇢` (costly — schema + API contract), and the decision involves choosing a cloud provider and database, which is a material call. Present the options; Bobak picks.