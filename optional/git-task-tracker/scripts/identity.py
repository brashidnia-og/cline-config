#!/usr/bin/env python3
"""Tracker-number identity allocation and record resolution.

Identity slice for the approved mutators and status/resume: the one
tracker-number sequence shared by records, products and parsed epics,
and the resolution of a user-facing identifier to exactly one
requirement record (feature or product), with a feature-only wrapper
for the operations that write or resume features.

``next_number(inventory, graph)``
    The next safe tracker number: one sequence across record
    ``tracker_number`` fields and parsed PRD epic numbers
    (``graph.numbers``), i.e. the maximum existing number plus one, or
    1 when no number is in use. Allocation is refused with the
    offending path whenever number occupancy cannot be established:

    * the inventory carries a material record diagnostic — a
      malformed document, a withheld duplicate ID/number flag, an
      unreadable or boundary-refused record-shaped entry, or a
      directory-level failure. Only the provably immaterial "record
      vanished before read" is ignored; every other diagnostic leaves
      record content (and with it a possible tracker number)
      unaccounted for.
    * a product record has no parsed index in ``graph.indexes``, so
      its epic numbers are unknown;
    * the graph diagnoses an ambiguous tracker number (the number is
      withheld from ``graph.numbers``).

    Ordinary graph readiness/dependency issues (PRD row diagnostics,
    block reasons, cycles, non-READY parents) never prevent numbering
    otherwise safe identities. Pure read: the caller owns approval and
    the cooperating lock.

``resolve_record(graph, identifier)``
    Resolve a status identifier to one requirement record: the
    canonical ``FEATURE-``/``PRODUCT-`` ID (``graph.by_id``) or an
    exact positive bare/``#`` number uniquely attributed to a record
    (``graph.numbers``; canonical decimal spelling, no leading zeros).
    Refuses missing and ambiguous identifiers (withheld duplicate IDs
    and withheld ambiguous/duplicate numbers are reported as ambiguous,
    not missing) and numeric references that name a parsed epic rather
    than a real record. No kind check: the caller decides whether the
    resolved record kind fits its operation. No filesystem access or
    side effects.

``resolve_feature(graph, identifier)``
    Thin feature-only wrapper over :func:`resolve_record` for status
    writes and resume: the resolved record must be a ``feature``; a
    product record is refused. Otherwise identical.

Raises :class:`workspace.TrackerError` only for invalid arguments and
refusals; refusal messages name the offending path or identifier.
"""

import re

# Sibling module in the same scripts directory; the TrackerError type is
# shared so callers match on one error class (see workspace.py).
from workspace import TrackerError

# Canonical FEATURE-/PRODUCT- key shapes, mirrored from
# records.py/product_index.py (ASCII alphanumerics, dash-joined
# segments).
_FEATURE_ID_RE = re.compile(r"^FEATURE-[A-Z0-9]+(?:-[A-Z0-9]+)*$")
_PRODUCT_ID_RE = re.compile(r"^PRODUCT-[A-Z0-9]+(?:-[A-Z0-9]+)*$")
_BARE_INT_RE = re.compile(r"^[0-9]+$")

# records.py and graph.py flag withheld ambiguous IDs with this message
# prefix ("duplicate record ID <id>: <paths>", or the graph's defensive
# "duplicate record ID <id>" without a suffix); the ID it names is
# absent from ``by_id`` as ambiguous. eligibility.py uses the same
# coupling.
_DUPLICATE_ID_PREFIX = "duplicate record ID "
# graph.py withholds tracker numbers referenced by more than one source
# and diagnoses them with this message prefix ("ambiguous tracker
# number <n>: <sources>"); the number is absent from ``numbers``.
_AMBIGUOUS_NUMBER_PREFIX = "ambiguous tracker number "
# records.py flags records withheld for a duplicated assigned number
# with this message prefix ("duplicate tracker number <n>: <paths>").
_DUPLICATE_NUMBER_PREFIX = "duplicate tracker number "
# load_records emits exactly this message for a record-shaped entry
# that was listed but is already gone; such an entry cannot hide a
# tracker number.
_VANISHED_MESSAGE = "record vanished before read"


def _diagnostic_text(diagnostic):
    """``path: message`` for a Diagnostic, without doubling the path."""
    prefix = diagnostic.path + ": "
    if diagnostic.message.startswith(prefix):
        return diagnostic.message
    return f"{diagnostic.path}: {diagnostic.message}"


def _withheld_id_diagnostic(graph, record_id):
    """The duplicate diagnostic withholding ``record_id``, or None."""
    for diagnostic in graph.diagnostics:
        if diagnostic.message.startswith(_DUPLICATE_ID_PREFIX):
            named = diagnostic.message[len(_DUPLICATE_ID_PREFIX):]
            if named.split(":", 1)[0] == record_id:
                return diagnostic
    return None


def _withheld_number_diagnostic(graph, number):
    """The diagnostic withholding tracker number ``number``, or None.

    Covers graph-level ambiguity (the number is referenced by more
    than one source) and inventory-level duplicate assignment. The
    number is compared with its trailing colon so e.g. ``1`` never
    matches the diagnostic for ``12``.
    """
    prefixes = (f"{_AMBIGUOUS_NUMBER_PREFIX}{number}:",
                f"{_DUPLICATE_NUMBER_PREFIX}{number}:")
    for diagnostic in graph.diagnostics:
        if diagnostic.message.startswith(prefixes):
            return diagnostic
    return None


def _identifier_number(identifier):
    """Exact positive integer of a bare/``#``-prefixed identifier.

    Only the canonical decimal spelling is accepted (``7`` or ``#7``,
    never ``07``, ``#007``, ``0`` or ``# 7``); None otherwise.
    """
    text = identifier[1:] if identifier.startswith("#") else identifier
    if not _BARE_INT_RE.match(text):
        return None
    number = int(text)
    if number < 1 or str(number) != text:
        return None
    return number


def next_number(inventory, graph):
    """Next safe tracker number; see the module docstring."""
    if not (hasattr(inventory, "records")
            and hasattr(inventory, "diagnostics")):
        raise TrackerError("next_number requires a records.Inventory")
    if not all(hasattr(graph, attr) for attr in
               ("indexes", "diagnostics", "numbers")):
        raise TrackerError("next_number requires a graph.Graph")

    # 1. Material inventory diagnostics. Any diagnostic except the
    #    provably immaterial "vanished" flag leaves record content
    #    unaccounted for, and unaccounted content may carry a tracker
    #    number that would collide with the allocation.
    for diagnostic in inventory.diagnostics:
        if diagnostic.message == _VANISHED_MESSAGE:
            continue
        raise TrackerError(
            "cannot allocate a tracker number: "
            f"{_diagnostic_text(diagnostic)}")

    # 2. Every product record needs a parsed index in the graph;
    #    without it the product's epic numbers are unknown and
    #    occupancy cannot be established.
    for record in inventory.records:
        if record.kind == "product" \
                and record.record_id not in graph.indexes:
            raise TrackerError(
                f"cannot allocate a tracker number: {record.path}: "
                f"product index for {record.record_id} failed to parse; "
                f"epic-number occupancy cannot be established")

    # 3. Ambiguous tracker numbers are withheld from graph.numbers;
    #    allocating past them could collide with one of their sources.
    for diagnostic in graph.diagnostics:
        if diagnostic.message.startswith(_AMBIGUOUS_NUMBER_PREFIX):
            raise TrackerError(
                "cannot allocate a tracker number: "
                f"{_diagnostic_text(diagnostic)}")

    if graph.numbers:
        return max(graph.numbers) + 1
    return 1


def resolve_record(graph, identifier):
    """Resolve one status identifier to any requirement record.

    Returns the :class:`records.Record` from ``graph.by_id`` for the
    canonical ``FEATURE-``/``PRODUCT-`` ID or an exact positive
    bare/``#`` number uniquely attributed to a record (no kind check;
    the caller decides whether the resolved kind fits its operation —
    :func:`resolve_feature` does for feature-only writes and resume).
    Pure read: no filesystem access or side effects.
    """
    if not all(hasattr(graph, attr) for attr in
               ("by_id", "numbers", "diagnostics")):
        raise TrackerError("resolve_record requires a graph.Graph")
    if (identifier is None or isinstance(identifier, bool)
            or not isinstance(identifier, str)):
        raise TrackerError("identifier must be a string")

    if _FEATURE_ID_RE.match(identifier) or _PRODUCT_ID_RE.match(identifier):
        record = graph.by_id.get(identifier)
        if record is None:
            diagnostic = _withheld_id_diagnostic(graph, identifier)
            if diagnostic is not None:
                raise TrackerError(
                    f"{identifier}: ambiguous — "
                    f"{_diagnostic_text(diagnostic)}")
            raise TrackerError(f"{identifier}: no record in the graph")
        return record

    number = _identifier_number(identifier)
    if number is None:
        raise TrackerError(
            f"{identifier!r}: not a canonical FEATURE-/PRODUCT- ID and "
            f"not an exact positive bare/# tracker number")

    ref = graph.numbers.get(number)
    if ref is None:
        diagnostic = _withheld_number_diagnostic(graph, number)
        if diagnostic is not None:
            raise TrackerError(
                f"#{number}: ambiguous — "
                f"{_diagnostic_text(diagnostic)}")
        raise TrackerError(f"#{number}: no tracker number in the graph")
    kind, path = ref
    if kind == "epic":
        raise TrackerError(
            f"#{number}: epic number in {path}; epics are not records")
    # ("record", path): resolve the record by its path.
    for record in graph.by_id.values():
        if record.path == path:
            return record
    raise TrackerError(f"#{number}: no record at {path} in the graph")


def resolve_feature(graph, identifier):
    """Resolve one status/resume identifier to a feature record.

    A thin feature-only wrapper over :func:`resolve_record`: the
    resolved record must be a ``feature``; a product record is
    refused. Status writes and resume are feature-only operations.
    Pure read: no filesystem access or side effects.
    """
    record = resolve_record(graph, identifier)
    if record.kind != "feature":
        number = _identifier_number(identifier)
        ref = f"#{number}" if number is not None else identifier
        raise TrackerError(
            f"{ref}: {record.path} is a {record.kind} record, "
            f"not a feature")
    return record
