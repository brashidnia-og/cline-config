#!/usr/bin/env python3
"""Shared status/transition parsing for the ``## Delivery tracking`` section.

Reads the real ``## Delivery tracking`` section of a requirement record
and its canonical ``- **Label:** value`` field lines. Structural only:
never writes to disk and never executes record content, and never reads
or exposes anything outside the tracking section.

``read_tracking(record)`` parses ``record`` (a ``records.Record``; its
``raw`` bytes are scanned untouched, ``path`` labels diagnostics) and
returns a frozen :class:`Tracking`. ``start``/``end`` are byte offsets
into ``Record.raw``: the section runs from the real ``## Delivery
tracking`` heading (ATX level 2, outside code fences) up to, not
including, the next real heading of level <= 2, or to the end of the
record; subheads (level 3+) and body lines stay inside. ``fields`` maps
each exact canonical field line's label to its value. Fences are tracked
by delimiter character and run length, so fenced mentions and literal
headings inside code do not count. Raises :class:`TrackerError` carrying
the path when the section is absent or a recognized field is repeated;
no field is required, so legacy records read cleanly.
``tracking_values(record)`` returns ``read_tracking(record).fields``.
``render_update(record, fields, *, timestamp, previous, target, actor,
reason)`` is the single renderer: it returns the entire record bytes
with only the real tracking section updated (canonical field
replacements/inserts and exactly one appended history row), preserving
every other byte exactly. See there for the refusal contract.
"""

import dataclasses
import re

# Sibling module; callers match on one error class (see workspace.py).
from workspace import TrackerError

# Canonical section heading (ATX level 2, outside code fences); the
# shape is mirrored from records.py so a fenced or near-miss mention
# never counts.
_DELIVERY_HEADING_RE = re.compile(r"^##[ \t]+Delivery tracking[ \t]*$")
# A real ATX heading of level 1 or 2: the section boundary.
_LEVEL12_HEADING_RE = re.compile(r"^#{1,2}[ \t]")
# A code fence opening line: three or more backticks or tildes, with an
# optional (ignored) info string; mirrored from records.py.
_FENCE_OPEN_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})(.*)$")
# Exact canonical tracking field: ``- **Label:** value``. The label
# carries no asterisks; the value is the remainder of the line.
_FIELD_RE = re.compile(r"^[ \t]*-[ \t]+\*\*([^*]+):\*\*[ \t]*(.*)$")

# Tracking fields the output contract recognizes; "Blocked prior stage"
# is optional. A repeated recognized field is a structural violation.
_RECOGNIZED_FIELDS = frozenset({
    "Current blocker",
    "Next action",
    "Acceptance evidence",
    "Branches",
    "Blocked prior stage",
})

# Canonical ``### Status history`` subheading (ATX level 3, outside code
# fences) and the status history table shape: exactly the five canonical
# columns plus a separator row directly below the header.
_STATUS_HISTORY_RE = re.compile(r"^###[ \t]+Status history[ \t]*$")
_HISTORY_COLUMNS = ("UTC timestamp", "From", "To", "Actor",
                    "Evidence / reason")
_SEPARATOR_CELL_RE = re.compile(r"^:?-+:?$")


@dataclasses.dataclass(frozen=True)
class Tracking:
    """The real ``## Delivery tracking`` section of one record.

    ``start``/``end`` are byte offsets into ``Record.raw``; ``fields``
    maps each exact canonical ``- **Label:** value`` line's label to its
    value (a ``dict[str, str]``).
    """

    start: int
    end: int
    fields: dict[str, str]


def _open_fence(line):
    """Return ``(char, length)`` for a code fence opening line, or None."""
    match = _FENCE_OPEN_RE.match(line)
    if match is None:
        return None
    marker = match.group(1)
    return (marker[0], len(marker))


def _closes_fence(line, char, length):
    """True when ``line`` closes a fence opened as ``(char, length)``.

    The closing delimiter uses the same character with an equal or
    longer run and may carry trailing spaces/tabs only.
    """
    body = line.lstrip(" \t")
    run = 0
    while run < len(body) and body[run] == char:
        run += 1
    if run < length:
        return False
    rest = body[run:]
    return rest == "" or rest.strip(" \t") == ""


def read_tracking(record):
    """Parse the ``## Delivery tracking`` section of ``record``.

    ``record`` is a parsed requirement record (``records.Record``).
    Read-only: nothing is executed or rendered. See the module docstring
    for the section bounds and field contract. Raises :class:`TrackerError`
    carrying the path when the section is absent or a recognized field is
    repeated.
    """
    raw = record.raw
    path = record.path
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise TrackerError(
            f"{path}: record is not valid UTF-8") from None
    # Exact byte offset of each physical line plus the decoded line
    # content for matching. Splitting on "\n" is safe (it never occurs
    # inside a UTF-8 multi-byte sequence); one trailing "\r" per line is
    # tolerated for matching (CRLF), mirroring records.parse_record. The
    # raw bytes are never rewritten.
    offsets = []
    acc = 0
    for chunk in raw.split(b"\n"):
        offsets.append(acc)
        acc += len(chunk) + 1
    logical = [line[:-1] if line.endswith("\r") else line
               for line in text.split("\n")]

    start = None
    end = len(raw)
    fields = {}
    seen = set()
    fence = None
    for index, line in enumerate(logical):
        if fence is not None:
            if _closes_fence(line, fence[0], fence[1]):
                fence = None
            continue
        opened = _open_fence(line)
        if opened is not None:
            fence = opened
            continue
        if start is None:
            # Before the section: only the canonical heading starts it.
            if _DELIVERY_HEADING_RE.match(line):
                start = offsets[index]
            continue
        # Inside the section: a real level <= 2 heading ends it.
        if _LEVEL12_HEADING_RE.match(line):
            end = offsets[index]
            break
        match = _FIELD_RE.match(line)
        if match is None:
            continue
        label, value = match.group(1), match.group(2)
        if label in _RECOGNIZED_FIELDS:
            if label in seen:
                raise TrackerError(
                    f"{path}: duplicate '## Delivery tracking' field "
                    f"{label!r}")
            seen.add(label)
        fields[label] = value
    if start is None:
        raise TrackerError(
            f"{path}: missing the '## Delivery tracking' section")
    return Tracking(start=start, end=end, fields=fields)


def tracking_values(record):
    """The ``## Delivery tracking`` field values of ``record`` as a dict.

    Thin helper over :func:`read_tracking`; see there for the contract.
    """
    return read_tracking(record).fields


def _table_cells(line):
    """Cells of a Markdown table row, or None when the line is not one.

    A row is a stripped line starting and ending with ``|``; cells are
    the pipe-separated pieces with surrounding whitespace stripped.
    Escaped pipes inside cells are not resolved here (row detection is
    shape-only; cell parsing is never needed for existing rows).
    """
    text = line.strip()
    if len(text) < 2 or text[0] != "|" or text[-1] != "|":
        return None
    return [cell.strip() for cell in text[1:-1].split("|")]


def _escape_cell(value, name, path):
    """One escaped history-cell value; refuses embedded newlines.

    Backslash and pipe are escaped so the cell cannot start or end an
    escape or split the row; ASCII control characters become ``\\xNN``.
    A newline in any user field value would break the line structure
    and is refused instead of escaped.
    """
    if "\n" in value or "\r" in value:
        raise TrackerError(
            f"{path}: history field {name!r} contains a newline")
    out = []
    for char in value:
        code = ord(char)
        if char == "\\":
            out.append("\\\\")
        elif char == "|":
            out.append("\\|")
        elif code < 0x20 or code == 0x7F:
            out.append("\\x%02x" % code)
        else:
            out.append(char)
    return "".join(out)


def render_update(record, fields, *, timestamp, previous, target, actor,
                  reason):
    """Return the entire record bytes with only the tracking section changed.

    ``fields`` maps canonical ``- **Label:**`` labels to replacement
    values. Within the real ``## Delivery tracking`` section of
    ``record``, outside code fences: a requested label matching exactly
    one canonical field line is replaced there (duplicate matches are
    refused); a label with no match is inserted just before the real
    ``### Status history`` heading. Exactly one unfenced history table
    with the five canonical columns and a separator must exist; one
    escaped row is appended immediately after its existing rows. Field
    and row values refuse newlines; row fields escape backslash, pipe
    and control characters. Bytes outside changed lines are preserved
    exactly, including mixed CRLF endings; inserted lines take the
    heading's/table's ending. Raises :class:`TrackerError` carrying the
    path on any violation; nothing is written or executed.
    """
    tracking = read_tracking(record)
    raw = record.raw
    path = record.path
    text = raw.decode("utf-8")  # read_tracking validated UTF-8
    # Physical lines as (logical, tail): one trailing "\r" is stripped
    # from logical (mirroring read_tracking); logical + tail is the
    # original text, so unchanged lines re-emit byte-identically.
    entries = []
    offsets = []
    pos = 0
    while pos < len(text):
        nl = text.find("\n", pos)
        stop = len(text) if nl == -1 else nl
        logical = text[pos:stop]
        if logical.endswith("\r"):
            tail = "\r" + ("\n" if nl != -1 else "")
            logical = logical[:-1]
        else:
            tail = "\n" if nl != -1 else ""
        offsets.append(pos)
        entries.append((logical, tail))
        pos = stop + 1
    # read_tracking bounds are byte offsets; line boundaries are ASCII,
    # so prefix-decoding converts them to character offsets safely.
    start = len(raw[:tracking.start].decode("utf-8"))
    end = len(raw[:tracking.end].decode("utf-8"))

    fence = None
    field_hits = {}
    heading_hits = []
    header_hits = []
    for index, (logical, _) in enumerate(entries):
        if fence is not None:
            if _closes_fence(logical, fence[0], fence[1]):
                fence = None
            continue
        opened = _open_fence(logical)
        if opened is not None:
            fence = opened
            continue
        if not start <= offsets[index] < end:
            continue
        match = _FIELD_RE.match(logical)
        if match is not None and match.group(1) in fields:
            field_hits.setdefault(match.group(1), []).append(index)
        if _STATUS_HISTORY_RE.match(logical):
            heading_hits.append(index)
        if tuple(_table_cells(logical) or ()) == _HISTORY_COLUMNS:
            header_hits.append(index)

    for label, hits in field_hits.items():
        if len(hits) > 1:
            raise TrackerError(
                f"{path}: duplicate '## Delivery tracking' field {label!r}")
    for label, value in fields.items():
        if "\n" in label or "\n" in value or "\r" in value:
            raise TrackerError(
                f"{path}: tracking field {label!r} contains a newline")

    if len(header_hits) == 0:
        raise TrackerError(f"{path}: missing status history table")
    if len(header_hits) > 1:
        raise TrackerError(f"{path}: ambiguous status history table")
    header = header_hits[0]
    sep_cells = (_table_cells(entries[header + 1][0])
                 if header + 1 < len(entries) else None)
    if (sep_cells is None or len(sep_cells) != len(_HISTORY_COLUMNS)
            or not all(_SEPARATOR_CELL_RE.match(cell) for cell in sep_cells)):
        raise TrackerError(
            f"{path}: malformed status history table (no separator)")
    after = header + 1
    while (after + 1 < len(entries)
           and _table_cells(entries[after + 1][0]) is not None):
        after += 1

    replace_map = {}
    for label, hits in field_hits.items():
        logical = entries[hits[0]][0]
        match = _FIELD_RE.match(logical)
        replace_map[hits[0]] = logical[:match.start(2)] + fields[label]
    insert_before = {}
    missing = [(label, value) for label, value in fields.items()
               if label not in field_hits]
    if missing:
        if len(heading_hits) != 1:
            raise TrackerError(
                f"{path}: cannot insert missing field(s): expected exactly "
                "one '### Status history' heading")
        heading_tail = entries[heading_hits[0]][1] or "\n"
        for label, value in missing:
            insert_before.setdefault(heading_hits[0], []).append(
                f"- **{label}:** {value}" + heading_tail)

    cells = [_escape_cell(value, name, path) for name, value in (
        ("timestamp", timestamp), ("previous", previous), ("target", target),
        ("actor", actor), ("reason", reason))]
    row_tail = entries[after][1] or entries[header + 1][1] or "\n"
    row = "| " + " | ".join(cells) + " |" + row_tail
    if not entries[after][1]:
        row = "\n" + row  # table ends the file without a trailing newline
    pieces = []
    for index, (logical, tail) in enumerate(entries):
        pieces.extend(insert_before.get(index, ()))
        pieces.append(replace_map.get(index, logical) + tail)
        if index == after:
            pieces.append(row)
    return "".join(pieces).encode("utf-8")
