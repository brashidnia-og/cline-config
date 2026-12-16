# Calibration: Bobak's actual decisions

These entries outrank the defaults in SKILL.md. Each confirmed entry comes from Bobak's own answer, not inference.

## Status

v0.1 draft, all 8 scenarios answered (follow-ups noted inline). A prior stays **unconfirmed** until a scenario answer confirms or rejects it.

## Priors

| ID | Prior | Source | Status |
|---|---|---|---|
| P1 | Simple solution beats a clever one on a close call | stated by Bobak | confirmed (C2 "simplicity") |
| P2 | Two-way doors preferred; pay a little code for reversibility | stated by Bobak | confirmed (C1, C4) |
| P3 | Replaceable third-party libs go behind a project-owned interface | stated by Bobak | confirmed (C1, C4) → CP1 |
| P4 | Large work proceeds in checkpointed milestones, with a stop and report after each | past sessions | unconfirmed |
| P5 | Nothing merges and no next milestone starts without explicit approval | past sessions | unconfirmed |
| P6 | Cross-platform (Android ↔ iOS) reach weighs heavily for game features | past sessions | unconfirmed |
| P7 | Fix the class of bug (every path), not just the reported call site | past sessions (netcode END broadcast) | confirmed (C3 → B + C) → CP19 |

## Confirmed preferences

| ID | Preference | From |
|---|---|---|
| CP1 | Hide a third-party provider or a platform capability behind a project-owned interface, with one implementation class per provider/platform. Shape the interface around the project's own concepts (game events), not the vendor's API or limits | C1, C4 |
| CP2 | Familiar patterns win by default, but Bobak is open to a less familiar pattern once he sees concretely when it wins and when it loses. When recommending one, include the "better when / worse when" signals | C1 |
| CP3 | For anything long-lived, prefer readable, portable, engine-independent formats over engine-native convenience | C2 |
| CP4 | Raw performance is not a reason to accept a migration risk unless the gain is measured and significant | C2 |
| CP5 | Common, well-known practices earn trust | C2 |
| CP6 | The weight of a dependency should match the size of the problem. For small data, a lightweight built-in beats a heavy dependency even if the heavy one is more portable | C2 (revised) |
| CP7 | Reliability means handling failures the other side can't report (out of range, crash, dead battery). Make the receiving side robust first, rather than relying on the sender to announce its exit | C3 |
| CP8 | Prefer platform-native stacks: they're the best-maintained option | C4 |
| CP9 | Ship a cheap MVP implementation behind a generic interface, anticipating its known limits so you can upgrade it later without touching callers | C4 |
| CP10 | Split responsibilities into separate interfaces (e.g. discovery vs data transfer). Implementations may share code, but the interfaces don't depend on each other | C4 |
| CP11 | No closed, externally managed dependency for a **core** capability (e.g. networking in a multiplayer game): fixing issues and taking upgrades is out of your control. External services are acceptable for **peripheral** features (e.g. analytics) when behind an interface | C4, C1 (confirmed) |
| CP12 | Do it right the first time by default. Tech debt compounds: it normalizes shortcuts and makes later refactors hard to test and verify for regressions | C5 |
| CP13 | Business criticality can override CP12. Only a truly business-critical, immovable deadline justifies a flagged hack; first ask whether the deadline can move without consequence | C5 |
| CP14 | Ask for the missing context (who's affected, what it costs, what depends on it) instead of guessing; a conditional answer is a valid answer | C5, C6 |
| CP15 | Phase it: first ship the increment in the newest existing pattern, then separately re-evaluate, compare similarities/differences, and plan the unified, extensible approach. Don't mix a feature with a big rewrite | C6 |
| CP16 | Prefer the newer of two coexisting mechanisms, and Python over Bash for readability, unless the other language is clearly better suited to the job | C6 |
| CP17 | Layer the guarantees: fix the expected path (send the event) and recover from the unexpected one (a defensive timeout) | C3 |
| CP19 | Fix future-proof: make the bug impossible on every current and future path (one choke point), rather than patching the known instances | C3 |
| CP20 | Defensive timeouts must line up with the product's recovery window and match how it feels to the user ("the game has really ended"), not an arbitrary short value | C3 |
| CP21 | Schedule margin is a real factor: an option that leaves time for testing can beat a cleaner option that uses up the whole window. Estimate each option's duration against the deadline | C5 |
| CP22 | Deliver incrementally: ship the clean subset now and finish the full version right after, rather than all-or-nothing. Weigh how the reduced scope will be perceived | C5 |
| CP23 | Run the proper fix in parallel with the stopgap (separate branch, possibly an AI agent) so the stopgap's debt is temporary by construction. Conditions: the proper fix is scheduled right after or already running in parallel; its branch is rebased onto main daily, with the shared interface agreed first and review before switching; the stopgap and its flag are deleted when the proper fix lands | C5 |
| CP24 | "If it ain't broke, don't fix it" applies only under deadline pressure. With time available, proactively upgrade, test and clean up | C7 |
| CP25 | Big cloud providers (AWS, Google Cloud) are trusted for managed infrastructure: large customer base, resources, long-term investment. Distrust a small vendor's SDK for a core protocol, which can't keep improving it | C8, C4 |
| CP26 | Prefer usage-priced, on-demand, scale-to-zero services (free tier a plus) for infrequent workloads; don't pay around the clock for idle capacity | C8 |
| CP27 | Put data in a database chosen by the queries the feature needs, preferably cloud-managed; keep the logic in the existing service. Combine options when no single one fits. For a leaderboard, Postgres: rank queries plus easy advanced metrics | C8 |
| CP28 | Ground user-facing timing (timeouts, reconnect windows) in research on real-world conditions and best practice, not a guessed number | C3 |
| CP18 | A working cross-platform MVP beats a platform-optimized partial one. Ship one shared path that works everywhere (e.g. Bluetooth LE), then optimize the common same-platform cases behind the same interfaces | C4 |

## Avoid list (why Bobak rejects options)

| ID | Avoid | From |
|---|---|---|
| AV1 | Calling a vendor SDK directly from many call sites (tight coupling; switching providers means editing every site) | C1 |
| AV2 | Engine/vendor-native formats for data that must outlive the engine choice (they add migration risk and complexity) | C2 |
| AV3 | Heavy dependencies whose resource cost outweighs a small problem | C2 |
| AV4 | Paid, closed-source third-party SDKs for core capabilities: hard to debug, and upgrades are on the vendor's schedule. Treat as a near-veto (W5-level con). Peripheral features are exempt if behind an interface | C4 |
| AV8 | Patching only the known call sites of a bug class | C3 |
| AV9 | Always-on, fixed-cost infrastructure for rarely used features | C8 |
| AV10 | Small or unknown vendors for core protocols/SDKs | C8, C4 |
| AV5 | Relying only on the remote side to announce its exit; it can't when it's out of range or crashed | C3 |
| AV6 | Coupling discovery and transport in one interface | C4 |
| AV7 | Treating minor tech debt as harmless; it builds a culture of shortcuts and compounds | C5 |

## Decision log

Format: `C<n> #tags · scenario · pick · why · why-not-others · principle extracted`.

- C1 `#wrapper` · S1 analytics · **B** (interface + Firebase implementation) · decouples the game from Firebase, and it's the pattern he knows · not A: tight coupling to Firebase · C (event bus): not rejected, just less familiar; he would pick it if the "when it wins" signals apply · principle (confirmed): decouple at the vendor boundary; consider adding an event bus only for a "many reactions to one game event" need. Moving from B to C later is a cheap, reversible change, so starting with B is acceptable.
- C2 `#format` · S2 save format · **A** (versioned JSON + migrations) · readable, simple, JSON works everywhere · ranked first as A > C > B, **revised to A > B > C** once he registered that the data set is small · not B (originally): migration worry and added complexity; reconsidered as second because the data is small · not C: resource cost on a small amount of data (it was second for being common, reliable and surviving a move off Godot) · principle: the most portable, readable option wins; the size of the problem decides the runner-up. Lesson for the skill: state the data size and load in the scenario, because they change his ranking.
- C3 `#bug-class` · S3 missing END on host close · **B + C** (final: one close_session() that always sends END + a client-side timeout for silent loss, ~30 s, aligned with the reconnect grace so it truly feels like the game ended) · history: C alone first (an out-of-range host can't send END), then A + C, then B + C once A vs B was clear; the first picks came from misreading the options · not A: patches only today's 2 paths, not future ones · not 3 s: conflicts with reconnecting and would feel abrupt · principle: future-proof choke point + defensive recovery tuned to the UX. · follow-up: the timeout value (≈30 s?) should come from research on real-world connectivity loss and best practice, not a guess (CP28). Lesson for the skill: spell out "known instances only" vs "every future path" explicitly.
- C4 `#build-vs-buy` · S4 cross-platform proximity · **C primary** (platform-native stacks behind one interface) · native stacks are the best maintained · A (own BLE) as an MVP proof of concept behind generic interfaces, one for discovery and one for data transfer, kept separate · not B: never buy a cross-platform mesh SDK, because externally managed software makes issues and upgrades very hard · principle: own or use first-party code, start cheap behind an interface, separate interfaces by responsibility. · follow-up: Bluetooth LE for both discovery and transfer is OK for the cross-platform MVP; the optimized native paths (iPhone–iPhone common in the US, Android–Android abroad) come later. A working game comes first, even though a slower mixed session might look like "Android is slowing my iPhone down". Optimizations (or a self-built mesh) come after the MVP.
- C5 `#deadline` · S5 deadline vs quality · **conditional** · business-critical demo → A (flagged hack); demo can move without consequence → B (refactor first); default ranking B > C > A · why: doing it right first sharply reduces future debt · not A by default: minor debt seems acceptable but builds a culture of shortcuts and compounds into a regression suite that's rough to test and verify during a big refactor · C over A when acceptable, B still preferred · principle: quality first; only real business criticality buys debt. Lesson for the skill: state the business stakes in scenarios and ask when they're unknown. · follow-up (final): once C was clear (demo-ready, no debt, smaller scope, gap communicated), **C, then B after the demo**, provided C doesn't hurt how the project is perceived, and because it's a two-way door. Schedule margin can flip it: if C needs 4–5 of the 5 days but A needs 1–2, A + 2–3 days of testing beats C's razor-thin margin. Default order: C > B > A; A only for business criticality or when C leaves no buffer. · addendum: avoid permanent debt by developing B in parallel on a branch off main (e.g. an AI agent builds B while the team ships A or C), then migrate to B (conditions confirmed: see CP23).
- C6 `#generalize` · S6 copy vs generalize (7th AI tool in cline-config) · **B now, C later as its own phase** · B: multitool.py is the newer mechanism, and Python is easier for him to read and use · phase 2: re-evaluate all 6 installers, compare similarities/differences, plan a unified, extensible approach (likely building on the Python implementation; Bash only if better suited) · not A: implied, it extends the older mechanism · not C now: shouldn't be bundled with adding a tool · principle: newest pattern first, then a deliberate consolidation phase. (Note: the agent first said 2 tools use multitool.py; it's 3.)
- C7 `#upgrade` · S7 Godot minor upgrade mid-milestone · **C if time permits, B if time is tight** · C: upgrading with testing on both versions is the priority when time allows, along with cleaning up the code base · B: "if it ain't broke, don't fix it", but only to meet a deadline · not A: implied, an untested upgrade mid-milestone · principle: proactive upgrades with evidence; defer only under deadline.
- C8 `#infra #build-vs-buy` · S8 global leaderboard · **own hybrid (not offered)**: logic in the existing server + a cloud-managed database (DynamoDB, Postgres or Firebase, chosen by data shape and traffic; DynamoDB liked for horizontal scaling, on-demand pricing, free tier) · not B: implied, a second service to run · C reframed: big cloud providers are fine, a random small vendor's protocol SDK is not · principle: managed infrastructure from big providers, usage-based pricing, database chosen by access pattern. · follow-up: after hearing that rank queries are awkward in DynamoDB, picked **Postgres** for native rank queries and advanced metrics.
