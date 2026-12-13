#!/usr/bin/env python3
"""Tests for think-like-bobak's deterministic decision renderer.

The script is imported from the full profile; the lite copy is kept
byte-identical by the shared-skill parity test.
"""

import copy
import importlib.util
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "full" / ".cline" / "skills" / "think-like-bobak"
SCRIPT = SKILL / "scripts" / "decide.py"
EXAMPLE = SKILL / "templates" / "options.example.json"


def load_module():
    spec = importlib.util.spec_from_file_location("decide", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def option(oid, door="two-way", simplicity=3, claims=None, effort="S"):
    return {
        "id": oid, "name": f"Option {oid}", "door": door, "simplicity": simplicity,
        "blast_radius": "Low · 1 file", "effort": effort, "edges_touched": "1 site",
        "tradeoff": "t", "claims": claims or [{"text": "p", "dir": "pro", "w": 3}],
    }


def decision(options, recs=None, **extra):
    ids = [o["id"] for o in options]
    data = {
        "options": options,
        "scenario": {"title": "A player does a thing", "beats": [
            {"beat": f"b{n}", "outcomes": {i: ["ok", "fine"] for i in ids}} for n in range(3)]},
        "recommendations": recs or [{"option": ids[0], "why": "w", "give_up": "g",
                                     "exit_path": "e", "flip_if": "f"}],
        "next_step": "do the smallest thing",
    }
    data.update(extra)
    return data


class DecideTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_module()

    def run_eval(self, data):
        self.assertEqual([], self.mod.validate(data))
        results, ranked, log = self.mod.evaluate(data)
        return results, ranked, log

    def test_example_validates_and_renders(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        results, ranked, log = self.run_eval(data)
        self.assertEqual([], self.mod.semantic_errors(data, results))
        text = self.mod.render(data, results, ranked, log)
        for block in ("**A. At a glance**", "**B. Pros / cons**", "**C. Scenario walkthrough:**",
                      "**Recommendations**", "**Next step:**", "Modifiers: peripheral-feature"):
            self.assertIn(block, text)
        self.assertEqual("B", ranked[0])

    def test_score_is_pros_minus_cons_with_tag_defaults(self):
        claims = [{"text": "swap", "dir": "pro", "tags": ["swappable"]},
                  {"text": "code", "dir": "con", "tags": ["more-code"]}]
        results, _, _ = self.run_eval(decision([option("A", claims=claims), option("B"), option("C")]))
        self.assertEqual((4, 2, 2), (results["A"]["plus"], results["A"]["minus"], results["A"]["score"]))

    def test_explicit_weight_overrides_tag_default(self):
        claims = [{"text": "swap", "dir": "pro", "tags": ["swappable"], "w": 2}]
        results, _, _ = self.run_eval(decision([option("A", claims=claims), option("B"), option("C")]))
        self.assertEqual(2, results["A"]["score"])

    def test_modifier_adds_and_clamps(self):
        claims = [{"text": "sqlite", "dir": "con", "tags": ["heavy-dependency"]},
                  {"text": "format", "dir": "con", "w": 5, "tags": ["lock-in"], "mitigated": True}]
        data = decision([option("A", claims=claims), option("B"), option("C")],
                        recs=[{"option": "B", "why": "w", "give_up": "g", "exit_path": "e", "flip_if": "f"}],
                        modifiers=["small-data", "long-lived-data"])
        results, _, log = self.run_eval(data)
        self.assertEqual(4 + 5, results["A"]["minus"])  # 3+1, and 5+1 clamped to 5
        self.assertTrue(any(entry.startswith("small-data (sqlite ▼3→▼4)") for entry in log))

    def test_core_capability_gates_closed_vendor(self):
        claims = [{"text": "mesh sdk", "dir": "con", "tags": ["closed-vendor"]},
                  {"text": "fast", "dir": "pro", "w": 5}]
        data = decision([option("A", claims=claims), option("B"), option("C")],
                        recs=[{"option": "B", "why": "w", "give_up": "g", "exit_path": "e", "flip_if": "f"}],
                        modifiers=["core-capability"])
        results, ranked, _ = self.run_eval(data)
        self.assertTrue(results["A"]["gated"])
        self.assertEqual("A", ranked[-1])

    def test_recommending_gated_option_is_rejected(self):
        claims = [{"text": "deletes saves", "dir": "con", "tags": ["data-loss"]}]
        data = decision([option("A", claims=claims), option("B"), option("C")])
        results, _, _ = self.run_eval(data)
        errors = self.mod.semantic_errors(data, results)
        self.assertTrue(any("gated" in e for e in errors))

    def test_mitigated_w5_con_is_not_gated(self):
        claims = [{"text": "deletes saves (mitigated: dual-read)", "dir": "con", "tags": ["data-loss"],
                   "mitigated": True}]
        results, _, _ = self.run_eval(decision([option("A", claims=claims), option("B"), option("C")]))
        self.assertFalse(results["A"]["gated"])

    def test_close_call_prefers_better_door(self):
        a = option("A", door="costly", claims=[{"text": "p", "dir": "pro", "w": 5}])
        b = option("B", door="two-way", claims=[{"text": "p", "dir": "pro", "w": 4}])
        _, ranked, _ = self.run_eval(decision([a, b, option("C", claims=[{"text": "p", "dir": "pro", "w": 1}])]))
        self.assertEqual(["B", "A"], ranked[:2])

    def test_close_call_same_door_prefers_simpler(self):
        a = option("A", simplicity=2, claims=[{"text": "p", "dir": "pro", "w": 5}])
        b = option("B", simplicity=4, claims=[{"text": "p", "dir": "pro", "w": 4}])
        _, ranked, _ = self.run_eval(decision([a, b, option("C", claims=[{"text": "p", "dir": "pro", "w": 1}])]))
        self.assertEqual(["B", "A"], ranked[:2])

    def test_clear_winner_is_not_reordered(self):
        a = option("A", door="costly", claims=[{"text": "p", "dir": "pro", "w": 5}, {"text": "q", "dir": "pro", "w": 4}])
        b = option("B", door="two-way", claims=[{"text": "p", "dir": "pro", "w": 4}])
        _, ranked, _ = self.run_eval(decision([a, b, option("C", claims=[{"text": "p", "dir": "pro", "w": 1}])]))
        self.assertEqual("A", ranked[0])

    def test_validation_messages(self):
        base = decision([option("A"), option("B"), option("C")])
        cases = {
            "at least 3": lambda d: d["options"].pop(),
            "unknown slug": lambda d: d.__setitem__("modifiers", ["nope"]),
            "door must be": lambda d: d["options"][0].__setitem__("door", "maybe"),
            "simplicity must be": lambda d: d["options"][0].__setitem__("simplicity", 9),
            "give 'w'": lambda d: d["options"][0]["claims"][0].pop("w"),
            "3-5 beats": lambda d: d["scenario"]["beats"].pop(),
            "needs [ok|cost|fail": lambda d: d["scenario"]["beats"][0]["outcomes"].pop("B"),
            "'exit_path' is required": lambda d: d["recommendations"][0].pop("exit_path"),
            "next_step": lambda d: d.pop("next_step"),
        }
        for needle, mutate in cases.items():
            data = copy.deepcopy(base)
            mutate(data)
            errors = self.mod.validate(data)
            self.assertTrue(any(needle in e for e in errors), f"{needle!r} not in {errors}")

    def test_effort_accepts_size_with_duration(self):
        data = decision([option("A", effort="M · 4-5 days"), option("B", effort="XL"), option("C")])
        self.assertEqual([], self.mod.validate(data))
        data["options"][0]["effort"] = "4-5 days"
        self.assertTrue(any("effort must start with" in e for e in self.mod.validate(data)))

    def test_fewer_than_three_needs_reason(self):
        data = decision([option("A"), option("B")], fewer_than_three_reason="only two are viable")
        self.assertEqual([], self.mod.validate(data))

    def test_alternative_recommendation_needs_when(self):
        rec = {"option": "B", "why": "w", "give_up": "g", "exit_path": "e", "flip_if": "f"}
        data = decision([option("A"), option("B"), option("C")],
                        recs=[{"option": "A", "why": "w", "give_up": "g", "exit_path": "e", "flip_if": "f"}, rec])
        self.assertTrue(any("'when'" in e for e in self.mod.validate(data)))

    def test_unresearched_timing_requires_research_next_step(self):
        claims = [{"text": "3 s timeout", "dir": "con", "tags": ["unresearched-timing"]}]
        data = decision([option("A"), option("B", claims=claims), option("C")], modifiers=["user-facing-timing"])
        results, _, _ = self.run_eval(data)
        self.assertTrue(any("research" in e for e in self.mod.semantic_errors(data, results)))
        self.assertTrue(results["B"]["cons"][0][1].endswith("?"))
        data["next_step"] = "Spike: measure real disconnect durations on the subway"
        self.assertEqual([], self.mod.semantic_errors(data, results))

    def test_verdict_act_and_wait(self):
        data = decision([option("A", claims=[{"text": "p", "dir": "pro", "w": 5}]),
                         option("B", claims=[{"text": "p", "dir": "pro", "w": 1}]), option("C")])
        results, ranked, _ = self.run_eval(data)
        self.assertTrue(self.mod.verdict(data, results, ranked).startswith("Act"))
        data["options"][0]["door"] = "costly"
        results, ranked, _ = self.run_eval(data)
        self.assertIn("door is costly", self.mod.verdict(data, results, ranked))
        data["options"][0]["door"] = "two-way"
        data["product_visible"] = True
        results, ranked, _ = self.run_eval(data)
        self.assertIn("product-visible", self.mod.verdict(data, results, ranked))

    def test_cli_exit_codes(self):
        ok = subprocess.run([sys.executable, str(SCRIPT), str(EXAMPLE), "--check"],
                            capture_output=True, text=True)
        self.assertEqual(0, ok.returncode, ok.stderr)
        self.assertEqual("", ok.stdout)
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_text(json.dumps({"options": [option("A")]}), encoding="utf-8")
            res = subprocess.run([sys.executable, str(SCRIPT), str(bad)], capture_output=True, text=True)
            self.assertEqual(1, res.returncode)
            self.assertIn("problem(s)", res.stderr)
            broken = Path(tmp) / "broken.json"
            broken.write_text("{not json", encoding="utf-8")
            res = subprocess.run([sys.executable, str(SCRIPT), str(broken)], capture_output=True, text=True)
            self.assertEqual(2, res.returncode)
            out = Path(tmp) / "decision.md"
            res = subprocess.run([sys.executable, str(SCRIPT), str(EXAMPLE), "--out", str(out)],
                                 capture_output=True, text=True)
            self.assertEqual(0, res.returncode, res.stderr)
            self.assertIn("**A. At a glance**", out.read_text(encoding="utf-8"))


class ParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_module()
        cls.skill = (SKILL / "SKILL.md").read_text(encoding="utf-8")

    def test_modifier_slugs_match_skill_table(self):
        slugs = set(re.findall(r"^\| `([a-z-]+)` \|", self.skill, re.M))
        self.assertEqual(set(self.mod.MODIFIERS), slugs)

    def test_modifier_tags_are_known_claim_tags(self):
        for slug, rules in self.mod.MODIFIERS.items():
            for tag, *_ in rules:
                self.assertIn(tag, self.mod.CLAIM_TAGS, slug)

    def test_weights_reference_matches_script(self):
        text = (SKILL / "references" / "weights.md").read_text(encoding="utf-8")
        rows = {tag: int(w) for tag, w in re.findall(r"^\| `([a-z-]+)` \| (\d) \|", text, re.M)}
        self.assertEqual(self.mod.CLAIM_TAGS, rows)

    def test_skill_cites_only_existing_calibration_ids(self):
        cal = (SKILL / "references" / "calibration.md").read_text(encoding="utf-8")
        for ident in set(re.findall(r"\b(CP\d+|P\d+)\b", self.skill)):
            self.assertRegex(cal, r"\| " + ident + r" \|", ident)

    def test_skill_references_existing_files(self):
        for rel in set(re.findall(r"`((?:references|templates|scripts)/[^`\s]+)`", self.skill)):
            self.assertTrue((SKILL / rel).is_file(), rel)


if __name__ == "__main__":
    unittest.main()
