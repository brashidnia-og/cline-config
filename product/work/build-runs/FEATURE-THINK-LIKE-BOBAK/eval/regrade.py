#!/usr/bin/env python3
"""Re-grade an archived run's Markdown outputs with the current grader (no model calls).

Usage: python3 regrade.py run4
"""
import collections
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from grader import grade_markdown  # noqa: E402

MODS = {"push": {"peripheral-feature"}, "leaderboard": {"infrequent-workload"},
        "demo": {"business-critical-deadline"}}
run_dir = HERE / sys.argv[1]
passed, total, failures = collections.Counter(), collections.Counter(), collections.defaultdict(collections.Counter)
for md in sorted(run_dir.glob("*-*-*.md")):
    task, rest = md.stem.split("-", 1)
    variant = rest.rsplit("-", 1)[0]
    grades = grade_markdown(md.read_text(encoding="utf-8"), MODS[task])
    total[variant] += 1
    passed[variant] += all(grades.values())
    for k, v in grades.items():
        failures[variant][k] += not v
for variant in ("baseline", "skill-manual", "skill+script"):
    print(f"{variant}: {passed[variant]}/{total[variant]} pass all")
    for k, n in failures[variant].items():
        if n:
            print(f"    failed {k}: {n}")
