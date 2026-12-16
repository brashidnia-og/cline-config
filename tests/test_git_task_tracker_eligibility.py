#!/usr/bin/env python3
"""Eligibility gating fixtures for the optional git-task-tracker skill.

Covers the prerequisite-readiness slice of ``eligibility.py``: the
wording requires a prerequisite to be requirements READY *and* delivery
COMPLETE, so the gate must reject when ``requirements_status != READY``
OR ``delivery_normalized != COMPLETE`` (an earlier ``and``-joined
condition wrongly accepted READY-but-in-flight and COMPLETE-but-not-
READY prerequisites). The full requirements x delivery combination
matrix is asserted with exact reason tuples, which also pins the
precise ``CLOSED``/``DRAFT`` messages (no generic reason may leak in
alongside them). Dependency cycles and missing prerequisites block only
the features they touch; unrelated candidates stay unblocked, and
``candidate_reasons`` still applies the record's own READY / READY FOR
DEVELOPMENT gates on top.

Contract under test (optional/git-task-tracker/scripts/eligibility.py
over the real graph.Graph from scripts/graph.py and a real
records.Inventory):
  * ``assess_graph`` freezes a graph into an ``Assessment``;
  * ``dependency_reasons`` accepts a prerequisite exactly when it is
    requirements READY and delivery COMPLETE, and otherwise reports one
    precise reason: DRAFT requirements, CLOSED delivery, or the generic
    "requires requirements READY and delivery COMPLETE" block;
  * ``candidate_reasons`` adds the record's own status gates.

Fixtures are typed ``records.Record``/``records.Inventory`` objects fed
through the real ``graph.build_graph`` — parser acceptance of a given
status combination is a different slice, so combinations the parser
would reject are still exercised here as pure eligibility inputs.
"""

import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "optional" / "git-task-tracker" / "scripts"

# Load the modules under test directly from the optional package. Each
# sibling module is registered in sys.modules under its plain name while
# loading so the 'from workspace import ...' / 'from records import ...'
# chains resolve to these very module objects, then the previous
# sys.modules state is restored (other test files load their own copies).
# Bytecode caching is suppressed for the loads so the source tree stays
# clean.
_prev_dont_write_bytecode = sys.dont_write_bytecode
_MODULE_NAMES = ("workspace", "records", "product_index", "graph",
                 "eligibility")
_saved_modules = {name: sys.modules.get(name) for name in _MODULE_NAMES}
sys.dont_write_bytecode = True
try:
    def _load(name):
        spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
        return mod

    _load("workspace")
    records_mod = _load("records")
    _load("product_index")
    graph_mod = _load("graph")
    eligibility_mod = _load("eligibility")
finally:
    sys.dont_write_bytecode = _prev_dont_write_bytecode
    for name, saved in _saved_modules.items():
        if saved is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = saved

Record = records_mod.Record
Inventory = records_mod.Inventory
build_graph = graph_mod.build_graph
assess_graph = eligibility_mod.assess_graph
dependency_reasons = eligibility_mod.dependency_reasons
candidate_reasons = eligibility_mod.candidate_reasons

# Canonical vocabularies from records.py: three requirements statuses
# and the nine canonical (v2) delivery strings.
REQUIREMENTS_STATUSES = ("DRAFT", "READY", "SUPERSEDED")
DELIVERY_STATUSES = ("BACKLOG", "READY FOR DEVELOPMENT", "IN DEVELOPMENT",
                     "READY FOR REVIEW", "TESTING", "READY FOR RELEASE",
                     "CLOSED", "BLOCKED", "COMPLETE")


def make_feature(record_id, depends_on, requirements_status="READY",
                 delivery_normalized="READY FOR DEVELOPMENT"):
    """Typed standalone feature fixture (parent 'none', explicit
    depends_on declaration so eligibility is decidable)."""
    return Record(
        path=(f"product/work/requirements/20260101T000000Z-"
              f"{record_id.lower()}.md"),
        raw=b"",
        schema_version=2,
        kind="feature",
        record_id=record_id,
        delivery_raw=delivery_normalized,
        delivery_normalized=delivery_normalized,
        requirements_status=requirements_status,
        parent="none",
        depends_on=tuple(depends_on),
        tracker_number=None,
        release_required=None,
        title=None)


def assess(records):
    """Real Graph -> real Assessment over typed record fixtures."""
    graph = build_graph(Inventory(records=tuple(records), diagnostics=()))
    return assess_graph(graph)


def expected_prereq_reason(req, delivery):
    """Contract restatement, independent of the implementation's branch
    order: DRAFT wins, then CLOSED, then READY+COMPLETE accepts, else
    the generic block."""
    if req == "DRAFT":
        return ("prerequisite FEATURE-001 requirements are DRAFT "
                "(not READY)",)
    if delivery == "CLOSED":
        return ("prerequisite FEATURE-001 delivery status is CLOSED",)
    if req == "READY" and delivery == "COMPLETE":
        return ()
    return (f"prerequisite FEATURE-001 requires requirements READY and "
            f"delivery COMPLETE (requirements {req}, delivery {delivery})",)


class PrerequisiteStageMatrix(unittest.TestCase):
    """Every requirements x delivery prerequisite combination."""

    def test_all_requirements_delivery_combinations(self):
        for req in REQUIREMENTS_STATUSES:
            for delivery in DELIVERY_STATUSES:
                with self.subTest(requirements=req, delivery=delivery):
                    prereq = make_feature(
                        "FEATURE-001", (),
                        requirements_status=req,
                        delivery_normalized=delivery)
                    dependent = make_feature("FEATURE-002", ("FEATURE-001",))
                    assessment = assess([prereq, dependent])
                    reasons = dependency_reasons(assessment, dependent)
                    self.assertEqual(
                        reasons,
                        expected_prereq_reason(req, delivery))

    def test_ready_but_not_complete_prerequisites_block(self):
        # Regression for the old and-joined condition: READY with any
        # other delivery stage used to slip through unblocked.
        in_flight = ("BACKLOG", "READY FOR DEVELOPMENT", "IN DEVELOPMENT",
                     "READY FOR REVIEW", "TESTING", "READY FOR RELEASE",
                     "BLOCKED")
        for delivery in in_flight:
            with self.subTest(delivery=delivery):
                prereq = make_feature(
                    "FEATURE-001", (),
                    requirements_status="READY",
                    delivery_normalized=delivery)
                dependent = make_feature("FEATURE-002", ("FEATURE-001",))
                assessment = assess([prereq, dependent])
                reasons = dependency_reasons(assessment, dependent)
                self.assertEqual(len(reasons), 1)
                self.assertIn(
                    "requires requirements READY and delivery COMPLETE",
                    reasons[0])
                self.assertIn(f"delivery {delivery}", reasons[0])

    def test_complete_but_not_ready_prerequisites_block(self):
        # Regression for the old and-joined condition: SUPERSEDED with
        # COMPLETE used to slip through unblocked. DRAFT+COMPLETE stays
        # blocked with the precise DRAFT reason (matrix above).
        prereq = make_feature("FEATURE-001", (),
                              requirements_status="SUPERSEDED",
                              delivery_normalized="COMPLETE")
        dependent = make_feature("FEATURE-002", ("FEATURE-001",))
        assessment = assess([prereq, dependent])
        reasons = dependency_reasons(assessment, dependent)
        self.assertEqual(
            reasons,
            ("prerequisite FEATURE-001 requires requirements READY and "
             "delivery COMPLETE (requirements SUPERSEDED, delivery "
             "COMPLETE)",))

    def test_ready_and_complete_prerequisite_accepted(self):
        prereq = make_feature("FEATURE-001", (),
                              requirements_status="READY",
                              delivery_normalized="COMPLETE")
        dependent = make_feature("FEATURE-002", ("FEATURE-001",))
        assessment = assess([prereq, dependent])
        self.assertEqual(dependency_reasons(assessment, dependent), ())

    def test_closed_prerequisite_keeps_precise_reason(self):
        # The precise CLOSED message must not be diluted by the generic
        # block reason for any non-DRAFT requirements status.
        for req in ("READY", "SUPERSEDED"):
            with self.subTest(requirements=req):
                prereq = make_feature(
                    "FEATURE-001", (),
                    requirements_status=req,
                    delivery_normalized="CLOSED")
                dependent = make_feature("FEATURE-002", ("FEATURE-001",))
                assessment = assess([prereq, dependent])
                self.assertEqual(
                    dependency_reasons(assessment, dependent),
                    ("prerequisite FEATURE-001 delivery status is CLOSED",))


class CycleAndMissingIsolation(unittest.TestCase):
    """Cycle/missing problems block only the features they touch."""

    def test_dependency_cycle_blocks_only_cycle_members(self):
        cycle_a = make_feature("FEATURE-001", ("FEATURE-002",))
        cycle_b = make_feature("FEATURE-002", ("FEATURE-001",))
        unrelated = make_feature("FEATURE-003", ())
        assessment = assess([cycle_a, cycle_b, unrelated])
        cycle_reason = ("feature FEATURE-001 is in a dependency cycle or "
                        "transitively depends on one")
        self.assertIn(cycle_reason, dependency_reasons(assessment, cycle_a))
        self.assertIn(
            "feature FEATURE-002 is in a dependency cycle or "
            "transitively depends on one",
            dependency_reasons(assessment, cycle_b))
        self.assertEqual(dependency_reasons(assessment, unrelated), ())
        # The unrelated candidate is also gate-clean on its own status.
        self.assertEqual(candidate_reasons(assessment, unrelated), ())

    def test_missing_prerequisite_blocks_only_the_dependent(self):
        dependent = make_feature("FEATURE-001", ("FEATURE-404",))
        unrelated = make_feature("FEATURE-002", ())
        assessment = assess([dependent, unrelated])
        reasons = dependency_reasons(assessment, dependent)
        self.assertIn(
            "prerequisite FEATURE-404 is missing from the graph", reasons)
        self.assertEqual(dependency_reasons(assessment, unrelated), ())


class CandidateOwnGate(unittest.TestCase):
    """candidate_reasons = dependency reasons + own status gates."""

    def test_candidate_reports_own_status_gates(self):
        feature = make_feature("FEATURE-001", (),
                               requirements_status="DRAFT",
                               delivery_normalized="BLOCKED")
        assessment = assess([feature])
        self.assertEqual(candidate_reasons(assessment, feature), (
            "record requirements_status is DRAFT (READY required)",
            "record delivery status is BLOCKED (READY FOR DEVELOPMENT "
            "required)",))


if __name__ == "__main__":
    unittest.main()
