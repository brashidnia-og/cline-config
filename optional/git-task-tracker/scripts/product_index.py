#!/usr/bin/env python3
"""PRD feature/epic index parsing for the optional git-task-tracker skill.

Row-data slice of the PRD index contract (spec lines 83-105; the
requirements-contract "Product feature index"). Linking rows to real
feature files, membership/parent checks, graph diagnostics, rendering
and tests are later slices.

``parse_product(record)`` parses one ``records.Record`` product record
(``kind: product``, schema version 1 or 2; ``record.raw`` exact UTF-8,
one trailing CR per line tolerated, as in records.py) into a frozen
:class:`ProductIndex` of :class:`FeatureRow`/:class:`EpicRow`, each
carrying its 1-based Markdown line number.

Exactly one real ``### Feature index`` outside fenced code (fence
tracking mirrors records.py) is required, with columns ``Feature ID |
Requirements path | Depends on | Status`` plus optional ``Epic`` on
schema v2 only (v1 PRDs are ungrouped; an ``Epic`` column or ``###
Epic index`` there is refused); column order is free, unknown/duplicate
columns refused, Status ignored semantically. Feature IDs are
canonical ``FEATURE-`` keys (tracker/epic numbers and ``#N`` refused);
paths workspace-relative POSIX (``..`` escapes, absolute, drive-letter
and backslash forms refused; safe Markdown relative links unwrapped);
Depends on is ``none`` or comma-separated ``FEATURE-`` IDs; one pair of
surrounding code quotes is stripped from IDs/paths; escaped pipes
(``\\|``) honored in table text. Exactly one optional ``### Epic index``
on v2 (``ID | Title | Goal``) with bare positive integer IDs;
duplicate epic IDs and duplicate feature index IDs refused. Errors
raise workspace :class:`TrackerError` carrying ``record.path`` plus
line number and condition; unknown-shape cell text is never echoed.
"""

import dataclasses
import re

# Sibling module; callers match on one error class (see workspace.py).
from workspace import TrackerError

# Shapes mirrored from records.py (canonical IDs, fence openers) plus
# the Markdown heading/separator/link/table-cell patterns.
_FEATURE_ID_RE = re.compile(r"^FEATURE-[A-Z0-9]+(?:-[A-Z0-9]+)*$")
_FEATURE_HEADING_RE = re.compile(r"^###[ \t]+Feature index[ \t]*$")
_EPIC_HEADING_RE = re.compile(r"^###[ \t]+Epic index[ \t]*$")
_FENCE_OPEN_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})(.*)$")
_SEPARATOR_RE = re.compile(r"^:?-+:?$")
_BARE_INT_RE = re.compile(r"^[0-9]+$")
_LINK_RE = re.compile(r"\[[^\[\]]*\]\(([^()]*)\)")
# Split table cells on pipes not preceded by a backslash.
_CELL_SPLIT_RE = re.compile(r"(?<!\\)\|")

# Canonical column names (case-insensitive, code quotes stripped).
_FEATURE_COLUMNS = ("feature id", "requirements path", "depends on", "status")
_EPIC_COLUMNS = ("id", "title", "goal")


@dataclasses.dataclass(frozen=True)
class FeatureRow:
    """One ``### Feature index`` data row; ``line`` is 1-based."""
    record_id: str
    requirements_path: str
    depends_on: tuple
    epic_number: int | None
    line: int


@dataclasses.dataclass(frozen=True)
class EpicRow:
    """One ``### Epic index`` data row; ``line`` is 1-based."""
    number: int
    title: str
    goal: str
    line: int


@dataclasses.dataclass(frozen=True)
class ProductIndex:
    """Parsed index rows: features in table order, then epics."""
    features: tuple
    epics: tuple


def _fail(path_text, condition, line_no=None):
    """Raise the shared TrackerError: path, optional line, condition."""
    where = f"{path_text}: line {line_no}" if line_no else str(path_text)
    raise TrackerError(f"{where}: {condition}")


def _strip_code(text):
    """Strip one pair of surrounding backticks (Markdown code quotes)."""
    if len(text) >= 2 and text[0] == "`" and text[-1] == "`":
        return text[1:-1]
    return text


def _split_row(line):
    """Split a table row into trimmed cells; ``None`` when the line does
    not start with ``|``. ``\\|`` in a cell becomes a literal pipe."""
    stripped = line.strip()
    if not stripped.startswith("|"):
        return None
    body = stripped
    if body.endswith("|") and not body.endswith("\\|"):
        body = body[:-1]
    return [cell.strip().replace("\\|", "|")
            for cell in _CELL_SPLIT_RE.split(body[1:])]


def _find_headings(lines):
    """Real heading indexes (0-based) outside fenced code, as
    ``(feature_indexes, epic_indexes)``; fence tracking mirrors
    records.py (delimiter char and run length)."""
    feature, epic, fence = [], [], None
    for index, line in enumerate(lines):
        if fence is not None:
            body = line.lstrip(" \t")
            rest = body.lstrip(fence[0])
            if len(body) - len(rest) >= fence[1] and not rest.strip(" \t"):
                fence = None
            continue
        opened = _FENCE_OPEN_RE.match(line)
        if opened is not None:
            fence = (opened.group(1)[0], len(opened.group(1)))
        elif _FEATURE_HEADING_RE.match(line):
            feature.append(index)
        elif _EPIC_HEADING_RE.match(line):
            epic.append(index)
    return feature, epic


def _table_rows(lines, heading_index, path_text, label, required,
                optional=(), special=None):
    """Parse the table under ``heading_index``; returns
    ``([(line_number, cells)], column_map)``. Header columns must match
    the allowed set (``special`` overrides the refusal reason for a
    known name), the next line a GFM separator, then pipe rows with the
    same cell count. A blank line, heading or fence ends the table.
    """
    header_index = heading_index + 1
    # Blank lines between the heading and the table are tolerated (as in
    # real PRDs); prose in between is not.
    while header_index < len(lines) and not lines[header_index].strip():
        header_index += 1
    header = (_split_row(lines[header_index])
              if header_index < len(lines) else None)
    if header is None:
        _fail(path_text, f"{label} table must start after the heading",
              header_index + 1)
    allowed = required + optional
    column_map = {}
    for position, cell in enumerate(header):
        name = _strip_code(cell).strip().lower()
        if name not in allowed:
            reason = (special or {}).get(name)
            if reason:
                _fail(path_text, reason, header_index + 1)
            _fail(path_text, f"unexpected column in {label} table "
                             f"(allowed: {', '.join(allowed)})",
                  header_index + 1)
        if name in column_map:
            _fail(path_text, f"duplicate column {name!r}", header_index + 1)
        column_map[name] = position
    missing = [name for name in required if name not in column_map]
    if missing:
        _fail(path_text, f"missing column(s): {', '.join(missing)}",
              header_index + 1)
    separator_index = header_index + 1
    separator = (_split_row(lines[separator_index])
                 if separator_index < len(lines) else None)
    if (separator is None or len(separator) != len(header)
            or not all(_SEPARATOR_RE.match(cell) for cell in separator)):
        _fail(path_text, "missing or malformed separator row",
              separator_index + 1)
    rows = []
    index = separator_index + 1
    while index < len(lines) and lines[index].strip():
        row = _split_row(lines[index])
        if row is None:
            break
        if len(row) != len(header):
            _fail(path_text, f"expected {len(header)} cells in {label} "
                             f"table row, found {len(row)}", index + 1)
        rows.append((index + 1, row))
        index += 1
    return rows, column_map


def _feature_key(path_text, line_no, cell, field):
    """Canonical FEATURE- key from a table cell (code quotes stripped)."""
    value = _strip_code(cell).strip()
    if _BARE_INT_RE.match(value) or value.startswith("#"):
        _fail(path_text, f"{field}: numbers are not feature IDs", line_no)
    if not _FEATURE_ID_RE.match(value):
        _fail(path_text, f"{field}: not a FEATURE- ID", line_no)
    return value


def _requirements_path(path_text, line_no, cell):
    value = _strip_code(cell).strip()
    link = _LINK_RE.fullmatch(value)
    if link:
        value = link.group(1).strip()
    if "\\" in value or value.startswith("/") or value[1:2] == ":":
        _fail(path_text, "paths must be workspace-relative POSIX (no "
                         "absolute/backslash/drive forms)", line_no)
    parts = value.split("/")
    if ".." in parts or "" in parts:
        _fail(path_text, "'..' escape or empty path component", line_no)
    return value


def _depends_on(path_text, line_no, cell):
    value = _strip_code(cell).strip()
    if value.lower() == "none":
        return ()
    return tuple(_feature_key(path_text, line_no, part, "Depends on")
                 for part in value.split(","))


def _epic_number(path_text, line_no, cell, allow_none):
    """Bare positive integer; ``None`` when ``allow_none`` and the cell
    is empty or ``none``."""
    value = _strip_code(cell).strip()
    if allow_none and (not value or value.lower() == "none"):
        return None
    if not _BARE_INT_RE.match(value):
        if value.startswith("#") and _BARE_INT_RE.match(value[1:]):
            _fail(path_text, "use a bare integer; '#N' is not valid",
                  line_no)
        _fail(path_text, "epic IDs are bare positive integers", line_no)
    if int(value) < 1:
        _fail(path_text, "epic IDs must be positive", line_no)
    return int(value)


def parse_product(record):
    """Parse a product record's PRD index; see the module docstring."""
    if not all(hasattr(record, name) for name in
               ("path", "raw", "kind", "schema_version")):
        raise TrackerError("record must be a records.Record")
    path_text = record.path
    if record.kind != "product":
        _fail(path_text, "requires a kind: product record")
    if record.schema_version not in (1, 2):
        _fail(path_text, "unsupported requirements_schema_version")
    if not isinstance(record.raw, bytes):
        _fail(path_text, "record.raw must be exact bytes")
    try:
        text = record.raw.decode("utf-8")
    except UnicodeDecodeError:
        raise TrackerError(f"{path_text}: not valid UTF-8") from None
    # One trailing CR per line tolerated (CRLF records), as records.py.
    lines = [line[:-1] if line.endswith("\r") else line
             for line in text.split("\n")]
    feature_headings, epic_headings = _find_headings(lines)
    if len(feature_headings) != 1:
        _fail(path_text,
              "missing the '### Feature index' section"
              if not feature_headings else
              f"multiple '### Feature index' sections "
              f"(found {len(feature_headings)})")
    if len(epic_headings) > 1:
        _fail(path_text,
              f"multiple '### Epic index' sections "
              f"(found {len(epic_headings)})")
    if epic_headings and record.schema_version == 1:
        _fail(path_text, "Epic grouping is schema v2 only; v1 is "
                         "ungrouped", epic_headings[0] + 1)
    rows, column_map = _table_rows(
        lines, feature_headings[0], path_text, "feature index",
        _FEATURE_COLUMNS,
        optional=("epic",) if record.schema_version == 2 else (),
        special=None if record.schema_version == 2 else
        {"epic": "'Epic' grouping is schema v2 only; v1 PRDs are "
                 "ungrouped"})
    features, seen = [], {}
    for line_no, cells in rows:
        record_id = _feature_key(path_text, line_no,
                                 cells[column_map["feature id"]],
                                 "Feature ID")
        if record_id in seen:
            _fail(path_text, f"duplicate feature index ID {record_id} "
                             f"(line {seen[record_id]})", line_no)
        seen[record_id] = line_no
        epic_cell = cells[column_map["epic"]] if "epic" in column_map else ""
        features.append(FeatureRow(
            record_id,
            _requirements_path(path_text, line_no,
                               cells[column_map["requirements path"]]),
            _depends_on(path_text, line_no,
                        cells[column_map["depends on"]]),
            _epic_number(path_text, line_no, epic_cell, True), line_no))
    epics = []
    if epic_headings:
        epic_rows, epic_columns = _table_rows(
            lines, epic_headings[0], path_text, "epic index",
            _EPIC_COLUMNS)
        seen_epics = {}
        for line_no, cells in epic_rows:
            number = _epic_number(path_text, line_no,
                                  cells[epic_columns["id"]], False)
            if number in seen_epics:
                _fail(path_text, f"duplicate epic ID {number} "
                                 f"(line {seen_epics[number]})", line_no)
            seen_epics[number] = line_no
            epics.append(EpicRow(number, cells[epic_columns["title"]],
                                 cells[epic_columns["goal"]], line_no))
    return ProductIndex(tuple(features), tuple(epics))
