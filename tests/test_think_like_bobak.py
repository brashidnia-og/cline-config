#!/usr/bin/env python3
"""Tests for think-like-bobak's deterministic decision renderer.

The script is imported from the full profile; the lite copy is kept
byte-identical by the shared-skill parity test.
"""

import copy
import importlib.util
import itertools
import json
import os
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


def rec(oid, **extra):
    r = {"option": oid, "why": "w", "give_up": "g", "exit_path": "e", "flip_if": "f"}
    r.update(extra)
    return r


def decision(options, recs=None, **extra):
    ids = [o["id"] for o in options]
    data = {
        "map": "a ─▶ b",
        "product_visible": False,
        "options": options,
        "scenario": {"title": "A player does a thing", "beats": [
            {"beat": f"b{n}", "outcomes": {i: ["ok", "fine"] for i in ids}} for n in range(3)]},
        "recommendations": recs if recs is not None else [rec(ids[0])],
        "next_step": "do the smallest thing",
        "next_step_kind": "implement",
    }
    data.update(extra)
    return data


def pro(w, text="p"):
    return {"text": text, "dir": "pro", "w": w}


class DecideTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_module()

    def full(self, data):
        """Validate, evaluate and return (results, ranked, log, semantic errors)."""
        self.assertEqual([], self.mod.validate(data))
        results, ranked, log = self.mod.evaluate(data)
        return results, ranked, log, self.mod.semantic_errors(data, results, ranked)

    def run_eval(self, data):
        results, ranked, log, errors = self.full(data)
        self.assertEqual([], errors)
        return results, ranked, log

    def test_example_validates_and_renders(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        results, ranked, log = self.run_eval(data)
        text = self.mod.render(data, results, ranked, log)
        for block in ("```text", "**A. At a glance**", "**B. Pros / cons**", "**C. Scenario walkthrough:**",
                      "**Recommendations**", "**Next step (implement):**", "Modifiers: peripheral-feature [B, C]"):
            self.assertIn(block, text)
        self.assertEqual("B", ranked[0])
        self.assertTrue(text.rstrip().endswith("**Act: proceed with R1 within the authorized scope, and report**"))

    def test_example_modifier_is_scoped_to_interface_options(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        results, _, _ = self.run_eval(data)
        a_dep = [w for w, t in results["A"]["cons"] if "leaks" in t]
        self.assertEqual([3], a_dep, "direct SDK calls are not 'behind an interface'")

    def test_example_has_rollback_beat(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        self.assertTrue(any("roll back" in b["beat"].lower() for b in data["scenario"]["beats"]))

    def test_score_is_pros_minus_cons_with_tag_defaults(self):
        claims = [{"text": "swap", "dir": "pro", "tags": ["swappable"]},
                  {"text": "code", "dir": "con", "tags": ["more-code"]}]
        weak = [option("B", claims=[pro(1)]), option("C", claims=[pro(1)])]
        results, _, _ = self.run_eval(decision([option("A", claims=claims)] + weak))
        self.assertEqual((4, 2, 2), (results["A"]["plus"], results["A"]["minus"], results["A"]["score"]))

    def test_explicit_weight_overrides_tag_default(self):
        claims = [{"text": "swap", "dir": "pro", "tags": ["swappable"], "w": 2}]
        weak = [option("B", claims=[pro(1)]), option("C", claims=[pro(1)])]
        results, _, _ = self.run_eval(decision([option("A", claims=claims)] + weak))
        self.assertEqual(2, results["A"]["score"])

    def test_multi_tag_claim_takes_highest_default_regardless_of_order(self):
        for tags in (["more-code", "lock-in"], ["lock-in", "more-code"]):
            claim = {"text": "x", "dir": "con", "tags": tags}
            self.assertEqual(4, self.mod.base_weight(claim), tags)

    # --- modifiers -------------------------------------------------------

    EXPECTED_MODIFIER_EFFECTS = {
        # slug: (tag, dir, default weight, effective weight)
        "long-lived-data": ("lock-in", "con", 4, 5),
        "small-data": ("heavy-dependency", "con", 3, 4),
        "core-capability": ("closed-vendor", "con", 4, 5),
        "peripheral-feature": ("external-dependency", "con", 3, 2),
        "big-cloud-provider": ("vendor-risk", "con", 3, 2),
        "business-critical-deadline": ("schedule-margin", "con", 2, 4),
        "time-available": ("deferral", "con", 1, 2),
        "infrequent-workload": ("always-on-cost", "con", 2, 3),
        "bug-class": ("known-instances-only", "con", 3, 4),
        "user-facing-timing": ("unresearched-timing", "con", 2, 2),
    }

    def effective(self, slug, tag, direction):
        log = []
        claim = {"text": "c", "dir": direction, "tags": [tag]}
        return self.mod.apply_modifiers(claim, "A", [(slug, None)], log)

    def test_every_modifier_has_its_documented_effect(self):
        self.assertEqual(set(self.mod.MODIFIERS), set(self.EXPECTED_MODIFIER_EFFECTS))
        for slug, (tag, direction, default, effective) in self.EXPECTED_MODIFIER_EFFECTS.items():
            self.assertEqual(default, self.mod.CLAIM_TAGS[tag], slug)
            w, inferred = self.effective(slug, tag, direction)
            self.assertEqual(effective, w, slug)
            self.assertEqual(slug == "user-facing-timing", inferred, slug)

    def test_con_only_modifiers_leave_pros_alone(self):
        for slug, rules in self.mod.MODIFIERS.items():
            for tag, side, *_ in rules:
                if side == "con":
                    w, _ = self.effective(slug, tag, "pro")
                    self.assertEqual(self.mod.CLAIM_TAGS[tag], w, slug)

    def test_deadline_modifier_raises_schedule_margin_pros_too(self):
        w, _ = self.effective("business-critical-deadline", "schedule-margin", "pro")
        self.assertEqual(4, w)

    def test_modifier_adds_and_clamps(self):
        claims = [{"text": "sqlite", "dir": "con", "tags": ["heavy-dependency"]},
                  {"text": "format", "dir": "con", "w": 5, "tags": ["lock-in"], "mitigated": True,
                   "mitigation": "versioned format"}]
        data = decision([option("A", claims=claims), option("B"), option("C")], recs=[rec("B")],
                        modifiers=["small-data", "long-lived-data"])
        results, _, log = self.run_eval(data)
        self.assertEqual(4 + 5, results["A"]["minus"])  # 3+1, and 5+1 clamped to 5
        self.assertIn("small-data (sqlite ▼3→▼4)", log)

    def test_modifier_never_lowers_a_critical_claim(self):
        claims = [{"text": "service deletes saves", "dir": "con", "tags": ["external-dependency", "data-loss"]}]
        data = decision([option("A", claims=claims), option("B"), option("C")], recs=[rec("B")],
                        modifiers=["peripheral-feature"])
        results, _, log = self.run_eval(data)
        self.assertEqual([5], [w for w, _ in results["A"]["cons"]])
        self.assertTrue(results["A"]["gated"])
        explicit = {"text": "explicit critical", "dir": "con", "w": 5, "tags": ["external-dependency"]}
        log = []
        w, _ = self.mod.apply_modifiers(explicit, "A", [("peripheral-feature", None)], log)
        self.assertEqual(5, w)
        self.assertTrue(any("kept ▼5" in e for e in log), log)

    def test_modifier_order_never_changes_weight_or_gate(self):
        cases = (
            (["lock-in", "schedule-margin"], ["long-lived-data", "business-critical-deadline"]),
            (["lock-in", "external-dependency"], ["long-lived-data", "peripheral-feature"]),
        )
        for tags, mods in cases:
            seen = set()
            for order in itertools.permutations(mods):
                claim = {"text": "c", "dir": "con", "tags": tags}
                w, _ = self.mod.apply_modifiers(claim, "A", [(m, None) for m in order], [])
                seen.add(w)
            self.assertEqual({5}, seen, (tags, mods))

    def test_each_tag_is_adjusted_by_at_most_one_modifier(self):
        targets = [rule[0] for rules in self.mod.MODIFIERS.values() for rule in rules]
        self.assertEqual(len(targets), len(set(targets)), "one tag per modifier keeps order irrelevant")

    def test_scoped_modifier_only_touches_listed_options(self):
        dep = {"text": "dep", "dir": "con", "tags": ["external-dependency"]}
        data = decision([option("A", claims=[dict(dep)]), option("B", claims=[dict(dep)]), option("C")],
                        modifiers=[{"slug": "peripheral-feature", "options": ["B"]}], recs=[rec("C")])
        results, _, _ = self.run_eval(data)
        self.assertEqual([3], [w for w, _ in results["A"]["cons"]])
        self.assertEqual([2], [w for w, _ in results["B"]["cons"]])

    def test_noop_modifier_still_reported(self):
        data = decision([option("A"), option("B"), option("C")], modifiers=["small-data"])
        results, ranked, log = self.run_eval(data)
        self.assertIn("Modifiers: small-data: no matching claims", self.mod.render(data, results, ranked, log))

    def test_duplicate_or_badly_scoped_modifiers_rejected(self):
        base = decision([option("A"), option("B"), option("C")])
        for mods, needle in ((["small-data", "small-data"], "more than once"),
                             ([{"slug": "small-data", "options": ["Z"]}], "options must be"),
                             ([{"slug": "nope"}], "unknown slug")):
            data = dict(base, modifiers=mods)
            self.assertTrue(any(needle in e for e in self.mod.validate(data)), mods)

    # --- gate ------------------------------------------------------------

    def test_core_capability_gates_closed_vendor(self):
        claims = [{"text": "mesh sdk", "dir": "con", "tags": ["closed-vendor"]}, pro(5, "fast")]
        data = decision([option("A", claims=claims), option("B"), option("C")], recs=[rec("B")],
                        modifiers=["core-capability"])
        results, ranked, _ = self.run_eval(data)
        self.assertTrue(results["A"]["gated"])
        self.assertEqual("A", ranked[-1])

    def test_recommending_gated_option_is_rejected(self):
        claims = [{"text": "deletes saves", "dir": "con", "tags": ["data-loss"]}]
        data = decision([option("A", claims=claims), option("B"), option("C")])
        _, _, _, errors = self.full(data)
        self.assertTrue(any("gated" in e for e in errors))

    def test_mitigation_needs_literal_true_and_text(self):
        con = {"text": "deletes saves", "dir": "con", "tags": ["data-loss"]}
        for flags, needle in (({"mitigated": "false"}, "must be true or false"),
                              ({"mitigated": True}, "'mitigation' must describe it")):
            data = decision([option("A", claims=[dict(con, **flags)]), option("B"), option("C")])
            self.assertTrue(any(needle in e for e in self.mod.validate(data)), flags)
        data = decision([option("A", claims=[dict(con, mitigated=True, mitigation="dual-read")]),
                         option("B"), option("C")], recs=[rec("B")])
        results, _, _ = self.run_eval(data)
        self.assertFalse(results["A"]["gated"])

    def test_is_mitigated_requires_literal_true_and_text(self):
        for claim, expected in (({"mitigated": True, "mitigation": "dual-read"}, True),
                                ({"mitigated": True}, False),
                                ({"mitigated": True, "mitigation": "  "}, False),
                                ({"mitigated": "yes", "mitigation": "dual-read"}, False),
                                ({"mitigated": 1, "mitigation": "dual-read"}, False)):
            self.assertEqual(expected, self.mod.is_mitigated(claim), claim)

    def test_gate_error_names_the_blocking_con(self):
        claims = [{"text": "scores tied to host", "dir": "con", "tags": ["lock-in"]},
                  {"text": "no backup", "dir": "con", "tags": ["data-loss"], "mitigated": True, "mitigation": "export"}]
        data = decision([option("A", claims=claims), option("B"), option("C")], recs=[rec("B"), rec("A", when="x")],
                        modifiers=["long-lived-data"])
        _, _, _, errors = self.full(data)
        self.assertTrue(any("'scores tied to host' (raised to ▼5 by a modifier)" in e for e in errors), errors)
        self.assertFalse(any("no backup" in e for e in errors))

    def test_outcome_synonyms_are_normalized_and_bad_values_echoed(self):
        data = decision([option("A"), option("B"), option("C")])
        data["scenario"]["beats"][0]["outcomes"]["A"] = ["warn", "slow"]
        self.assertEqual([], self.mod.validate(self.mod.normalize(data)))
        self.assertEqual("cost", data["scenario"]["beats"][0]["outcomes"]["A"][0])
        data["scenario"]["beats"][0]["outcomes"]["A"] = ["meh", "slow"]
        errors = self.mod.validate(self.mod.normalize(data))
        self.assertTrue(any('got ["meh", "slow"]' in e for e in errors), errors)

    def test_all_gated_allows_no_recommendation_and_waits(self):
        con = {"text": "loses data", "dir": "con", "tags": ["data-loss"]}
        opts = [option(i, claims=[dict(con)]) for i in "ABC"]
        data = decision(opts, recs=[])
        results, ranked, log = self.run_eval(data)
        text = self.mod.render(data, results, ranked, log)
        self.assertIn("No viable option", text)
        self.assertIn("Wait for Bobak: no option survives the W5 gate", text)

    def test_empty_recommendations_rejected_when_an_option_is_viable(self):
        _, _, _, errors = self.full(decision([option("A"), option("B"), option("C")], recs=[]))
        self.assertTrue(any("at least 1 is required" in e for e in errors))

    # --- ranking ---------------------------------------------------------

    def ranked_for(self, opts):
        results, ranked, _ = self.mod.evaluate(decision(opts))
        return ranked

    def test_ranking_is_independent_of_input_order(self):
        opts = [option("A", door="costly", claims=[pro(5)]), option("B", door="costly", claims=[pro(5)]),
                option("C", door="two-way", claims=[pro(5)]), option("D", simplicity=5, claims=[pro(1)])]
        orders = {tuple(self.ranked_for(list(p))) for p in itertools.permutations(opts)}
        self.assertEqual({("C", "A", "B", "D")}, orders)

    def test_close_call_prefers_better_door(self):
        a = option("A", door="costly", claims=[pro(5)])
        b = option("B", door="two-way", claims=[pro(4)])
        self.assertEqual(["B", "A"], self.ranked_for([a, b, option("C", claims=[pro(1)])])[:2])

    def test_close_call_same_door_prefers_simpler(self):
        a = option("A", simplicity=2, claims=[pro(5)])
        b = option("B", simplicity=4, claims=[pro(4)])
        self.assertEqual(["B", "A"], self.ranked_for([a, b, option("C", claims=[pro(1)])])[:2])

    def test_clear_winner_is_not_reordered(self):
        a = option("A", door="costly", claims=[pro(5), pro(4, "q")])
        b = option("B", door="two-way", claims=[pro(4)])
        self.assertEqual("A", self.ranked_for([a, b, option("C", claims=[pro(1)])])[0])

    def test_cohort_boundary_is_two_points(self):
        a = option("A", door="costly", claims=[pro(5)])
        for score, expect in ((3, "B"), (2, "A")):
            b = option("B", door="two-way", claims=[pro(score)])
            self.assertEqual(expect, self.ranked_for([a, b, option("C", claims=[pro(1)])])[0], score)

    # --- recommendations and verdict ---------------------------------------

    def verdict_of(self, data):
        results, ranked, _, errors = self.full(data)
        self.assertEqual([], errors)
        return self.mod.verdict(data, results, ranked)

    def test_verdict_act(self):
        data = decision([option("A", claims=[pro(5)]), option("B", claims=[pro(1)]), option("C")])
        self.assertTrue(self.verdict_of(data).startswith("Act: proceed with R1"))

    def test_verdict_wait_reasons(self):
        winner = [pro(5)]
        cases = {
            "R1 door is costly": dict(opts=[option("A", door="costly", claims=winner)]),
            "product-visible": dict(product_visible=True),
            "product impact not classified": dict(drop="product_visible"),
            "next step is a question": dict(next_step_kind="ask"),
        }
        for needle, spec in cases.items():
            opts = spec.get("opts", [option("A", claims=winner)]) + [option("B", claims=[pro(1)]),
                                                                     option("C", claims=[pro(1)])]
            data = decision(opts, **{k: v for k, v in spec.items() if k not in ("opts", "drop")})
            if "drop" in spec:
                data.pop(spec["drop"])
            self.assertIn(needle, self.verdict_of(data), needle)

    def test_verdict_waits_on_mixed_door_cohort_including_third_option(self):
        opts = [option("A", claims=[pro(5)]), option("B", claims=[pro(5)]),
                option("C", door="costly", claims=[pro(5)])]
        for perm in itertools.permutations(opts):
            self.assertIn("close call with different doors", self.verdict_of(decision(list(perm), recs=[rec("A")])))

    def test_same_door_cohort_does_not_wait(self):
        opts = [option("A", simplicity=4, claims=[pro(5)]), option("B", claims=[pro(5)]), option("C", claims=[pro(1)])]
        self.assertTrue(self.verdict_of(decision(opts)).startswith("Act"))

    def test_override_requires_reason_and_waits(self):
        opts = [option("A", claims=[pro(5)]), option("B", claims=[pro(1)]), option("C")]
        _, _, _, errors = self.full(decision(opts, recs=[rec("B")]))
        self.assertTrue(any("override_reason" in e for e in errors))
        data = decision(opts, recs=[rec("B", override_reason="A needs a license we lack")])
        self.assertIn("R1 overrides the score ranking", self.verdict_of(data))

    def test_unverified_premise_on_r1_needs_spike(self):
        claims = [{"text": "BLE fast enough", "dir": "pro", "w": 5, "inferred": True}]
        opts = [option("A", claims=claims), option("B", claims=[pro(1)]), option("C")]
        self.assertIn("unverified W4+ claim", self.verdict_of(decision(opts)))
        spike = self.verdict_of(decision(opts, next_step="Spike: measure BLE latency on 2 phones",
                                         next_step_kind="spike", next_step_timebox="2 hours"))
        self.assertTrue(spike.startswith("Act on the next step only if it is a spike within the authorized scope"))
        self.assertIn("time-boxed to 2 hours", spike)
        self.assertIn("ships no product change", spike)

    def test_experiment_needs_timebox(self):
        for box in (None, "", "until done", "soon", "hours", "a while"):
            data = decision([option("A"), option("B"), option("C")], next_step_kind="research")
            if box is not None:
                data["next_step_timebox"] = box
            self.assertTrue(any("next_step_timebox" in e for e in self.mod.validate(data)), box)
        for box in ("2 hours", "30 min", "1 day", "1.5h", "2 days max"):
            data = decision([option("A"), option("B"), option("C")], next_step_kind="spike", next_step_timebox=box)
            self.assertFalse(any("next_step_timebox" in e for e in self.mod.validate(data)), box)

    def test_explicit_weight_cannot_hide_critical_con(self):
        loss = {"text": "Loses offline saves on upgrade", "dir": "con", "tags": ["data-loss"], "w": 4}
        opts = [option("A", claims=[pro(5), loss]), option("B", claims=[pro(1)]), option("C", claims=[pro(1)])]
        results, _, log = self.run_eval(decision(opts, recs=[rec("B")]))
        self.assertTrue(results["A"]["gates"])
        self.assertIn(5, [w for w, _ in results["A"]["cons"]])
        self.assertTrue(any("kept ▼5" in e for e in log), log)
        # a pro with a critical tag may still carry a lower explicit weight
        self.assertEqual(3, self.mod.base_weight({"text": "p", "dir": "pro", "tags": ["security"], "w": 3}))

    def test_option_ids_must_be_short_single_line(self):
        for bad in ("A\n```", "A B", "-A", "A|B", "X" * 17, "A\r"):
            opts = [option(bad), option("B"), option("C")]
            self.assertTrue(any("short id" in e for e in self.mod.validate(decision(opts, recs=[rec(bad)]))), bad)

    def test_cli_handles_bad_encodings(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_bytes(b'{"options": "\xff\xfe"}')
            p = subprocess.run([sys.executable, str(SCRIPT), str(bad)], capture_output=True, text=True)
            self.assertEqual(2, p.returncode)
            self.assertNotIn("Traceback", p.stderr)
        env = dict(os.environ, PYTHONIOENCODING="ascii")
        p = subprocess.run([sys.executable, str(SCRIPT), str(EXAMPLE)], capture_output=True, env=env)
        self.assertEqual(0, p.returncode, p.stderr)
        self.assertIn("▲".encode("utf-8"), p.stdout)

    def test_unresearched_timing_requires_spike_or_research_kind(self):
        claims = [{"text": "3 s timeout", "dir": "con", "tags": ["unresearched-timing"]}, pro(5)]
        data = decision([option("A", claims=[pro(1)]), option("B", claims=claims), option("C", claims=[pro(1)])],
                        modifiers=["user-facing-timing"], recs=[rec("B")],
                        next_step="Implement guessed timeout; do not measure it")
        _, _, _, errors = self.full(data)
        self.assertTrue(any("spike or research" in e for e in errors))
        data["next_step_kind"] = "research"
        data["next_step_timebox"] = "1 day"
        results, _, _ = self.run_eval(data)
        self.assertTrue(results["B"]["cons"][0][1].endswith("?"))

    def test_timing_rule_applies_only_to_r1_and_allows_ask(self):
        timing = [{"text": "3 s timeout", "dir": "con", "tags": ["unresearched-timing"]}, pro(5)]
        opts = [option("A", claims=[pro(5)]), option("B", claims=timing), option("C", claims=[pro(1)])]
        # timing claim only on B, but R1 is A: no spike required
        self.run_eval(decision(opts, recs=[rec("A")], modifiers=["user-facing-timing"]))
        # scope excludes the option with the claim: no spike required
        data = decision(opts, recs=[rec("B", override_reason="r")],
                        modifiers=[{"slug": "user-facing-timing", "options": ["A"]}])
        self.run_eval(data)
        # R1 carries it: implement rejected, ask allowed (and waits)
        data = decision(opts, recs=[rec("B", override_reason="r")], modifiers=["user-facing-timing"])
        _, _, _, errors = self.full(data)
        self.assertTrue(any("R1 (B) relies on unresearched" in e for e in errors), errors)
        data["next_step_kind"] = "ask"
        self.assertIn("question for Bobak", self.verdict_of(data))

    def test_null_modifier_scope_rejected(self):
        data = decision([option("A"), option("B"), option("C")],
                        modifiers=[{"slug": "small-data", "options": None}])
        self.assertTrue(any("options must be" in e for e in self.mod.validate(data)))

    def test_alternative_recommendation_needs_when(self):
        data = decision([option("A"), option("B"), option("C")], recs=[rec("A"), rec("B")])
        self.assertTrue(any("'when'" in e for e in self.mod.validate(data)))

    def test_duplicate_recommendation_rejected(self):
        data = decision([option("A"), option("B"), option("C")], recs=[rec("A"), rec("A", when="x")])
        self.assertTrue(any("recommended once" in e for e in self.mod.validate(data)))

    # --- validation and rendering safety ------------------------------------

    def test_validation_messages(self):
        base = decision([option("A"), option("B"), option("C")])
        cases = {
            "at least 3": lambda d: d["options"].pop(),
            "door must be": lambda d: d["options"][0].__setitem__("door", "maybe"),
            "simplicity must be": lambda d: d["options"][0].__setitem__("simplicity", 4.0),
            "give 'w'": lambda d: d["options"][0]["claims"][0].pop("w"),
            "w must be": lambda d: d["options"][0]["claims"][0].__setitem__("w", True),
            "3-5 beats": lambda d: d["scenario"]["beats"].pop(),
            "'beat' label": lambda d: d["scenario"]["beats"][0].pop("beat"),
            "needs [\"ok\"|\"cost\"|\"fail\"": lambda d: d["scenario"]["beats"][0]["outcomes"].pop("B"),
            "'exit_path' is required": lambda d: d["recommendations"][0].pop("exit_path"),
            "next_step:": lambda d: d.pop("next_step"),
            "next_step_kind": lambda d: d.__setitem__("next_step_kind", "maybe"),
            "map:": lambda d: d.pop("map"),
            "product_visible": lambda d: d.__setitem__("product_visible", "no"),
            "every option must be an object": lambda d: d["options"].__setitem__(1, None),
        }
        for needle, mutate in cases.items():
            data = copy.deepcopy(base)
            mutate(data)
            errors = self.mod.validate(data)
            self.assertTrue(any(needle in e for e in errors), f"{needle!r} not in {errors}")

    def test_wrong_types_never_crash_and_check_agrees_with_render(self):
        """Replace every field of the example with wrong-typed values: the CLI must
        exit 0 or 1 (never a traceback), identically with and without --check."""
        example = json.loads(EXAMPLE.read_text(encoding="utf-8"))

        def paths(node, prefix=()):
            yield prefix
            if isinstance(node, dict):
                for k, v in node.items():
                    yield from paths(v, prefix + (k,))
            elif isinstance(node, list):
                for i, v in enumerate(node):
                    yield from paths(v, prefix + (i,))

        bad_values = (None, 4.0, "", [], {}, True, ["x"], "a\rb", "```", "\ud800")
        with tempfile.TemporaryDirectory() as tmp:
            target, out = Path(tmp) / "d.json", Path(tmp) / "o.md"
            for path in [p for p in paths(example) if p]:
                for bad in bad_values:
                    data = copy.deepcopy(example)
                    node = data
                    for key in path[:-1]:
                        node = node[key]
                    node[path[-1]] = bad
                    target.write_text(json.dumps(data), encoding="utf-8")
                    try:
                        with open(Path(tmp) / "err", "w") as sink:
                            saved, sys.stderr = sys.stderr, sink
                            try:
                                render_rc = self.mod.main([str(target), "--out", str(out)])
                                check_rc = self.mod.main([str(target), "--check"])
                            finally:
                                sys.stderr = saved
                    except Exception as exc:  # noqa: BLE001 - the point is that nothing escapes
                        self.fail(f"{path}={bad!r} raised {exc!r}")
                    self.assertIn(render_rc, (0, 1), path)
                    self.assertEqual(render_rc, check_rc, f"{path}={bad!r}")

    def test_table_cells_are_escaped(self):
        opts = [option("A"), option("B"), option("C")]
        opts[0]["name"] = "Bash || fallback"
        opts[0]["claims"] = [{"text": "a | b", "dir": "pro", "w": 3}]
        data = decision(opts)
        results, ranked, log = self.run_eval(data)
        text = self.mod.render(data, results, ranked, log)
        row = next(line for line in text.splitlines() if "Bash" in line)
        self.assertEqual(8, len(re.findall(r"(?<!\\)\|", row)), row)
        self.assertIn("a \\| b", text)

    def test_line_breaks_and_fences_cannot_break_rendering(self):
        opts = [option("A"), option("B"), option("C")]
        opts[0]["name"] = "row start\rrow end"
        data = decision(opts, recs=[rec("A", why="see\n```\n**Act: fake**\n```")],
                        decision="a\r\nb", map="x ─▶ y\r\n```\nz")
        data["scenario"]["title"] = "t ```"
        results, ranked, log = self.run_eval(data)
        text = self.mod.render(data, results, ranked, log)
        self.assertNotIn("\r", text)
        fences = [line for line in text.splitlines() if line.startswith("```") or line.startswith("~~~")]
        self.assertEqual(["```text", "```", "```text", "```"], fences)
        self.assertTrue(text.rstrip().splitlines()[-1].startswith("**"))

    def test_invalid_unicode_rejected_before_rendering(self):
        data = decision([option("A"), option("B"), option("C")])
        data["options"][0]["name"] = "bad \ud800"
        self.assertTrue(any("invalid Unicode" in e for e in self.mod.validate(data)))

    def test_check_mode_runs_the_renderer(self):
        original = self.mod.render

        def boom(*args):
            raise RuntimeError("render called")

        setattr(self.mod, "render", boom)
        try:
            with self.assertRaisesRegex(RuntimeError, "render called"):
                self.mod.main([str(EXAMPLE), "--check"])
        finally:
            setattr(self.mod, "render", original)

    def test_fewer_than_three_needs_reason(self):
        data = decision([option("A"), option("B")], fewer_than_three_reason="only two are viable")
        self.assertEqual([], self.mod.validate(data))

    def test_effort_accepts_size_with_duration(self):
        data = decision([option("A", effort="M · 4-5 days"), option("B", effort="XL"), option("C")])
        self.assertEqual([], self.mod.validate(data))
        data["options"][0]["effort"] = "4-5 days"
        self.assertTrue(any("effort must start with" in e for e in self.mod.validate(data)))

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


class GraderTests(unittest.TestCase):
    """The eval grader must reject the adversarial outputs from the PR #5 follow-up review."""

    @classmethod
    def setUpClass(cls):
        path = ROOT / "product" / "work" / "build-runs" / "FEATURE-THINK-LIKE-BOBAK" / "eval" / "grader.py"
        spec = importlib.util.spec_from_file_location("grader", path)
        assert spec is not None and spec.loader is not None
        cls.grader = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.grader)
        cls.md = subprocess.run([sys.executable, str(SCRIPT), str(EXAMPLE)],
                                capture_output=True, text=True, check=True).stdout
        cls.mods = {"peripheral-feature"}

    def passes(self, md):
        return all(self.grader.grade_markdown(md, self.mods).values())

    def test_real_output_passes(self):
        self.assertTrue(self.passes(self.md), self.grader.grade_markdown(self.md, self.mods))

    def test_adversarial_outputs_fail(self):
        md = self.md
        cases = {
            "no map": md[md.index("**A. At a glance**"):],
            "verdict in map, no final verdict": md.replace("```text\nmatch.gd", "```text\n**Act: bogus**\nmatch.gd")
                                                  .rsplit("**Act:", 1)[0],
            "extra unscored row": md.replace("Modifiers:", "| D-extra | Extra | ↔ | ●●●○○ | Low | S | +99 |\n\n"
                                                           "Modifiers:", 1),
            "one outcome per beat": re.sub(r"^(\| (?:Happy path|Firebase drops[^|]*|Switch to Amplitude[^|]*|"
                                           r"Achievements[^|]*|Roll back[^|]*) \| [^|]*\|).+$", r"\1", md, flags=re.M),
            "missing R2 Flip if": md.replace("  Flip if:     only analytics ever listens\n", ""),
            "critical con not gated": md.replace("▼4 25 sites to edit on a provider switch",
                                                 "▼5 25 sites to edit on a provider switch")
                                        .replace("| S | -4 |", "| S | -5 |"),
            "every option wrongly gated": re.sub(r"^(\| [ABC] \|[^\n]*\| [SM][^|]*\|) [+-]\d+ \|$", r"\1 ⛔ |",
                                                 md, flags=re.M),
            "empty output": "",
        }
        for label, bad in cases.items():
            self.assertNotEqual(md, bad, label)
            self.assertFalse(self.passes(bad), label)


class ParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_module()
        cls.skill = (SKILL / "SKILL.md").read_text(encoding="utf-8")

    def test_modifier_slugs_match_skill_table(self):
        slugs = set(re.findall(r"^\| `([a-z-]+)` \|", self.skill, re.M))
        self.assertEqual(set(self.mod.MODIFIERS), slugs)

    def test_skill_table_names_the_tag_each_modifier_changes(self):
        rows = dict(re.findall(r"^\| `([a-z-]+)` \|[^|]*\| `([a-z-]+)`", self.skill, re.M))
        for slug, rules in self.mod.MODIFIERS.items():
            self.assertEqual(rules[0][0], rows.get(slug), slug)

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

    def test_skill_documents_every_next_step_kind(self):
        for kind in self.mod.NEXT_STEP_KINDS:
            self.assertIn(f"`{kind}`", self.skill, kind)


if __name__ == "__main__":
    unittest.main()
