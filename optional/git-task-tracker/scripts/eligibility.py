#!/usr/bin/env python3
"""Eligibility assessment over the resolved dependency graph.

:func:`assess_graph` freezes a ``graph.Graph`` into an ``Assessment``:
``structural_problems`` maps feature IDs to structural issues (missing,
ambiguous/withheld-duplicate, non-feature or self-referencing
prerequisites; cycle or cycle-reach via ``graphlib.TopologicalSorter``
— ``prepare`` may raise ``CycleError``, but acyclic nodes still drain,
so unrelated features are never blocked). ``diagnostics`` mirrors
those issues as new ``Diagnostic`` entries by feature path, appended to
the graph's existing ones; record status and absent declarations are
eligibility outcomes, never structural diagnostics.
:func:`dependency_reasons` does not gate the record's own status:
graph authority, its structural issues, undecidable absence, and
direct prerequisites — blocked, structurally defective, DRAFT, CLOSED,
or prerequisites that are not requirements READY and delivery COMPLETE
block; a prerequisite's own absent optional dependencies do not.
:func:`candidate_reasons` adds requirements READY and delivery READY
FOR DEVELOPMENT (``delivery_normalized`` maps v1 spellings). Pure
reads; :class:`workspace.TrackerError` only for invalid arguments.
"""

import dataclasses
import graphlib

# Sibling modules in the same scripts directory.
from records import Diagnostic
from workspace import TrackerError

# records.py flags withheld duplicate IDs with this message prefix; a
# prerequisite ID it names is absent from ``by_id`` as ambiguous.
_DUPLICATE_ID_PREFIX = "duplicate record ID "


@dataclasses.dataclass(frozen=True)
class Assessment:
    """Typed outputs of :func:`assess_graph`; see module docstring."""

    graph: object
    structural_problems: dict
    diagnostics: tuple


def assess_graph(graph):
    """Assess structural problems and diagnostics; see docstring."""
    if not all(hasattr(graph, attr) for attr in
               ("by_id", "dependencies", "problems", "diagnostics")):
        raise TrackerError("assess_graph requires a graph.Graph")
    withheld = {m.message[len(_DUPLICATE_ID_PREFIX):].split(":", 1)[0]
                for m in graph.diagnostics
                if m.message.startswith(_DUPLICATE_ID_PREFIX)}
    structural = {}
    edges = {}
    for feature in graph.by_id.values():
        if feature.kind != "feature":
            continue
        fid = feature.record_id
        issues = []
        cycle_deps = []
        for dep in graph.dependencies.get(fid, ()):
            if dep == fid:
                issues.append(f"feature {fid} depends on itself")
            elif dep not in graph.by_id:
                if dep in withheld:
                    issues.append(f"prerequisite {dep} is ambiguous: the "
                                  "record ID was withheld as a duplicate")
                else:
                    issues.append(f"prerequisite {dep} is missing from "
                                  "the graph")
            elif graph.by_id[dep].kind != "feature":
                issues.append(f"prerequisite {dep} is not a feature record")
            else:
                cycle_deps.append(dep)
        if issues:
            structural[fid] = tuple(issues)
        # Self-edges are reported above, not as cycles; only resolved
        # feature targets take part in cycle detection.
        edges[fid] = tuple(dict.fromkeys(cycle_deps))

    sorter = graphlib.TopologicalSorter(edges)
    try:
        sorter.prepare()
    except graphlib.CycleError:
        pass  # acyclic nodes are still drainable; see docstring
    drained = set()
    ready = sorter.get_ready()
    while ready:
        drained.update(ready)
        sorter.done(*ready)
        ready = sorter.get_ready()
    for fid in sorted(set(edges) - drained):
        structural[fid] = structural.get(fid, ()) + (
            f"feature {fid} is in a dependency cycle or transitively "
            "depends on one",)

    diagnostics = list(graph.diagnostics)
    for fid in sorted(structural):
        for issue in structural[fid]:
            diagnostics.append(Diagnostic(graph.by_id[fid].path, issue))
    return Assessment(graph=graph,
                      structural_problems=structural,
                      diagnostics=tuple(diagnostics))


def dependency_reasons(assessment, record):
    """Dependency eligibility reasons for ``record``; see docstring."""
    if not (hasattr(assessment, "graph")
            and hasattr(assessment, "structural_problems")):
        raise TrackerError("dependency_reasons requires an Assessment")
    graph = assessment.graph
    if record.record_id not in graph.by_id:
        return (f"record {record.record_id} is not an authoritative "
                f"graph entry",)
    if record.kind != "feature":
        return (f"record {record.record_id} is not a feature record",)
    deps = graph.dependencies.get(record.record_id)
    if deps is None:
        return (f"no authoritative dependency declaration for "
                f"{record.record_id}; eligibility is undecidable",)
    reasons = list(assessment.structural_problems.get(record.record_id, ()))
    for dep in deps:
        if dep == record.record_id:
            continue  # self-reference is already a structural issue
        if dep in graph.problems:
            reasons.append(f"prerequisite {dep} is blocked: "
                           + "; ".join(graph.problems[dep]))
        prereq_issues = assessment.structural_problems.get(dep, ())
        if prereq_issues:
            reasons.append(f"prerequisite {dep} has structural problems: "
                           + "; ".join(prereq_issues))
        target = graph.by_id.get(dep)
        if target is None or target.kind != "feature":
            continue  # covered by the record's own structural issues
        if target.requirements_status == "DRAFT":
            reasons.append(f"prerequisite {dep} requirements are DRAFT "
                           f"(not READY)")
        elif target.delivery_normalized == "CLOSED":
            reasons.append(f"prerequisite {dep} delivery status is CLOSED")
        elif (target.requirements_status != "READY"
                or target.delivery_normalized != "COMPLETE"):
            reasons.append(
                f"prerequisite {dep} requires requirements READY and "
                f"delivery COMPLETE (requirements "
                f"{target.requirements_status}, delivery "
                f"{target.delivery_normalized})")
    return tuple(reasons)


def candidate_reasons(assessment, record):
    """Candidate eligibility: dependency reasons plus feature gates."""
    reasons = list(dependency_reasons(assessment, record))
    if record.requirements_status != "READY":
        reasons.append(f"record requirements_status is "
                       f"{record.requirements_status} (READY required)")
    # delivery_normalized maps v1 spellings (e.g. READY TO BUILD).
    if record.delivery_normalized != "READY FOR DEVELOPMENT":
        reasons.append(f"record delivery status is "
                       f"{record.delivery_normalized} (READY FOR "
                       f"DEVELOPMENT required)")
    return tuple(reasons)
