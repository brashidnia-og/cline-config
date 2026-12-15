**Decision:** How should the game build a global leaderboard (top scores, my rank, friends' ranks) on the existing Godot server?

```text
Godot game server (existing) ─▶ [leaderboard logic: submit score, query top/rank/friends] ─▶ cloud-managed DB (Postgres) ⚠ (rank queries are the deciding access pattern)
  upstream: ~5k daily players, bursty/infrequent outside tournaments
  downstream: client UI (top list, my rank, friends' ranks) ⚠ (rank shape is a client contract)
```

**A. At a glance**

| | Option | Door | Simplicity | Blast radius | Effort | Score |
|---|---|---|---|---|---|---|
| A | Own hybrid: logic in existing Godot server + cloud-managed Postgres | ↔ | ●●●●○ | Low · 1 server module + 1 managed DB | M · ~3-4 days | +10 |
| D | Status quo: no leaderboard | ↔ | ●●●●● | None | S · 0 days | +2 |
| B | Run a second dedicated leaderboard service | ⇢ | ●●○○○ | Med · new service + deploy/monitor | L · ~1-2 weeks | -5 |
| C | Buy a third-party leaderboard SDK | ⇢ | ●●●○○ | Med · vendor SDK in game | S · ~1-2 days | -10 |

Modifiers: infrequent-workload: always-on cost for infrequent load ▼2→▼3 · big-cloud-provider: no matching claims

**B. Pros / cons**

| Option | Pros | Cons | Edges touched | Key trade-off |
|---|---|---|---|---|
| A | ▲4 DB swappable behind the server module · ▲3 big cloud provider, trusted for managed infra · ▲3 no new service to run; reuses existing server · ▲3 rank queries native in Postgres · ▲2 usage-priced, scale-to-zero for bursty load | ▼3 depends on managed Postgres · ▼2 new server module to maintain | existing server + Postgres | small new module now; DB swappable, no new always-on service |
| D | ▲3 zero cost and zero risk | ▼1 feature does not exist | none | no cost, but the feature is missing |
| B | ▲3 clean separation of concerns | ▼3 always-on cost for infrequent load · ▼3 second service to deploy, monitor, scale · ▼2 more moving parts than the hybrid | new service + DB + deploy | isolation, but a second always-on service to run for a bursty feature |
| C | ▲2 fastest to ship | ▼4 closed vendor SDK for a core feature · ▼4 lock-in to vendor's rank API · ▼4 upgrades/fixes on vendor's schedule | game client + vendor SDK | fastest to ship, but a closed vendor owns a core feature |

Scores: A +15 −5 = +10 · D +3 −1 = +2 · B +3 −8 = -5 · C +2 −12 = -10

**C. Scenario walkthrough:** A player submits a new high score during a tournament burst and checks their global rank

| Beat | A | D | B | C |
|---|---|---|---|---|
| Happy path: submit + read top 100 | ✅ Postgres rank query | ❌ no feature | ✅ service answers | ✅ SDK answers |
| Tournament burst: 5k players in minutes | ✅ scale-to-zero absorbs burst | ❌ no feature | ✅ must pre-scale service | ✅ vendor scales |
| Query friends' ranks (join across players) | ✅ native SQL join | ❌ no feature | ✅ custom query | ⚠️ vendor API limits |
| Vendor raises price / changes API in 12 months | ✅ swap DB behind module | ✅ no dependency | ✅ own service | ❌ vendor's schedule |
| Roll back the feature | ✅ drop module + DB | ✅ nothing to do | ⚠️ decommission service | ⚠️ remove SDK + data |

**Recommendations**

```text
R1 — A. Own hybrid: logic in existing Godot server + cloud-managed Postgres   (+10, two-way)
  Why:         ▲4 swappable + ▲3 simpler (native rank queries, reuses existing server, scale-to-zero) vs ▼2 more-code; matches Bobak's C8 pick
  Give up:     a new server module to maintain; depends on managed Postgres
  Exit path:   swap Postgres for another managed DB behind the same module; no client contract change
  Flip if:     leaderboard must be a standalone product or the existing server can't absorb the load
  Better when: bursty/infrequent load, rank queries are the core access pattern, you already run a server
  Worse when:  you need a fully independent, independently-scaled leaderboard service
R2 — B. Run a second dedicated leaderboard service   (-5, costly)
  When:        the leaderboard must scale or deploy independently of the game server
  Why:         clean isolation and independent scaling
  Give up:     a second always-on service to run and monitor for a bursty feature
  Exit path:   collapse back into the server module if load stays low
  Flip if:     load is steady/high enough that a dedicated service is justified
R3 — C. Buy a third-party leaderboard SDK   (-10, costly)
  When:        a truly immovable, business-critical deadline and no time to build
  Why:         fastest to ship
  Give up:     closed-vendor lock-in on a core feature; upgrades on vendor's schedule
  Exit path:   re-implement behind an interface later (costly)
  Flip if:     time becomes available — prefer A
```

**Next step (implement):** Stand up managed Postgres, add a leaderboard module to the existing Godot server (submit + top-100 + my-rank + friends-rank via SQL), and verify rank queries under a simulated 5k-player burst

**Wait for Bobak: product-visible behavior change**
