#!/usr/bin/env python3
"""Markdown board rendering for the optional git-task-tracker skill.

Rendering slice of the board contract: pure Markdown from an assessed
graph. No CLI, no writes, no graph building here.

Contract summary
----------------
``display_id(graph, record)``
    ``#<tracker_number>`` exactly when ``graph.numbers`` attributes that
    number uniquely to this record (``('record', record.path)``); the
    canonical ``record_id`` otherwise (no number, an ambiguous/withheld
    number, or a number sourced from an epic index).

``render_board(assessment)``
    Markdown board of an eligibility ``Assessment``: one section per
    valid product (``graph.indexes``) with its defined epic sections
    (empty epics shown) and ungrouped tasks, then standalone and
    orphan features. Task tables use the exact columns ``ID | Title |
    Requirements | Delivery | Depends on | Record`` with canonical
    statuses, authoritative dependencies (absent declarations render
    as ``undecidable``, explicit empty as ``none``), quoted relative
    file links (epic headings link to ``#epic-index``) and escaped
    cells, so titles with pipes, newlines or raw HTML stay safe.
    ``assessment.diagnostics`` render under a visibly labeled
    ``## Diagnostics`` section. Stable inventory order throughout;
    pure read, raises :class:`workspace.TrackerError` only for
    invalid arguments.
"""

import urllib.parse

# Sibling modules in the same scripts directory.
from workspace import TrackerError

_TABLE_HEADER = "| ID | Title | Requirements | Delivery | Depends on | Record |"
_TABLE_RULE = "| --- | --- | --- | --- | --- | --- |"


def _cell(text):
    """Escape a Markdown table cell or link label: backslash, pipe,
    '<' and newlines made inert; the result stays on one line."""
    return (str(text).replace("\\", "\\\\")
            .replace("|", "\\|").replace("<", "\\<")
            .replace("\r", " ").replace("\n", " "))


def _link(label, path, anchor=""):
    """Markdown link: quoted workspace-relative target, escaped label."""
    target = urllib.parse.quote(path, safe="/")
    if anchor:
        target += "#" + anchor
    return f"[{_cell(label)}]({target})"


def display_id(graph, record):
    """``#N`` only for a tracker number uniquely sourced from this
    record; the canonical ``record_id`` otherwise. Pure read."""
    if not hasattr(graph, "numbers"):
        raise TrackerError("display_id requires a graph.Graph")
    number = record.tracker_number
    if number is not None and (
            graph.numbers.get(number) == ("record", record.path)):
        return f"#{number}"
    return record.record_id


def _task_rows(graph, records):
    """One task table's rows; columns and cell rules per the docstring."""
    rows = [_TABLE_HEADER, _TABLE_RULE]
    for record in records:
        deps = graph.dependencies.get(record.record_id)
        depends = "undecidable" if deps is None else (
            ", ".join(deps) or "none")
        rows.append("| {} | {} | {} | {} | {} | {} |".format(
            _link(display_id(graph, record), record.path),
            _cell(record.title) if record.title else "(no title)",
            _cell(record.requirements_status),
            _cell(record.delivery_normalized),
            _cell(depends),
            _link(record.path, record.path)))
    return rows


def render_board(assessment):
    """Render the Markdown board; see the module docstring. Pure read."""
    graph = getattr(assessment, "graph", None)
    if not all(hasattr(graph, attr) for attr in (
            "by_id", "indexes", "membership", "dependencies", "numbers")):
        raise TrackerError("render_board requires an assessed graph")

    grouped = {}
    standalone = []
    orphan = []
    for record in graph.by_id.values():
        if record.kind != "feature":
            continue
        if record.parent == "none":
            standalone.append(record)
        elif record.parent in graph.indexes:
            grouped.setdefault(record.parent, []).append(record)
        else:
            orphan.append(record)

    lines = ["# Task board", ""]
    for product_id, index in graph.indexes.items():
        product = graph.by_id[product_id]
        lines.append(f"## {_link(product_id, product.path)}")
        lines.append("")
        tasks = grouped.get(product_id, ())
        for epic in index.epics:
            lines.append("### " + _link(f"Epic #{epic.number}: "
                                        f"{epic.title}",
                                        product.path, "epic-index"))
            lines.append("")
            epic_tasks = [t for t in tasks
                          if graph.membership.get(t.record_id)
                          == epic.number]
            if epic_tasks:
                lines.extend(_task_rows(graph, epic_tasks))
            else:
                lines.append("_(no tasks)_")
            lines.append("")
        ungrouped = [t for t in tasks
                     if t.record_id not in graph.membership]
        if ungrouped:
            lines.append("### Ungrouped")
            lines.append("")
            lines.extend(_task_rows(graph, ungrouped))
            lines.append("")

    for heading, records in (("Standalone features", standalone),
                             ("Orphan features", orphan)):
        if records:
            lines.append(f"## {heading}")
            lines.append("")
            lines.extend(_task_rows(graph, records))
            lines.append("")

    diagnostics = getattr(assessment, "diagnostics", ())
    if diagnostics:
        lines.append("## Diagnostics")
        lines.append("")
        for diagnostic in diagnostics:
            lines.append(f"- {_cell(diagnostic.path)}: "
                         f"{_cell(diagnostic.message)}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
