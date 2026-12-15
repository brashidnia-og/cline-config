**Map**

```text
Game events (match_start, daily_reward) ─┐
App lifecycle (foreground/background) ───┼─▶ [PushNotificationService] ─▶ FCM/APNs tokens ⚠ (vendor)
User prefs (opt-in, quiet hours) ─────────┘                              └─▶ device: notification ⚠ (vendor delivery)
```

**A. At a glance**

| | Option | Door | Simplicity | Blast radius | Effort | Score |
|---|---|---|---|---|---|---|
| A | Firebase Cloud Messaging (FCM) + APNs, direct | ↔ | ●●●●○ | Low · 2 files | S · 1-2 days | +7 |
| B | Own interface + FCM/APNs adapter | ↔ | ●●●○○ | Low · 3 files | M · 3-4 days | +6 |
| C | OneSignal (small-vendor SDK) | ⇢ | ●●●●○ | Low · 2 files | S · 1-2 days | ⛔ |

Modifiers: peripheral-feature [A, B, C]: external-dependency ▼3→▼2 · small-data: no matching claims · infrequent-workload: no matching claims

**B. Pros / cons**

| Option | Pros | Cons | Edges touched | Key trade-off |
|---|---|---|---|---|
| A | ▲4 big-cloud vendor (AWS/Google) · ▲3 fits Godot pattern · ▲3 simple | ▼2 +~120 LOC direct calls | FCM/APNs, device | vendor API leaks to call sites |
| B | ▲4 swappable behind interface · ▲3 fits pattern · ▲3 testable | ▼2 +~200 LOC (interface + adapter) | FCM/APNs, device, 3 call sites | more code for reversibility |
| C | ▲3 simple · ▲3 managed dashboard | ▼5 closed small-vendor SDK (gate) | FCM/APNs, device | vendor controls core delivery |

Scores: A +7 −2 = +5 · B +6 −2 = +4 · C ⛔ (W5 gate, unmitigated)

**C. Scenario walkthrough**

| Beat | A | B | C |
|---|---|---|---|
| Friend starts match; player gets push | ✅ FCM delivers in <5 s | ✅ via adapter, <5 s | ✅ OneSignal delivers |
| Player uninstalls app; token stale | ⚠️ must handle 410 cleanup | ⚠️ adapter handles cleanup | ⚠️ vendor handles, but opaque |
| Switch to APNs-only in 12 mo | ⚠️ edit 2 call sites | ✅ swap adapter, 0 call-site edits | ❌ locked to OneSignal protocol |
| Rollback (remove push) | ✅ delete 2 files | ✅ delete interface + adapter | ⚠️ remove SDK, residual config |

**Recommendations**

```text
R1 — B (Own interface + FCM/APNs adapter)   (+4, ↔)
  Why:       ▲4 swappable behind project-owned interface (CP1, CP11) · ▲3 fits existing Godot patterns
  Give up:   ▼2 ~200 LOC for interface + adapter vs A's ~120
  Exit path: swap adapter to any other provider (e.g. APNs direct, or a different vendor) without touching call sites
  Flip if:   Bobak judges the interface overkill for a peripheral feature with no realistic replacement in 12 months → A

R2 — A (Firebase Cloud Messaging direct)   (+5, ↔)
  When:      if Bobak prefers minimal code and accepts vendor API at 2 call sites; peripheral feature, big-cloud vendor, no hard deadline
  Why:       ▲4 big-cloud provider trusted (CP25) · ▲3 simplest
  Give up:   vendor API leaks to call sites; switching providers means editing every site (AV1)
  Exit path: wrap in interface later (cheap, reversible, per C1)

R3 — C (OneSignal)   (⛔, ⇢)
  When:      never — W5 gate: closed small-vendor SDK for a capability that touches every device (AV4, AV10, CP11)
```

**Next step (implement):** Create `PushNotificationService` interface (send, register_token, unregister_token) + `FirebasePushAdapter` implementing it; wire to existing match-start and daily-reward events.

**Verdict:** Wait for Bobak — R1 (B) is not the top-ranked option (A scores +5 vs B +4); this is a close call (within 2 points) with the same door type, so per the tie-break rule (door → simplicity → score) A would win on simplicity, but the interface (CP1) is a confirmed Bobak preference that outranks the raw score. Present both; Bobak picks.