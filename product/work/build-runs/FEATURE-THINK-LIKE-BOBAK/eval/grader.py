"""Strict structural grader for think-like-bobak decision output (stdlib only)."""
import re

DOOR_SYMBOL = {"↔": 0, "⇢": 1, "🔒": 2}
VERDICT_RE = re.compile(r"^\*\*(Act: |Act on the next step only|Wait for Bobak: )")
SECTIONS = ("**A. At a glance**", "Modifiers:", "**B. Pros / cons**", "**C. Scenario walkthrough",
            "**Recommendations**", "**Next step")


def split_row(line):
    return [c.strip() for c in re.split(r"(?<!\\)\|", line.strip())[1:-1]]


def table_after(lines, start, header_re):
    """Rows of the first table at or after line `start` whose header matches header_re."""
    for n in range(start, len(lines)):
        if re.match(header_re, lines[n]):
            rows = []
            for row in lines[n + 2:]:
                if not row.startswith("|"):
                    break
                rows.append(split_row(row))
            return rows
    return []


def grade_markdown(md, mods):
    """Strict structural grader: named sections in order, exact option coverage in every
    table, every recommendation complete, the final line is the verdict, gates checked in
    both directions, arithmetic and ranking re-derived for every option."""
    g = {}
    lines = md.splitlines()
    nonblank_lines = [l for l in lines if l.strip()]
    # sections present, in order, with the map fence first
    pos, ok = [], True
    for s in SECTIONS:
        idx = next((n for n, l in enumerate(lines) if l.startswith(s)), None)
        ok = ok and idx is not None and (not pos or idx > pos[-1])
        pos.append(idx if idx is not None else -1)
    first_fence = next((n for n, l in enumerate(lines) if l.startswith("```")), None)
    g["map then sections in order"] = ok and first_fence is not None and first_fence < pos[0]
    g["final line is the verdict"] = bool(nonblank_lines) and bool(VERDICT_RE.match(nonblank_lines[-1]))
    g["only one verdict line"] = sum(bool(VERDICT_RE.match(l)) for l in lines) == 1
    if not g["map then sections in order"]:
        for key in ("3+ options in table A", "tables cover exactly the same options", "weighted claims ▲N/▼N",
                    "scenario 3-5 beats, every option", "every recommendation complete",
                    "expected modifier in Modifiers line", "scores match claims (every option)",
                    "gates match ▼5 cons (both directions)", "table A order follows ranking rule"):
            g[key] = False
        return g
    a = table_after(lines, pos[0], r"^\|\s*\|\s*Option\s*\|")
    b = table_after(lines, pos[2], r"^\|\s*Option\s*\|\s*Pros")
    beats = table_after(lines, pos[3], r"^\|\s*Beat\s*\|")
    header = next((split_row(l) for l in lines[pos[3]:] if re.match(r"^\|\s*Beat\s*\|", l)), [])
    a_ids = [r[0] for r in a if len(r) == 7]
    b_rows = {r[0]: r for r in b if len(r) == 5}
    g["3+ options in table A"] = len(set(a_ids)) >= 3 and len(a_ids) == len(a)
    stray = sum(l.startswith("|") for l in lines) - sum(len(t) + 2 for t in (a, b, beats) if t)
    g["tables cover exactly the same options"] = (
        stray == 0 and set(a_ids) == set(b_rows) == set(header[1:]) and len(b_rows) == len(b) == len(a_ids))
    g["weighted claims ▲N/▼N"] = sum(len(re.findall(r"[▲▼][1-5]", " ".join(r[1:3]))) for r in b_rows.values()) >= 6
    g["scenario 3-5 beats, every option"] = 3 <= len(beats) <= 5 and all(
        len(r) == len(header) and all(re.match(r"^(✅|⚠️|⚠|❌) \S", c) for c in r[1:]) for r in beats)
    rec_text = "\n".join(lines[pos[4]:pos[5]])
    blocks = re.split(r"(?m)^R\d+ — ", rec_text)[1:]
    if blocks:
        complete = all(all(f"{k}:" in blk for k in ("Why", "Give up", "Exit path", "Flip if")) for blk in blocks)
        complete = complete and all("When:" in blk for blk in blocks[1:])
    else:
        complete = "No viable option" in rec_text and bool(a) and all(r[6] == "⛔" for r in a if len(r) == 7)
    g["every recommendation complete"] = complete
    mod_line = lines[pos[1]]
    g["expected modifier in Modifiers line"] = any(m in mod_line for m in mods)
    ok, gate_ok, parsed = True, True, []
    for r in a:
        if len(r) != 7 or r[0] not in b_rows:
            ok = gate_ok = False
            continue
        oid, score = r[0], r[6]
        pros, cons = b_rows[oid][1:3]
        pw = [int(x) for x in re.findall(r"▲([1-5])", pros)]
        cw = [int(x) for x in re.findall(r"▼([1-5])", cons)]
        critical = [s for s in cons.split(" · ") if s.startswith("▼5") and "(mitigated:" not in s]
        if bool(critical) != (score == "⛔"):
            gate_ok = False
        if score == "⛔":
            parsed.append((oid, None, 0, 0))
            continue
        try:
            value = int(score.replace("−", "-"))
        except ValueError:
            ok = False
            continue
        if value != sum(pw) - sum(cw):
            ok = False
        parsed.append((oid, value, DOOR_SYMBOL.get(r[2], 9), r[3].count("●")))
    g["scores match claims (every option)"] = ok and len(parsed) == len(a) and bool(a)
    g["gates match ▼5 cons (both directions)"] = gate_ok and bool(a)
    viable = [p for p in parsed if p[1] is not None]
    gated_tail = [p[0] for p in parsed if p[1] is None]
    if viable:
        top = max(p[1] for p in viable)
        cohort = sorted((p for p in viable if p[1] >= top - 2), key=lambda p: (p[2], -p[3], -p[1], p[0]))
        rest = sorted((p for p in viable if p[1] < top - 2), key=lambda p: (-p[1], p[0]))
        expected = [p[0] for p in cohort + rest]
        order = [p[0] for p in parsed]
        g["table A order follows ranking rule"] = order == expected + [i for i in order if i in gated_tail]
    else:
        g["table A order follows ranking rule"] = bool(a)
    return g
