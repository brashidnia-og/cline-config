# Common claims and their default weights

A small model should **classify** each pro or con into one of these tags rather than invent a weight. `scripts/decide.py` uses the default when a claim has a tag but no explicit `w`. An explicit `w` overrides the default; say why in the claim text. On a con, a critical (W5) tag cannot be lowered by an explicit `w`: if the con is not really critical, change the tag. A claim with several tags takes the highest default. Context modifiers (SKILL.md) adjust these weights afterward, but never lower a W5 claim.

| Tag | W | Typical claim |
|---|---|---|
| `correctness` | 5 | wrong results, broken invariant |
| `security` | 5 | exposes data, bypasses auth, runs untrusted code |
| `data-loss` | 5 | deletes or corrupts user data |
| `user-breakage` | 5 | users see a crash or broken feature |
| `one-way` | 5 | irreversible: deleted data, shipped protocol, on-chain contract |
| `swappable` | 4 | provider/library replaceable in one place |
| `reversible` | 4 | can be undone within days (flag, adapter, versioned format) |
| `upgrade-path` | 4 | long-term maintenance and upgrades stay easy or get hard |
| `blast-radius` | 4 | many modules, services or users touched |
| `lock-in` | 4 | format, vendor or API that is costly to leave |
| `closed-vendor` | 4 | closed SDK from a small vendor (W5 with `core-capability`) |
| `simpler` | 3 | fewer moving parts or concepts |
| `testable` | 3 | easy or hard to test in isolation |
| `fits-pattern` | 3 | matches or breaks the project's existing patterns |
| `operability` | 3 | deploy, monitor, debug burden |
| `heavy-dependency` | 3 | large dependency for the problem size |
| `external-dependency` | 3 | managed external service (W2 with `peripheral-feature`) |
| `vendor-risk` | 3 | vendor pricing, shutdown or roadmap risk |
| `known-instances-only` | 3 | bug fix covers only today's paths (W4 with `bug-class`) |
| `more-code` | 2 | extra LOC, wrapper or boilerplate |
| `effort` | 2 | time to build |
| `schedule-margin` | 2 | buffer left before the deadline (W4 with `business-critical-deadline`) |
| `learning-curve` | 2 | new tool or pattern for the team |
| `always-on-cost` | 2 | pays around the clock for idle capacity (W3 with `infrequent-workload`) |
| `unresearched-timing` | 2 | guessed timeout or retry value (marked `?` with `user-facing-timing`) |
| `deferral` | 1 | postpones an upgrade, cleanup or refactor (W2 with `time-available`) |
| `style` | 1 | naming, formatting, taste |
| `micro-perf` | 1 | unmeasured small speed difference |
