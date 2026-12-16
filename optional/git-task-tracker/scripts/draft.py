#!/usr/bin/env python3
"""Draft preview and approved publication for the optional
git-task-tracker skill.

Write-phase slice for the approved ``add`` and ``add-product``
operations (spec: "Query, create, transition, and resume"): one new
standalone v2 record (feature or product), previewed and bound to its
tracker, identities, canonical path and exact bytes before any
publication; the apply slice reconstructs the approved bytes under
the cooperating lock and publishes them with replay semantics. The
explicit ``kind`` argument (default ``feature``) selects the record
kind; the approval token binds the matching operation. No CLI wiring
or tests here.

Contract summary
----------------
``plan_draft(ws, activation, draft, slug, now=None, kind="feature")``
    Pure read-only preview of one draft record; returns a frozen
    :class:`DraftPlan` and raises :class:`workspace.TrackerError` for
    every refusal (the message names the offending path or
    identifier). Pure read: no working-tree, index, lock or
    Git-metadata writes.

    * Destination: the canonical UTC dated filename
      ``YYYYMMDDTHHMMSSZ-<slug>.md`` inside the activated tracker's
      requirements directory. ``slug`` is an explicit kebab-case key
      (ASCII lowercase alphanumeric segments joined by single dashes;
      never rewritten or normalized). A taken name gets the canonical
      collision suffix ``-2``/``-3``/... before ``.md`` — the suffixed
      name stays a canonical requirement filename — and the
      destination is never overwritten: the plan only names a free
      path. ``now`` is None (current UTC) or a datetime; a naive
      datetime reads as UTC, an aware one is converted.
    * Draft contract: the exact draft bytes must parse with
      ``records.parse_record`` at the proposed filename as a schema v2
      standalone ``DRAFT``/``BACKLOG`` record of the explicit ``kind``
      (default ``feature``) with a canonical kind-matching ID that is
      unique across the tracker's current inventory. A product draft
      additionally requires a parseable PRD Feature index and carries
      no parsed epic rows: a new product may have an empty or absent
      Epic index, and every new epic number goes through the shared
      tracker sequence in a later approved edit. An inventory that
      cannot account for its numbers (material diagnostics, unknown
      product epics, ambiguous numbers) refuses allocation via
      ``identity.next_number``.
    * Numbering: the inventory (``records.load_records``), the graph
      (``graph.build_graph``) and the number (``identity.next_number``
      — the one shared tracker sequence) feed
      :func:`numbered_draft`, which inserts one ``tracker_number``
      scalar before the closing frontmatter line — preserving every
      other byte exactly, including CRLF — or accepts a prefilled
      number only when it equals the allocated one. The completed
      bytes are re-parsed and revalidated.
    * Approval: a URL-safe base64 JSON token binding the approval
      schema version, the operation (``add`` for the default feature
      kind, ``add-product`` for a product draft), the workspace root,
      tracker root and tracker ID, the canonical workspace-relative
      record path, both identities and the SHA-256 of the exact final
      bytes. No draft content and no external state are embedded;
      identical inputs yield the identical token.

``numbered_draft(draft, path, number, kind="feature")``
    The reusable, workspace-independent numbering step for later
    apply/debug reuse: parse ``draft`` at ``path`` (any path form;
    only the final component is validated, as in
    ``records.parse_record``), require the v2 standalone
    ``DRAFT``/``BACKLOG`` contract of the explicit ``kind``, bind
    ``number`` (insert it before the closing frontmatter, or accept an
    equal prefill) and revalidate the completed bytes. Returns a
    frozen :class:`NumberedDraft` (parsed record + exact proposed
    bytes). Pure function of its arguments.

``apply_draft(ws, draft, approval, kind="feature")``
    Publish an approved draft under one ``ws.locked()``;
    returns ``(plan, replay)`` where ``replay`` is True when the
    exact approved result already exists. The caller must not
    already hold the lock (flock is not reentrant).

    Decodes the approval token first — strict bounded ASCII
    URL-safe base64 JSON with exactly the known keys/types plus the
    bound schema version and the operation the explicit ``kind``
    binds (a token for the other operation is refused); decode
    errors never echo raw token content. Under the lock the
    activation is reloaded from the workspace and the approval's
    immutable bindings (workspace root, tracker root, tracker ID)
    must still hold. ``ws.path`` must resolve the approved path to a
    direct canonical ``.md`` under the activated tracker's
    requirements directory (the dated filename, schema/state/ID
    contract is revalidated by :func:`numbered_draft`, which also
    reconstructs the exact bytes with the approved number); the
    canonical token is recomputed and must equal the given approval
    before any write. No timestamp is recomputed — the token binds
    the previewed filename.

    Then, from a target snapshot and a fresh inventory:

    * target present with exactly the approved bytes and the
      canonical ID/number uniquely resolving to that path, with the
      number still resolving uniquely to this record in the graph
      (a newly introduced record/epic collision withholds the number
      and refuses the replay): return ``(plan, True)`` (replay) even
      if higher numbers are now used;
    * target present otherwise: refuse a conflict — never a second
      filename, never an overwrite;
    * target absent: require a unique ID and ``next_number`` equal
      to the approved number (recomputed under the lock, so
      contention refuses), create only a missing requirements
      directory if necessary, recheck the target and publish
      compare-and-swap against the original absent snapshot; return
      ``(plan, False)``.

    Nothing outside the canonical record is written and nothing is
    staged in Git. Raises :class:`workspace.TrackerError` for every
    refusal.
"""

import base64
import dataclasses
import datetime
import hashlib
import json
import os
import re
from pathlib import Path, PurePath

# Sibling module in the same scripts directory; the TrackerError type is
# shared so callers match on one error class (see workspace.py).
from activation import load_activation
from graph import build_graph
from identity import next_number
from product_index import parse_product
from records import Record, load_records, parse_record
from workspace import TrackerError

# Approval token schema version; the token binds the operation of the
# explicit draft kind (``add`` for the default feature kind,
# ``add-product`` for a product draft).
_APPROVAL_SCHEMA = 1
_OPERATION_FEATURE = "add"
_OPERATION_PRODUCT = "add-product"

# Bounded length (characters) of an approval token: the legitimate
# token is the compact deterministic JSON document of
# :func:`_approval_token` (well under 1 KB even with long paths); the
# bound refuses pathological input before any decoding.
_MAX_APPROVAL_LEN = 8192

# The exact key set :func:`_approval_token` emits; a decoded token
# must carry exactly these keys (kept in sync with its digest fields).
_APPROVAL_KEYS = frozenset({
    "schema", "operation", "workspace_root", "tracker_root",
    "tracker_id", "path", "record_id", "number", "sha256",
})

# Explicit kebab-case slug: ASCII lowercase alphanumeric segments joined
# by single dashes — the slug shape records.py's canonical requirement
# filename accepts. The slug is never rewritten or normalized.
_SLUG_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


@dataclasses.dataclass(frozen=True)
class NumberedDraft:
    """Exact proposed draft bytes and their parsed record.

    Result of :func:`numbered_draft`; ``record`` is the revalidated
    :class:`records.Record` of ``data``.
    """

    record: Record
    data: bytes


@dataclasses.dataclass(frozen=True)
class DraftPlan:
    """Immutable result of :func:`plan_draft`; pure preview.

    ``path`` is the absolute in-scope destination inside the tracker's
    requirements directory (a free path at preview time; publication
    later revalidates it); ``record_id`` and ``number`` are the bound
    identities; ``data`` the exact bytes to publish; ``approval`` the
    URL-safe base64 JSON token described in the module docstring.
    """

    path: Path
    record_id: str
    number: int
    data: bytes
    approval: str


def _timestamp(now):
    """Canonical UTC stamp ``YYYYMMDDTHHMMSSZ`` for the record filename.

    ``now`` is None (current UTC) or a :class:`datetime.datetime`; a
    naive datetime reads as UTC, an aware one is converted. Sub-second
    precision is not part of the canonical stamp.
    """
    if now is None:
        moment = datetime.datetime.now(datetime.timezone.utc)
    else:
        if not isinstance(now, datetime.datetime):
            raise TrackerError("now must be None or a datetime")
        if now.tzinfo is None or now.tzinfo.utcoffset(now) is None:
            moment = now.replace(tzinfo=datetime.timezone.utc)
        else:
            moment = now.astimezone(datetime.timezone.utc)
    return (f"{moment.year:04d}{moment.month:02d}{moment.day:02d}T"
            f"{moment.hour:02d}{moment.minute:02d}{moment.second:02d}Z")


def frontmatter_insertion(data):
    """Insertion point for ``tracker_number``; see :func:`numbered_draft`.

    Returns ``(offset, terminator)`` where ``offset`` is the byte
    offset of the closing frontmatter ``---`` line's first byte and
    ``terminator`` is the line terminator of the line immediately
    before it (so a CRLF record stays CRLF), or ``None`` when no
    closing line exists. The scan mirrors records.py: the opening
    ``---`` is line 0 (parse_record validated that) and the closing
    line is the next line whose content — one trailing CR tolerated —
    is exactly ``---``.

    Public so the backfill slice (``backfill.py``) can insert the same
    additive line into existing v1/v2 records with the exact same
    byte-preserving semantics.
    """
    if not data.startswith(b"---"):
        return None
    newline = data.find(b"\n")
    if newline < 0:
        return None  # unterminated frontmatter; parse_record refuses
    pos = newline + 1
    while pos < len(data):
        newline = data.find(b"\n", pos)
        line_end = newline if newline >= 0 else len(data)
        line = data[pos:line_end]
        core = line[:-1] if line.endswith(b"\r") else line
        if core == b"---":
            # The preceding line always exists (at least the opening
            # '---' line) and always ends with its terminator.
            before = data[:pos]
            terminator = b"\r\n" if before.endswith(b"\r\n") else b"\n"
            return pos, terminator
        if newline < 0:
            break
        pos = line_end + 1
    return None


def _operation_for_kind(kind):
    """The approval operation bound to an explicit draft kind.

    ``feature`` (the default) binds the ``add`` operation; ``product``
    binds ``add-product``. Any other value is refused — the caller
    must never treat an unknown kind as a default.
    """
    if kind == "feature":
        return _OPERATION_FEATURE
    if kind == "product":
        return _OPERATION_PRODUCT
    raise TrackerError(
        "kind must be 'feature' or 'product' (the explicit draft record "
        "kind; the default is 'feature')")


def _require_draft_record(record, kind):
    """Refuse anything that is not a standalone v2 DRAFT/BACKLOG record
    of the requested kind.

    The canonical kind-matching ID shape is already enforced by
    ``records.parse_record``; this gate adds the draft-creation
    contract (spec: "First persistence is ``DRAFT`` / ``BACKLOG`` in
    requirements schema v2"; standalone — PRD linkage is a separate
    approved edit). A product draft additionally requires a parseable
    PRD Feature index (``product_index.parse_product``) and carries no
    parsed epic rows: a new product may have an empty or absent Epic
    index, and every new epic number must go through the shared
    tracker sequence in a later approved edit.
    """
    path = record.path
    operation = _operation_for_kind(kind)
    if record.schema_version != 2:
        raise TrackerError(
            f"{path}: a new tracker record requires "
            f"requirements_schema_version 2 (first persistence is "
            f"DRAFT/BACKLOG in v2)")
    if record.kind != kind:
        raise TrackerError(
            f"{path}: {operation} drafts only create {kind} records "
            f"(found kind {record.kind!r})")
    if record.parent != "none":
        raise TrackerError(
            f"{path}: {operation} drafts only create standalone {kind} "
            f"records (parent_product {record.parent}); PRD linkage is "
            f"a separate approved edit")
    if record.requirements_status != "DRAFT":
        raise TrackerError(
            f"{path}: a new tracker record must start DRAFT (found "
            f"{record.requirements_status})")
    if record.delivery_normalized != "BACKLOG":
        raise TrackerError(
            f"{path}: a new tracker record must start BACKLOG (found "
            f"{record.delivery_normalized})")
    if kind == "product":
        # Parseable Feature index: parse_product refuses a missing,
        # duplicated or malformed index (its diagnostics carry the
        # path and line number). Epic rows are refused: the new
        # product's Epic index stays empty or absent here, so no
        # arbitrary epic number is imported into the shared sequence.
        index = parse_product(record)
        if index.epics:
            raise TrackerError(
                f"{path}: a new product draft must not carry epic rows "
                f"(found {len(index.epics)} parsed); a new product may "
                f"have an empty or absent Epic index, and new epic "
                f"numbers go through the shared tracker sequence in a "
                f"later approved edit")


def numbered_draft(draft, path, number, kind="feature"):
    """Bind ``number`` to ``draft`` at ``path``; exact proposed bytes.

    Parses ``draft`` with :func:`records.parse_record` at ``path``,
    requires the standalone v2 ``DRAFT``/``BACKLOG`` contract of the
    explicit ``kind`` (default ``feature``; see
    :func:`_require_draft_record`), then inserts one
    ``tracker_number: <number>`` line immediately before the closing
    frontmatter ``---`` — reusing the line terminator of the line just
    before it, so every other byte (including CRLF) is preserved
    exactly. A draft that already carries ``tracker_number`` is
    accepted only when it equals ``number``; those bytes stay
    untouched. The completed bytes are re-parsed and revalidated
    before returning. Returns a :class:`NumberedDraft`. Pure
    function of its arguments; raises :class:`TrackerError` with the
    path for every refusal.
    """
    if not isinstance(draft, bytes):
        raise TrackerError("draft must be the exact record bytes")
    if isinstance(path, bool) or not isinstance(path, (str, os.PathLike)):
        raise TrackerError("record path must be a string or path")
    path_text = os.fspath(path)
    if not isinstance(path_text, str) or not path_text or "\0" in path_text:
        raise TrackerError(f"{path!r}: invalid record path")
    if isinstance(number, bool) or not isinstance(number, int) \
            or number < 1:
        raise TrackerError("number must be a positive integer")
    _operation_for_kind(kind)

    record = parse_record(path_text, draft)
    _require_draft_record(record, kind)

    if record.tracker_number is not None:
        # Prefilled: accepted only when it equals the allocated number.
        if record.tracker_number != number:
            raise TrackerError(
                f"{path_text}: the draft already carries tracker_number "
                f"{record.tracker_number}; it is accepted only when "
                f"equal to the allocated number {number} (never "
                f"overwritten)")
        final = draft
    else:
        located = frontmatter_insertion(draft)
        if located is None:
            raise TrackerError(
                f"{path_text}: cannot insert tracker_number (no closing "
                f"frontmatter line; the record structure is unexpected)")
        offset, terminator = located
        final = (draft[:offset]
                 + b"tracker_number: " + str(number).encode("ascii")
                 + terminator
                 + draft[offset:])

    # Revalidate the completed bytes: they must parse at the proposed
    # filename, carry the bound number and keep the record identity.
    confirmed = parse_record(path_text, final)
    if confirmed.tracker_number != number \
            or confirmed.record_id != record.record_id:
        raise TrackerError(
            f"{path_text}: the completed draft failed revalidation "
            f"(expected {record.record_id} with tracker_number "
            f"{number})")
    _require_draft_record(confirmed, kind)
    return NumberedDraft(record=confirmed, data=final)


def _approval_token(ws, activation, relative, record_id, number, final,
                    operation):
    """The URL-safe base64 JSON approval token; see module docstring.

    Binds the approval schema, the operation, the workspace root,
    tracker root and tracker ID, the canonical workspace-relative
    record path, both identities and the SHA-256 of the exact final
    bytes. Deterministic JSON (sorted keys, compact separators); no
    draft content and no external state.
    """
    digest = {
        "schema": _APPROVAL_SCHEMA,
        "operation": operation,
        "workspace_root": str(ws.root),
        "tracker_root": str(activation.root),
        "tracker_id": activation.tracker_id,
        "path": relative,
        "record_id": record_id,
        "number": number,
        "sha256": hashlib.sha256(final).hexdigest(),
    }
    blob = json.dumps(digest, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(blob).decode("ascii")


def _decode_approval(approval, operation):
    """Strictly decode a URL-safe base64 JSON approval token.

    Returns the digest mapping. The token must be bounded ASCII
    URL-safe base64 in canonical form (no stray characters, standard
    padding) of a strict JSON object (no repeated keys, no
    non-standard constants) carrying exactly the keys
    :func:`_approval_token` emits, with the expected types, the bound
    schema version and the given operation (the caller passes the
    operation its explicit kind binds — a token for the other
    operation is refused). Every refusal is a
    :class:`TrackerError` that never echoes raw token content.
    """
    if not isinstance(approval, str) or not approval:
        raise TrackerError("approval token must be a non-empty string")
    if len(approval) > _MAX_APPROVAL_LEN:
        raise TrackerError(
            f"approval token exceeds the bounded length "
            f"({_MAX_APPROVAL_LEN} characters)")
    try:
        blob = base64.urlsafe_b64decode(approval.encode("ascii"))
    except ValueError:
        # UnicodeEncodeError (subclass of ValueError): non-ASCII
        # character; binascii.Error (also ValueError): invalid
        # base64. Raw token content is never echoed.
        raise TrackerError(
            "approval token must be URL-safe base64") from None
    if base64.urlsafe_b64encode(blob).decode("ascii") != approval:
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
    if not isinstance(parsed, dict):
        raise TrackerError("approval token JSON must be an object")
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
            or parsed["operation"] != operation:
        raise TrackerError(
            f"approval token operation must be {operation!r}")
    for key in ("workspace_root", "tracker_root", "tracker_id",
                "path", "record_id", "sha256"):
        if not isinstance(parsed[key], str) or not parsed[key]:
            raise TrackerError(
                f"approval token field {key!r} must be a non-empty "
                f"string")
    number = parsed["number"]
    if isinstance(number, bool) or not isinstance(number, int):
        raise TrackerError(
            "approval token field 'number' must be an integer")
    return parsed


def plan_draft(ws, activation, draft, slug, now=None, kind="feature"):
    """Read-only preview of one draft record; see module docstring.

    ``ws`` provides ``root``/``path``/``snapshot`` (a
    :class:`Workspace`); ``activation`` provides ``root``/
    ``tracker_id`` (an :class:`Activation`); ``draft`` is the exact
    proposed record bytes; ``slug`` the explicit kebab-case destination
    slug; ``now`` None (current UTC) or a datetime for the canonical
    filename stamp; ``kind`` the explicit record kind (``feature``
    default, or ``product`` for an ``add-product`` draft). Pure read;
    raises :class:`TrackerError` for every refusal.
    """
    operation = _operation_for_kind(kind)
    for attribute in ("root", "path", "snapshot"):
        if not hasattr(ws, attribute):
            raise TrackerError(
                "workspace must provide root/path/snapshot (a Workspace)")
    for attribute in ("root", "tracker_id"):
        if not hasattr(activation, attribute):
            raise TrackerError(
                "activation must provide root/tracker_id (an Activation)")
    if isinstance(activation.root, bool) \
            or not isinstance(activation.root, (str, os.PathLike)) \
            or not str(activation.root).strip():
        raise TrackerError("activation.root must be a non-empty path")
    if not isinstance(activation.tracker_id, str) \
            or not activation.tracker_id:
        raise TrackerError("activation.tracker_id must be a non-empty "
                           "string")
    if not isinstance(draft, bytes):
        raise TrackerError("draft must be the exact record bytes")
    if not isinstance(slug, str) or _SLUG_RE.fullmatch(slug) is None:
        raise TrackerError(
            "slug must be kebab-case: ASCII lowercase alphanumeric "
            "segments joined by single dashes (for example "
            "'my-feature'); it is never rewritten")

    # -- destination: canonical dated filename, collision suffix, no overwrite
    requirements_dir = ws.path(
        PurePath(str(activation.root)) / "requirements", kind="dir")
    stem = _timestamp(now) + "-" + slug
    candidate = requirements_dir / (stem + ".md")
    suffix = 2
    while ws.snapshot(candidate).exists:
        # Canonical collision suffix before ".md"; the suffixed stem
        # stays a canonical requirement filename. The plan only names
        # a free destination — it never overwrites.
        candidate = requirements_dir / (f"{stem}-{suffix}.md")
        suffix += 1
    relative = candidate.relative_to(ws.root).as_posix()

    # -- draft contract at the proposed filename ------------------------
    record = parse_record(relative, draft)
    _require_draft_record(record, kind)

    # -- allocation: the one shared tracker-number sequence --------------
    inventory = load_records(ws, activation.root)
    graph = build_graph(inventory)
    # next_number refuses any material inventory diagnostic, so once it
    # returns the inventory is clean and graph.by_id holds every valid
    # record ID (withheld ambiguous IDs already refused allocation).
    number = next_number(inventory, graph)

    existing = graph.by_id.get(record.record_id)
    if existing is not None:
        raise TrackerError(
            f"{relative}: record ID {record.record_id} is already used "
            f"by {existing.path}; a new record needs a unique ID")

    numbered = numbered_draft(draft, relative, number, kind)

    approval = _approval_token(ws, activation, relative,
                               numbered.record.record_id, number,
                               numbered.data, operation)
    return DraftPlan(path=candidate,
                     record_id=numbered.record.record_id,
                     number=number,
                     data=numbered.data,
                     approval=approval)


def apply_draft(ws, draft, approval, kind="feature"):
    """Publish one approved draft; see module docstring.

    ``ws`` provides ``root``/``path``/``snapshot``/``locked``/
    ``publish`` (a :class:`Workspace`); ``draft`` the exact proposed
    record bytes as previewed; ``approval`` the URL-safe base64 JSON
    token from :func:`plan_draft` for the same explicit ``kind``
    (default ``feature``). Holds the cooperating lock for the whole
    read-modify-write; the caller must not already hold it (flock is
    not reentrant). Returns ``(plan, replay)``: ``replay`` is True
    when the exact approved result already exists and nothing was
    written. Raises :class:`TrackerError` for every refusal.
    """
    operation = _operation_for_kind(kind)
    for attribute in ("root", "path", "snapshot", "locked", "publish"):
        if not hasattr(ws, attribute):
            raise TrackerError(
                "workspace must provide root/path/snapshot/locked/"
                "publish (a Workspace)")
    if not isinstance(draft, bytes):
        raise TrackerError("draft must be the exact record bytes")
    digest = _decode_approval(approval, operation)
    relative = digest["path"]
    record_id = digest["record_id"]
    number = digest["number"]

    with ws.locked():
        # -- reload the activation from the workspace (never an assumed
        # root) and require the approval's immutable bindings.
        activation = load_activation(ws)
        if str(ws.root) != digest["workspace_root"]:
            raise TrackerError(
                "the approval binds a different workspace root; "
                "re-preview in the selected workspace")
        if str(activation.root) != digest["tracker_root"] \
                or activation.tracker_id != digest["tracker_id"]:
            raise TrackerError(
                "the approval binds a different tracker root or "
                "tracker ID; re-preview")

        # -- destination: the approved path must resolve to a direct
        # canonical .md under the activated tracker's requirements
        # directory (dated filename, schema, state and ID contract are
        # revalidated by numbered_draft below).
        requirements_candidate = (PurePath(str(activation.root))
                                  / "requirements")
        requirements_dir = ws.path(requirements_candidate, kind="dir")
        target = ws.path(relative)
        if target.parent != requirements_dir:
            raise TrackerError(
                f"{relative}: the approved record path must be a "
                f"direct .md file under the tracker's requirements "
                f"directory")
        if target.relative_to(ws.root).as_posix() != relative:
            raise TrackerError(
                f"{relative}: the approved record path is not the "
                f"canonical workspace-relative path; re-preview")

        # -- reconstruct the exact approved bytes with the approved
        # number and rebind the approval; nothing is written until
        # the canonical token matches.
        numbered = numbered_draft(draft, relative, number, kind)
        if numbered.record.record_id != record_id:
            raise TrackerError(
                f"{relative}: the draft carries a different record ID "
                f"than the approval binds; re-preview")
        expected = _approval_token(ws, activation, relative,
                                   numbered.record.record_id, number,
                                   numbered.data, operation)
        if expected != approval:
            raise TrackerError(
                f"{relative}: the draft bytes or bindings no longer "
                f"match the approval; re-preview (a fresh plan is "
                f"required)")
        plan = DraftPlan(path=target, record_id=record_id,
                         number=number, data=numbered.data,
                         approval=approval)

        # -- current state: target snapshot and fresh inventory.
        target_snapshot = ws.snapshot(target)
        inventory = load_records(ws, activation.root)
        graph = build_graph(inventory)

        if target_snapshot.exists:
            if target_snapshot.data != numbered.data:
                raise TrackerError(
                    f"{target}: the approved record path already "
                    f"holds different bytes; refusing to overwrite; "
                    f"re-preview")
            resolved = graph.by_id.get(record_id)
            if resolved is not None and resolved.path == relative \
                    and resolved.tracker_number == number \
                    and graph.numbers.get(number) == ("record", relative):
                # Exact approved result: replay, even if higher
                # numbers are now used elsewhere. The number must
                # still resolve uniquely to this record: a record or
                # epic row that now collides with it withholds the
                # number from graph.numbers, which refuses the replay
                # until the collision is reconciled.
                return (plan, True)
            raise TrackerError(
                f"{relative}: the record ID/number does not uniquely "
                f"resolve to the approved path in the current "
                f"inventory; refusing; re-preview")

        # -- truly absent: the identity must still be unique and the
        # approved number must still be the next allocatable number
        # (recomputed under the lock, so contention refuses instead
        # of publishing a colliding number).
        existing = graph.by_id.get(record_id)
        if existing is not None:
            raise TrackerError(
                f"{relative}: record ID {record_id} is already used "
                f"by {existing.path}; a new record needs a unique ID")
        if next_number(inventory, graph) != number:
            raise TrackerError(
                f"{relative}: tracker number {number} is no longer "
                f"the next allocatable number; re-preview (the "
                f"approved bytes keep their bound number)")

        # -- create only the missing requirements directory, if
        # needed, then recheck the target.
        if not os.path.lexists(requirements_dir):
            try:
                os.mkdir(requirements_dir)
            except FileExistsError:
                pass  # appeared concurrently; revalidated below
            except OSError as exc:
                raise TrackerError(
                    f"{requirements_dir}: cannot create the missing "
                    f"requirements directory: {exc}") from exc
            requirements_dir = ws.path(requirements_candidate,
                                       kind="dir")
        if ws.snapshot(target).exists:
            raise TrackerError(
                f"{target}: appeared since the approval preview; "
                f"refusing to publish; re-run apply with the same "
                f"approval")

        # -- publish compare-and-swap against the original absent
        # snapshot; publish revalidates the boundary and the target
        # state again before the atomic step.
        ws.publish(target, target_snapshot, numbered.data)
        return (plan, False)
