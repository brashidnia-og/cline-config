#!/usr/bin/env python3
"""Small-model eval for think-like-bobak: baseline vs skill-manual vs skill+decide.py.

Model: local vLLM at http://localhost:8000/v1 (default qwen3.8-27b-intel).
Structural/arithmetic grading only (not decision quality). Results -> results.json + summary.
"""
import json, re, subprocess, sys, time, urllib.request
from pathlib import Path

URL = "http://localhost:8000/v1/chat/completions"
MODEL = sys.argv[1] if len(sys.argv) > 1 else "qwen3.8-27b-intel"
RUNS = int(sys.argv[2]) if len(sys.argv) > 2 else 2
SK = Path(__file__).resolve().parents[5] / "full/.cline/skills/think-like-bobak"
OUT = Path(__file__).resolve().parent / "eval_out"  # gitignored-by-convention scratch; delete after use
OUT.mkdir(exist_ok=True)
skill = (SK / "SKILL.md").read_text()
weights = (SK / "references/weights.md").read_text()
example = (SK / "templates/options.example.json").read_text()
template = (SK / "templates/output.md").read_text()
calib = (SK / "references/calibration.md").read_text()

TASKS = {
 "push": ("Our Godot mobile game (Android + iOS) needs push notifications for 'your friend started a match' "
          "and daily-reward reminders. Data is tiny; ~5k daily players; this is a peripheral feature; no hard deadline. "
          "How should we integrate push notifications?", {"peripheral-feature"}),
 "leaderboard": ("We need a global leaderboard (top scores, my rank, friends' ranks) for the game. We already run a "
                 "small Godot game server. Usage is bursty and infrequent outside tournaments; ~5k daily players. "
                 "How should we build it?", {"infrequent-workload"}),
 "demo": ("A publisher demo is in 5 days and it is business-critical (cannot move). Clean spectator mode needs a "
          "2-week refactor; a reduced clean version (live view only) needs 4-5 days; a flagged hack needs 1-2 days "
          "leaving 3 days for testing. What should we do?", {"business-critical-deadline"}),
}

def chat(system, user, max_tokens=7000):
    body = {"model": MODEL, "temperature": 0.3, "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "chat_template_kwargs": {"enable_thinking": False}}
    req = urllib.request.Request(URL, json.dumps(body).encode(), {"Content-Type": "application/json"})
    t = time.time()
    with urllib.request.urlopen(req, timeout=900) as r:
        data = json.load(r)
    txt = data["choices"][0]["message"]["content"] or ""
    txt = re.sub(r"<think>.*?</think>", "", txt, flags=re.S).strip()
    return txt, time.time() - t, data.get("usage", {})

def grade_markdown(md, mods):
    g = {}
    a_rows = re.findall(r"^\|\s*([A-F])\s*\|[^\n]*\|\s*([+−-]?\d+|⛔)\s*\|\s*$", md, re.M)
    g["3+ options in table A"] = len({r[0] for r in a_rows}) >= 3
    g["weighted claims ▲N/▼N"] = len(re.findall(r"[▲▼][1-5]", md)) >= 6
    g["scenario table 3+ beats"] = bool(re.search(r"Scenario", md)) and len(re.findall(r"[✅⚠❌]", md)) >= 9
    g["rec fields (why/give up/exit/flip)"] = all(re.search(k, md, re.I) for k in ("Why:", "Give up:", "Exit path:", "Flip if:"))
    g["next step"] = bool(re.search(r"Next step", md, re.I))
    g["act/wait verdict"] = bool(re.search(r"\b(Act|Wait for Bobak)\b", md))
    g["expected modifier named"] = any(m in md for m in mods)
    # arithmetic: recompute score per option from table B, compare to table A
    ok, checked = True, 0
    scores = {r[0]: r[1] for r in a_rows}
    for m in re.finditer(r"^\|\s*([A-F])\s*\|([^|]*)\|([^|]*)\|", md, re.M):
        oid, pros, cons = m.groups()
        pw = [int(x) for x in re.findall(r"▲([1-5])", pros)]
        cw = [int(x) for x in re.findall(r"▼([1-5])", cons)]
        if not (pw or cw) or oid not in scores or scores[oid] == "⛔":
            continue
        checked += 1
        if int(scores[oid].replace("−", "-")) != sum(pw) - sum(cw):
            ok = False
    g["scores match claims (arithmetic)"] = ok and checked >= 2
    return g

def extract_json(txt):
    start = txt.find("{")
    if start < 0:
        return txt
    try:
        obj, _ = json.JSONDecoder().raw_decode(txt[start:])
        return json.dumps(obj, ensure_ascii=False)
    except ValueError:
        return txt[start: txt.rfind("}") + 1]

def run_script(js, path):
    path.write_text(js)
    p = subprocess.run([sys.executable, str(SK / "scripts/decide.py"), str(path)], capture_output=True, text=True)
    return p.returncode, p.stdout, p.stderr

SYS_BASE = "You are a senior software engineer advising Bobak, a mobile game developer. Give a recommendation."
SYS_MANUAL = (f"Follow this skill exactly. Python is NOT available, so fill templates/output.md by hand.\n\n{skill}\n\n"
              f"## references/calibration.md\n{calib}\n\n## references/weights.md\n{weights}\n\n## templates/output.md\n{template}")
SYS_SCRIPT = (f"Follow this skill exactly. Python IS available: output ONLY the options JSON for scripts/decide.py "
              f"(one ```json block, nothing else).\n\n{skill}\n\n## references/calibration.md\n{calib}\n\n"
              f"## references/weights.md\n{weights}\n\n## templates/options.example.json\n{example}")
USER_SUFFIX = ("\n\nThere is no codebase to inspect; treat the facts above as verified step-1 context and do not ask "
               "questions. You have no tools and no file access in this reply; everything you need is above. Do not "
               "describe reading or writing files. Produce the final step 4-5 output now, in this single reply.")

results = []
for run in range(RUNS):
    for tid, (task, mods) in TASKS.items():
        for variant in ("baseline", "skill-manual", "skill+script"):
            rec = {"run": run, "task": tid, "variant": variant}
            try:
                if variant == "baseline":
                    md, dt, use = chat(SYS_BASE, "/think-like-bobak " + task + USER_SUFFIX)
                    rec.update(time=dt, attempts=1)
                elif variant == "skill-manual":
                    md, dt, use = chat(SYS_MANUAL, "/think-like-bobak " + task + USER_SUFFIX)
                    rec.update(time=dt, attempts=1)
                else:
                    txt, dt, use = chat(SYS_SCRIPT, "/think-like-bobak " + task + USER_SUFFIX)
                    total, attempts = dt, 1
                    path = OUT / f"{tid}-{run}.json"
                    code, md, err = run_script(extract_json(txt), path)
                    while code != 0 and attempts < 3:  # fix-and-rerun loop, as the skill instructs
                        prev = extract_json(txt)
                        txt, dt2, _ = chat(SYS_SCRIPT, "/think-like-bobak " + task + USER_SUFFIX +
                                           f"\n\nYour previous JSON:\n```json\n{prev}\n```\n"
                                           f"decide.py rejected it:\n{err}\nOutput the corrected JSON only.")
                        total += dt2; attempts += 1
                        code, md, err = run_script(extract_json(txt), path)
                    rec.update(time=total, attempts=attempts, script_exit=code, script_err=err[-600:])
                    if code != 0:
                        md = ""
                (OUT / f"{tid}-{variant}-{run}.md").write_text(md)
                rec["grades"] = grade_markdown(md, mods)
                rec["pass_all"] = all(rec["grades"].values())
                rec["usage"] = use
            except Exception as exc:  # record, don't abort the batch
                rec["error"] = repr(exc)
            results.append(rec)
            print(json.dumps({k: rec.get(k) for k in ("run", "task", "variant", "pass_all", "attempts", "script_exit", "error")}), flush=True)
            (OUT / "results.json").write_text(json.dumps(results, indent=1))
print("DONE")
