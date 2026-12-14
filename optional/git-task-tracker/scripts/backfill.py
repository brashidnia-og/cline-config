#!/usr/bin/env python3
"""Additive tracker-number backfill for the optional git-task-tracker
skill.

AC-20 slice (spec: "the user can explicitly request numbers for named
existing records via the requirements workflow"): named existing v1/v2
records are numbered in place — one additive ``tracker_number`` line
each, nothing else touched. The schema version is never upgraded (the
number is valid on v1 and v2), and previous IDs, links, checkpoint
paths and every other byte stay exactly as they are. The mediated
entry points receive the explicit workspace-relative manifest and
tracker root (build-run DECISIONS item 8) and validate them against
the activation chain — never a fallback to an assumed root.

Contract summary
----------------
``plan_backfill(ws, manifest, tracker_root, identifiers)``
    Pure read-only preview; returns a frozen :class:`BackfillPlan` —
    the ordered proposed changes plus the URL-safe base64 JSON
    approval token described below. No working-tree, index, lock or
    Git-metadata writes; a canceled backfill (no apply) leaves every
    byte untouched.

    * Explicit activation: :func:`build_context.validate_activation_context`
      validates the manifest path and tracker root against the
      workspace activation chain and refuses any mismatch.
    * Canonical selection: every identifier resolves through
      :func:`identity.resolve_record` to exactly one unambiguous
      record (canonical ``FEATURE-``/``PRODUCT-`` ID or an exact
      bare/``#`` number); missing, ambiguous and epic references are
      refused, the selection must be non-empty and must not name the
      same record twice. A record that already carries
      ``tracker_number`` is refused: backfill never edits a previously
      numbered input.
    * Order: the changes are in stable inventory order (ascending
      dated filename), so the plan and its token are independent of
      the input identifier order.
    * Allocation: the one shared tracker-number sequence
      (:func:`identity.next_number` — record numbers plus parsed PRD
      epic numbers, across features and products); it refuses any
      occupancy uncertainty exactly as new-item allocation does. Each
      selected record takes the next number of the sequence in plan
      order.
    * Bytes: per record, the current file must still carry exactly the
      parsed bytes (drift refuses); one ``tracker_number: <number>``
      line is inserted immediately before the closing frontmatter via
      :func:`draft.frontmatter_insertion`, reusing the line terminator
      of the preceding line (a CRLF record stays CRLF) so every other
      byte is preserved exactly. The completed bytes are re-parsed and
      revalidated: the bound number is present and the schema version,
      record identity, links and every other parsed field are
      unchanged.
    * Approval: a URL-safe base64 JSON token binding the approval
      schema version, the operation (``backfill``), the workspace
      root, tracker root and tracker ID, and the ordered per-record
      bindings — canonical record ID, workspace-relative path,
      assigned number, file mode and the SHA-256 of the exact before
      and after bytes. Deterministic: identical inputs yield the
      identical token.
    * Bound: the selection is refused when it would produce an
      approval token longer than the decoder's bounded length
      (``_MAX_APPROVAL_LEN``) — a preview never hands back a token
      the apply could not decode; split the selection and re-preview.

``apply_backfill(ws, manifest, tracker_root, identifiers, token)``
    Publish one approved backfill under a single ``ws.locked()``;
    returns ``(plan, replayed)`` where ``replayed`` is the tuple of
    record IDs (in plan order) already in the exact approved state and
    ``plan`` describes the approved result. The caller must not
    already hold the lock (flock is not reentrant).

    Decodes the token strictly first (bounded canonical URL-safe
    base64 of strict canonical JSON — sorted keys, compact separators
    — carrying exactly the :func:`_backfill_token` keys and per-change
    bindings with distinct record IDs, paths and numbers; decode
    errors never echo raw token content). Under the lock the explicit
    context is revalidated and the approval's immutable bindings
    (workspace root, tracker root, tracker ID) must still hold. The
    selection is re-resolved through the fresh inventory/graph and
    must still match the approval's bound records bijectively (same
    record IDs and paths).

    Then every item is classified against its current state BEFORE
    any write; a single refusal stops the whole apply with nothing
    written and nothing renumbered:

    * exact approved after state (bytes SHA-256 and mode) with the
      number still resolving uniquely to this record in the graph:
      replay — accepted, nothing written (an interrupted backfill
      retries against the same approved mapping);
    * untouched exact before state (bytes SHA-256 and mode) with the
      number still free (not used by another record/epic and not
      withheld as ambiguous/duplicate): pending — the approved after
      bytes are reconstructed from the current bytes with the same
      approved number (never a new allocation) and must hash to the
      approved after digest;
    * anything else — edited, vanished, reallocated, mode changed,
      number collided or withheld: refused with fresh-preview advice.

    Before any write, if any item is pending, the bound pending
    numbers must still be exactly the next allocation of the one
    shared sequence: ``next_number(inventory, graph)`` plus the
    pending offset, in plan order. This refuses a stale proposal even
    when its number is still free (a later unrelated allocation moved
    the sequence), and reuses the allocator's own gates, so malformed
    inventory, withheld duplicates and ambiguous numbers refuse here
    too. Fully replayed plans write nothing and remain reportable
    after later unrelated allocations.

    Only then are the pending items published one at a time, each a
    compare-and-swap against its approved before snapshot. A CAS
    failure stops the apply with the earlier items published; a retry
    replays them. Nothing outside the selected records is written and
    nothing is staged in Git. Raises :class:`workspace.TrackerError`
    for every refusal.
"""

import base64
import dataclasses
import hashlib
import json
import re
from pathlib import Path

# Sibling modules in the same scripts directory. The explicit activation
# validation, the shared number sequence, the canonical resolver and the
# byte-preserving frontmatter insertion are reused (not mirrored) so the
# backfill gates are exactly the tracker's definitions. TrackerError is
# shared so callers match on one error class (see workspace.py).
from build_context import validate_activation_context
from draft import frontmatter_insertion
from graph import build_graph
from identity import next_number, resolve_record
from records import load_records, parse_record
from workspace import Snapshot, TrackerError

# Approval token schema version and the operation it binds.
_APPROVAL_SCHEMA = 1
_OPERATION = "backfill"

# Bounded length (characters) of an approval token: the legitimate token
# is the compact deterministic JSON document of :func:`_backfill_token`,
# whose size scales with the number of bound changes; the bound refuses
# pathological input before any decoding.
_MAX_APPROVAL_LEN = 262144

# The exact key set :func:`_backfill_token` emits; a decoded token must
# carry exactly these keys (kept in sync with its binding fields).
_APPROVAL_KEYS = frozenset({
    "schema", "operation", "workspace_root", "tracker_root",
    "tracker_id", "changes",
})

# The exact key set of one per-record change binding.
_CHANGE_KEYS = frozenset({
    "record_id", "path", "number", "mode", "before", "after",
})

# Lowercase SHA-256 hex digest shape (the token's before/after fields);
# never echoes the offending value.
_SHA256_RE = re.compile(r"[0-9a-f]{64}")

# The parsed fields a backfilled record must keep unchanged (the exact
# raw bytes and the added tracker_number are the only differences).
_PRESERVED_FIELDS = (
    "schema_version", "kind", "record_id", "delivery_raw",
    "delivery_normalized", "requirements_status", "parent",
    "depends_on", "release_required", "title")

# graph.py and records.py withhold contested tracker numbers with these
# message prefixes ("ambiguous tracker number <n>: <sources>" and
# "duplicate tracker number <n>: <paths>"); the number is absent from
# ``graph.numbers``. identity.py uses the same coupling.
_AMBIGUOUS_NUMBER_PREFIX = "ambiguous tracker number "
_DUPLICATE_NUMBER_PREFIX = "duplicate tracker number "


@dataclasses.dataclass(frozen=True)
class BackfillChange:
    """One proposed additive ``tracker_number`` change; pure preview.

    ``path`` is the absolute in-workspace record path, ``relative`` the
    canonical workspace-relative POSIX path, ``record_id`` and ``number``
    the bound identity and the assigned number of the shared sequence,
    ``expected`` the exact :class:`workspace.Snapshot` (presence plus
    bytes and mode) the change is bound to — the plan-time before state
    at preview, the state it was classified against at apply — and
    ``data`` the exact after bytes.
    """

    path: Path
    relative: str
    record_id: str
    number: int
    expected: Snapshot
    data: bytes


@dataclasses.dataclass(frozen=True)
class BackfillPlan:
    """Immutable result of :func:`plan_backfill`; pure preview.

    ``changes`` is the ordered tuple of :class:`BackfillChange` entries
    (stable inventory order) and ``approval`` the URL-safe base64 JSON
    token described in the module docstring.
    """

    changes: tuple
    approval: str


def _selection(graph, identifiers):
    """Resolve the backfill selection; see the module docstring.

    Shared by preview and apply: a non-empty list/tuple of identifier
    strings, each resolving through :func:`identity.resolve_record` to
    exactly one unambiguous record, no record named twice. The
    previously-numbered refusal is plan-only (apply classifies numbered
    records against the approval instead).
    """
    if isinstance(identifiers, (str, bytes)) \
            or not isinstance(identifiers, (list, tuple)):
        raise TrackerError(
            "identifiers must be a list or tuple of record identifier "
            "strings")
    if not identifiers:
        raise TrackerError(
            "the backfill selection must name at least one record")
    selected = {}
    resolved = []
    for identifier in identifiers:
        if not isinstance(identifier, str) or not identifier:
            raise TrackerError(
                "each backfill identifier must be a non-empty string")
        record = resolve_record(graph, identifier)
        if record.path in selected:
            raise TrackerError(
                f"{record.path}: the selection names this record more "
                f"than once (via {selected[record.path]!r} and "
                f"{identifier!r}); each record is numbered at most once")
        selected[record.path] = identifier
        resolved.append(record)
    return resolved


def _number_contested(graph, number):
    """True when ``number`` is used by another source or withheld.

    Covers a number mapped in ``graph.numbers`` (a record
    ``tracker_number`` or a parsed epic row references it) and a number
    withheld as ambiguous/duplicate (a diagnostic names it;
    ``graph.numbers`` does not carry it).
    """
    if graph.numbers.get(number) is not None:
        return True
    prefixes = (f"{_AMBIGUOUS_NUMBER_PREFIX}{number}:",
                f"{_DUPLICATE_NUMBER_PREFIX}{number}:")
    return any(diagnostic.message.startswith(prefixes)
               for diagnostic in graph.diagnostics)


def _numbered(path, data, number):
    """Exact after bytes: one additive ``tracker_number`` line.

    Parses ``data`` at ``path`` (schema v1 or v2; the version is never
    upgraded), refuses a record that already carries ``tracker_number``
    (backfill never edits a previously numbered input), inserts one
    ``tracker_number: <number>`` line immediately before the closing
    frontmatter ``---`` via :func:`draft.frontmatter_insertion` —
    reusing the line terminator of the line just before it, so every
    other byte (including CRLF) is preserved exactly — and re-parses
    the completed bytes: the bound number must be present and every
    other parsed field (schema version, record identity, links,
    statuses) must be unchanged. Returns the exact after bytes. Pure
    function of its arguments.
    """
    if isinstance(number, bool) or not isinstance(number, int) \
            or number < 1:
        raise TrackerError("number must be a positive integer")
    record = parse_record(path, data)
    if record.tracker_number is not None:
        raise TrackerError(
            f"{path}: the record already carries tracker_number "
            f"{record.tracker_number}; backfill never edits a previously "
            f"numbered record")
    located = frontmatter_insertion(data)
    if located is None:
        raise TrackerError(
            f"{path}: cannot insert tracker_number (no closing "
            f"frontmatter line; the record structure is unexpected)")
    offset, terminator = located
    final = (data[:offset]
             + b"tracker_number: " + str(number).encode("ascii")
             + terminator
             + data[offset:])
    confirmed = parse_record(path, final)
    if confirmed.tracker_number != number:
        raise TrackerError(
            f"{path}: the completed record failed revalidation "
            f"(expected tracker_number {number})")
    for field in _PRESERVED_FIELDS:
        if getattr(confirmed, field) != getattr(record, field):
            raise TrackerError(
                f"{path}: the completed record failed revalidation "
                f"(field {field!r} changed; the schema version, record "
                f"IDs, links and every other byte must stay unchanged)")
    return final


def _backfill_token(ws, activation, changes):
    """The URL-safe base64 JSON approval token; see module docstring.

    Binds the approval schema, the operation, the workspace root,
    tracker root and tracker ID, and the ordered per-record bindings:
    canonical record ID, workspace-relative path, assigned number, file
    mode and the SHA-256 of the exact before and after bytes.
    Deterministic JSON (sorted keys, compact separators); no record
    content and no external state are embedded; identical inputs yield
    the identical token.
    """
    digest = {
        "schema": _APPROVAL_SCHEMA,
        "operation": _OPERATION,
        "workspace_root": str(ws.root),
        "tracker_root": str(activation.root),
        "tracker_id": activation.tracker_id,
        "changes": [
            {"record_id": change.record_id,
             "path": change.relative,
             "number": change.number,
             "mode": change.expected.mode,
             "before": hashlib.sha256(change.expected.data).hexdigest(),
             "after": hashlib.sha256(change.data).hexdigest()}
            for change in changes
        ],
    }
    blob = json.dumps(digest, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(blob).decode("ascii")


def _decode_approval(token):
    """Strictly decode a URL-safe base64 JSON approval token.

    Returns the digest mapping. The token must be bounded ASCII
    URL-safe base64 in canonical form (no stray characters, standard
    padding) of strict canonical JSON (no repeated keys, no
    non-standard constants, and the exact canonical serialization
    :func:`_backfill_token` emits — sorted keys, compact separators)
    carrying exactly the keys :func:`_backfill_token` emits, with the
    expected types: the bound schema version and operation, and an
    ordered ``changes`` list whose entries carry exactly the change
    schema keys — non-empty record ID and path, a positive integer
    number, an integer mode and lowercase SHA-256 ``before``/``after``
    digests that differ — with pairwise distinct record IDs, paths and
    numbers. Every refusal is a :class:`TrackerError` that never echoes
    raw token content.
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
        # character; binascii.Error (also ValueError): invalid
        # base64. Raw token content is never echoed.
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
        raise TrackerError(
            "approval token must be strict JSON") from None
    except RecursionError:
        raise TrackerError(
            "approval token JSON is nested too deeply") from None
    except ValueError as exc:
        # Python's integer digit limit (sys.set_int_max_str_digits) makes
        # the scanner raise a bare ValueError for integers past the
        # limit. The strictness hooks raise TrackerError (a ValueError
        # subclass) with clean messages already, so re-raise those
        # unchanged; never echo any token content.
        if isinstance(exc, TrackerError):
            raise
        raise TrackerError(
            "approval token JSON integer exceeds the decoder's digit "
            "limit") from None
    if not isinstance(parsed, dict):
        raise TrackerError("approval token JSON must be an object")
    # Canonical encoding gate: the JSON text must be exactly the
    # compact sorted-key serialization the token schema emits.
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
    for key in ("workspace_root", "tracker_root", "tracker_id"):
        if not isinstance(parsed[key], str) or not parsed[key]:
            raise TrackerError(
                f"approval token field {key!r} must be a non-empty "
                f"string")

    # -- the ordered per-record change bindings ------------------------
    changes = parsed["changes"]
    if not isinstance(changes, list):
        raise TrackerError(
            "approval token field 'changes' must be a list")
    seen_ids, seen_paths, seen_numbers = set(), set(), set()
    for item in changes:
        if not isinstance(item, dict) or set(item) != _CHANGE_KEYS:
            raise TrackerError(
                "each approval token change must carry exactly the "
                "change schema keys")
        for key in ("record_id", "path"):
            if not isinstance(item[key], str) or not item[key]:
                raise TrackerError(
                    f"approval token change field {key!r} must be a "
                    f"non-empty string")
        number = item["number"]
        if isinstance(number, bool) or not isinstance(number, int) \
                or number < 1:
            raise TrackerError(
                "approval token change field 'number' must be a "
                "positive integer")
        mode = item["mode"]
        if isinstance(mode, bool) or not isinstance(mode, int):
            raise TrackerError(
                "approval token change field 'mode' must be an integer")
        for key in ("before", "after"):
            if not isinstance(item[key], str) \
                    or _SHA256_RE.fullmatch(item[key]) is None:
                raise TrackerError(
                    f"approval token change field {key!r} must be a "
                    f"lowercase SHA-256 hex digest")
        if item["before"] == item["after"]:
            raise TrackerError(
                "approval token change must bind a before state that "
                "differs from the after state")
        if item["record_id"] in seen_ids \
                or item["path"] in seen_paths or number in seen_numbers:
            raise TrackerError(
                "approval token changes must bind distinct record IDs, "
                "paths and numbers")
        seen_ids.add(item["record_id"])
        seen_paths.add(item["path"])
        seen_numbers.add(number)
    return parsed


def plan_backfill(ws, manifest, tracker_root, identifiers):
    """Read-only preview of one additive backfill; see module docstring.

    ``ws`` provides ``root``/``path``/``snapshot`` (a
    :class:`Workspace`); ``manifest``/``tracker_root`` the explicit
    workspace-relative manifest path and tracker root, validated
    against the activation chain; ``identifiers`` the selection. Pure
    read: raises :class:`TrackerError` for every refusal and writes
    nothing.
    """
    for attribute in ("root", "path", "snapshot"):
        if not hasattr(ws, attribute):
            raise TrackerError(
                "workspace must provide root/path/snapshot (a Workspace)")
    activation, root_rel = validate_activation_context(
        ws, manifest, tracker_root)
    inventory = load_records(ws, root_rel)
    graph = build_graph(inventory)

    # -- canonical selection: distinct, unambiguous, unnumbered records
    resolved = _selection(graph, identifiers)
    paths = {record.path for record in resolved}
    ordered = [record for record in inventory.records
               if record.path in paths]
    if len(ordered) != len(paths):
        raise TrackerError(
            "the selection does not resolve to inventory records; "
            "re-preview")
    for record in ordered:
        if record.tracker_number is not None:
            raise TrackerError(
                f"{record.path}: the record already carries "
                f"tracker_number {record.tracker_number}; backfill never "
                f"edits a previously numbered record")

    # -- allocation: the one shared tracker-number sequence ------------
    number = next_number(inventory, graph)
    changes = []
    for record in ordered:
        snapshot = ws.snapshot(record.path)
        if not snapshot.exists:
            raise TrackerError(
                f"{record.path}: record vanished before preview; retry "
                f"the backfill preview")
        if snapshot.data != record.raw:
            raise TrackerError(
                f"{record.path}: record changed since the inventory "
                f"read; retry the backfill preview")
        data = _numbered(record.path, snapshot.data, number)
        changes.append(BackfillChange(
            path=ws.root / record.path,
            relative=record.path,
            record_id=record.record_id,
            number=number,
            expected=snapshot,
            data=data))
        number += 1

    approval = _backfill_token(ws, activation, tuple(changes))
    if len(approval) > _MAX_APPROVAL_LEN:
        # Never hand back a token the apply decoder would refuse; the
        # selection is too large for one approval.
        raise TrackerError(
            "the approval token for this backfill selection would "
            f"exceed the bounded length ({_MAX_APPROVAL_LEN} "
            "characters); split the selection into smaller previews")
    return BackfillPlan(changes=tuple(changes), approval=approval)


def apply_backfill(ws, manifest, tracker_root, identifiers, token):
    """Publish one approved backfill; see module docstring.

    ``ws`` provides ``root``/``path``/``snapshot``/``locked``/
    ``publish`` (a :class:`Workspace`); ``manifest``/``tracker_root``
    the explicit mediated context; ``identifiers`` the previewed
    selection; ``token`` the URL-safe base64 JSON approval token from
    :func:`plan_backfill`. Holds the cooperating lock for the whole
    read-modify-write; the caller must not already hold it (flock is
    not reentrant). Returns ``(plan, replayed)``: ``replayed`` is the
    tuple of record IDs (in plan order) already in the exact approved
    state and nothing was written for them. Raises :class:`TrackerError`
    for every refusal; stale or conflicting state carries fresh-preview
    advice and is never renumbered.
    """
    for attribute in ("root", "path", "snapshot", "locked", "publish"):
        if not hasattr(ws, attribute):
            raise TrackerError(
                "workspace must provide root/path/snapshot/locked/"
                "publish (a Workspace)")
    digest = _decode_approval(token)
    items = digest["changes"]

    with ws.locked():
        # -- explicit context + the approval's immutable bindings -----
        activation, root_rel = validate_activation_context(
            ws, manifest, tracker_root)
        if str(ws.root) != digest["workspace_root"]:
            raise TrackerError(
                "the approval binds a different workspace root; "
                "re-preview in the selected workspace")
        if str(activation.root) != digest["tracker_root"] \
                or activation.tracker_id != digest["tracker_id"]:
            raise TrackerError(
                "the approval binds a different tracker root or "
                "tracker ID; re-preview")

        # -- fresh inventory/graph; the selection must still resolve
        # bijectively to the approval's bound records ------------------
        inventory = load_records(ws, root_rel)
        graph = build_graph(inventory)
        resolved = _selection(graph, identifiers)
        if len(resolved) != len(items):
            raise TrackerError(
                "the backfill selection no longer matches the approval "
                "(a different set of records is named); re-preview")
        by_path = {item["path"]: item for item in items}
        for record in resolved:
            item = by_path.get(record.path)
            if item is None or item["record_id"] != record.record_id:
                raise TrackerError(
                    f"{record.path}: the record named by the selection "
                    f"is not bound by the approval; re-preview")

        # -- classify every item against the current state BEFORE any
        # write; one refusal stops the whole apply ---------------------
        changes = []
        replayed = []
        pending = []
        for item in items:
            relative = item["path"]
            target = ws.root / relative
            snapshot = ws.snapshot(relative)
            if not snapshot.exists:
                raise TrackerError(
                    f"{relative}: the record vanished before apply; "
                    f"refusing without re-allocating; re-preview")
            current = hashlib.sha256(snapshot.data).hexdigest()
            if current == item["after"] and snapshot.mode == item["mode"]:
                # Exact approved already-numbered result: accept the
                # replay only while the number still resolves uniquely
                # to this record (a new collision withholds the number
                # and refuses the replay).
                if graph.numbers.get(item["number"]) \
                        != ("record", relative):
                    raise TrackerError(
                        f"{relative}: the approved number "
                        f"#{item['number']} no longer resolves uniquely "
                        f"to this record (colliding or withheld); "
                        f"refusing without re-allocating; re-preview")
                replayed.append(item["record_id"])
                changes.append(BackfillChange(
                    path=target, relative=relative,
                    record_id=item["record_id"],
                    number=item["number"],
                    expected=snapshot,
                    data=snapshot.data))
            elif current == item["before"] and snapshot.mode == item["mode"]:
                # Untouched exact before state: continue with the same
                # approved number, only while it is still free.
                if _number_contested(graph, item["number"]):
                    raise TrackerError(
                        f"{relative}: the approved number "
                        f"#{item['number']} is no longer free (used or "
                        f"withheld); refusing without re-allocating; "
                        f"re-preview")
                data = _numbered(relative, snapshot.data, item["number"])
                if hashlib.sha256(data).hexdigest() != item["after"]:
                    raise TrackerError(
                        f"{relative}: the approved result no longer "
                        f"reconstructs from the approved before state; "
                        f"re-preview")
                pending.append((target, snapshot, data, item))
                changes.append(BackfillChange(
                    path=target, relative=relative,
                    record_id=item["record_id"],
                    number=item["number"],
                    expected=snapshot,
                    data=data))
            else:
                raise TrackerError(
                    f"{relative}: the record is no longer in the exact "
                    f"approved before or after state (edited, vanished, "
                    f"reallocated or its mode changed); refusing without "
                    f"re-allocating; re-preview")

        # -- shared monotonic rule: before any write, the pending
        # numbers must still be exactly the next allocation of the
        # one shared sequence (``next_number`` plus the pending
        # offset, in plan order). A pending number that is merely
        # free but below a later allocation is a stale proposal; the
        # allocator's own gates also refuse malformed inventory,
        # withheld duplicates and ambiguous numbers here. Replayed
        # items write nothing and are exempt — a fully replayed plan
        # stays reportable after later unrelated allocations.
        if pending:
            base = next_number(inventory, graph)
            for offset, (_target, _snapshot, _data, item) in \
                    enumerate(pending):
                number = item["number"]
                if number != base + offset:
                    raise TrackerError(
                        f"{item['path']}: the approved number "
                        f"#{number} is no longer the next allocation "
                        f"of the shared sequence (expected "
                        f"#{base + offset}); refusing without "
                        f"re-allocating; re-preview")

        # -- every selection and snapshot revalidated: publish one at
        # a time, compare-and-swap against the approved before state.
        for target, snapshot, data, _item in pending:
            ws.publish(target, snapshot, data)
        return (BackfillPlan(changes=tuple(changes), approval=token),
                tuple(replayed))
