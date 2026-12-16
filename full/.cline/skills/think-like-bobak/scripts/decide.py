#!/usr/bin/env python3
"""Score, gate, rank and render a think-like-bobak decision.

Input: a JSON file shaped like templates/options.example.json.
Output: Markdown map, tables A/B/C, recommendations, next step and a verdict.

The model classifies and fills fields; this script applies the arithmetic and
rules so they are identical on every run and every model size. Input order
never changes the result.

Exit codes: 0 ok, 1 validation errors (listed on stderr), 2 usage/JSON error.
--check validates and renders in memory, so it fails exactly when rendering would.
Stdlib only.
"""

import argparse
import json
import re
import sys

DOORS = {"two-way": "↔", "costly": "⇢", "one-way": "🔒"}
DOOR_RANK = {"two-way": 0, "costly": 1, "one-way": 2}
OUTCOMES = {"ok": "✅", "cost": "⚠️", "fail": "❌"}
# Common small-model synonyms, normalized before validation.
OUTCOME_ALIASES = {"warn": "cost", "warning": "cost", "partial": "cost", "⚠️": "cost", "⚠": "cost",
                   "pass": "ok", "good": "ok", "✅": "ok", "bad": "fail", "broken": "fail", "❌": "fail"}
NEXT_STEP_KINDS = ("implement", "spike", "research", "ask")
EXPERIMENTS = ("spike", "research")
ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,15}")
TIMEBOX_RE = re.compile(r"\d+(\.\d+)?\s*(m|min|mins|minutes?|h|hrs?|hours?|d|days?|w|wks?|weeks?)\b.*",
                        re.IGNORECASE)
CLOSE_CALL = 2  # points: options within this of the top score form the tie-break cohort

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
REC_OPTIONAL = ("when", "better_when", "worse_when", "override_reason")


def nonblank(value):
    return isinstance(value, str) and value.strip() != ""


def is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def clamp(w):
    return max(1, min(5, w))


def inline(value):
    """Flatten model-written text to one line, so it can never start a code fence or table row."""
    return re.sub(r"\r\n|\r|\n|\u2028|\u2029|\x85", " ", str(value)).strip()


def cell(value):
    """Make text safe inside a Markdown table cell."""
    return inline(value).replace("\\", "\\\\").replace("|", "\\|")


def has_critical_tag(claim):
    return claim.get("dir") == "con" and any(CLAIM_TAGS.get(t) == 5 for t in claim.get("tags") or []
                                             if isinstance(t, str))


def base_weight(claim):
    """Explicit w, else the highest default among known tags (tag order never matters).

    A con with a critical tag is always at least W5: an explicit lower w cannot
    hide it. If the tag is wrong, fix the tag.
    """
    known = [CLAIM_TAGS[t] for t in claim.get("tags") or [] if isinstance(t, str) and t in CLAIM_TAGS]
    if is_int(claim.get("w")):
        return max(claim["w"], 5) if has_critical_tag(claim) else claim["w"]
    return max(known) if known else None


def is_mitigated(claim):
    return claim.get("mitigated") is True and nonblank(claim.get("mitigation"))


def modifier_entries(data):
    """Normalize modifiers to [(slug, option ids or None for all)]."""
    out = []
    for m in data.get("modifiers") or []:
        if isinstance(m, str):
            out.append((m, None))
        else:
            out.append((m["slug"], list(m["options"]) if m.get("options") is not None else None))
    return out


def apply_modifiers(claim, option_id, modifiers, log):
    """Return (effective weight, inferred flag); append human-readable changes to log.

    A claim whose own weight is 5 (critical) is never lowered by a modifier: a
    discount on one attribute must not clear a critical risk.
    """
    base = base_weight(claim)
    inferred = claim.get("inferred") is True
    if base is None:  # validate() rejects this; keep the function total
        return 1, inferred
    # Each tag carries its own weight and each modifier adjusts only its tag, so the
    # order of modifiers never matters; the claim takes the highest tag weight.
    tags = [t for t in claim.get("tags") or [] if t in CLAIM_TAGS]
    explicit = is_int(claim.get("w"))
    parts = {t: (claim["w"] if explicit else CLAIM_TAGS[t]) for t in tags} or {None: base}
    arrow = "▲" if claim["dir"] == "pro" else "▼"
    for slug, scope in modifiers:
        if scope is not None and option_id not in scope:
            continue
        for tag, side, op, value in MODIFIERS[slug]:
            if tag not in parts or (side != "any" and side != claim["dir"]):
                continue
            if op == "infer":
                if not inferred:
                    inferred = True
                    log.append(f"{slug} ({claim['text']} marked ?)")
                continue
            before = parts[tag]
            parts[tag] = clamp(before + value) if op == "add" else clamp(value)
            if parts[tag] != before:
                log.append(f"{slug} ({claim['text']} {arrow}{before}→{arrow}{parts[tag]})")
    w = max(parts.values())
    if base == 5 and w < 5:
        w = 5
        log.append(f"critical ({claim['text']} kept {arrow}5)")
    return w, inferred


def normalize(data):
    """Map outcome synonyms (e.g. 'warn') to the canonical ok/cost/fail, in place."""
    scenario = data.get("scenario") if isinstance(data, dict) else None
    beats = scenario.get("beats") if isinstance(scenario, dict) else None
    for b in beats if isinstance(beats, list) else []:
        outs = b.get("outcomes") if isinstance(b, dict) else None
        for v in outs.values() if isinstance(outs, dict) else []:
            if isinstance(v, list) and v and isinstance(v[0], str):
                v[0] = OUTCOME_ALIASES.get(v[0].strip().lower(), v[0].strip().lower())
    return data


def validate(data):
    """Structural validation. Anything that passes renders without exceptions."""
    if not isinstance(data, dict):
        return ["top-level JSON must be an object"]
    try:
        json.dumps(data, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        return ["text contains invalid Unicode (e.g. an unpaired surrogate such as \\ud800); remove it"]
    errors = []
    options = data.get("options")
    if not isinstance(options, list) or not options:
        return ["options: a non-empty list is required"]
    if not all(isinstance(o, dict) for o in options):
        return ["options: every option must be an object"]
    ids = [o.get("id") for o in options]
    if any(not isinstance(i, str) or not ID_RE.fullmatch(i) for i in ids) or len(set(ids)) != len(ids):
        return ["options: every option needs a unique short id (letters, digits, '-', '_' or '.', "
                "up to 16 characters, e.g. 'A')"]
    if len(options) < 3 and not nonblank(data.get("fewer_than_three_reason")):
        errors.append("options: at least 3 are required, or state fewer_than_three_reason")
    if not nonblank(data.get("map")):
        errors.append("map: the step-1 dependency map is required (text; mark risky edges with ⚠)")
    if "decision" in data and not nonblank(data["decision"]):
        errors.append("decision: must be non-blank text when present")
    if "product_visible" in data and not isinstance(data["product_visible"], bool):
        errors.append("product_visible: must be true or false (omit only if unknown; that means Wait)")

    mods = data.get("modifiers", [])
    if not isinstance(mods, list):
        errors.append("modifiers: must be a list")
        mods = []
    seen = set()
    for m in mods:
        if isinstance(m, dict):
            slug, scope = m.get("slug"), m.get("options")
            if "options" in m and (not isinstance(scope, list) or not scope
                                   or any(not isinstance(s, str) or s not in ids for s in scope)):
                errors.append(f"modifiers: '{slug}' options must be a non-empty list of option ids")
        else:
            slug = m
        if not isinstance(slug, str) or slug not in MODIFIERS:
            errors.append(f"modifiers: unknown slug {slug!r} (known: {', '.join(MODIFIERS)})")
            continue
        if slug in seen:
            errors.append(f"modifiers: '{slug}' listed more than once; list each slug once "
                          "(use \"options\" to limit it to some options)")
        seen.add(slug)

    for o in options:
        oid = o.get("id", "?")
        for field in ("name", "blast_radius", "edges_touched", "tradeoff"):
            if not nonblank(o.get(field)):
                errors.append(f"option {oid}: '{field}' is required (text)")
        if not (isinstance(o.get("door"), str) and o["door"] in DOORS):
            errors.append(f"option {oid}: door must be one of {', '.join(DOORS)}")
        if not (is_int(o.get("simplicity")) and 1 <= o["simplicity"] <= 5):
            errors.append(f"option {oid}: simplicity must be an integer 1-5")
        if not (isinstance(o.get("effort"), str) and re.match(r"^(S|M|L|XL)\b", o["effort"])):
            errors.append(f"option {oid}: effort must start with S, M, L or XL "
                          "(optionally '· <duration>', e.g. 'M · 4-5 days')")
        claims = o.get("claims")
        if not isinstance(claims, list) or not claims:
            errors.append(f"option {oid}: at least one pro or con claim is required")
            continue
        for i, c in enumerate(claims, 1):
            where = f"option {oid} claim {i}"
            if not isinstance(c, dict):
                errors.append(f"{where}: must be an object")
                continue
            if not nonblank(c.get("text")):
                errors.append(f"{where}: 'text' is required")
            if c.get("dir") not in ("pro", "con"):
                errors.append(f"{where}: dir must be 'pro' or 'con'")
            tags = c.get("tags", [])
            if not (isinstance(tags, list) and all(isinstance(t, str) for t in tags)):
                errors.append(f"{where}: tags must be a list of strings")
                continue
            if "w" in c and not (is_int(c["w"]) and 1 <= c["w"] <= 5):
                errors.append(f"{where}: w must be an integer 1-5")
            elif base_weight(c) is None:
                errors.append(f"{where}: give 'w' (1-5) or a known tag (references/weights.md)")
            for flag in ("inferred", "mitigated"):
                if flag in c and not isinstance(c[flag], bool):
                    errors.append(f"{where}: {flag} must be true or false")
            if c.get("mitigated") is True and not nonblank(c.get("mitigation")):
                errors.append(f"{where}: mitigated is true, so 'mitigation' must describe it")

    scenario = data.get("scenario")
    if not isinstance(scenario, dict):
        errors.append("scenario: an object with 'title' and 3-5 'beats' is required")
        scenario = {}
    if not nonblank(scenario.get("title")):
        errors.append("scenario: 'title' is required (name the user, action and data)")
    beats = scenario.get("beats")
    if not isinstance(beats, list) or not 3 <= len(beats) <= 5:
        errors.append("scenario: 3-5 beats are required (happy path, failure, 6-12 month change, rollback)")
        beats = beats if isinstance(beats, list) else []
    for n, b in enumerate(beats, 1):
        if not isinstance(b, dict):
            errors.append(f"scenario beat {n}: must be an object")
            continue
        if not nonblank(b.get("beat")):
            errors.append(f"scenario beat {n}: 'beat' label is required")
        outs = b.get("outcomes")
        if not isinstance(outs, dict):
            errors.append(f"scenario beat {n}: 'outcomes' must map each option id to [ok|cost|fail, outcome]")
            continue
        for oid in ids:
            v = outs.get(oid)
            if not (isinstance(v, list) and len(v) == 2 and isinstance(v[0], str) and v[0] in OUTCOMES
                    and nonblank(v[1])):
                errors.append(f"scenario beat {n}: option {oid} needs [\"ok\"|\"cost\"|\"fail\", \"outcome text\"]; "
                              f"got {json.dumps(v, ensure_ascii=False)}")

    recs = data.get("recommendations")
    if not isinstance(recs, list) or len(recs) > 3:
        errors.append("recommendations: a list of 0-3 is required (0 only when every option is gated)")
        recs = []
    rec_ids = []
    for n, r in enumerate(recs, 1):
        if not isinstance(r, dict):
            errors.append(f"R{n}: must be an object")
            continue
        if not (isinstance(r.get("option"), str) and r["option"] in ids):
            errors.append(f"R{n}: option must be one of {', '.join(map(str, ids))}")
        else:
            rec_ids.append(r["option"])
        for field in REC_FIELDS:
            if not nonblank(r.get(field)):
                errors.append(f"R{n}: '{field}' is required")
        for field in REC_OPTIONAL:
            if field in r and not nonblank(r[field]):
                errors.append(f"R{n}: '{field}' must be non-blank text when present")
        if n > 1 and not nonblank(r.get("when")):
            errors.append(f"R{n}: alternatives must say 'when' they would be preferred")
    if len(set(rec_ids)) != len(rec_ids):
        errors.append("recommendations: each option may be recommended once")
    if not nonblank(data.get("next_step")):
        errors.append("next_step: the smallest safe action or experiment is required")
    if data.get("next_step_kind") not in NEXT_STEP_KINDS:
        errors.append(f"next_step_kind: must be one of {', '.join(NEXT_STEP_KINDS)}")
    box = data.get("next_step_timebox")
    if data.get("next_step_kind") in EXPERIMENTS and not (isinstance(box, str) and TIMEBOX_RE.fullmatch(box.strip())):
        errors.append("next_step_timebox: a spike or research step needs a time limit as a number and unit "
                      "(e.g. '2 hours', '30 min', '1 day'); "
                      "if the step changes product code, it is not a spike: use 'implement'")
    return errors


def rank(results):
    """Deterministic ranking, independent of input order.

    Viable options within CLOSE_CALL of the top score form a cohort ordered by
    door, then simplicity, then score, then id. Others follow by score, then id;
    gated options come last.
    """
    viable = [i for i in results if not results[i]["gated"]]
    gated = sorted((i for i in results if results[i]["gated"]), key=lambda i: (-results[i]["score"], i))
    if not viable:
        return [], gated
    top = max(results[i]["score"] for i in viable)
    cohort = sorted((i for i in viable if results[i]["score"] >= top - CLOSE_CALL),
                    key=lambda i: (DOOR_RANK[results[i]["option"]["door"]],
                                   -results[i]["option"]["simplicity"], -results[i]["score"], i))
    rest = sorted((i for i in viable if i not in cohort), key=lambda i: (-results[i]["score"], i))
    return cohort, cohort + rest + gated


def evaluate(data):
    """Return (results by option id, ranked ids, modifier log)."""
    modifiers = modifier_entries(data)
    log, results = [], {}
    timing_scope = next((scope for slug, scope in modifiers if slug == "user-facing-timing"), False)
    for o in data["options"]:
        pros, cons, gates, unverified, timing = [], [], [], False, False
        for c in o["claims"]:
            if (timing_scope is not False and "unresearched-timing" in (c.get("tags") or [])
                    and (timing_scope is None or o["id"] in timing_scope)):
                timing = True
            w, inferred = apply_modifiers(c, o["id"], modifiers, log)
            text = c["text"] + ("?" if inferred else "")
            if c["dir"] == "con" and w == 5 and is_mitigated(c):
                text += f" (mitigated: {c['mitigation']})"
            entry = (w, text)
            (pros if c["dir"] == "pro" else cons).append(entry)
            if c["dir"] == "con" and w == 5 and not is_mitigated(c):
                raised = base_weight(c) != 5
                gates.append(f"'{c['text']}'" + (" (raised to ▼5 by a modifier)" if raised else ""))
            if inferred and w >= 4:
                unverified = True
        plus, minus = sum(w for w, _ in pros), sum(w for w, _ in cons)
        results[o["id"]] = {"option": o, "pros": pros, "cons": cons, "plus": plus, "minus": minus,
                            "score": plus - minus, "gated": bool(gates), "gates": gates,
                            "unverified": unverified, "timing": timing}
    cohort, ranked = rank(results)
    for i in results:
        results[i]["cohort"] = i in cohort
    return results, ranked, log


def verdict(data, results, ranked):
    recs = data.get("recommendations") or []
    if not recs:
        return "Wait for Bobak: no option survives the W5 gate"
    r1 = results[recs[0]["option"]]
    reasons = []
    if r1["option"]["door"] != "two-way":
        reasons.append(f"R1 door is {r1['option']['door']}")
    if any(w == 5 for w, _ in r1["cons"]):
        reasons.append("R1 has a W5 con")
    if "product_visible" not in data:
        reasons.append("product impact not classified")
    elif data["product_visible"]:
        reasons.append("product-visible behavior change")
    if ranked and recs[0]["option"] != ranked[0]:
        reasons.append("R1 overrides the score ranking")
    cohort = [i for i in ranked if results[i]["cohort"]]
    if len({results[i]["option"]["door"] for i in cohort}) > 1:
        reasons.append("close call with different doors")
    kind = data["next_step_kind"]
    if kind == "ask":
        reasons.append("next step is a question for Bobak")
    if r1["unverified"] and kind not in EXPERIMENTS:
        reasons.append("R1 rests on an unverified W4+ claim")
    if reasons:
        return "Wait for Bobak: " + "; ".join(reasons)
    if kind in EXPERIMENTS:
        return (f"Act on the next step only if it is a {kind} within the authorized scope, "
                f"time-boxed to {inline(data['next_step_timebox'])}, that ships no product change; "
                "then re-run this decision")
    return "Act: proceed with R1 within the authorized scope, and report"


def claims_cell(entries, arrow):
    ordered = sorted(entries, key=lambda e: (-e[0], e[1]))
    return " · ".join(f"{arrow}{w} {cell(t)}" for w, t in ordered) or "—"


def modifiers_line(data, log):
    entries = modifier_entries(data)
    if not entries:
        return "Modifiers: none"
    parts = []
    for slug, scope in entries:
        changes = [e[len(slug) + 2:-1] for e in log if e.startswith(slug + " (")]
        label = slug + (f" [{', '.join(scope)}]" if scope else "")
        parts.append(f"{label}: " + ("; ".join(changes) if changes else "no matching claims"))
    kept = [e[len("critical ("):-1] for e in log if e.startswith("critical (")]
    if kept:
        parts.append("critical: " + "; ".join(kept))
    return "Modifiers: " + " · ".join(inline(p) for p in parts)


def render(data, results, ranked, log):
    out = []
    if data.get("decision"):
        out += [f"**Decision:** {inline(data['decision'])}", ""]
    map_lines = re.split(r"\r\n|\r|\n", data["map"].strip("\r\n"))
    out += ["```text"] + [line.replace("```", "'''").replace("~~~", "'''") for line in map_lines] + ["```", ""]
    out += ["**A. At a glance**", "",
            "| | Option | Door | Simplicity | Blast radius | Effort | Score |",
            "|---|---|---|---|---|---|---|"]
    for i in ranked:
        r, o = results[i], results[i]["option"]
        dots = "●" * o["simplicity"] + "○" * (5 - o["simplicity"])
        score = "⛔" if r["gated"] else f"{r['score']:+d}"
        out.append(f"| {cell(i)} | {cell(o['name'])} | {DOORS[o['door']]} | {dots} | "
                   f"{cell(o['blast_radius'])} | {cell(o['effort'])} | {score} |")
    out += ["", modifiers_line(data, log), "",
            "**B. Pros / cons**", "",
            "| Option | Pros | Cons | Edges touched | Key trade-off |", "|---|---|---|---|---|"]
    for i in ranked:
        r, o = results[i], results[i]["option"]
        out.append(f"| {cell(i)} | {claims_cell(r['pros'], '▲')} | {claims_cell(r['cons'], '▼')} "
                   f"| {cell(o['edges_touched'])} | {cell(o['tradeoff'])} |")
    out += ["", "Scores: " + " · ".join(
        f"{i} +{results[i]['plus']} −{results[i]['minus']} = {results[i]['score']:+d}"
        + (" ⛔" if results[i]["gated"] else "") for i in ranked), ""]
    sc = data["scenario"]
    out += [f"**C. Scenario walkthrough:** {inline(sc['title'])}", "",
            "| Beat | " + " | ".join(cell(i) for i in ranked) + " |", "|---|" + "---|" * len(ranked)]
    for b in sc["beats"]:
        cells = [f"{OUTCOMES[b['outcomes'][i][0]]} {cell(b['outcomes'][i][1])}" for i in ranked]
        out.append(f"| {cell(b['beat'])} | " + " | ".join(cells) + " |")
    out += ["", "**Recommendations**", ""]
    recs = data["recommendations"]
    if not recs:
        out += ["No viable option: every option is gated by an unmitigated W5 con. "
                "Find a mitigation or a new option before deciding.", ""]
    else:
        out.append("```text")
        for n, rec in enumerate(recs, 1):
            r = results[rec["option"]]
            score = "⛔" if r["gated"] else f"{r['score']:+d}"
            out.append(f"R{n} — {rec['option']}. {inline(r['option']['name'])}   ({score}, {r['option']['door']})")
            for label, field in (("When", "when"), ("Override", "override_reason"), ("Why", "why"),
                                 ("Give up", "give_up"), ("Exit path", "exit_path"), ("Flip if", "flip_if"),
                                 ("Better when", "better_when"), ("Worse when", "worse_when")):
                if rec.get(field):
                    out.append(f"  {label + ':':<13}{inline(rec[field])}")
        out += ["```", ""]
    box = f", time-box {inline(data['next_step_timebox'])}" if data["next_step_kind"] in EXPERIMENTS else ""
    out += [f"**Next step ({data['next_step_kind']}{box}):** {inline(data['next_step'])}", "",
            f"**{verdict(data, results, ranked)}**"]
    return "\n".join(out) + "\n"


def semantic_errors(data, results, ranked):
    errors = []
    recs = data.get("recommendations") or []
    viable = [i for i in ranked if not results[i]["gated"]]
    if not recs and viable:
        errors.append(f"recommendations: at least 1 is required while options {', '.join(viable)} are viable")
    for n, rec in enumerate(recs, 1):
        if results[rec["option"]]["gated"]:
            errors.append(f"R{n}: option {rec['option']} is gated (⛔) by unmitigated W5 con(s): "
                          f"{', '.join(results[rec['option']]['gates'])}. Delete R{n} from recommendations, "
                          "or, only if a real mitigation exists, set \"mitigated\": true and \"mitigation\" "
                          "on that exact con")
    if recs and viable and recs[0]["option"] != ranked[0] and not recs[0].get("override_reason"):
        errors.append(f"R1: option {recs[0]['option']} is not the top-ranked option ({ranked[0]}); recommend "
                      f"{ranked[0]} first, or add 'override_reason' explaining why the ranking is wrong here")
    if recs and results[recs[0]["option"]]["timing"] and data.get("next_step_kind") not in EXPERIMENTS + ("ask",):
        errors.append(f"next_step_kind: R1 ({recs[0]['option']}) relies on unresearched user-facing timing; "
                      "the next step must be a spike or research (or 'ask')")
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
    except (OSError, ValueError) as exc:  # ValueError covers JSONDecodeError and UnicodeDecodeError
        print(f"error: {args.input}: {exc}", file=sys.stderr)
        return 2
    if not isinstance(data, dict):
        print("error: top-level JSON must be an object", file=sys.stderr)
        return 2
    errors = validate(normalize(data))
    if errors:
        return report(errors)
    results, ranked, log = evaluate(data)
    errors = semantic_errors(data, results, ranked)
    if errors:
        return report(errors)
    text = render(data, results, ranked, log)
    if args.check:
        return 0
    try:
        if args.out:
            with open(args.out, "w", encoding="utf-8") as fh:
                fh.write(text)
        elif hasattr(sys.stdout, "buffer"):
            sys.stdout.flush()
            sys.stdout.buffer.write(text.encode("utf-8"))  # UTF-8 whatever the terminal encoding
            sys.stdout.buffer.flush()
        else:
            sys.stdout.write(text)
    except OSError as exc:
        print(f"error: cannot write output: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
