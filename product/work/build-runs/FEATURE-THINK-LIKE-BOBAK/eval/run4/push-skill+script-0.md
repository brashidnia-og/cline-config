**Decision:** How should the Godot mobile game (Android + iOS) integrate push notifications for match-start and daily-reward reminders?

```text
match-start event, daily-reward scheduler ─▶ [push service] ─▶ FCM / APNs ─▶ Android + iOS devices
  ⚠ token lifecycle (device change, reinstall, OS opt-out) · ⚠ APNs requires Apple developer account + cert · ⚠ FCM requires Google Play services on Android
```

**A. At a glance**

| | Option | Door | Simplicity | Blast radius | Effort | Score |
|---|---|---|---|---|---|---|
| B | Push interface + FCM/APNs implementation | ↔ | ●●●●○ | Low · 1 interface, 1 adapter | S · 3-4 days | +6 |
| C | Managed push service (e.g. OneSignal / Firebase Cloud Messaging via console) | ⇢ | ●●●○○ | Med · SDK + external dashboard + token store | S · 2-3 days | -7 |
| A | Direct FCM + APNs calls from game code | ⇢ | ●●●●● | Med · every send site + token handling | S · 2-3 days | -8 |

Modifiers: peripheral-feature [A, B, C]: depends on FCM/APNs, behind the adapter ▼3→▼2 · small-data [A, B, C]: no matching claims · infrequent-workload [A, B, C]: no matching claims

**B. Pros / cons**

| Option | Pros | Cons | Edges touched | Key trade-off |
|---|---|---|---|---|
| B | ▲4 provider swappable in one file · ▲3 interface shaped by game concepts (match, reward), not vendor API · ▲3 token lifecycle owned in one place | ▼2 depends on FCM/APNs, behind the adapter · ▼2 ~80 LOC wrapper | match-start, daily-reward → 1 interface → FCM/APNs | ~80 LOC now for a one-file provider swap and clean token handling |
| C | ▲3 less code to write | ▼4 small-vendor SDK for a user-facing channel · ▼3 dashboard + SDK = two sources of truth · ▼3 vendor roadmap risk for a user-facing feature | SDK init, dashboard, match-start, daily-reward, token store | less code, but a small-vendor SDK for a user-facing channel; dashboard is a second source of truth |
| A | ▲3 no wrapper to maintain | ▼4 FCM/APNs API leaks into gameplay code · ▼4 every provider change touches all send sites · ▼3 token lifecycle handled ad-hoc per site | match-start, daily-reward, token store, FCM/APNs clients | fastest to ship; vendor API leaks into every send site, hard to swap |

Scores: B +10 −4 = +6 · C +3 −10 = -7 · A +3 −11 = -8

**C. Scenario walkthrough:** A friend starts a match; the game pushes 'X started a match' to the other player's phone

| Beat | B | C | A |
|---|---|---|---|
| Happy path: match-start event fires, push delivered | ✅ delivered | ✅ delivered via SDK | ✅ delivered |
| Player reinstalls; old token invalid | ✅ handled in adapter | ✅ SDK handles | ⚠️ handled per site |
| Switch to a different push provider in 12 months | ✅ new class + 1 line | ⚠️ re-integrate SDK | ❌ edit every send site |
| Add a second notification type (e.g. friend request) | ✅ new method on interface | ✅ new SDK call | ⚠️ new send site |
| Roll back the push integration | ✅ revert 1 class + call sites | ⚠️ remove SDK + dashboard | ⚠️ revert all sites |

**Recommendations**

```text
R1 — B. Push interface + FCM/APNs implementation   (+6, two-way)
  Why:         ▲4 swappable + ▲3 operability (token lifecycle in one place) for ▼2 code; two-way door; matches CP1 (own the boundary, shape by project concepts)
  Give up:     ~80 LOC wrapper; one extra concept (Push interface)
  Exit path:   swap the FCM/APNs implementation class for any other provider; interface stays
  Flip if:     a managed service (C) offers a capability FCM/APNs cannot (e.g. deep-link templates, A/B testing) that the game actually needs
R2 — C. Managed push service (e.g. OneSignal / Firebase Cloud Messaging via console)   (-7, costly)
  When:        if the team wants zero server-side code and accepts a small-vendor SDK for a peripheral feature
  Why:         least code; dashboard handles token lifecycle
  Give up:     vendor lock-in on a user-facing channel; two sources of truth
  Exit path:   remove SDK, re-implement behind the B interface
  Flip if:     vendor shuts down or changes pricing; or a second provider is needed
```

**Next step (implement):** Create a Push interface (send_match_start, send_daily_reward, register_token, unregister_token) and an FCM/APNs implementation class; wire the match-start event and daily-reward scheduler to the interface; verify delivery on one Android and one iOS device

**Wait for Bobak: product-visible behavior change**
