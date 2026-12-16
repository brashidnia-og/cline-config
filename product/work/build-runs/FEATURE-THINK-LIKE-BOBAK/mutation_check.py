#!/usr/bin/env python3
"""Mutation check for think-like-bobak's decide.py (the script only).

Each mutant makes one small, plausible bug in decide.py. The grader, the Cursor
cleanup and the docs are covered by their own regression tests, not by this file. The skill's unit tests must fail for
every mutant ("killed"). Run from anywhere:

    python3 product/work/build-runs/FEATURE-THINK-LIKE-BOBAK/mutation_check.py

Exits 1 if any mutant survives or a pattern no longer matches. The original file
is always restored.
"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
TARGET = ROOT / "full/.cline/skills/think-like-bobak/scripts/decide.py"

MUTANTS = {
    # from the first review
    "deadline margin W2": ('"business-critical-deadline": [("schedule-margin", "any", "set", 4)]',
                           '"business-critical-deadline": [("schedule-margin", "any", "set", 2)]'),
    "drop mixed-door wait": ('reasons.append("close call with different doors")', 'pass'),
    "tie cohort 3 points": ("CLOSE_CALL = 2", "CLOSE_CALL = 3"),
    "first-tag weight": ("return max(known) if known else None", "return known[0] if known else None"),
    "modifier can lower critical": ("if base == 5 and w < 5:", "if False:"),
    "truthy mitigated": ('return claim.get("mitigated") is True and nonblank(claim.get("mitigation"))',
                         'return bool(claim.get("mitigated"))'),
    "no clamp": ("return max(1, min(5, w))", "return w"),
    "scope ignored": ("if scope is not None and option_id not in scope:", "if False:"),
    "duplicate modifiers allowed": ("if slug in seen:", "if False:"),
    "pipes not escaped": ('.replace("|", "\\\\|")', ""),
    "missing product_visible acts": ('reasons.append("product impact not classified")', "pass"),
    "override does not wait": ('reasons.append("R1 overrides the score ranking")', "pass"),
    "unverified premise does not wait": ('reasons.append("R1 rests on an unverified W4+ claim")', "pass"),
    "all-gated still needs a recommendation": ("if not recs and viable:", "if not recs:"),
    "door ignored in cohort": ('key=lambda i: (DOOR_RANK[results[i]["option"]["door"]],', "key=lambda i: (0,"),
    # from the follow-up review
    "check skips rendering": ("    text = render(data, results, ranked, log)\n    if args.check:\n        return 0",
                              "    if args.check:\n        return 0\n    text = render(data, results, ranked, log)"),
    "last tag wins (order-dependent)": ("w = max(parts.values())", "w = list(parts.values())[-1]"),
    "timing ignores R1": ('if recs and results[recs[0]["option"]]["timing"] and',
                          'if recs and any(r["timing"] for r in results.values()) and'),
    "ask not allowed for timing": ('not in EXPERIMENTS + ("ask",):', "not in EXPERIMENTS:"),
    "no time-box required": ('if data.get("next_step_kind") in EXPERIMENTS and not (isinstance(box, str)',
                             'if False and (isinstance(box, str)'),
    "line breaks not flattened": (r'return re.sub(r"\r\n|\r|\n|\u2028|\u2029|\x85", " ", str(value)).strip()',
                                  "return str(value).strip()"),
    "map fences not neutralized": ('[line.replace("```", "\'\'\'").replace("~~~", "\'\'\'") for line in map_lines]',
                                   "map_lines"),
    "invalid unicode accepted": ('json.dumps(data, ensure_ascii=False).encode("utf-8")', "pass"),
    # from the third review
    "explicit w hides critical con": ('return max(claim["w"], 5) if has_critical_tag(claim) else claim["w"]',
                                      'return claim["w"]'),
    "multiline ids accepted": ("not ID_RE.fullmatch(i)", "not i.strip()"),
    "any timebox text accepted": ("TIMEBOX_RE.fullmatch(box.strip())", "box.strip()"),
    "decode error traceback": ("except (OSError, ValueError) as exc:", "except (OSError, json.JSONDecodeError) as exc:"),
    "output uses terminal encoding": ('elif hasattr(sys.stdout, "buffer"):', "elif False:"),
    "null scope accepted": ('if "options" in m and (not isinstance(scope, list)',
                            'if scope is not None and (not isinstance(scope, list)'),
}


def main():
    original = TARGET.read_text(encoding="utf-8")
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    bad = 0
    try:
        for name, (old, new) in MUTANTS.items():
            if original.count(old) != 1:
                print(f"STALE     {name}: pattern found {original.count(old)} times")
                bad += 1
                continue
            TARGET.write_text(original.replace(old, new), encoding="utf-8")
            result = subprocess.run([sys.executable, "-m", "unittest", "tests.test_think_like_bobak"],
                                    cwd=ROOT, capture_output=True, text=True, env=env)
            killed = result.returncode != 0
            bad += not killed
            print(f"{'KILLED ' if killed else 'SURVIVED'}  {name}")
    finally:
        TARGET.write_text(original, encoding="utf-8")
    print(f"{len(MUTANTS) - bad}/{len(MUTANTS)} killed; original restored")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
