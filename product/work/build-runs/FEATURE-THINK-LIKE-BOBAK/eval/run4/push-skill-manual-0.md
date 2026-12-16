**Map**

```text
GameClient (Android/iOS) ─┐
MatchService (friend start) ┼─▶ [PushProvider] ─▶ FCM / APNs ─▶ device (user sees banner) ⚠ (vendor protocol)
RewardScheduler (daily) ───┘
```

**A. At a glance**

| | Option | Door | Simplicity | Blast radius | Effort | Score |
|---|---|---|---|---|---|---|
| A | Direct FCM/APNs SDK in client | ⇢ | ●●●●○ | Low · 2 files | S | +4 |
| B | Own `PushService` interface + FCM/APNs adapter | ↔ | ●●●○○ | Low · 4 files | M · 2-3 days | +6 |
| C | Managed service (OneSignal/Firebase Cloud Messaging) | ⇢ | ●●●●● | Low · 1 file | S | +3 |

Modifiers: peripheral-feature [B, C]: external-dependency ▼3→▼2 · small-data: no matching claims

**B. Pros / cons**

| Option | Pros | Cons | Edges touched | Key trade-off |
|---|---|---|---|---|
| A | ▲3 fits-pattern · ▲3 operability | ▼4 lock-in (FCM API in client) · ▼4 blast-radius (many call sites) | client, FCM | simple now, hard to swap later |
| B | ▲4 swappable · ▲4 reversible · ▲3 fits-pattern | ▼2 more-code (~80 LOC) | client, adapter | flexibility now for a little more code |
| C | ▲3 simpler · ▲3 operability | ▼2 external-dependency · ▼4 lock-in (vendor dashboard) | client, vendor | least code, most vendor control |

Scores: A +4 −8 = −4 · B +11 −2 = +9 · C +6 −6 = 0

**C. Scenario walkthrough**

| Beat | A | B | C |
|---|---|---|---|
| Friend starts match, banner appears | ✅ works | ✅ works | ✅ works |
| Daily reward reminder fires | ✅ works | ✅ works | ✅ works |
| Switch to another provider in 6-12 mo | ❌ rewrite client | ✅ swap adapter | ❌ re-integrate vendor |
| Vendor raises price / changes API | ⚠️ stuck | ✅ unaffected | ⚠️ stuck |
| Rollback to no push | ⚠️ remove SDK | ✅ remove adapter | ⚠️ remove vendor |

**Recommendations**

```text
R1 — B (Own PushService interface + FCM/APNs adapter)   (+9, ↔)
  Why:       ▲4 swappable + ▲4 reversible; peripheral feature behind interface (CP1, CP11)
  Give up:   ▼2 ~80 LOC for interface + adapter
  Exit path: swap adapter to any provider; interface stays
  Flip if:   deadline becomes business-critical (then A)

R2 — A (Direct FCM/APNs SDK)   (−4, ⇢)
  When:      business-critical, immovable deadline; no time for interface
  Why:       ▲3 fits-pattern, fastest to ship
  Give up:   ▼4 lock-in, ▼4 blast-radius
  Exit path: extract interface later (costly)
  Flip if:   never — B dominates unless deadline forces

R3 — C (Managed service)   (0, ⇢)
  When:      zero backend, want dashboard; accept vendor lock-in
  Why:       ▲3 simpler, ▲3 operability
  Give up:   ▼4 lock-in, ▼2 external-dependency
  Exit path: re-integrate (costly)
  Flip if:   never — B dominates for a peripheral feature
```

**Next step (implement):** Create `PushService` interface (send, subscribe, unsubscribe) + `FirebasePushAdapter` in the client. Ship behind a feature flag.

**Verdict:** Wait for Bobak. R1 is top-ranked, ↔ door, no W5 con, not product-visible, no close call with different doors, no unverified W4+ premise. However, this is a product-visible feature (users see banners) and the interface shape (what events, what data) is a design decision Bobak should confirm before implementation.