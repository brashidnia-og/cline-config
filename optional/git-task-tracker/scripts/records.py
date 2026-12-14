#!/usr/bin/env python3
"""Structural record parser and inventory for the optional git-task-tracker skill.

Foundation slice for AC-04 (adopt existing records in place), AC-08
(mixed valid/malformed records, literal and quoted delivery values) and
AC-15 (mixed v1/v2 fixtures). Structural only: this module reads and
classifies records. It never writes, never builds a dependency graph,
never renders a board, never parses PRD feature/epic indexes, and
applies no semantic gating to ordinary metadata beyond the documented
frontmatter contract.

Contract summary
----------------
``parse_record(path, data)``
    Parse one requirement record from exact bytes and return a frozen
    :class:`Record`. Validates:

    * the canonical UTC dated filename
      ``YYYYMMDDTHHMMSSZ-kebab-case-slug.md`` (real UTC timestamp with
      ASCII digits only, ASCII lowercase alphanumeric slug segments
      joined by single dashes; the whole final path component must
      match, with no trailing newline);
    * flat v1/v2 frontmatter opening and closing with ``---``: the
      required keys ``requirements_schema_version`` (bare ``1``/``2``
      only), ``kind`` (``feature``/``product``), ``id`` (kind-matching
      alphanumeric ``FEATURE-``/``PRODUCT-`` key),
      ``requirements_status`` (``DRAFT``/``READY``/``SUPERSEDED``),
      ``delivery_status`` (the schema's vocabulary, literal or quoted),
      and ``parent_product`` (``none`` or a ``PRODUCT-`` key; products
      must be ``none``); plus the additive optional keys
      ``tracker_number`` (bare positive integer, valid on v1 and v2),
      ``depends_on`` (inline feature-ID list or YAML block list;
      ``[]`` is an explicit empty declaration and absence stays
      ``None``) and ``release_required`` (bare ``true``/``false``, v2
      only, required for a READY v2 feature). Ordinary blank and
      comment lines are inert inside frontmatter; block list values
      are valid only for ``depends_on``;
    * exactly one real ``## Delivery tracking`` section (an ATX level-2
      heading outside fenced code blocks; fences are tracked by
      delimiter character and run length, so ``###`` subsections,
      fenced mentions and literal headings inside Markdown code do
      not count);
    * status combinations the vocabulary defines: a development-stage
      delivery status (``READY FOR DEVELOPMENT``, ``IN DEVELOPMENT``,
      ``READY FOR REVIEW``, ``TESTING``, ``READY FOR RELEASE``) requires
      ``requirements_status: READY``; ``COMPLETE`` is not valid on a
      ``DRAFT`` requirement; ``BACKLOG`` (the v1 ``DEFINING`` spelling
      normalizes to it) is not valid on a ``READY`` requirement; and a
      v2 feature in ``READY FOR RELEASE`` additionally requires
      ``release_required: true``. ``DRAFT``/``BLOCKED`` and v2
      ``DRAFT``/``CLOSED`` stay valid.

    v1 delivery aliases are normalized at the read boundary
    (``DEFINING`` -> ``BACKLOG``, ``READY TO BUILD`` ->
    ``READY FOR DEVELOPMENT``, ``IN PROGRESS`` -> ``IN DEVELOPMENT``);
    the record keeps the raw spelling in ``delivery_raw`` and never
    rewrites bytes. A v1 record needs no tracker additions; no defaults
    are invented. Unknown ordinary frontmatter keys are accepted and
    preserved via the record's raw bytes (no semantic gating).

    Raises :class:`TrackerError` whose message carries the record path
    for: malformed or duplicate frontmatter keys (a line number only —
    never the raw line text), missing or empty required keys, invalid
    IDs, invalid status values or combinations, unsupported schema
    versions, invalid ``depends_on`` entries, missing/duplicate
    delivery-tracking sections, and non-UTF-8 or non-bytes input.
    Errors never echo raw malformed frontmatter lines or opaque
    invalid field contents; path plus key/line number plus expectation
    is sufficient. The filename check uses only the final path
    component; Git/workspace boundary validation is the caller's
    (``Workspace.path``) responsibility.

``load_records(workspace, tracker_root)``
    Inventory ``<tracker_root>/requirements`` of a :class:`Workspace`
    (resolved through ``workspace.path(..., kind='dir')`` and read
    through ``workspace.snapshot``). Returns a frozen :class:`Inventory`
    with:

    * ``records``: the valid, unambiguous records in stable ascending
      filename order (dated filename ascending, filename as tie-breaker);
    * ``diagnostics``: per-entry problems for record-shaped (``.md``)
      entries — workspace boundary refusals (symlink, nested, wrong
      type), unsafe entries and malformed documents — in filename
      order, then one flag per duplicate canonical ID or assigned
      tracker number listing every colliding path. Dotfiles and
      non-Markdown support files are out of scope for the inventory
      and never produce diagnostics.

    Ambiguous records (duplicate canonical ID or duplicate assigned
    tracker number) are omitted from ``records`` — their flags carry the
    paths. A missing or empty requirements directory yields an empty
    inventory with no diagnostics; directory-level refusals (wrong
    type, escape, symlink, ignored destination, nested boundary) and
    per-entry problems become diagnostics instead of exceptions. The
    function raises :class:`TrackerError` only for invalid arguments.
    Reads are pure: no working-tree, index or Git-metadata writes.
"""

import dataclasses
import datetime
import os
import re
from pathlib import Path, PurePath

# Sibling module in the same scripts directory; the TrackerError type is
# shared so callers match on one error class (see workspace.py).
from workspace import TrackerError

# Canonical dated requirement filename: real UTC stamp, kebab-case slug.
# ASCII digit classes only (never \d, which also matches non-ASCII
# decimal digits) and whole-component matching via fullmatch (never a
# trailing-newline-tolerant $).
_FILENAME_RE = re.compile(
    r"([0-9]{8}T[0-9]{6}Z)-([a-z0-9]+(?:-[a-z0-9]+)*)\.md")
_TIME_FORMAT = "%Y%m%dT%H%M%SZ"

# Flat frontmatter: "key" then ":" then the rest of the line.
_KEY_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_-]*):(.*)$")

# A YAML block list sequence item: an optional-indent dash followed by
# whitespace and a value, or a bare dash (an empty/null entry).
_BLOCK_ITEM_RE = re.compile(r"^[ \t]*-(?:[ \t]+(.*))?$")

# Current alphanumeric record keys (uppercase segments, dash-joined).
_FEATURE_ID_RE = re.compile(r"^FEATURE-[A-Z0-9]+(?:-[A-Z0-9]+)*$")
_PRODUCT_ID_RE = re.compile(r"^PRODUCT-[A-Z0-9]+(?:-[A-Z0-9]+)*$")

# The canonical section heading (ATX level 2, outside code fences).
_DELIVERY_HEADING_RE = re.compile(r"^##[ \t]+Delivery tracking[ \t]*$")
# The document title (first real ATX level-1 heading).
_TITLE_HEADING_RE = re.compile(r"^#[ \t]+(.*)$")
# A code fence opening line: three or more backticks or tildes, with an
# optional (ignored) info string.
_FENCE_OPEN_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})(.*)$")

_NUMERIC_RE = re.compile(r"^[0-9]+$")

# v1 delivery vocabulary -> canonical (v2) delivery status.
_V1_DELIVERY = {
    "DEFINING": "BACKLOG",
    "READY TO BUILD": "READY FOR DEVELOPMENT",
    "IN PROGRESS": "IN DEVELOPMENT",
    "READY FOR REVIEW": "READY FOR REVIEW",
    "TESTING": "TESTING",
    "COMPLETE": "COMPLETE",
    "BLOCKED": "BLOCKED",
}

# Requirements schema v2 delivery vocabulary (the nine canonical
# strings); normalization is the identity.
_V2_DELIVERY = {
    "BACKLOG": "BACKLOG",
    "READY FOR DEVELOPMENT": "READY FOR DEVELOPMENT",
    "IN DEVELOPMENT": "IN DEVELOPMENT",
    "READY FOR REVIEW": "READY FOR REVIEW",
    "TESTING": "TESTING",
    "READY FOR RELEASE": "READY FOR RELEASE",
    "CLOSED": "CLOSED",
    "BLOCKED": "BLOCKED",
    "COMPLETE": "COMPLETE",
}

_REQUIREMENTS_STATUSES = frozenset({"DRAFT", "READY", "SUPERSEDED"})

# Delivery states the vocabulary defines as requiring requirements
# READY ("Requirements are READY and the feature can be considered for
# development" and the downstream development states).
_DEVELOPMENT_STAGE_DELIVERY = frozenset({
    "READY FOR DEVELOPMENT",
    "IN DEVELOPMENT",
    "READY FOR REVIEW",
    "TESTING",
    "READY FOR RELEASE",
})

_REQUIRED_KEYS = ("requirements_schema_version", "kind", "id",
                  "requirements_status", "delivery_status",
                  "parent_product")


@dataclasses.dataclass(frozen=True)
class Diagnostic:
    """One structural diagnostic: the offending path and the reason.

    ``path`` is the record path for parse failures and entry problems,
    or the first colliding path for a duplicate flag; the full set of
    colliding paths is listed in ``message``.
    """

    path: str
    message: str


@dataclasses.dataclass(frozen=True)
class Inventory:
    """Result of :func:`load_records` (see the module docstring)."""

    records: tuple
    diagnostics: tuple


@dataclasses.dataclass(frozen=True)
class Record:
    """One parsed requirement record; every value derives from ``raw``.

    Fields:

    ``path``
        Record path as given to the parser. ``load_records`` supplies
        workspace-relative POSIX paths; direct callers choose the form
        (only the final component is used for filename validation).
    ``raw``
        Exact file bytes, never normalized or rewritten.
    ``schema_version``
        ``1`` or ``2``.
    ``kind``
        ``feature`` or ``product``.
    ``record_id``
        Canonical alphanumeric ID (``FEATURE-...``/``PRODUCT-...``).
    ``delivery_raw``
        Delivery status spelling as written (surrounding quotes
        removed, legacy spelling preserved).
    ``delivery_normalized``
        Canonical delivery status; v1 aliases mapped to the v2
        vocabulary (``DEFINING`` -> ``BACKLOG`` etc.).
    ``requirements_status``
        ``DRAFT``, ``READY`` or ``SUPERSEDED``.
    ``parent``
        ``none`` (standalone) or a ``PRODUCT-`` ID.
    ``depends_on``
        Tuple of ``FEATURE-`` IDs from an inline list or a YAML block
        list; ``()`` is an explicit empty declaration (``depends_on:
        []``) and ``None`` means absent (eligibility undecidable). No
        default is invented.
    ``tracker_number``
        Positive integer or ``None`` (additive on v1 and v2).
    ``release_required``
        Boolean or ``None``; required for a READY v2 feature, where a
        missing flag is never defaulted.
    ``title``
        First real ``#`` heading text, or ``None`` when absent.
    """

    path: str
    raw: bytes
    schema_version: int
    kind: str
    record_id: str
    delivery_raw: str
    delivery_normalized: str
    requirements_status: str
    parent: str
    depends_on: tuple | None
    tracker_number: int | None
    release_required: bool | None
    title: str | None


def _unquote(value):
    """Strip one matching pair of surrounding quotes; else literal."""
    if (len(value) >= 2 and value[0] == value[-1]
            and value[0] in ("'", '"')):
        return value[1:-1]
    return value


def _validate_filename(path_text, name):
    # fullmatch: the whole component must match; a trailing newline or
    # any other stray character is refused (a '$'-anchored match would
    # tolerate one trailing newline).
    match = _FILENAME_RE.fullmatch(name)
    if not match:
        raise TrackerError(
            f"{path_text}: not a canonical requirement filename "
            f"(expected YYYYMMDDTHHMMSSZ-kebab-case-slug.md)")
    try:
        datetime.datetime.strptime(match.group(1), _TIME_FORMAT)
    except ValueError:
        raise TrackerError(
            f"{path_text}: filename timestamp {match.group(1)!r} is not a "
            f"valid UTC date/time") from None


def _split_frontmatter(lines, path_text):
    """Return (fields, body_start) for the flat frontmatter block.

    Values are kept raw (quotes included). Ordinary blank and comment
    lines are inert inside frontmatter: they neither become fields nor
    interrupt a block list. A key whose value is empty collects the
    following YAML block list items (``- entry`` lines, indented or at
    top level) into a list value; with no items the value stays an
    empty string. Duplicate keys and malformed lines are refused with
    the path and the 1-based line number only — the raw line text is
    never echoed.
    """
    if not lines or lines[0] != "---":
        raise TrackerError(
            f"{path_text}: missing YAML frontmatter (the record must open "
            f"with a '---' line)")
    end = None
    for index in range(1, len(lines)):
        if lines[index] == "---":
            end = index
            break
    if end is None:
        raise TrackerError(
            f"{path_text}: unterminated YAML frontmatter (missing closing "
            f"'---')")
    fields = {}
    pending = None        # key with an empty value awaiting block items
    pending_items = []
    for index in range(1, end):
        line = lines[index]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            # Ordinary blank/comment line: inert, block list survives.
            continue
        if pending is not None:
            item = _BLOCK_ITEM_RE.match(line)
            if item:
                pending_items.append("" if item.group(1) is None
                                     else item.group(1).strip(" \t"))
                continue
            # Not a sequence item: the block ends here and this line is
            # processed as an ordinary frontmatter line.
            fields[pending] = list(pending_items) if pending_items else ""
            pending = None
            pending_items = []
        match = _KEY_RE.match(line)
        if not match:
            raise TrackerError(
                f"{path_text}: malformed frontmatter line {index + 1} "
                f"(expected 'key: value')")
        key, rest = match.group(1), match.group(2)
        if rest and rest[0] not in " \t":
            raise TrackerError(
                f"{path_text}: malformed frontmatter line {index + 1} "
                f"(expected 'key: value'; a space or tab must follow "
                f"the colon)")
        if key in fields:
            raise TrackerError(
                f"{path_text}: duplicate frontmatter key {key!r}")
        if rest.strip(" \t"):
            fields[key] = rest.strip(" \t")
        else:
            pending = key
            pending_items = []
    if pending is not None:
        fields[pending] = list(pending_items) if pending_items else ""
    return fields, end + 1


def _required(fields, key, path_text):
    if key not in fields:
        raise TrackerError(
            f"{path_text}: missing frontmatter key {key!r}")
    value = fields[key]
    if not value:
        raise TrackerError(
            f"{path_text}: frontmatter key {key!r} is empty")
    return value


def _open_fence(line):
    """Return ``(char, length)`` for a code fence opening line, or None.

    A fence opens on three or more backticks or tildes (optionally
    indented, with an ignored info string).
    """
    match = _FENCE_OPEN_RE.match(line)
    if match is None:
        return None
    marker = match.group(1)
    return (marker[0], len(marker))


def _closes_fence(line, char, length):
    """True when ``line`` closes a fence opened as ``(char, length)``.

    The closing delimiter uses the same character with an equal or
    longer run and may carry trailing spaces/tabs only. A shorter run,
    a different character, or trailing content is fence content, not a
    closing delimiter.
    """
    body = line.lstrip(" \t")
    run = 0
    while run < len(body) and body[run] == char:
        run += 1
    if run < length:
        return False
    rest = body[run:]
    return rest == "" or rest.strip(" \t") == ""


def _scan_body(lines, start):
    """Count real delivery headings and find the title, outside fences.

    Code fences are tracked by delimiter character and run length
    (never by toggling on every backtick/tilde line), so literal
    headings inside Markdown code cannot count.
    """
    headings = 0
    title = None
    fence = None  # (char, length) of the open code fence, else None
    for index in range(start, len(lines)):
        line = lines[index]
        if fence is not None:
            if _closes_fence(line, fence[0], fence[1]):
                fence = None
            continue
        opened = _open_fence(line)
        if opened is not None:
            fence = opened
            continue
        if _DELIVERY_HEADING_RE.match(line):
            headings += 1
        if title is None:
            match = _TITLE_HEADING_RE.match(line)
            if match:
                title = match.group(1).rstrip()
    return headings, title


def parse_record(path, data):
    """Parse one requirement record; see the module docstring.

    ``path`` may be a string or path-like (any form; only the final
    component is validated and the value is stored on the record).
    ``data`` must be the exact file bytes. Raises :class:`TrackerError`
    carrying the path for every structural violation.
    """
    if isinstance(path, bool) or not isinstance(path, (str, os.PathLike)):
        raise TrackerError("record path must be a string or path")
    path_text = os.fspath(path)
    if not isinstance(path_text, str) or not path_text or "\0" in path_text:
        raise TrackerError(f"{path!r}: invalid record path")
    if not isinstance(data, bytes):
        raise TrackerError(f"{path_text}: record data must be bytes")

    name = path_text.rsplit("/", 1)[-1]
    _validate_filename(path_text, name)

    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise TrackerError(
            f"{path_text}: record is not valid UTF-8") from None
    # One trailing carriage return per line is tolerated (CRLF records);
    # the raw bytes on the record are preserved untouched.
    lines = [line[:-1] if line.endswith("\r") else line
             for line in text.split("\n")]

    fields, body_start = _split_frontmatter(lines, path_text)

    # Strict flat contract: block list values are valid only for
    # depends_on; every other frontmatter key stays a flat scalar.
    for key, value in fields.items():
        if key != "depends_on" and not isinstance(value, str):
            raise TrackerError(
                f"{path_text}: frontmatter key {key!r} must be a scalar "
                f"value (block lists are only valid for depends_on)")

    # -- schema version: bare 1 or 2 only ------------------------------
    raw_schema = fields.get("requirements_schema_version")
    if raw_schema is None:
        raise TrackerError(
            f"{path_text}: missing frontmatter key "
            f"'requirements_schema_version'")
    if raw_schema not in ("1", "2"):
        raise TrackerError(
            f"{path_text}: unsupported requirements_schema_version "
            f"(supported: bare 1 or 2)")
    schema_version = int(raw_schema)

    # -- kind and ID ----------------------------------------------------
    kind = _unquote(_required(fields, "kind", path_text))
    if kind not in ("feature", "product"):
        raise TrackerError(
            f"{path_text}: invalid kind (expected 'feature' or 'product')")
    record_id = _unquote(_required(fields, "id", path_text))
    id_pattern = _FEATURE_ID_RE if kind == "feature" else _PRODUCT_ID_RE
    if not id_pattern.match(record_id):
        raise TrackerError(
            f"{path_text}: invalid {kind} record ID (expected an uppercase "
            f"alphanumeric {kind.upper()}- key, dash-joined segments)")

    # -- statuses -------------------------------------------------------
    requirements_status = _unquote(
        _required(fields, "requirements_status", path_text))
    if requirements_status not in _REQUIREMENTS_STATUSES:
        raise TrackerError(
            f"{path_text}: invalid requirements_status (expected DRAFT, "
            f"READY or SUPERSEDED)")
    delivery_raw = _unquote(_required(fields, "delivery_status", path_text))
    table = _V1_DELIVERY if schema_version == 1 else _V2_DELIVERY
    if delivery_raw not in table:
        raise TrackerError(
            f"{path_text}: invalid delivery_status for requirements schema "
            f"v{schema_version} (expected a vocabulary spelling of that "
            f"schema)")
    delivery_normalized = table[delivery_raw]

    # -- status combinations --------------------------------------------
    # Development-stage delivery states require a passed requirements
    # gate (READY); COMPLETE is likewise not valid on a DRAFT
    # requirement; BACKLOG means the gate has NOT been passed, so it is
    # not valid on a READY requirement (the v1 DEFINING spelling
    # normalizes to BACKLOG and is covered too). DRAFT/BLOCKED and v2
    # DRAFT/CLOSED stay valid; unflagged combinations stay unchanged.
    if (delivery_normalized in _DEVELOPMENT_STAGE_DELIVERY
            and requirements_status != "READY"):
        raise TrackerError(
            f"{path_text}: invalid status combination: delivery status "
            f"{delivery_normalized} requires requirements_status READY")
    if (delivery_normalized == "COMPLETE"
            and requirements_status == "DRAFT"):
        raise TrackerError(
            f"{path_text}: invalid status combination: COMPLETE is not "
            f"valid on a DRAFT requirement")
    if (delivery_normalized == "BACKLOG"
            and requirements_status == "READY"):
        raise TrackerError(
            f"{path_text}: invalid status combination: BACKLOG is not "
            f"valid on a READY requirement")

    # -- parent ---------------------------------------------------------
    parent = _unquote(_required(fields, "parent_product", path_text))
    if kind == "product":
        if parent != "none":
            raise TrackerError(
                f"{path_text}: product records must declare "
                f"parent_product: none")
    elif parent != "none" and not _PRODUCT_ID_RE.match(parent):
        raise TrackerError(
            f"{path_text}: parent_product must be 'none' or a PRODUCT- ID "
            f"(expected an uppercase alphanumeric PRODUCT- key, "
            f"dash-joined segments)")

    # -- additive optional fields ---------------------------------------
    tracker_number = None
    if "tracker_number" in fields:
        raw_number = fields["tracker_number"]
        if not _NUMERIC_RE.match(raw_number) or int(raw_number) < 1:
            raise TrackerError(
                f"{path_text}: tracker_number must be a positive integer "
                f"(bare, 1 or greater)")
        tracker_number = int(raw_number)

    depends_on = None
    if "depends_on" in fields:
        value = fields["depends_on"]
        if isinstance(value, list):
            # YAML block list: one FEATURE- ID per '- entry' item
            # (quoted entries accepted; blank/comment lines inert).
            entries = []
            for raw_entry in value:
                entry = _unquote(raw_entry)
                if not _FEATURE_ID_RE.match(entry):
                    raise TrackerError(
                        f"{path_text}: depends_on entry is not a FEATURE- "
                        f"ID (expected an uppercase alphanumeric FEATURE- "
                        f"key, dash-joined segments)")
                entries.append(entry)
            depends_on = tuple(entries)
        else:
            # Inline list: [FEATURE-002, ...] or [] for none.
            raw_depends = value
            if not (raw_depends.startswith("[")
                    and raw_depends.endswith("]")):
                raise TrackerError(
                    f"{path_text}: depends_on must be an inline list (for "
                    f"example [FEATURE-002] or [] for none) or a YAML "
                    f"block list of FEATURE- IDs")
            entries = []
            inner = raw_depends[1:-1].strip()
            if inner:
                for part in inner.split(","):
                    entry = _unquote(part.strip())
                    if not _FEATURE_ID_RE.match(entry):
                        raise TrackerError(
                            f"{path_text}: depends_on entry is not a "
                            f"FEATURE- ID (expected an uppercase "
                            f"alphanumeric FEATURE- key, dash-joined "
                            f"segments)")
                    entries.append(entry)
            # '[]' is an explicit empty declaration; absence stays None.
            depends_on = tuple(entries)

    release_required = None
    if "release_required" in fields:
        if schema_version != 2:
            raise TrackerError(
                f"{path_text}: release_required is a schema v2 field; not "
                f"valid on schema v1 records")
        raw_flag = fields["release_required"]
        if raw_flag not in ("true", "false"):
            raise TrackerError(
                f"{path_text}: release_required must be the bare boolean "
                f"true or false")
        release_required = raw_flag == "true"
    if (schema_version == 2 and kind == "feature"
            and requirements_status == "READY" and release_required is None):
        raise TrackerError(
            f"{path_text}: a READY v2 feature requires an explicit "
            f"release_required boolean (no default is inferred)")
    if (schema_version == 2 and kind == "feature"
            and delivery_normalized == "READY FOR RELEASE"
            and release_required is False):
        # The specification: when release_required is false, READY FOR
        # RELEASE does not apply.
        raise TrackerError(
            f"{path_text}: invalid status combination: delivery status "
            f"READY FOR RELEASE requires release_required true")

    # -- body -----------------------------------------------------------
    headings, title = _scan_body(lines, body_start)
    if headings == 0:
        raise TrackerError(
            f"{path_text}: missing the '## Delivery tracking' section")
    if headings > 1:
        raise TrackerError(
            f"{path_text}: multiple '## Delivery tracking' sections "
            f"(found {headings})")

    return Record(
        path=path_text,
        raw=data,
        schema_version=schema_version,
        kind=kind,
        record_id=record_id,
        delivery_raw=delivery_raw,
        delivery_normalized=delivery_normalized,
        requirements_status=requirements_status,
        parent=parent,
        depends_on=depends_on,
        tracker_number=tracker_number,
        release_required=release_required,
        title=title,
    )


def load_records(workspace, tracker_root):
    """Inventory ``<tracker_root>/requirements``; see the module docstring.

    ``workspace`` provides ``root``/``path``/``snapshot`` (a
    :class:`Workspace`); ``tracker_root`` is a non-empty relative or
    workspace-absolute path. Directory-level and per-entry problems are
    returned as diagnostics; only invalid arguments raise
    :class:`TrackerError`. Pure read.
    """
    if (isinstance(tracker_root, bool)
            or not isinstance(tracker_root, (str, os.PathLike))
            or not str(tracker_root).strip()):
        raise TrackerError(
            "tracker_root must be a non-empty path string")
    for attribute in ("root", "path", "snapshot"):
        if not hasattr(workspace, attribute):
            raise TrackerError(
                "workspace must provide root/path/snapshot (a Workspace)")

    root = Path(workspace.root)
    try:
        requirements_dir = workspace.path(
            PurePath(str(tracker_root)) / "requirements", kind="dir")
    except TrackerError as exc:
        return Inventory((), (Diagnostic(str(tracker_root), str(exc)),))

    # DECISIONS item 6: an absent requirements directory is empty.
    if not requirements_dir.is_dir():
        return Inventory((), ())
    try:
        entries = sorted(requirements_dir.iterdir(), key=lambda p: p.name)
    except OSError as exc:
        return Inventory((), (Diagnostic(
            str(tracker_root),
            f"cannot list requirements directory: {exc}"),))

    records = []
    diagnostics = []
    for entry in entries:
        relative = entry.relative_to(root).as_posix()
        if entry.name.startswith("."):
            # Dotfiles (e.g. .gitkeep, .DS_Store) are out of scope for
            # the record inventory; they never produce diagnostics.
            continue
        if not entry.name.endswith(".md"):
            # Non-Markdown support files are out of scope too; only
            # record-shaped (.md) entries are validated and diagnosed.
            continue
        try:
            snapshot = workspace.snapshot(entry)
        except TrackerError as exc:
            diagnostics.append(Diagnostic(relative, str(exc)))
            continue
        if not snapshot.exists:
            diagnostics.append(Diagnostic(
                relative, "record vanished before read"))
            continue
        try:
            record = parse_record(relative, snapshot.data)
        except TrackerError as exc:
            diagnostics.append(Diagnostic(relative, str(exc)))
            continue
        records.append(record)

    # Duplicate canonical IDs and assigned tracker numbers are flagged
    # with every colliding path; ambiguous records are withheld from the
    # actionable set. Groups are emitted in first-seen (filename) order.
    id_groups = {}
    for record in records:
        id_groups.setdefault(record.record_id, []).append(record)
    number_groups = {}
    for record in records:
        if record.tracker_number is not None:
            number_groups.setdefault(
                record.tracker_number, []).append(record)
    ambiguous = set()
    duplicate_diagnostics = []
    for groups, label in ((id_groups, "record ID"),
                          (number_groups, "tracker number")):
        for key, group in groups.items():
            if len(group) > 1:
                paths = "; ".join(r.path for r in group)
                duplicate_diagnostics.append(Diagnostic(
                    group[0].path,
                    f"duplicate {label} {key}: {paths}"))
                for record in group:
                    ambiguous.add(record.path)

    return Inventory(
        records=tuple(r for r in records if r.path not in ambiguous),
        diagnostics=tuple(diagnostics + duplicate_diagnostics))
