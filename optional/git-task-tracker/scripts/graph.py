#!/usr/bin/env python3
"""Authority resolution and typed outputs for the dependency graph.

Slice of the graph contract: resolve which requirements are
authoritative and assemble the graph outputs. Individual prerequisite
checks, cycles, COMPLETE gating, eligibility decisions and CLI
rendering are later slices.

``build_graph(inventory)`` consumes a ``records.Inventory`` (sorted
tuple of unambiguous ``records.Record`` plus per-entry diagnostics)
and returns a frozen :class:`Graph`:

``by_id``
    Canonical record map, ``record_id`` -> record, in inventory order.
    A duplicate ID is withheld with a diagnostic (defensive; the
    inventory contract already withholds ambiguous records).
``indexes``
    Product ``record_id`` -> ``product_index.ProductIndex`` for every
    product whose PRD parses; invalid PRDs become diagnostics and are
    absent here.
``dependencies``
    Known authoritative ``depends_on`` tuples per feature. Standalone
    features use their declared ``depends_on``; absence means
    undecidable eligibility, not structural corruption, and stays
    absent. Parented features use the PRD row's ``depends_on`` once
    the feature resolves cleanly; a redundant record declaration must
    match the row's dependency set.
``membership``
    Resolved epic number per feature, only from a valid matching PRD
    row whose epic number is listed in that product's epic index;
    unknown epic membership blocks the feature.
``problems``
    Reasons keyed by the affected feature ID. A PRD row whose record
    ID is not a feature record yields a diagnostic only; a row naming
    a real feature that does not belong to the product, whose
    requirements path does not resolve to it, or whose epic is not
    listed blocks that feature (even standalone). Parented features
    additionally need a READY valid product, exactly one matching row
    and a redundant declaration matching the row; each remaining
    block reason is also a record-level diagnostic. A valid non-READY
    parent blocks eligibility without a diagnostic. Defects block only
    the affected features; unrelated standalone and other valid
    products stay usable.
``diagnostics``
    Inventory diagnostics, then one per invalid PRD and one per
    invalid PRD row (path plus line number and condition), then one
    per record-level block reason on a parented feature.
``numbers``
    Unique tracker-number references across record ``tracker_number``
    fields and PRD epic numbers, ``number`` -> ``(source, path)``. A
    number referenced by more than one source is a collision: a
    diagnostic names every colliding source path and the number is
    withheld from the map (ambiguous references are not resolved).

Reads are pure; raises :class:`workspace.TrackerError` only for
invalid arguments.
"""

import dataclasses
from pathlib import PurePosixPath

from product_index import parse_product
from records import Diagnostic
from workspace import TrackerError


@dataclasses.dataclass(frozen=True)
class Graph:
    """Typed outputs of :func:`build_graph`; see module docstring."""

    by_id: dict
    indexes: dict
    dependencies: dict
    membership: dict
    problems: dict
    diagnostics: tuple
    numbers: dict


def build_graph(inventory):
    """Resolve authority and data; see the module docstring."""
    if not (hasattr(inventory, "records")
            and hasattr(inventory, "diagnostics")):
        raise TrackerError("build_graph requires a records.Inventory")
    diagnostics = list(inventory.diagnostics)

    by_id = {}
    for record in inventory.records:
        if record.record_id in by_id:
            diagnostics.append(Diagnostic(
                record.path, f"duplicate record ID {record.record_id}"))
            continue
        by_id[record.record_id] = record

    indexes = {}
    for record in inventory.records:
        if record.kind != "product":
            continue
        try:
            indexes[record.record_id] = parse_product(record)
        except TrackerError as exc:
            diagnostics.append(Diagnostic(record.path, str(exc)))

    def parented_row(record):
        """``(row, reasons)`` for one parented feature. ``row`` is the
        single matching PRD row when the feature resolves cleanly;
        ``reasons`` are non-empty exactly when it is blocked. Row-level
        defects (parent agreement, path, epic) are covered by the row
        pass below; reasons returned here get record-level diagnostics
        in the feature loop."""
        product = by_id.get(record.parent)
        if product is None or product.kind != "product":
            return None, [f"parent {record.parent} is not a product "
                          f"record in the inventory"]
        index = indexes.get(product.record_id)
        if index is None:
            return None, [f"parent product {product.record_id} has no "
                          f"valid feature index"]
        rows = [row for row in index.features
                if row.record_id == record.record_id]
        if not rows:
            return None, [f"no feature index row for {record.record_id} "
                          f"in {product.record_id}"]
        if len(rows) > 1:
            return None, [f"multiple feature index rows for "
                          f"{record.record_id} in {product.record_id}"]
        row = rows[0]
        if record.depends_on is not None and (
                set(record.depends_on) != set(row.depends_on)):
            return None, ["declared depends_on does not match the PRD "
                          "dependency set"]
        return row, []

    dependencies = {}
    membership = {}
    problems = {}

    # Row pass: every PRD feature row must name a real feature record
    # that declares this product as parent, with a requirements path
    # resolving to that record and a listed epic number. Each defect
    # becomes a PRD diagnostic; a real feature named by a defective
    # row is blocked in ``problems`` and skipped by the feature loop.
    for product_id, index in indexes.items():
        product = by_id[product_id]
        for row in index.features:
            feature = by_id.get(row.record_id)
            if feature is None or feature.kind != "feature":
                diagnostics.append(Diagnostic(
                    product.path,
                    f"line {row.line}: record ID {row.record_id} is not "
                    f"a feature record in the inventory"))
                continue
            reasons = []
            if feature.parent != product_id:
                reasons.append(f"PRD row names feature {row.record_id} "
                               f"whose parent is {feature.parent}, not "
                               f"{product_id}")
                diagnostics.append(Diagnostic(
                    product.path,
                    f"line {row.line}: feature {row.record_id} does not "
                    f"belong to product {product_id}"))
            if (PurePosixPath(product.path).parent / row.requirements_path
                    != PurePosixPath(feature.path)):
                reasons.append(f"PRD requirements path "
                               f"{row.requirements_path} does not resolve "
                               f"to {feature.path}")
                diagnostics.append(Diagnostic(
                    product.path,
                    f"line {row.line}: requirements path does not resolve "
                    f"to feature {row.record_id}"))
            if row.epic_number is not None and not any(
                    epic.number == row.epic_number for epic in index.epics):
                reasons.append(f"epic {row.epic_number} is not in the epic "
                               f"index of {product_id}")
                diagnostics.append(Diagnostic(
                    product.path,
                    f"line {row.line}: epic {row.epic_number} is not "
                    f"listed in the epic index"))
            if reasons:
                problems[row.record_id] = (
                    problems.get(row.record_id, ()) + tuple(reasons))

    for record in inventory.records:
        if record.kind != "feature":
            continue
        if record.record_id in problems:
            # A defective PRD row already blocks this feature (even
            # standalone); the row diagnostics are above.
            continue
        if record.parent == "none":
            # Declared depends_on is authoritative; absence stays
            # absent (eligibility undecidable, not a problem).
            if record.depends_on is not None:
                dependencies[record.record_id] = record.depends_on
            continue
        product = by_id.get(record.parent)
        if product is not None and product.kind == "product" \
                and product.requirements_status != "READY":
            # A valid non-READY parent blocks eligibility but is not a
            # structural defect, so it gets no diagnostic.
            problems[record.record_id] = (
                f"parent product {product.record_id} is not READY "
                f"(requirements_status {product.requirements_status})",)
            continue
        row, reasons = parented_row(record)
        if reasons:
            for reason in reasons:
                diagnostics.append(Diagnostic(record.path, reason))
            problems[record.record_id] = tuple(reasons)
            continue
        dependencies[record.record_id] = row.depends_on
        if row.epic_number is not None:
            membership[record.record_id] = row.epic_number

    number_refs = {}
    for record in inventory.records:
        if record.tracker_number is not None:
            number_refs.setdefault(record.tracker_number, []).append(
                ("record", record.path))
    for product_id, index in indexes.items():
        for epic in index.epics:
            number_refs.setdefault(epic.number, []).append(
                ("epic", by_id[product_id].path))
    numbers = {}
    for number in sorted(number_refs):
        refs = number_refs[number]
        if len(refs) > 1:
            named = "; ".join(f"{kind} {path}" for kind, path in refs)
            diagnostics.append(Diagnostic(
                refs[0][1],
                f"ambiguous tracker number {number}: {named}"))
            continue
        numbers[number] = refs[0]

    return Graph(
        by_id=by_id,
        indexes=indexes,
        dependencies=dependencies,
        membership=membership,
        problems={key: tuple(value) for key, value in problems.items()},
        diagnostics=tuple(diagnostics),
        numbers=numbers)
