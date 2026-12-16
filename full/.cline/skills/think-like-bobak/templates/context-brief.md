# Context brief: delegated step 1

Use this only when SKILL.md's size gate says to delegate: the touch point spans more than one module or crosses a boundary. Send each worker the brief below with the placeholders filled in. Don't send SKILL.md, calibration or your preferred option; workers collect evidence, they don't decide.

## Worker brief (fill in and send as-is)

```text
Role: <explore-upstream | explore-downstream | scout>. Read-only; do not edit anything.
Decision context (one line): <problem sentence>
Touch point: <symbol(s) / file(s), e.g. NetworkSession.close in net/net_session.gd>
Direction:
  upstream   = who calls / feeds it: callers, entry points (UI, network, CLI, scheduler), inputs, config/flags, dependency versions
  downstream = who consumes it: transitive callers, persisted state and formats, protocols and older-version peers,
               events/signals and listeners, APIs, tests, build/installer outputs, other repos
  scout      = external facts: library/engine version behavior, changelogs, known issues, platform limits
Start with: <searches to run, e.g. "close_session(", "peer_disconnected", "END">
Limits: at most <N, default 25> files read; stop when every edge from the touch point is listed or the limit is hit.
Return ONLY the rows below (no prose, no options, no recommendations), then one line:
  coverage: <what you searched> · gaps: <what you could not check>
```

## Edge-row format

| from | to | kind | break_risk | evidence | status |
|---|---|---|---|---|---|

- **from / to**: symbol, file, service, data or peer. One of them is the touch point or its transitive neighbor.
- **kind**: `call` · `data` · `format` · `protocol` · `event` · `config` · `dependency` · `test` · `build`
- **break_risk**: one line describing how a change here breaks it (contract, type, ordering, lifecycle, concurrency, platform, mixed versions, migration). Use `none found` if you looked and found none.
- **evidence**: `path:line`, test name, or URL with version/date.
- **status**: `verified` (you read the code or source) or `inferred` (name match, docs only, or reasoning). A search with no hits is a gap, not proof.

Example rows (illustrative paths, not from a real repo):

| from | to | kind | break_risk | evidence | status |
|---|---|---|---|---|---|
| UI Back button | NetworkSession.close | call | skips END → clients stuck "Reconnecting" | ui/menu.gd:88 | verified |
| NetworkSession.close | client peer_disconnected | protocol | no END on this path → mapped to reconnecting | net/client.gd:140 | verified |
| Godot ENet 4.7.x | peer timeout | dependency | default timeout may differ by version | docs.godotengine.org (4.7) | inferred |

## Primary: merge and verify

1. Merge the rows from all workers and remove duplicates (same from/to/kind).
2. Re-check the 2–3 rows with the highest break risk yourself, plus any row a decision would hinge on. Flip `verified` to `inferred` if you can't confirm it.
3. List the workers' `gaps` as open unknowns in step 1. Don't fill them by guessing.
4. Draw the map for step 4 from the merged rows, marking risky edges with `⚠`.
