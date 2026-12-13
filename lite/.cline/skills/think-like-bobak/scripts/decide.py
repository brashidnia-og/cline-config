#!/usr/bin/env python3
"""Score, gate, rank and render a think-like-bobak decision.

Input: a JSON file shaped like templates/options.example.json.
Output: Markdown tables A/B/C, recommendations, next step and an act/wait verdict.

The model classifies and fills fields; this script applies the arithmetic and
rules so they are identical on every run and every model size.

Exit codes: 0 ok, 1 validation errors (listed on stderr), 2 usage/JSON error.
Stdlib only.
"""

import argparse
import json
import re
import sys

DOORS = {"two-way": "↔", "costly": "⇢", "one-way": "🔒"}
DOOR_RANK = {"two-way": 0, "costly": 1, "one-way": 2}
OUTCOMES = {"ok": "✅", "cost": "⚠️", "fail": "❌"}

# Claim tag -> default weight. Mirrored in references/weights.md (a test enforces parity).
CLAIM_TAGS = {
    "correctness": 5,
    "security": 5,
    "data-loss": 5,
    "user-breakage": 5,
    "one-way": 5,
    "swappable": 4,
    "reversible": 4,
    "upgrade-path": 4,
    "blast-radius": 4,
    "lock-in": 4,
    "closed-vendor": 4,
    "simpler": 3,
    "testable": 3,
    "fits-pattern": 3,
    "operability": 3,
    "heavy-dependency": 3,
    "external-dependency": 3,
    "vendor-risk": 3,
    "known-instances-only": 3,
    "more-code": 2,
    "effort": 2,
    "schedule-margin": 2,
    "learning-curve": 2,
    "always-on-cost": 2,
    "unresearched-timing": 2,
    "deferral": 1,
    "style": 1,
    "micro-perf": 1,
}

# Modifier slug -> rules (tag, applies to "pro"/"con"/"any", op, value).
# Mirrored in SKILL.md's context-modifiers table (a test enforces parity).
MODIFIERS = {
    "long-lived-data": [("lock-in", "con", "add", 1)],
    "small-data": [("heavy-dependency", "con", "add", 1)],
    "core-capability": [("closed-vendor", "con", "set", 5)],
    "peripheral-feature": [("external-dependency", "con", "set", 2)],
    "big-cloud-provider": [("vendor-risk", "con", "add", -1)],
    "business-critical-deadline": [("schedule-margin", "any", "set", 4)],
    "time-available": [("deferral", "con", "set", 2)],
    "infrequent-workload": [("always-on-cost", "con", "set", 3)],
    "bug-class": [("known-instances-only", "con", "set", 4)],
    "user-facing-timing": [("unresearched-timing", "any", "infer", 0)],
}

REC_FIELDS = ("why", "give_up", "exit_path", "flip_if")


def clamp(w):
    return max(1, min(5, w))


def base_weight(claim):
    if isinstance(claim.get("w"), int):
        return claim["w"]
    for tag in claim.get("tags", []):
        if tag in CLAIM_TAGS:
            return CLAIM_TAGS[tag]
    return None


def apply_modifiers(claim, modifiers, log):
    """Return (effective weight, inferred flag); append human-readable changes to log."""
    w = base_weight(claim)
    inferred = bool(claim.get("inferred"))
    if w is None:
        return None, inferred
    for slug in modifiers:
        for tag, side, op, value in MODIFIERS.get(slug, []):
            if tag not in claim.get("tags", []) or (side != "any" and side != claim.get("dir")):
                continue
            before = w
            if op == "add":
                w = clamp(w + value)
            elif op == "set":
                w = clamp(value)
            elif op == "infer":
                inferred = True
            if w != before:
                arrow = "▲" if claim["dir"] == "pro" else "▼"
                log.append(f"{slug} ({claim['text']} {arrow}{before}→{arrow}{w})")
            elif op == "infer":
                log.append(f"{slug} ({claim['text']} marked ?)")
    return w, inferred


def validate(data):
    errors = []
    options = data.get("options")
    if not isinstance(options, list) or not options:
        return ["options: a non-empty list is required"]
    ids = [o.get("id") for o in options]
    if len(set(ids)) != len(ids) or any(not i for i in ids):
        errors.append("options: every option needs a unique id")
    if len(options) < 3 and not data.get("fewer_than_three_reason"):
        errors.append("options: at least 3 are required, or state fewer_than_three_reason")
    for slug in data.get("modifiers", []):
        if slug not in MODIFIERS:
            errors.append(f"modifiers: unknown slug '{slug}' (known: {', '.join(MODIFIERS)})")
    for o in options:
        oid = o.get("id", "?")
        for field in ("name", "blast_radius", "edges_touched", "tradeoff"):
            if not o.get(field):
                errors.append(f"option {oid}: '{field}' is required")
        if o.get("door") not in DOORS:
            errors.append(f"option {oid}: door must be one of {', '.join(DOORS)}")
        if o.get("simplicity") not in (1, 2, 3, 4, 5):
            errors.append(f"option {oid}: simplicity must be an integer 1-5")
        if not re.match(r"^(S|M|L|XL)\b", str(o.get("effort", ""))):
            errors.append(f"option {oid}: effort must start with S, M, L or XL (optionally '· <duration>', e.g. 'M · 4-5 days')")
        claims = o.get("claims") or []
        if not claims:
            errors.append(f"option {oid}: at least one pro or con claim is required")
        for i, c in enumerate(claims, 1):
            if not c.get("text"):
                errors.append(f"option {oid} claim {i}: 'text' is required")
            if c.get("dir") not in ("pro", "con"):
                errors.append(f"option {oid} claim {i}: dir must be 'pro' or 'con'")
            w = base_weight(c)
            if w is None:
                errors.append(f"option {oid} claim {i}: give 'w' (1-5) or a known tag")
            elif not 1 <= w <= 5:
                errors.append(f"option {oid} claim {i}: w must be 1-5")
    scenario = data.get("scenario") or {}
    beats = scenario.get("beats") or []
    if not scenario.get("title"):
        errors.append("scenario: 'title' is required (name the user, action and data)")
    if not 3 <= len(beats) <= 5:
        errors.append("scenario: 3-5 beats are required")
    for b in beats:
        outs = b.get("outcomes") or {}
        for oid in ids:
            cell = outs.get(oid)
            if not (isinstance(cell, list) and len(cell) == 2 and cell[0] in OUTCOMES and cell[1]):
                errors.append(f"scenario beat '{b.get('beat', '?')}': option {oid} needs [ok|cost|fail, outcome]")
    recs = data.get("recommendations") or []
    if not 1 <= len(recs) <= 3:
        errors.append("recommendations: 1-3 are required")
    for n, r in enumerate(recs, 1):
        if r.get("option") not in ids:
            errors.append(f"R{n}: option must be one of {', '.join(map(str, ids))}")
        for field in REC_FIELDS:
            if not r.get(field):
                errors.append(f"R{n}: '{field}' is required")
        if n > 1 and not r.get("when"):
            errors.append(f"R{n}: alternatives must say 'when' they would be preferred")
    if not data.get("next_step"):
        errors.append("next_step: the smallest safe action or experiment is required")
    return errors


def evaluate(data):
    """Return (results by option id, ranked ids, modifier log)."""
    modifiers = data.get("modifiers", [])
    log, results = [], {}
    for o in data["options"]:
        pros, cons, gated = [], [], False
        for c in o["claims"]:
            w, inferred = apply_modifiers(c, modifiers, log)
            entry = (w, c["text"] + ("?" if inferred else ""))
            (pros if c["dir"] == "pro" else cons).append(entry)
            if c["dir"] == "con" and w == 5 and not c.get("mitigated"):
                gated = True
        plus, minus = sum(w for w, _ in pros), sum(w for w, _ in cons)
        results[o["id"]] = {"option": o, "pros": pros, "cons": cons,
                            "plus": plus, "minus": minus, "score": plus - minus, "gated": gated}
    open_ids = sorted((i for i in results if not results[i]["gated"]),
                      key=lambda i: -results[i]["score"])
    if len(open_ids) >= 2:
        a, b = results[open_ids[0]], results[open_ids[1]]
        if a["score"] - b["score"] <= 2:
            key = lambda r: (DOOR_RANK[r["option"]["door"]], -r["option"]["simplicity"])
            if key(b) < key(a):
                open_ids[0], open_ids[1] = open_ids[1], open_ids[0]
    ranked = open_ids + [i for i in results if results[i]["gated"]]
    return results, ranked, log


def verdict(data, results, ranked):
    reasons = []
    recs = data.get("recommendations") or []
    r1 = results.get(recs[0]["option"]) if recs else None
    if r1 is None:
        return "Wait for Bobak: no recommendation"
    if r1["option"]["door"] != "two-way":
        reasons.append(f"R1 door is {r1['option']['door']}")
    if any(w == 5 for w, _ in r1["cons"]):
        reasons.append("R1 has a W5 con")
    if data.get("product_visible"):
        reasons.append("product-visible behavior change")
    open_ids = [i for i in ranked if not results[i]["gated"]]
    if len(open_ids) >= 2:
        a, b = results[open_ids[0]], results[open_ids[1]]
        if abs(a["score"] - b["score"]) <= 2 and a["option"]["door"] != b["option"]["door"]:
            reasons.append("close call with different doors")
    return "Wait for Bobak: " + "; ".join(reasons) if reasons else "Act: proceed with R1 and report"


def claims_cell(entries, arrow):
    ordered = sorted(entries, key=lambda e: -e[0])
    return " · ".join(f"{arrow}{w} {t}" for w, t in ordered) or "—"


def render(data, results, ranked, log):
    out = []
    if data.get("decision"):
        out += [f"**Decision:** {data['decision']}", ""]
    if data.get("map"):
        out += ["```text", data["map"].rstrip("\n"), "```", ""]
    out += ["**A. At a glance**", "",
            "| | Option | Door | Simplicity | Blast radius | Effort | Score |",
            "|---|---|---|---|---|---|---|"]
    for i in ranked:
        r, o = results[i], results[i]["option"]
        dots = "●" * o["simplicity"] + "○" * (5 - o["simplicity"])
        score = "⛔" if r["gated"] else f"{r['score']:+d}"
        out.append(f"| {i} | {o['name']} | {DOORS[o['door']]} | {dots} | {o['blast_radius']} | {o['effort']} | {score} |")
    out += ["", "Modifiers: " + ("; ".join(log) if log else "none"), "",
            "**B. Pros / cons**", "",
            "| Option | Pros | Cons | Edges touched | Key trade-off |", "|---|---|---|---|---|"]
    for i in ranked:
        r, o = results[i], results[i]["option"]
        out.append(f"| {i} | {claims_cell(r['pros'], '▲')} | {claims_cell(r['cons'], '▼')} "
                   f"| {o['edges_touched']} | {o['tradeoff']} |")
    out += ["", "Scores: " + " · ".join(
        f"{i} +{results[i]['plus']} −{results[i]['minus']} = {results[i]['score']:+d}"
        + (" ⛔" if results[i]["gated"] else "") for i in ranked), ""]
    sc = data["scenario"]
    out += [f"**C. Scenario walkthrough:** {sc['title']}", "",
            "| Beat | " + " | ".join(ranked) + " |", "|---|" + "---|" * len(ranked)]
    for b in sc["beats"]:
        cells = [f"{OUTCOMES[b['outcomes'][i][0]]} {b['outcomes'][i][1]}" for i in ranked]
        out.append(f"| {b['beat']} | " + " | ".join(cells) + " |")
    out += ["", "**Recommendations**", "", "```text"]
    for n, rec in enumerate(data["recommendations"], 1):
        r = results[rec["option"]]
        score = "⛔" if r["gated"] else f"{r['score']:+d}"
        out.append(f"R{n} — {rec['option']}. {r['option']['name']}   ({score}, {r['option']['door']})")
        if n > 1:
            out.append(f"  {'When:':<13}{rec['when']}")
        for label, field in (("Why", "why"), ("Give up", "give_up"), ("Exit path", "exit_path"),
                             ("Flip if", "flip_if"), ("Better when", "better_when"),
                             ("Worse when", "worse_when")):
            if rec.get(field):
                out.append(f"  {label + ':':<13}{rec[field]}")
    out += ["```", "", f"**Next step:** {data['next_step']}", "", f"**{verdict(data, results, ranked)}**"]
    return "\n".join(out) + "\n"


def semantic_errors(data, results):
    errors = []
    for n, rec in enumerate(data.get("recommendations") or [], 1):
        if results[rec["option"]]["gated"]:
            errors.append(f"R{n}: option {rec['option']} is gated by an unmitigated W5 con; remove this "
                          "recommendation, recommend another option, or (only if a real mitigation exists) set "
                          "mitigated: true on that con and describe the mitigation in its text")
    if "user-facing-timing" in data.get("modifiers", []) and not re.search(
            r"\b(research|spike|measure)", data.get("next_step", ""), re.I):
        errors.append("next_step: user-facing timing is unresearched; the next step must research, measure or spike it")
    return errors


def report(errors):
    print(f"{len(errors)} problem(s):", file=sys.stderr)
    for e in errors:
        print(f"  - {e}", file=sys.stderr)
    return 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="Score, gate, rank and render a think-like-bobak decision.")
    ap.add_argument("input", help="options JSON file")
    ap.add_argument("--check", action="store_true", help="validate only; print nothing on success")
    ap.add_argument("--out", help="write Markdown here instead of stdout")
    args = ap.parse_args(argv)
    try:
        with open(args.input, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if not isinstance(data, dict):
        print("error: top-level JSON must be an object", file=sys.stderr)
        return 2
    errors = validate(data)
    if errors:
        return report(errors)
    results, ranked, log = evaluate(data)
    errors = semantic_errors(data, results)
    if errors:
        return report(errors)
    if args.check:
        return 0
    text = render(data, results, ranked, log)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text)
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
