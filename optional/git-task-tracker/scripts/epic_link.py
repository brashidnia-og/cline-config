"""Feature-to-epic membership link renderer for the optional
git-task-tracker skill.

Pure renderer: links one feature record to one epic (or explicitly no
epic) of one product PRD. ``render_link(feature, product, epic_number,
*, depends_on=None)`` returns ``(feature_bytes, product_bytes)`` — the
exact proposed UTF-8 outputs of both sides of the two-file link; both
are re-parsed and proven before returning.

Mechanical plan/apply (no CLI)
------------------------------
``plan_link(ws, manifest, tracker_root, spec, feature_id, epic_number,
*, depends_on=None)``
    Pure read: the explicit :func:`build_context.load_context` check
    resolves ``spec`` to one unique product record, ``feature_id``
    resolves through ``identity.resolve_feature`` (canonical ID or
    exact unique tracker number), a requested epic must be uniquely
    attributed to this product in the fresh graph, and
    :func:`render_link` produces the exact proposed bytes for both
    records (the drift gates refuse a file that changed since the
    inventory read). Returns a frozen :class:`LinkPlan` (absolute
    paths, canonical identities, both before/after byte pairs,
    approval token).

``apply_link(ws, manifest, tracker_root, spec, feature_id, epic_number,
token, *, depends_on=None)``
    Publishes one approved link under a single ``ws.locked()`` and
    returns ``(plan, replayed)``. Decodes the token strictly first,
    then under the lock revalidates the approval bindings (scope,
    product/feature path+ID, epic number, depends_on, both modes and
    the before/after byte digests of both records), checks both
    snapshots and accepts each only in its exact approved before or
    after state, rerenders from the current bytes (idempotent for an
    already-applied side) and requires the approved after digests.
    Publishes only the pending files — feature parent first, PRD
    second — each a compare-and-swap; a stable replay (both records
    already at the approved result) writes nothing. An intervening
    edit refuses and preserves the files; a partially published link
    stays dependency-ineligible until recovered.

Approval token (schema 1, operation ``link``): canonical JSON (sorted
keys, compact separators) binding ``workspace_root``/``tracker_root``/
``tracker_id`` (scope), the product and feature ``path``/``record_id``,
``epic_number``/``depends_on`` (the exact request), ``feature_mode``/
``product_mode`` and ``feature_before``/``feature_after``/
``product_before``/``product_after`` (SHA-256 of the exact current/
proposed bytes of both records). Deterministic; no raw record content.

CLI wiring is later work.

Feature side
------------
The feature's ``parent_product`` must already be ``none`` or this
product; any other parent is refused. When it is ``none``, the flat
``parent_product`` scalar is swapped in place via
``status_write.replace_value`` (spacing/quotes/line ending preserved)
and nothing else changes — the feature's ``depends_on`` declaration,
delivery history and every other byte are never touched. When the
parent already names this product, the feature bytes are returned
verbatim.

Product side
------------
The product must be a schema v2 record and ``epic_number`` must be
``None`` (explicitly ungrouped) or an epic actually listed in the
product's ``### Epic index``. Its ``### Feature index`` (the contract
parsed by ``product_index.parse_product``) receives exactly one
membership change, rendered in the table's actual parsed column order
with byte-surgical cell edits (CRLF tails preserved):

* an existing row for the feature must agree on ID and requirements
  path (the row's path must resolve to the feature record); its
  Depends on and Status cells are preserved byte-for-byte — a
  same-parent move changes only the Epic cell;
* with no row, one canonical row is appended: the feature ID, the
  feature path relative to the PRD directory, the authoritative
  dependencies and the feature's actual requirements status;
* the ``Epic`` column is added only when grouping needs it; adding it
  gives every other row a ``none`` Epic cell.

Dependency authority for an appended row comes from the feature's
explicit ``depends_on`` declaration or the explicit ``depends_on``
tuple argument: when both are available their sets must match, and
with neither the link is refused (missing authority — the feature's
dependencies are never silently edited). An explicit ``depends_on``
argument against an existing row must match the preserved row
dependencies.

After rendering, both outputs are re-parsed (``records.parse_record``
and ``product_index.parse_product``) and proven before returning (an
unchanged side is the already-parsed input): the epic index and
every unrelated feature row keep their parsed values, the target row
keeps its path/dependencies and carries only the requested
membership, and every byte outside the intended Feature index edits
(including line endings) is identical. Any refusal raises the
workspace :class:`TrackerError` naming the offending path.
"""

import base64
import dataclasses
import hashlib
import json
import re

from pathlib import Path, PurePosixPath

# Sibling modules in the same scripts directory.
import build_context
import records
import product_index
import status_write
from identity import resolve_feature
from workspace import TrackerError

# Canonical FEATURE- key shape, mirrored from records.py/product_index.py.
_FEATURE_ID_RE = re.compile(r"^FEATURE-[A-Z0-9]+(?:-[A-Z0-9]+)*$")

# The header/separator cell text for a newly added Epic column.
_EPIC_HEADER_CELL = "Epic"
_EPIC_SEPARATOR_CELL = "---"
_UNGROUPED_CELL = "none"


def _fail(path_text, condition):
    """Raise the shared TrackerError: path plus condition."""
    raise TrackerError(f"{path_text}: {condition}")


def _cell(text):
    """Escape pipes for a product_index table cell."""
    return text.replace("|", "\\|")


def _check_epic_number(path_text, epic_number):
    """Bare positive integer or None (explicitly ungrouped)."""
    if epic_number is not None and (
            isinstance(epic_number, bool) or not isinstance(epic_number, int)
            or epic_number < 1):
        _fail(path_text, "epic number must be a positive integer or "
                         "None (explicitly ungrouped)")


def _check_depends_on(path_text, depends_on):
    """None or a tuple of canonical FEATURE- IDs; never echoed raw."""
    if depends_on is None:
        return
    if not isinstance(depends_on, tuple):
        _fail(path_text, "depends_on must be a tuple of FEATURE- IDs "
                         "or None")
    for entry in depends_on:
        if not isinstance(entry, str) \
                or _FEATURE_ID_RE.match(entry) is None:
            _fail(path_text, "depends_on entry is not a FEATURE- ID "
                             "(expected an uppercase alphanumeric "
                             "FEATURE- key, dash-joined segments)")


def _delimiters(line):
    """Positions of the unescaped ``|`` delimiters of a table line.

    Mirrors product_index's cell split (``(?<!\\)\\|``): a pipe
    directly preceded by a backslash is literal cell text, not a
    delimiter. Position 0 is the leading delimiter; the final position
    is the closing one, so the line holds ``len(positions) - 1``
    cells and cell ``i`` spans ``positions[i]`` to ``positions[i+1]``.
    """
    positions = []
    for index, char in enumerate(line):
        if char == "|" and not (index > 0 and line[index - 1] == "\\"):
            positions.append(index)
    return positions


def _replace_cell(line, position, value):
    """Byte-surgical swap of the 0-based cell at ``position``.

    Every other byte of the line (spacing, escapes, the closing
    delimiter and any trailing whitespace) is preserved exactly.
    """
    delimiters = _delimiters(line)
    if position < 0 or position + 1 >= len(delimiters):
        raise TrackerError(
            "table cell position is outside the parsed row")
    start = delimiters[position] + 1
    end = delimiters[position + 1]
    return line[:start] + " " + value + " " + line[end:]


def _append_cell(line, value):
    """Append one cell before the closing delimiter; every other byte
    of the line is preserved exactly."""
    stripped = line.rstrip()
    if (not stripped.endswith("|")
            or (len(stripped) >= 2 and stripped[-2] == "\\")):
        raise TrackerError(
            "table line does not end with an unescaped delimiter")
    return line + " " + value + " |"


@dataclasses.dataclass(frozen=True)
class _FeatureTable:
    """Parsed geometry of the ``### Feature index`` table.

    ``header``/``end`` are 0-based line indexes (``end`` is the last
    table line: the final data row, or the separator when the table
    holds no data rows); ``rows`` are the parsed ``(1-based line
    number, cells)`` data rows; ``column_map`` maps each canonical
    column name to its 0-based cell position.
    """

    header: int
    end: int
    rows: tuple
    column_map: dict


def _table_layout(lines, heading_index, path_text):
    """Re-parse the Feature index geometry under ``heading_index``.

    ``parse_product`` has already validated the table; this mirrors
    its parse (epic_create re-parses the same way for the Epic table)
    to expose the row/separator line indexes and the column map the
    surgical edits need.
    """
    rows, column_map = product_index._table_rows(
        lines, heading_index, path_text, "feature index",
        product_index._FEATURE_COLUMNS, optional=("epic",))
    header = heading_index + 1
    while header < len(lines) and not lines[header].strip():
        header += 1
    if rows:
        end = rows[-1][0] - 1
    else:
        end = header + 1
    return _FeatureTable(header, end, tuple(rows), column_map)


def _tail_at(entries, index):
    """Line ending for the line at ``index``, terminating an
    unterminated final line so an appended row starts on its own line
    (mirrors epic_create)."""
    tail = entries[index][1]
    if not tail:
        entries[index] = (entries[index][0], "\n")
        return "\n"
    return tail


# -- feature side ------------------------------------------------------


def _render_feature_parent(feature, product_id):
    """Exact feature bytes with ``parent_product`` bound to the
    product; only that scalar may change. ``feature.parent`` is
    already validated to be ``none`` or ``product_id``."""
    path_text = feature.path
    if feature.parent == product_id:
        return feature.raw
    entries = status_write.split_lines(feature.raw.decode("utf-8"))
    before = list(entries)
    end = next((i for i in range(1, len(entries))
                if entries[i][0] == "---"), None)
    if end is None:
        _fail(path_text, "malformed YAML frontmatter block")
    hits = [i for i in range(1, end)
            if entries[i][0].startswith("parent_product:")]
    if len(hits) != 1:
        _fail(path_text, "expected one frontmatter 'parent_product' line")
    edited = hits[0]
    entries[edited] = status_write.replace_value(entries[edited], product_id)
    data = "".join(logical + tail for logical, tail in entries).encode(
        "utf-8")
    # -- proof: one-line byte diff (tail preserved) plus the reparse
    # field gate (mirrors status_write.render_status).
    after_entries = status_write.split_lines(data.decode("utf-8"))
    if len(before) != len(after_entries):
        _fail(path_text, "rendered feature record changed the line count")
    changed = [i for i in range(len(before))
               if before[i] != after_entries[i]]
    if changed != [edited] or before[edited][1] != after_entries[edited][1]:
        _fail(path_text, "rendered feature record changed more than the "
                         "'parent_product' scalar")
    after = records.parse_record(path_text, data)
    for key in ("path kind record_id requirements_status delivery_raw "
                "delivery_normalized depends_on tracker_number title").split():
        if getattr(after, key) != getattr(feature, key):
            _fail(path_text, f"rendered feature record changed {key}")
    if (after.schema_version != feature.schema_version
            or after.release_required is not feature.release_required
            or after.parent != product_id):
        _fail(path_text, "rendered feature record does not bind the "
                         "product parent")
    return data


# -- product side ------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class _ProductEdit:
    """The intended Feature index edit, for the byte proof.

    ``edits`` maps each touched 0-based entry index to its intended
    logical line; ``appended_tail`` is the exact line ending of the
    appended row (or None when no row is appended); the remaining
    fields carry the expectations the proof re-checks independently.
    """

    table: _FeatureTable
    edits: dict
    appended_tail: str | None
    row_appended: bool
    target_id: str
    expected_cells: tuple
    expected_path: str
    expected_deps: tuple
    requested_epic: int | None


def _prove_product(path_text, before_index, before_entries, after_bytes,
                   edit):
    """Reparse and byte-prove one rendered Feature index edit; see the
    module docstring. Returns nothing on success."""
    after_record = records.parse_record(path_text, after_bytes)
    after_index = product_index.parse_product(after_record)

    # The Epic index is untouched.
    def epic_set(index):
        return {(epic.number, epic.title, epic.goal) for epic in index.epics}

    if epic_set(after_index) != epic_set(before_index):
        _fail(path_text, "rendered product changed the epic index")

    # Feature rows: only the target row may change, and only its
    # membership; its path and dependencies are preserved.
    def row_map(index):
        return {row.record_id: row for row in index.features}

    old_rows = row_map(before_index)
    new_rows = row_map(after_index)
    expected_count = len(old_rows) + (1 if edit.row_appended else 0)
    if len(new_rows) != expected_count:
        _fail(path_text, "rendered product changed the feature row count")
    for record_id, old in old_rows.items():
        if record_id == edit.target_id:
            continue
        new = new_rows.get(record_id)
        if new is None or (new.record_id, new.requirements_path,
                           new.depends_on, new.epic_number) != (
                old.record_id, old.requirements_path, old.depends_on,
                old.epic_number):
            _fail(path_text, f"rendered product changed the feature row "
                             f"{record_id}")
    target = new_rows.get(edit.target_id)
    if (target is None
            or (target.record_id, target.requirements_path,
                target.depends_on, target.epic_number)
            != (edit.target_id, edit.expected_path, edit.expected_deps,
                edit.requested_epic)):
        _fail(path_text, "rendered product feature row does not match the "
                         "requested membership")

    # Byte gate: everything before the table header (heading, blank
    # lines) and after the table keeps its exact bytes (logical lines
    # and tails, so CRLF is preserved); inside the table every line is
    # byte-identical or exactly its intended edit.
    table = edit.table
    end_after = table.end + (1 if edit.row_appended else 0)
    after_entries = status_write.split_lines(after_bytes.decode("utf-8"))
    if (after_entries[:table.header] != before_entries[:table.header]
            or after_entries[end_after + 1:]
            != before_entries[table.end + 1:]):
        _fail(path_text, "rendered product changed bytes outside the "
                         "feature index table")
    for position in range(table.header, table.end + 1):
        old = before_entries[position]
        new = after_entries[position]
        # The appended row's predecessor may gain the missing
        # terminator (the _tail_at rule); no other ending may change.
        tail_fixed = (edit.row_appended and position == table.end
                      and not old[1] and new[1] == "\n")
        if new[1] != old[1] and not tail_fixed:
            _fail(path_text, "rendered product changed a table line "
                             "ending")
        if new[0] == old[0]:
            if position in edit.edits:
                _fail(path_text, "rendered product edit was skipped")
            continue
        if position not in edit.edits or new[0] != edit.edits[position]:
            _fail(path_text, "rendered product changed a table line "
                             "beyond its intended edit")
    if edit.row_appended:
        appended = after_entries[table.end + 1]
        if (product_index._split_row(appended[0])
                != list(edit.expected_cells)
                or appended[1] != edit.appended_tail):
            _fail(path_text, "rendered product appended a row whose "
                             "cells or ending do not match the intended "
                             "link row")


# -- public API --------------------------------------------------------


def render_link(feature, product, epic_number, *, depends_on=None):
    """Render the two-file feature-to-epic link; see the module
    docstring. Raises the workspace :class:`TrackerError` on every
    refusal."""
    if not all(hasattr(feature, name) for name in
               ("path", "raw", "kind", "record_id", "parent",
                "depends_on", "requirements_status")):
        raise TrackerError("render_link requires two records.Record "
                           "inputs")
    if not all(hasattr(product, name) for name in
               ("path", "raw", "kind", "schema_version", "record_id")):
        raise TrackerError("render_link requires two records.Record "
                           "inputs")
    if feature.kind != "feature":
        _fail(feature.path, "linking requires a feature record (found "
                            f"kind {feature.kind!r})")
    if product.kind != "product":
        _fail(product.path, "linking requires a product record (found "
                            f"kind {product.kind!r})")
    if product.schema_version != 2:
        _fail(product.path, "Epic grouping is schema v2 only; the "
                            "product must be upgraded first")
    _check_epic_number(product.path, epic_number)
    _check_depends_on(feature.path, depends_on)

    index = product_index.parse_product(product)
    if epic_number is not None and not any(
            epic.number == epic_number for epic in index.epics):
        _fail(product.path, f"epic {epic_number} is not in the epic "
                            "index of this product")
    if feature.parent != "none" and feature.parent != product.record_id:
        _fail(feature.path, f"the feature belongs to parent "
                            f"{feature.parent}, not this product "
                            f"({product.record_id}) or standalone")

    # -- the feature's row in this PRD, and the path agreement ---------
    rows = [row for row in index.features
            if row.record_id == feature.record_id]
    row = rows[0] if rows else None
    product_dir = PurePosixPath(product.path).parent
    if row is not None:
        if product_dir / row.requirements_path \
                != PurePosixPath(feature.path):
            _fail(product.path, f"the feature index row for "
                                f"{feature.record_id} does not resolve "
                                f"to this feature record")
    else:
        try:
            rel_path = PurePosixPath(feature.path).relative_to(product_dir)
        except ValueError:
            _fail(feature.path, "the feature record is not under the "
                                "product PRD's directory; no canonical "
                                "relative path exists")

    # -- dependency authority (never silently edited) -------------------
    declared = feature.depends_on
    if depends_on is not None:
        if declared is not None and set(declared) != set(depends_on):
            _fail(feature.path, "the explicit depends_on declaration "
                                "does not match the given depends_on set")
        if row is not None and set(depends_on) != set(row.depends_on):
            _fail(product.path, "the given depends_on set does not match "
                                "the preserved feature index row "
                                "dependencies")
    elif row is None and declared is None:
        _fail(feature.path, "no dependency authority: the feature has "
                            "no explicit depends_on declaration and no "
                            "depends_on was given")
    deps = declared if declared is not None else depends_on

    # -- the product-side edit plan -------------------------------------
    entries = status_write.split_lines(product.raw.decode("utf-8"))
    original = list(entries)  # pre-mutation snapshot for the byte proof
    lines = [logical for logical, _tail in entries]
    feature_headings, _epic_headings = product_index._find_headings(lines)
    table = _table_layout(lines, feature_headings[0], product.path)
    has_epic = "epic" in table.column_map
    column_added = epic_number is not None and not has_epic
    row_appended = row is None
    epic_cell = (str(epic_number) if epic_number is not None
                 else _UNGROUPED_CELL)
    target_entry = (row.line - 1) if row is not None else None

    edits = {}
    if column_added:
        # Header, separator and every data row gain the trailing Epic
        # cell; other rows get 'none', the target row the epic number.
        edits[table.header] = _append_cell(lines[table.header],
                                           _EPIC_HEADER_CELL)
        edits[table.header + 1] = _append_cell(lines[table.header + 1],
                                               _EPIC_SEPARATOR_CELL)
        for line_no, _cells in table.rows:
            value = (epic_cell if line_no - 1 == target_entry
                     else _UNGROUPED_CELL)
            edits[line_no - 1] = _append_cell(lines[line_no - 1], value)
    elif row is not None and has_epic \
            and row.epic_number != epic_number:
        # Same-parent move with the column present: swap only the
        # Epic cell; a row already at the requested membership is a
        # no-op (its bytes stay untouched).
        position = table.column_map["epic"]
        edits[target_entry] = _replace_cell(lines[target_entry], position,
                                            epic_cell)

    appended = None
    tail = None
    expected_cells = ()
    if row_appended:
        values = {
            "feature id": feature.record_id,
            "requirements path": str(rel_path),
            "depends on": ", ".join(deps) or _UNGROUPED_CELL,
            "status": feature.requirements_status,
            "epic": epic_cell,
        }
        order = [name for _position, name in sorted(
            (position, name) for name, position in
            table.column_map.items())]
        if column_added:
            order = order + ["epic"]
        expected_cells = tuple(values[name] for name in order)
        row_text = "| " + " | ".join(
            _cell(value) for value in expected_cells) + " |"
        tail = _tail_at(entries, table.end)
        appended = (row_text, tail)

    product_edit = bool(edits or appended)
    if not product_edit:
        product_bytes = product.raw
    else:
        new_entries = list(entries)
        for position, logical in edits.items():
            new_entries[position] = (logical, new_entries[position][1])
        if appended is not None:
            new_entries.insert(table.end + 1, appended)
        product_bytes = "".join(logical + tail
                                for logical, tail in new_entries).encode(
                                    "utf-8")

    if product_edit:
        _prove_product(
            product.path, index, original, product_bytes,
            _ProductEdit(
                table=table,
                edits=dict(edits),
                appended_tail=tail,
                row_appended=row_appended,
                target_id=feature.record_id,
                expected_cells=expected_cells,
                expected_path=(row.requirements_path if row is not None
                               else str(rel_path)),
                expected_deps=(row.depends_on if row is not None
                               else deps),
                requested_epic=epic_number))

    feature_bytes = _render_feature_parent(feature, product.record_id)
    return feature_bytes, product_bytes


# -- mechanical plan/apply (no CLI) ------------------------------------

# Approval token schema version and operation.
_APPROVAL_SCHEMA = 1
_OPERATION = "link"

# Bounded length (characters) of an approval token: the legitimate
# token is the compact deterministic JSON document of
# :func:`_approval_token`; the bound refuses pathological input before
# any decoding (mirrors epic_create.py).
_MAX_APPROVAL_LEN = 8192

# The exact key set :func:`_approval_token` emits; a decoded token
# must carry exactly these keys.
_APPROVAL_KEYS = frozenset({
    "schema", "operation", "workspace_root", "tracker_root",
    "tracker_id", "product_path", "product_id", "feature_path",
    "feature_id", "epic_number", "depends_on", "feature_before",
    "feature_after", "product_before", "product_after",
    "feature_mode", "product_mode",
})

# Lowercase SHA-256 hex digest shape; never echoes the offending value.
_SHA256_RE = re.compile(r"[0-9a-f]{64}")


def _sha(data):
    """SHA-256 hex digest of exact bytes."""
    return hashlib.sha256(data).hexdigest()


def _state(current, before, after):
    """``"before"``/``"after"`` when the digest matches one bound
    state; ``None`` when it matches neither."""
    if current == after:
        return "after"
    if current == before:
        return "before"
    return None


def _require_product(record):
    """Epic linking is product-only; name the offending kind."""
    if record.kind != "product":
        raise TrackerError(
            f"{record.path}: epic linking requires a product record "
            f"(found kind {record.kind!r})")


def _check_epic_reference(graph, record, epic_number):
    """The requested epic number must be uniquely attributed to this
    product's epic index in the fresh graph (a withheld, ambiguous or
    foreign number refuses the link)."""
    if epic_number is None:
        return
    if graph.numbers.get(epic_number) != ("epic", record.path):
        raise TrackerError(
            f"{record.path}: epic {epic_number} is not uniquely "
            f"attributed to this product's epic index; refusing the "
            f"link")


def _approval_token(ws, activation, record, feature, feature_snapshot,
                    product_snapshot, feature_after, product_after,
                    epic_number, depends_on):
    """The URL-safe base64 JSON approval token; see module docstring.

    Binds the scope (workspace root, tracker root, tracker ID), the
    product and feature paths/record IDs, the exact request (epic
    number, depends_on), both file modes and the exact before/after
    byte digests of both records. Deterministic: no raw record content
    and no external state are embedded; identical inputs yield the
    identical token.
    """
    binding = {
        "schema": _APPROVAL_SCHEMA,
        "operation": _OPERATION,
        "workspace_root": str(ws.root),
        "tracker_root": str(activation.root),
        "tracker_id": activation.tracker_id,
        "product_path": record.path,
        "product_id": record.record_id,
        "feature_path": feature.path,
        "feature_id": feature.record_id,
        "epic_number": epic_number,
        "depends_on": None if depends_on is None else list(depends_on),
        "feature_before": _sha(feature_snapshot.data),
        "feature_after": _sha(feature_after),
        "product_before": _sha(product_snapshot.data),
        "product_after": _sha(product_after),
        "feature_mode": feature_snapshot.mode,
        "product_mode": product_snapshot.mode,
    }
    blob = json.dumps(binding, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(blob).decode("ascii")


def _decode_approval(token):
    """Strictly decode a URL-safe base64 JSON approval token.

    Returns the binding mapping. The token must be bounded ASCII
    URL-safe base64 in canonical form (no stray characters, standard
    padding) of strict canonical JSON (no repeated keys, no
    non-standard constants, and the exact canonical serialization
    :func:`_approval_token` emits — sorted keys, compact separators)
    carrying exactly the keys :func:`_approval_token` emits, with the
    expected types: the bound schema version and operation,
    non-empty scope/identity strings, lowercase SHA-256 digests, an
    integer epic number or null, a null or list of FEATURE- IDs, and
    integer modes. Every refusal is a :class:`TrackerError` that never
    echoes raw token content (mirrors epic_create.py).
    """
    if not isinstance(token, str) or not token:
        raise TrackerError("approval token must be a non-empty string")
    if len(token) > _MAX_APPROVAL_LEN:
        raise TrackerError(
            f"approval token exceeds the bounded length "
            f"({_MAX_APPROVAL_LEN} characters)")
    try:
        blob = base64.urlsafe_b64decode(token.encode("ascii"))
    except ValueError:
        # UnicodeEncodeError (subclass of ValueError): non-ASCII
        # character; binascii.Error (also ValueError): invalid base64.
        # Raw token content is never echoed.
        raise TrackerError(
            "approval token must be URL-safe base64") from None
    if base64.urlsafe_b64encode(blob).decode("ascii") != token:
        raise TrackerError(
            "approval token is not canonical URL-safe base64 "
            "(stray characters or non-canonical padding)")
    try:
        text = blob.decode("utf-8")
    except UnicodeDecodeError:
        raise TrackerError(
            "approval token must decode to UTF-8 JSON") from None

    def _no_repeated_keys(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise TrackerError(
                    "approval token JSON must not repeat keys")
            obj[key] = value
        return obj

    def _no_constants(_name):
        raise TrackerError(
            "approval token JSON must not carry non-standard "
            "constants")

    try:
        parsed = json.loads(text, object_pairs_hook=_no_repeated_keys,
                            parse_constant=_no_constants)
    except json.JSONDecodeError:
        raise TrackerError("approval token must be strict JSON") from None
    except RecursionError:
        raise TrackerError(
            "approval token JSON is nested too deeply") from None
    except ValueError as exc:
        # Python's integer digit limit makes the scanner raise a bare
        # ValueError for integers past the limit. The strictness hooks
        # raise TrackerError (a ValueError subclass) with clean messages
        # already, so re-raise those unchanged; never echo content.
        if isinstance(exc, TrackerError):
            raise
        raise TrackerError(
            "approval token JSON integer exceeds the decoder's digit "
            "limit") from None
    if not isinstance(parsed, dict):
        raise TrackerError("approval token JSON must be an object")
    try:
        canonical = json.dumps(parsed, sort_keys=True,
                               separators=(",", ":")).encode("utf-8")
    except RecursionError:
        raise TrackerError(
            "approval token JSON is nested too deeply") from None
    if canonical != blob:
        raise TrackerError(
            "approval token JSON is not canonical (sorted keys, "
            "compact separators)")
    if set(parsed) != _APPROVAL_KEYS:
        raise TrackerError(
            "approval token keys must be exactly the approval schema "
            "keys")

    # -- types and the bound schema version / operation ---------------
    schema = parsed["schema"]
    if isinstance(schema, bool) or not isinstance(schema, int) \
            or schema != _APPROVAL_SCHEMA:
        raise TrackerError(
            f"approval token schema must be {_APPROVAL_SCHEMA}")
    if not isinstance(parsed["operation"], str) \
            or parsed["operation"] != _OPERATION:
        raise TrackerError(
            f"approval token operation must be {_OPERATION!r}")
    for key in ("workspace_root", "tracker_root", "tracker_id",
                "product_path", "product_id", "feature_path",
                "feature_id"):
        if not isinstance(parsed[key], str) or not parsed[key]:
            raise TrackerError(
                f"approval token field {key!r} must be a non-empty "
                f"string")
    for key in ("feature_before", "feature_after", "product_before",
                "product_after"):
        if _SHA256_RE.fullmatch(parsed[key]) is None:
            raise TrackerError(
                f"approval token field {key!r} must be a lowercase "
                f"SHA-256 hex digest")
    epic = parsed["epic_number"]
    if epic is not None and (isinstance(epic, bool)
                             or not isinstance(epic, int) or epic < 1):
        raise TrackerError(
            "approval token field 'epic_number' must be a positive "
            "integer or null")
    dependencies = parsed["depends_on"]
    if dependencies is not None:
        if not isinstance(dependencies, list):
            raise TrackerError(
                "approval token field 'depends_on' must be a list of "
                "FEATURE- IDs or null")
        for entry in dependencies:
            if not isinstance(entry, str) \
                    or _FEATURE_ID_RE.match(entry) is None:
                raise TrackerError(
                    "approval token field 'depends_on' must be a list "
                    "of FEATURE- IDs or null")
    for key in ("feature_mode", "product_mode"):
        if isinstance(parsed[key], bool) or not isinstance(parsed[key], int):
            raise TrackerError(
                f"approval token field {key!r} must be an integer")
    return parsed


@dataclasses.dataclass(frozen=True)
class LinkPlan:
    """Immutable result of :func:`plan_link`; pure preview.

    ``feature_path``/``product_path`` are the absolute in-workspace
    record paths; the record ID fields the bound canonical identities;
    ``feature_before``/``product_before`` the exact current bytes and
    ``feature_after``/``product_after`` the exact proposed bytes of
    both records; ``approval`` the URL-safe base64 JSON token
    described in the module docstring (for the later CLI). When
    returned by :func:`apply_link`, the ``*_before`` fields carry the
    bytes that apply observed (equal to the ``*_after`` fields on a
    stable replay).
    """

    feature_path: Path
    product_path: Path
    feature_record_id: str
    product_record_id: str
    feature_before: bytes
    feature_after: bytes
    product_before: bytes
    product_after: bytes
    approval: str


def plan_link(ws, manifest, tracker_root, spec, feature_id, epic_number,
              *, depends_on=None):
    """Read-only preview of one feature-to-epic link; see the module
    docstring.

    ``ws`` provides ``root``/``path``/``snapshot`` (a
    :class:`Workspace`); ``manifest``/``tracker_root`` the explicit
    activation inputs, ``spec`` the product PRD path and ``feature_id``
    the canonical ``FEATURE-`` ID or exact unique tracker number of
    the feature, all mediated through :func:`build_context.load_context`
    and :func:`identity.resolve_feature` (never an assumed root). Pure
    read: no working-tree, index, lock or Git-metadata writes; raises
    :class:`TrackerError` on every refusal.
    """
    for attribute in ("root", "path", "snapshot"):
        if not hasattr(ws, attribute):
            raise TrackerError(
                "workspace must provide root/path/snapshot (a Workspace)")
    activation, graph, record = build_context.load_context(
        ws, manifest, tracker_root, spec)
    _require_product(record)
    _check_epic_number(record.path, epic_number)
    feature = resolve_feature(graph, feature_id)
    _check_depends_on(feature.path, depends_on)
    _check_epic_reference(graph, record, epic_number)
    # Drift gates: both files must still carry exactly the parsed
    # bytes.
    product_snapshot = ws.snapshot(record.path)
    if not product_snapshot.exists:
        raise TrackerError(f"{record.path}: record vanished before plan")
    if product_snapshot.data != record.raw:
        raise TrackerError(
            f"{record.path}: record changed since the inventory read; "
            f"retry the link plan")
    feature_snapshot = ws.snapshot(feature.path)
    if not feature_snapshot.exists:
        raise TrackerError(f"{feature.path}: record vanished before plan")
    if feature_snapshot.data != feature.raw:
        raise TrackerError(
            f"{feature.path}: record changed since the inventory read; "
            f"retry the link plan")
    feature_after, product_after = render_link(
        feature, record, epic_number, depends_on=depends_on)
    approval = _approval_token(ws, activation, record, feature,
                               feature_snapshot, product_snapshot,
                               feature_after, product_after,
                               epic_number, depends_on)
    return LinkPlan(
        feature_path=ws.root / feature.path,
        product_path=ws.root / record.path,
        feature_record_id=feature.record_id,
        product_record_id=record.record_id,
        feature_before=feature_snapshot.data,
        feature_after=feature_after,
        product_before=product_snapshot.data,
        product_after=product_after,
        approval=approval)


def apply_link(ws, manifest, tracker_root, spec, feature_id, epic_number,
               token, *, depends_on=None):
    """Publish one approved feature-to-epic link; see the module
    docstring.

    ``ws`` provides ``root``/``path``/``snapshot``/``locked``/
    ``publish`` (a :class:`Workspace`); the mediated context and the
    previewed inputs; ``token`` the URL-safe base64 JSON approval from
    :func:`plan_link`. Holds the cooperating lock for the whole
    read-modify-write; the caller must not already hold it (flock is
    not reentrant). Returns ``(plan, replayed)``: ``replayed`` is True
    when both records already carry the exact approved result and
    nothing was written. Raises :class:`TrackerError` for every
    refusal; stale state carries fresh-preview advice. The only writes
    are the pending compare-and-swap publications, feature parent
    first and the PRD second; a partially published link is recovered
    by replaying the same approval.
    """
    for attribute in ("root", "path", "snapshot", "locked", "publish"):
        if not hasattr(ws, attribute):
            raise TrackerError(
                "workspace must provide root/path/snapshot/locked/"
                "publish (a Workspace)")
    # -- the request must still carry exactly what the approval binds;
    # checked before the lock with path-free messages (mirrors
    # epic_create's title/goal binding).
    if not (epic_number is None
            or (isinstance(epic_number, int)
                and not isinstance(epic_number, bool)
                and epic_number >= 1)):
        raise TrackerError("epic number must be a positive integer or "
                           "None (explicitly ungrouped)")
    if depends_on is not None:
        if not isinstance(depends_on, tuple) or any(
                not isinstance(entry, str)
                or _FEATURE_ID_RE.match(entry) is None
                for entry in depends_on):
            raise TrackerError("depends_on must be a tuple of FEATURE- "
                               "IDs or None")
    digest = _decode_approval(token)
    if epic_number != digest["epic_number"]:
        raise TrackerError("the approval binds a different epic number; "
                           "re-preview")
    if (None if depends_on is None
            else list(depends_on)) != digest["depends_on"]:
        raise TrackerError("the approval binds a different depends_on; "
                           "re-preview")

    with ws.locked():
        # -- the explicit context must still hold and resolve to the
        # bound product record.
        activation, graph, record = build_context.load_context(
            ws, manifest, tracker_root, spec)
        if str(ws.root) != digest["workspace_root"]:
            raise TrackerError(
                "the approval binds a different workspace root; "
                "re-preview in the selected workspace")
        if (str(activation.root) != digest["tracker_root"]
                or activation.tracker_id != digest["tracker_id"]):
            raise TrackerError(
                "the approval binds a different tracker root or "
                "tracker ID; re-preview")
        _require_product(record)
        if (record.record_id != digest["product_id"]
                or record.path != digest["product_path"]):
            raise TrackerError(
                f"{digest['product_path']}: the spec no longer resolves "
                f"to the approved product record "
                f"({digest['product_id']}); re-preview")
        feature = resolve_feature(graph, feature_id)
        if (feature.record_id != digest["feature_id"]
                or feature.path != digest["feature_path"]):
            raise TrackerError(
                f"{digest['feature_path']}: the feature identifier no "
                f"longer resolves to the approved feature record "
                f"({digest['feature_id']}); re-preview")
        _check_epic_reference(graph, record, epic_number)

        # -- both snapshots, checked before any publication.
        product_snapshot = ws.snapshot(record.path)
        feature_snapshot = ws.snapshot(feature.path)
        if not product_snapshot.exists:
            raise TrackerError(
                f"{record.path}: record vanished before apply; retry "
                f"with a fresh preview")
        if not feature_snapshot.exists:
            raise TrackerError(
                f"{feature.path}: record vanished before apply; retry "
                f"with a fresh preview")
        if product_snapshot.data != record.raw:
            raise TrackerError(
                f"{record.path}: record changed between the inventory "
                f"read and the snapshot; retry with a fresh preview")
        if feature_snapshot.data != feature.raw:
            raise TrackerError(
                f"{feature.path}: record changed between the inventory "
                f"read and the snapshot; retry with a fresh preview")
        if (product_snapshot.mode != digest["product_mode"]
                or feature_snapshot.mode != digest["feature_mode"]):
            raise TrackerError(
                "a linked file's mode changed since the preview; "
                "re-preview")
        product_state = _state(_sha(product_snapshot.data),
                               digest["product_before"],
                               digest["product_after"])
        feature_state = _state(_sha(feature_snapshot.data),
                               digest["feature_before"],
                               digest["feature_after"])
        if product_state is None or feature_state is None:
            raise TrackerError(
                "a linked record is no longer in the approved before "
                "or after state; the approval is stale; re-run "
                "plan_link for a fresh preview")

        # -- rerun the render from the current bytes (idempotent for
        # already-applied sides) and require the exact approved after
        # digests before anything is published.
        current_product = records.parse_record(
            record.path, product_snapshot.data)
        current_feature = records.parse_record(
            feature.path, feature_snapshot.data)
        fresh_feature, fresh_product = render_link(
            current_feature, current_product, epic_number,
            depends_on=depends_on)
        if _sha(fresh_product) != digest["product_after"] \
                or _sha(fresh_feature) != digest["feature_after"]:
            raise TrackerError(
                "the re-run plan no longer matches the approval; "
                "re-preview (a fresh plan is required)")

        plan = LinkPlan(
            feature_path=ws.root / feature.path,
            product_path=ws.root / record.path,
            feature_record_id=feature.record_id,
            product_record_id=record.record_id,
            feature_before=feature_snapshot.data,
            feature_after=fresh_feature,
            product_before=product_snapshot.data,
            product_after=fresh_product,
            approval=token)
        if feature_state == "after" and product_state == "after":
            # Stable replay: both records already carry the exact
            # approved result; no writes.
            return (plan, True)
        # Publish only the pending files, feature parent first and the
        # PRD second, each a compare-and-swap against its snapshot.
        if feature_state != "after":
            ws.publish(ws.root / feature.path, feature_snapshot,
                       fresh_feature)
        if product_state != "after":
            ws.publish(ws.root / record.path, product_snapshot,
                       fresh_product)
        return (plan, False)
