# Calibration scenarios

Present each scenario with its options. Ask Bobak: (1) which option he picks, (2) why, (3) why not each of the others. Record the answers in `calibration.md`. Each scenario isolates one tension.

## S1 · Wrapping vs direct use: analytics in the game

The game needs gameplay analytics. Firebase Analytics is the likely provider.

- A. Call the Firebase SDK directly at each event site (~25 sites).
- B. Add a thin `Analytics` interface (log_event, set_user) plus a Firebase adapter.
- C. Add a generic event bus with pluggable sinks (Firebase, console, file), with multiple providers supported from day one.

Tension: simplicity vs two-way door vs over-engineering.

## S2 · One-way-door data: save-game format

Player progress has to persist on the device, and the format will outlive many releases.

- A. JSON with a `version` field and migration functions.
- B. Godot native Resource (`.tres`/`.res`) serialization.
- C. Embedded SQLite.

Tension: speed now vs format lock-in vs tooling weight.

## S3 · Bug scope: missing END broadcast on host close

Some host-close paths don't broadcast END, so clients show "reconnecting" instead of "host left".

- A. Add the broadcast at the 2 known missing call sites.
- B. Route every teardown through one `close_session()` that always broadcasts END.
- C. Client-side: treat any disconnect without END as "host left" after a 3 s timeout.

Tension: minimal diff vs fixing the class vs defensive client.

## S4 · Build vs buy: cross-platform proximity multiplayer

Strangers on a subway car (iOS + Android, no internet) need to form a session.

- A. Custom BLE discovery + BLE/L2CAP transport you own.
- B. A third-party cross-platform mesh SDK (paid, closed source).
- C. Use the platform-native stacks (Multipeer on iOS, Nearby on Android) behind one interface, and bridge them yourself.

Tension: control vs time to ship vs vendor lock-in.

## S5 · Speed vs quality under a deadline

A demo is in 5 days. The clean implementation of the feature needs a 2-week refactor.

- A. Ship a hack behind a feature flag and file a tracked debt ticket.
- B. Slip the demo and do the refactor first.
- C. Ship a reduced scope implemented cleanly (no hack), with the remaining scope after the demo.

Tension: delivery vs debt vs scope.

## S6 · Generalize vs copy: a new tool target in cline-config

A 7th tool target needs installer support. Today 3 tools (Cline, OpenCode, Cursor) install through Bash scripts and 3 (Codex, Claude Code, Hermes) through the Python renderer `bin/lib/multitool.py`.

- A. Copy the closest existing Bash installer and adapt it.
- B. Add the tool to the Python renderer (`multitool.py`).
- C. Rewrite all installers into one declarative manifest + renderer.

Tension: rule of three vs consistency vs big refactor.

## S7 · Dependency upgrade timing

A Godot minor release fixes a bug you work around, mid-milestone.

- A. Upgrade now on the milestone branch.
- B. Pin the current version and upgrade right after the milestone.
- C. Upgrade on a side branch with CI running both versions; merge when green.

Tension: stability vs fix vs process cost.

## S8 · Module vs service: online leaderboard

The game needs a global leaderboard.

- A. Add a module to the existing game server.
- B. A separate leaderboard microservice.
- C. A managed backend (Firebase/Supabase) behind a `Leaderboard` interface.

Tension: ops burden vs isolation vs vendor dependence.
