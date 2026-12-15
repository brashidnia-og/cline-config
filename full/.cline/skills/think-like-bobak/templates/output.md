# Output template (step 4–5)

Prefer generating this with `python3 scripts/decide.py <options.json>` (see `templates/options.example.json`). Fill it in by hand only when Python is unavailable, keeping the same order and symbols. No paragraphs between the blocks; keep cells to about 12 words or fewer.

**Map.** The step-1 dependency map; mark risky edges with `⚠`:

```text
GameUI.rejoin ─┐
NetSession.poll ┼─▶ [NetworkSession.close] ─▶ clients: peer_disconnected ⚠ (no END → "reconnecting")
Back button ───┘                           └─▶ lobby state, match stats save
```

**A. At a glance**, ranked: options within 2 points of the top score are ordered by door, then simplicity; then the rest by score; gated options last.

| | Option | Door | Simplicity | Blast radius | Effort | Score |
|---|---|---|---|---|---|---|
| A | Thin interface + adapter | ↔ | ●●●●○ | Low · 3 files | S | +7 |
| B | … | ⇢ | ●●○○○ | High · 4 modules | L | ⛔ |

Modifiers: small-data: SQLite dep ▼3→▼4 · peripheral-feature [B]: no matching claims

Simplicity is 1–5 dots (5 = simplest). Effort is S/M/L/XL, optionally with a duration (`M · 4-5 days`). Blast radius is Low/Med/High plus a concrete count. Doors: `↔` two-way · `⇢` costly · `🔒` one-way.

**B. Pros / cons**

| Option | Pros | Cons | Edges touched | Key trade-off |
|---|---|---|---|---|
| A | ▲4 lib swappable · ▲3 one new concept | ▼2 +80 LOC | 3 call sites | flexibility now for a little more code |

Scores: A +7 −2 = +5 · B ⛔

**C. Scenario walkthrough.** One concrete scenario from the actual product (name the user, the action and the data) with 3–5 beats: happy path, a failure or edge case, a change in 6–12 months, a rollback.

| Beat | A | B | C |
|---|---|---|---|
| Player rejoins after Wi-Fi drop | ✅ resumes from snapshot | ⚠️ full reload, ~3 s | ❌ kicked to lobby |

`✅` works · `⚠️` works at a cost · `❌` fails or is blocked.

**Recommendations**

```text
R1 — <option>   (score, door)
  Why:         the 1–2 deciding factors, with their weights
  Give up:     the concrete trade-offs accepted
  Exit path:   how to reverse or replace it later
  Flip if:     the evidence or condition that would make another option win
  Better when: (less familiar pattern only)
  Worse when:  (less familiar pattern only)
  Override:    (only if R1 is not the top-ranked option; then Wait)
R2 — <option>   (score, door)
  When:        the condition under which this one is preferred
  ...
```

**Next step (implement | spike | research | ask; spike and research add a time-box):** the smallest safe action or experiment (a spike when a premise is unverified).

**Verdict:** `Act` only with a `↔` door, no W5 con, not product-visible, R1 = top-ranked, no mixed-door close call and no unverified W4+ premise. `Act on the next step only` for a time-boxed spike or research within the authorized scope that ships no product change. Otherwise `Wait for Bobak`, with the reasons.
