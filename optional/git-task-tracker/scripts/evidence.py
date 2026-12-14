#!/usr/bin/env python3
"""Evidence derivations for requirement records (read-only).

``specification_digest(record)`` hashes the exact ``Record.raw`` bytes
after the closing frontmatter ``---`` line, minus the exact
``read_tracking(record)`` ``start:end`` byte range. Every other byte is
preserved (including CRLF), so status changes in the frontmatter or the
excluded tracking section never move the digest.

``required_evidence_ids(record)`` returns the canonical evidence IDs a
record requires: ``AC-*`` from real table first cells or bullet starts
under ``## Acceptance criteria``, ``RG-*`` from the real ``###
Regression contract`` subsection within ``## Verification strategy``.
Fenced examples and prose cross-references never count. Duplicate IDs,
no AC IDs, or no RG IDs without an explicit ``Not applicable —
<reason>`` are refused with :class:`TrackerError` carrying
``record.path`` and a reason; raw file contents are never echoed.
"""

import hashlib
import re

# Sibling modules; callers match on one error class (see workspace.py).
from tracking import read_tracking
from workspace import TrackerError

# Canonical section headings (ATX, outside code fences); the shape is
# mirrored from records.py so fenced or near-miss mentions never count.
_AC_HEADING_RE = re.compile(r"^##[ \t]+Acceptance criteria[ \t]*$")
_STRATEGY_HEADING_RE = re.compile(r"^##[ \t]+Verification strategy[ \t]*$")
_REGRESSION_HEADING_RE = re.compile(r"^###[ \t]+Regression contract[ \t]*$")
# Real headings at level <= 2 (section boundary) or <= 3 (the regression
# subsection boundary within the verification strategy).
_LEVEL12_HEADING_RE = re.compile(r"^#{1,2}[ \t]")
_LEVEL13_HEADING_RE = re.compile(r"^#{1,3}[ \t]")
# A code fence opening line: three or more backticks or tildes with an
# optional (ignored) info string; mirrored from records.py.
_FENCE_OPEN_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})(.*)$")
# A real bullet: optional indent, dash or asterisk, then whitespace.
_BULLET_RE = re.compile(r"^[ \t]*[-*][ \t]+(.*)$")
# Leading ID-position token: up to the first whitespace or colon.
_TOKEN_RE = re.compile(r"^[^\s:]+")
# Canonical evidence identifiers: uppercase letters and digits only.
_AC_ID_RE = re.compile(r"^AC-[A-Z0-9]+$")
_RG_ID_RE = re.compile(r"^RG-[A-Z0-9]+$")
# The explicit inapplicability escape: "Not applicable — <reason>".
_NOT_APPLICABLE_RE = re.compile(r"Not applicable[ \t]*—[ \t]*(\S.*)")


def _outside_fences(lines):
    """Yield ``(index, line)`` outside code fences, tracked by delimiter
    character and run length (mirrored from records.py)."""
    fence = None
    for index, line in enumerate(lines):
        if fence is not None:
            body = line.lstrip(" \t")
            run = 0
            while run < len(body) and body[run] == fence[0]:
                run += 1
            rest = body[run:]
            if run >= fence[1] and (rest == "" or rest.strip(" \t") == ""):
                fence = None
            continue
        opened = _FENCE_OPEN_RE.match(line)
        if opened is not None:
            marker = opened.group(1)
            fence = (marker[0], len(marker))
            continue
        yield index, line


def _find_section(lines, heading_re, stop_re):
    """``(start, end)`` line range of the first real section (content
    after its heading, up to the next real ``stop_re`` heading), or None.
    """
    start = None
    for index, line in _outside_fences(lines):
        if start is None:
            if heading_re.match(line):
                start = index + 1
            continue
        if stop_re.match(line):
            return (start, index)
    if start is None:
        return None
    return (start, len(lines))


def _id_candidate(line):
    """ID-position text of a table row (first cell) or bullet (leading
    token), bold markers stripped; else None."""
    stripped = line.lstrip(" \t")
    if stripped.startswith("|"):
        cells = stripped.split("|")
        text = cells[1] if len(cells) > 1 else ""
    else:
        bullet = _BULLET_RE.match(line)
        if bullet is None:
            return None
        text = bullet.group(1)
    token = _TOKEN_RE.match(text.strip())
    if token is None:
        return None
    return token.group(0).strip("*").strip()


def _collect_ids(lines, id_re):
    """Canonical IDs from real table rows/bullets, outside fences."""
    ids = []
    for _index, line in _outside_fences(lines):
        candidate = _id_candidate(line)
        if candidate is not None and id_re.match(candidate):
            ids.append(candidate)
    return ids


def specification_digest(record):
    """SHA-256 hex digest of the record's status-independent body (see
    the module docstring). Refuses with the path on invalid UTF-8,
    unclosed frontmatter, or a missing tracking section."""
    raw = record.raw
    path = record.path
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise TrackerError(f"{path}: record is not valid UTF-8") from None
    # Exact byte offset of each physical line, mirroring tracking.py;
    # splitting on "\n" is safe for UTF-8 and one trailing "\r" is
    # tolerated for matching (CRLF). The raw bytes are never rewritten.
    offsets = []
    acc = 0
    for chunk in raw.split(b"\n"):
        offsets.append(acc)
        acc += len(chunk) + 1
    logical = [line[:-1] if line.endswith("\r") else line
               for line in text.split("\n")]
    if not logical or logical[0] != "---":
        raise TrackerError(
            f"{path}: missing YAML frontmatter (no opening '---' line)")
    try:
        close = 1 + logical[1:].index("---")
    except ValueError:
        raise TrackerError(
            f"{path}: unterminated YAML frontmatter (no closing '---')"
        ) from None
    body_start = (offsets[close + 1]
                  if close + 1 < len(offsets) else len(raw))
    tracking = read_tracking(record)
    body = raw[body_start:tracking.start] + raw[tracking.end:]
    return hashlib.sha256(body).hexdigest()


def required_evidence_ids(record):
    """Canonical AC and RG evidence IDs required by ``record`` (AC IDs
    then RG IDs, each in document order). Refuses with the path — never
    raw contents — on missing sections, repeated IDs, no AC IDs, or no
    RG IDs without the ``Not applicable — <reason>`` escape."""
    raw = record.raw
    path = record.path
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise TrackerError(f"{path}: record is not valid UTF-8") from None
    # One trailing carriage return per line is tolerated (CRLF records);
    # mirroring records.parse_record and tracking.read_tracking.
    lines = [line[:-1] if line.endswith("\r") else line
             for line in text.split("\n")]

    ac_section = _find_section(lines, _AC_HEADING_RE, _LEVEL12_HEADING_RE)
    if ac_section is None:
        raise TrackerError(f"{path}: missing '## Acceptance criteria'")
    ac_ids = _collect_ids(lines[ac_section[0]:ac_section[1]], _AC_ID_RE)

    strategy = _find_section(lines, _STRATEGY_HEADING_RE,
                             _LEVEL12_HEADING_RE)
    if strategy is None:
        raise TrackerError(f"{path}: missing '## Verification strategy'")
    strategy_lines = lines[strategy[0]:strategy[1]]
    regression = _find_section(strategy_lines, _REGRESSION_HEADING_RE,
                               _LEVEL13_HEADING_RE)
    # RG identifiers come only from the real regression subsection; when
    # it is absent the escape hatch is searched across the strategy
    # section, where an inapplicability note can still be written.
    if regression is not None:
        regression_lines = strategy_lines[regression[0]:regression[1]]
        rg_ids = _collect_ids(regression_lines, _RG_ID_RE)
    else:
        regression_lines = strategy_lines
        rg_ids = []

    for kind, ids in (("AC", ac_ids), ("RG", rg_ids)):
        seen = set()
        for ident in ids:
            if ident in seen:
                raise TrackerError(
                    f"{path}: duplicate {kind} identifier {ident}")
            seen.add(ident)
    if not ac_ids:
        raise TrackerError(f"{path}: no AC identifier in "
                           "'## Acceptance criteria'")
    if not rg_ids and not any(
            _NOT_APPLICABLE_RE.search(line)
            for _index, line in _outside_fences(regression_lines)):
        raise TrackerError(
            f"{path}: no RG identifier and no 'Not applicable — "
            "<reason>' in the regression strategy")
    return tuple(ac_ids) + tuple(rg_ids)


def verify_ledger(record, ledger: bytes, revision: str, *,
                  require_release=False) -> None:
    """Verify a v2 evidence ledger against ``record`` and ``revision``.

    Raises :class:`TrackerError` with ``record.path`` and the offending
    field or AC/RG ID; ledger contents are never echoed. References are
    treated only as data and are never executed.
    """
    path = record.path
    if not isinstance(revision, str) or re.fullmatch(
            r"(?:[0-9a-f]{40}|[0-9a-f]{64})", revision) is None:
        raise TrackerError(
            f"{path}: revision must be a full lowercase 40 or 64 character "
            "Git SHA")

    expected_digest = specification_digest(record)
    required_ids = set(required_evidence_ids(record))
    try:
        text = ledger.decode("utf-8")
    except UnicodeDecodeError:
        raise TrackerError(f"{path}: ledger is not valid UTF-8") from None
    lines = [line[:-1] if line.endswith("\r") else line
             for line in text.split("\n")]

    spec_re = re.compile(r"^Specification SHA-256:[ \t]+(\S+)[ \t]*$")
    spec_values = []
    for _index, line in _outside_fences(lines):
        match = spec_re.match(line)
        if match is not None:
            spec_values.append(match.group(1))
    if not spec_values:
        raise TrackerError(f"{path}: missing Specification SHA-256")
    if len(spec_values) > 1:
        raise TrackerError(f"{path}: duplicate Specification SHA-256")
    if re.fullmatch(r"[0-9a-f]{64}", spec_values[0]) is None:
        raise TrackerError(f"{path}: invalid Specification SHA-256")
    if spec_values[0] != expected_digest:
        raise TrackerError(f"{path}: stale Specification SHA-256")

    def cells(line):
        stripped = line.strip()
        if stripped.startswith("|"):
            stripped = stripped[1:]
        if stripped.endswith("|"):
            stripped = stripped[:-1]
        return [cell.strip() for cell in stripped.split("|")]

    def plain(cell):
        return cell.strip().strip("*`").strip()

    def is_separator(line):
        if "|" not in line:
            return False
        values = cells(line)
        return bool(values) and all(
            re.fullmatch(r":?-{1,}:?", value) is not None for value in values)

    def is_placeholder(value):
        normalized = plain(value).lower()
        normalized = re.sub(r"[\s._]+", "", normalized)
        return normalized in {
            "", "-", "--", "...", "n/a", "na", "tbd", "todo", "fixme",
            "pending", "unknown", "none", "null", "placeholder", "x",
        }

    outside = list(_outside_fences(lines))
    tables = []
    index = 0
    while index + 1 < len(outside):
        (header_index, header_line) = outside[index]
        (next_index, next_line) = outside[index + 1]
        if (next_index == header_index + 1 and "|" in header_line
                and is_separator(next_line)):
            rows = []
            row_index = index + 2
            previous_index = next_index
            while row_index < len(outside):
                (candidate_index, candidate_line) = outside[row_index]
                if (candidate_index != previous_index + 1
                        or not candidate_line.strip()
                        or "|" not in candidate_line):
                    break
                rows.append(candidate_line)
                previous_index = candidate_index
                row_index += 1
            tables.append((header_line, rows))
            index = row_index
            continue
        index += 1

    if len(tables) != 1:
        raise TrackerError(
            f"{path}: ledger must contain exactly one Markdown table")
    header_line, rows = tables[0]
    header_cells = cells(header_line)
    columns = {"ac": None, "status": None, "evidence": None, "revision": None}
    for column_index, cell in enumerate(header_cells):
        name = plain(cell)
        if name in ("AC ID", "AC/RG ID"):
            columns["ac"] = column_index
        elif name in ("Status", "Result"):
            columns["status"] = column_index
        elif name == "Evidence path/command":
            columns["evidence"] = column_index
        elif name == "Revision":
            columns["revision"] = column_index
    missing_columns = []
    if columns["ac"] is None:
        missing_columns.append("AC ID/AC/RG ID")
    if columns["status"] is None:
        missing_columns.append("Status/Result")
    if columns["evidence"] is None:
        missing_columns.append("Evidence path/command")
    if columns["revision"] is None:
        missing_columns.append("Revision")
    if missing_columns:
        raise TrackerError(
            f"{path}: ledger table is missing column(s): "
            f"{', '.join(missing_columns)}")

    seen_ids = set()
    for row_number, row in enumerate(rows, start=1):
        row_cells = cells(row)
        if len(row_cells) != len(header_cells):
            raise TrackerError(
                f"{path}: malformed ledger table row {row_number}")
        ident = row_cells[columns["ac"]].strip().strip("*").strip()
        if ident not in required_ids:
            raise TrackerError(
                f"{path}: stale ledger row {ident or '(empty AC ID)'}")
        if ident in seen_ids:
            raise TrackerError(f"{path}: duplicate ledger row {ident}")
        seen_ids.add(ident)
        status = row_cells[columns["status"]].strip().strip("*").strip()
        if status != "VERIFIED":
            raise TrackerError(f"{path}: nonverified ledger row {ident}")
        evidence = row_cells[columns["evidence"]].strip()
        if not evidence or is_placeholder(evidence):
            raise TrackerError(
                f"{path}: missing or placeholder ledger evidence for {ident}")
        row_revision = row_cells[columns["revision"]].strip()
        if row_revision != revision:
            raise TrackerError(f"{path}: wrong revision in ledger row {ident}")
    missing_ids = sorted(required_ids - seen_ids)
    if missing_ids:
        raise TrackerError(
            f"{path}: missing ledger rows: {', '.join(missing_ids)}")

    review_re = re.compile(
        r"^Review findings:[ \t]+RESOLVED[ \t]+—[ \t]*(.*?)[ \t]*$")
    review_refs = []
    for _index, line in _outside_fences(lines):
        match = review_re.match(line)
        if match is not None:
            review_refs.append(match.group(1))
    if not review_refs:
        raise TrackerError(f"{path}: missing Review findings: RESOLVED")
    if len(review_refs) > 1:
        raise TrackerError(f"{path}: duplicate Review findings: RESOLVED")
    if not review_refs[0]:
        raise TrackerError(f"{path}: empty Review findings reference")

    if require_release:
        release_re = re.compile(
            r"^Release evidence:[ \t]+(\S+)[ \t]+—[ \t]*(.*?)[ \t]*$")
        release_values = []
        for _index, line in _outside_fences(lines):
            match = release_re.match(line)
            if match is not None:
                release_values.append(match.groups())
        if not release_values:
            raise TrackerError(f"{path}: missing Release evidence")
        if len(release_values) > 1:
            raise TrackerError(f"{path}: duplicate Release evidence")
        release_revision, release_reference = release_values[0]
        if re.fullmatch(
                r"(?:[0-9a-f]{40}|[0-9a-f]{64})", release_revision) is None:
            raise TrackerError(f"{path}: invalid Release evidence revision")
        if release_revision != revision:
            raise TrackerError(f"{path}: wrong revision in Release evidence")
        if not release_reference or is_placeholder(release_reference):
            raise TrackerError(
                f"{path}: missing or placeholder Release evidence reference")
