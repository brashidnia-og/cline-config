**Decision:** How should we build a global leaderboard (top scores, my rank, friends' ranks) for a Godot game with a small existing server, bursty/infrequent usage, ~5k daily players?

```text
Godot client (rank queries) ─▶ [existing Godot game server: auth + score submit + rank logic] ─▶ cloud-managed Postgres (scores, rank queries)
  ⚠ score-submit contract (client↔server) · ⚠ rank-query latency (user-facing) · ⚠ data must outlive the engine
```

**A. At a glance**

| | Option | Door | Simplicity | Blast radius | Effort | Score |
|---|---|---|---|---|---|---|
| A | Own hybrid: logic in existing server + cloud-managed Postgres | ↔ | ●●●●○ | Low · 1 server, 1 managed DB | M · 3-4 days | +14 |
| B | Second self-run leaderboard service | ⇢ | ●●○○○ | Med · new service + its own DB + deploy | L · 5-7 days | -5 |
| C | Small-vendor leaderboard SDK / hosted service | 🔒 | ●●●○○ | Med · SDK in client + vendor data | S · 1-2 days | ⛔ |

Modifiers: infrequent-workload: always-on cost for a bursty feature ▼2→▼3 · long-lived-data: vendor-hosted data, hard to migrate ▼4→▼5

**B. Pros / cons**

| Option | Pros | Cons | Edges touched | Key trade-off |
|---|---|---|---|---|
| A | ▲4 DB swappable behind server logic · ▲4 big cloud provider, trusted for managed infra · ▲3 rank queries native in Postgres · ▲3 score data is long-lived, Postgres is portable · ▲3 usage-priced, scale-to-zero for bursty load | ▼3 one managed external dependency | server + Postgres + client rank calls | one managed dependency; rank queries stay native and fast |
| B | ▲3 no external dependency | ▼3 always-on cost for a bursty feature · ▼3 second service to run, monitor, deploy · ▼2 new server↔service protocol to maintain | new service + DB + server↔service protocol | full control, but a second thing to run, monitor and deploy |
| C | ▲2 fastest to ship | ▼5 vendor-hosted data, hard to migrate · ▼4 closed small-vendor SDK for a core capability · ▼4 upgrades on the vendor's schedule | client SDK + vendor-hosted data | fastest to ship, but a closed small-vendor dependency on a core feature |

Scores: A +17 −3 = +14 · B +3 −8 = -5 · C +2 −13 = -11 ⛔

**C. Scenario walkthrough:** A player finishes a run, submits a score, and opens the leaderboard to see top 100, their rank, and friends' ranks

| Beat | A | B | C |
|---|---|---|---|
| Happy path: submit + rank | ✅ server writes, Postgres ranks | ✅ server calls 2nd service | ✅ SDK handles it |
| Tournament burst (10x load) | ✅ managed Postgres scales | ⚠️ self-run service must scale | ✅ vendor absorbs it |
| Idle week (near-zero traffic) | ✅ scale-to-zero, pay per use | ❌ pays around the clock | ✅ vendor billing |
| Vendor raises price / changes API in 12 mo | ✅ swap DB behind server logic | ✅ own it | ❌ locked to vendor |
| Roll back the leaderboard | ✅ drop DB, keep server | ⚠️ decommission a service | ⚠️ vendor data + SDK removal |

**Recommendations**

```text
R1 — A. Own hybrid: logic in existing server + cloud-managed Postgres   (+14, two-way)
  Why:         ▲4 swappable/reversible + ▲3 usage-priced scale-to-zero + ▲3 native rank queries; matches C8 precedent (Postgres chosen for rank queries + advanced metrics)
  Give up:     one managed external dependency; must keep rank logic in the existing server, not a new one
  Exit path:   swap Postgres for another managed DB behind the server's data layer; logic never leaves the existing server
  Flip if:     rank queries prove too slow in Postgres at tournament scale, or a big provider's purpose-built leaderboard (e.g. Firebase) is verified to fit the access pattern
R2 — B. Second self-run leaderboard service   (-5, costly)
  When:        if the team refuses any external dependency and has ops capacity to run a second service
  Why:         full ownership, no vendor
  Give up:     always-on cost + a second service to deploy/monitor for a bursty feature
  Exit path:   collapse into the main server later
  Flip if:     ops capacity exists and zero external dependency is a hard requirement
```

**Next step (implement):** Stand up a cloud-managed Postgres (usage-priced, scale-to-zero), add a scores table + rank query (top 100, my rank, friends' ranks) behind the existing server, and wire one client rank call to verify latency

**Wait for Bobak: product-visible behavior change**
