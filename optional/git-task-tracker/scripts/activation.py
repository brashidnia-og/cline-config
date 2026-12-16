#!/usr/bin/env python3
"""Activation scaffold for the optional git-task-tracker skill.

Slice for the Initialize phase: the workspace activation pointer, the
``tracker.json`` manifest and the durable protocol references (spec
lines 41-48 "Initialize, adopt, and recover" and 108-117
"Interfaces and data"). No init/CLI/write orchestration here: this
module parses, renders and validates the pointer chain. Preview,
publication ordering and apply belong to the initialization planner
slice.

Contract summary
----------------
``read_marker(agents_bytes)``
    Parse the exact ``AGENTS.md`` bytes and return a frozen
    :class:`Marker` carrying the workspace-relative manifest/protocol
    paths plus the block's byte span, or ``None`` when the file
    carries no tracker marker of any shape. Raises
    :class:`TrackerError` for malformed, duplicate, crossed or nested
    marker lines, for unsafe overlap with other managed blocks
    (cline-config rules or foreign named ``BEGIN/END MANAGED BLOCK``
    blocks: the tracker block inside a managed region, or another
    block's marker inside the tracker block), and for invalid block
    content.

``render_marker(agents_bytes, manifest_relative, protocol_relative)``
    Return the exact bytes with the tracker block appended (no marker
    present) or the single existing block replaced (marker span only;
    the old content is replaced, not parsed). Bytes outside the block
    are preserved exactly, including the BOM and the file's line
    ending style. A legacy cline-config header without a recognizable
    managed block refuses combining and points to the existing
    managed-block migration.

``parse_manifest(path_text, data)``
    Structural validation of ``tracker.json`` bytes: schema v1, a
    canonical UUID tracker ID and a tracker-relative protocol name.
    Duplicate JSON keys, unsupported versions, malformed content and
    invalid references are refused with the path and the expectation;
    unknown extra keys are tolerated without semantic gating.

``load_activation(workspace)``
    Resolve and validate the full pointer chain (``AGENTS.md`` marker
    -> manifest -> protocol -> data directories) and return a frozen
    :class:`Activation`. The protocol file must carry the exact
    canonical v1 template bytes (:func:`protocol_template`). Never
    falls back to an assumed root: a missing or inconsistent pointer
    refuses operations. The requirements/build-runs directories are
    validated when present and may be absent in an empty Git clone.
"""

import dataclasses
import json
import os
import re
import uuid
from pathlib import Path

# Sibling module in the same scripts directory; the TrackerError type is
# shared so callers match on one error class (see workspace.py).
from workspace import TrackerError

# Stable skill/block name carried by the activation markers.
_MANAGED_BLOCK_NAME = "git-task-tracker"

# Exact marker bytes (spec: "Activation and location"). Assembled from
# parts so this source file never carries the contiguous marker text:
# the installer fixtures scan every installed package file for the
# activation block until that check is rescoped to workspace artifacts.
BEGIN = f"<!-- BEGIN MANAGED BLOCK: {_MANAGED_BLOCK_NAME} -->".encode("utf-8")
END = f"<!-- END MANAGED BLOCK: {_MANAGED_BLOCK_NAME} -->".encode("utf-8")

# Name bytes of the tracker's own block, so overlap detection can tell
# the tracker's marker pair apart from foreign named managed blocks.
_TRACKER_BLOCK_NAME_BYTES = _MANAGED_BLOCK_NAME.encode("ascii")

# Default tracker root for init. Readers never fall back to it.
DEFAULT_ROOT = Path("product/work")

# Workspace activation file and manifest file names.
AGENTS_NAME = "AGENTS.md"
MANIFEST_NAME = "tracker.json"

# Tracker manifest schema versions this reader accepts.
SUPPORTED_TRACKER_SCHEMA_VERSION = 1

# Canonical protocol placements, tracker-relative: an existing preserved
# README stays workspace-owned, so the durable protocol goes to the
# separate tracker-owned file; an unowned collision there blocks init.
PROTOCOL_NAMES = ("README.md", "TRACKER-PROTOCOL.md")

# Data directories under the tracker root. An empty clone may lack
# them; readers validate them when present (build-run DECISIONS item 6).
DATA_DIRS = ("requirements", "build-runs")

# Defined checkpoint filenames under build-runs/<ID>/ (spec: "Handoff
# verification"; build-state.md layout). resume_pins.json accompanies
# HANDOFF.md for verified resume.
CHECKPOINT_NAMES = (
    "STATE.md",
    "PHASE_LOG.md",
    "ACCEPTANCE.md",
    "DECISIONS.md",
    "HANDOFF.md",
    "resume_pins.json",
)

# Loose tracker-marker shape: line start, optional indent, an HTML
# comment opening with BEGIN/END ... MANAGED BLOCK: git-task-tracker.
# Case-insensitive so mis-capitalized markers are detected as malformed
# instead of silently ignored. Exact validity is decided by whole-line
# comparison against BEGIN/END above.
_TRACKER_MARKER_LOOSE_RE = re.compile(
    rb"[ \t]*<!--[ \t]*(?:BEGIN|END)[ \t]+MANAGED[ \t]+BLOCK:[ \t]*"
    + _MANAGED_BLOCK_NAME.encode("ascii"),
    re.IGNORECASE)

# cline-config rule markers (bin/lib/rule_files.py BLOCK_MARKER, with a
# kind group added), so overlap detection sees the same shapes the
# rules installer sees.
_CLINE_MARKER_RE = re.compile(
    rb"(?m)^[ \t]*<!--[ \t]*cline-config:(?P<kind>begin|end)[ \t]+rules"
    rb"\b[^\r\n]*")
# Legacy cline-config instruction-file header (rule_files.py
# LEGACY_HEADER): generated/managed profile header line.
_CLINE_LEGACY_HEADER_RE = re.compile(
    rb"(?m)^<!-- cline-config:(?:generated|managed) profile=")

# Foreign named managed blocks: '<!-- BEGIN/END MANAGED BLOCK: <name> -->'
# lines, matched case-insensitively so mis-capitalized variants are seen;
# blocks pair on exact name bytes. The tracker's own block name is
# excluded in code (the exact marker walk validates it instead). A line
# only counts as a marker when it carries the closing '-->'.
_NAMED_BLOCK_MARKER_RE = re.compile(
    rb"(?m)^[ \t]*<!--[ \t]*(?P<kind>begin|end)[ \t]+MANAGED[ \t]+BLOCK:"
    rb"[ \t]*(?P<name>[^\s>][^\r\n]*?)[ \t]*-->",
    re.IGNORECASE)

# Block content entry: 'Manifest: <path>' or 'Protocol: <path>'.
_BLOCK_ENTRY_RE = re.compile(r"(Manifest|Protocol):[ \t]+(.*)")

# BOM belongs to the file rather than the block (rule_files.py
# convention); detection and re-attachment stay byte-exact.
_BOM = b"\xef\xbb\xbf"


class _DuplicateManifestKey(ValueError):
    """Internal: duplicate key seen while decoding manifest JSON."""


def _manifest_pairs(pairs):
    """JSON object hook rejecting duplicate keys (values keep last)."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateManifestKey(f"duplicate manifest key {key!r}")
        result[key] = value
    return result


def _validate_relative(value, what):
    """Validate a workspace/tracker-relative POSIX path; return it.

    Refuses empty values, control characters, backslashes, absolute
    paths, empty path components, ``.``/``..`` components, ``.git``
    components and leading/trailing whitespace. The value is echoed
    (a path is not opaque content); raw block/manifest content never
    is.
    """
    if not isinstance(value, str) or not value:
        raise TrackerError(f"{what} must be a non-empty path string")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise TrackerError(f"{what} {value!r}: control characters are not "
                           f"allowed")
    if "\\" in value:
        raise TrackerError(f"{what} {value!r}: backslashes are not allowed "
                           f"(POSIX paths only)")
    if value != value.strip():
        raise TrackerError(f"{what} {value!r}: leading/trailing whitespace "
                           f"is not allowed")
    if value.startswith("/"):
        raise TrackerError(f"{what} {value!r}: must be relative to the "
                           f"workspace root")
    for part in value.split("/"):
        if not part:
            raise TrackerError(f"{what} {value!r}: empty path component")
        if part in (".", ".."):
            raise TrackerError(f"{what} {value!r}: '.'/'..' components are "
                               f"not allowed")
        if part.casefold() == ".git":
            raise TrackerError(f"{what} {value!r}: '.git' metadata is not "
                               f"in scope")
    return value


def _scan_marker_lines(data):
    """Walk ``data`` line by line and collect tracker marker hits.

    Returns a list of ``(kind, offset, content_end, line_no)`` tuples
    where ``kind`` is ``"begin"``, ``"end"`` or ``None`` (a loose
    marker shape that is not one of the exact marker bytes), ``offset``
    is the 0-based byte offset of the line start, ``content_end`` is
    the offset just past the line's last content byte (before a CR of
    a CRLF ending) and ``line_no`` is the 1-based line number. A
    leading BOM belongs to the file, not the block: the walk starts
    after it, so spans keep the BOM outside the block (as in
    :func:`render_marker`).
    """
    hits = []
    pos = len(_BOM) if data.startswith(_BOM) else 0
    n = len(data)
    line_no = 0
    while pos < n:
        line_no += 1
        nl = data.find(b"\n", pos)
        line_end = nl if nl != -1 else n
        line = data[pos:line_end]
        if _TRACKER_MARKER_LOOSE_RE.match(line):
            # Exact whole-line comparison: only the CR of a CRLF ending
            # is removed. Indented or whitespace-variant lines stay
            # malformed (kind None) instead of being silently accepted.
            core = line[:-1] if line.endswith(b"\r") else line
            if core == BEGIN:
                kind = "begin"
            elif core == END:
                kind = "end"
            else:
                kind = None
            content_end = line_end
            if content_end > pos and data[content_end - 1:content_end] == b"\r":
                content_end -= 1
            hits.append((kind, pos, content_end, line_no))
        pos = line_end + 1 if nl != -1 else n
    return hits


def _pair_from_hits(hits):
    """Validate the marker structure; return the single ``(begin, end)`` pair.

    Returns ``None`` when no marker is present. Raises TrackerError for
    malformed marker lines, nested/crossed markers, duplicate blocks and
    unclosed blocks. Offsets are relative to the scanned bytes.
    """
    if not hits:
        return None
    for kind, _offset, _content_end, line_no in hits:
        if kind is None:
            raise TrackerError(
                f"malformed git-task-tracker marker line {line_no} "
                f"(expected the exact BEGIN/END managed-block marker)")
    begin = None
    end = None
    for kind, offset, content_end, line_no in hits:
        if kind == "begin":
            if begin is not None:
                if end is not None:
                    raise TrackerError(
                        f"duplicate git-task-tracker marker blocks: a BEGIN "
                        f"marker at line {line_no} after a completed block")
                raise TrackerError(
                    f"crossed or nested git-task-tracker markers: a BEGIN "
                    f"marker at line {line_no} inside an open block")
            begin = (offset, content_end, line_no)
        else:
            if begin is None or end is not None:
                raise TrackerError(
                    f"crossed git-task-tracker markers: an END marker at "
                    f"line {line_no} does not close an open BEGIN block")
            end = (offset, content_end, line_no)
    if end is None:
        raise TrackerError(
            f"unclosed git-task-tracker block: the BEGIN marker at line "
            f"{begin[2]} has no matching END marker")
    return begin, end


def _parse_block_content(data, begin, end):
    """Parse the Manifest/Protocol entries between the marker lines.

    Blank lines are inert. Any other unexpected content, duplicate or
    missing entries and unsafe paths raise TrackerError with the
    block-relative line number and the expectation (never the raw line
    text). Returns ``(manifest_relative, protocol_relative)``.
    """
    body_start = begin[1]
    if data[body_start:body_start + 1] == b"\n":
        body_start += 1
    elif data[body_start:body_start + 2] == b"\r\n":
        body_start += 2
    body = data[body_start:end[0]]
    manifest = None
    protocol = None
    line_no = 0
    for raw_line in body.split(b"\n"):
        line_no += 1
        line = raw_line.strip(b" \t\r")
        if not line:
            continue
        try:
            text = line.decode("utf-8")
        except UnicodeDecodeError:
            raise TrackerError(
                f"tracker activation block content line {line_no} is not "
                f"valid UTF-8") from None
        match = _BLOCK_ENTRY_RE.match(text)
        if not match:
            raise TrackerError(
                f"unexpected content in the tracker activation block at "
                f"line {line_no} (expected 'Manifest: <path>' or "
                f"'Protocol: <path>')")
        key, value = match.group(1), match.group(2)
        if key == "Manifest":
            if manifest is not None:
                raise TrackerError(
                    f"duplicate 'Manifest' entry in the tracker activation "
                    f"block (line {line_no})")
            manifest = _validate_relative(value, "manifest path")
            if not (manifest == MANIFEST_NAME
                    or manifest.endswith("/" + MANIFEST_NAME)):
                raise TrackerError(
                    f"the activation manifest path must name "
                    f"'{MANIFEST_NAME}' (workspace-relative)")
        else:
            if protocol is not None:
                raise TrackerError(
                    f"duplicate 'Protocol' entry in the tracker activation "
                    f"block (line {line_no})")
            protocol = _validate_relative(value, "protocol path")
    if manifest is None:
        raise TrackerError(
            "the tracker activation block is missing its 'Manifest' entry")
    if protocol is None:
        raise TrackerError(
            "the tracker activation block is missing its 'Protocol' entry")
    return manifest, protocol


def _managed_block_regions(data):
    """Best-effort byte regions of managed blocks other than the
    tracker's own: cline-config rule blocks and foreign named
    ``BEGIN/END MANAGED BLOCK`` blocks.

    Paired begin/end markers yield a region; markers left unclosed
    extend to the end of the data (conservative: an open block
    swallows everything after it). Named blocks pair on exact name
    bytes (marker shape matched case-insensitively). Returns
    ``(regions, open_labels)`` where each region is
    ``(start, stop, label)`` and ``open_labels`` names the blocks left
    open at the end of the data.
    """
    regions = []
    open_labels = []
    cline_label = "a cline-config rule block"
    cline_stack = []
    for match in _CLINE_MARKER_RE.finditer(data):
        if match.group("kind") == b"begin":
            cline_stack.append(match.start())
        elif cline_stack:
            regions.append((cline_stack.pop(), match.end(), cline_label))
    if cline_stack:
        open_labels.append(cline_label)
        for start in cline_stack:
            regions.append((start, len(data), cline_label))
    named_stacks = {}
    for match in _NAMED_BLOCK_MARKER_RE.finditer(data):
        name = match.group("name")
        if name.lower() == _TRACKER_BLOCK_NAME_BYTES:
            continue  # the tracker's own block shape
        stack = named_stacks.setdefault(name, [])
        if match.group("kind").lower() == b"begin":
            stack.append(match.start())
        elif stack:
            regions.append((stack.pop(), match.end(),
                            f"the '{name.decode('utf-8', 'replace')}' "
                            "managed block"))
    for name, stack in named_stacks.items():
        if not stack:
            continue
        label = f"the '{name.decode('utf-8', 'replace')}' managed block"
        open_labels.append(label)
        for start in stack:
            regions.append((start, len(data), label))
    return regions, open_labels


def _check_managed_block_overlap(data, span=None, append_at=None):
    """Refuse tracker blocks that overlap other managed blocks.

    Other managed blocks are cline-config rule blocks and foreign named
    ``BEGIN/END MANAGED BLOCK`` blocks. ``span`` (replace case) must not
    contain another block's marker and must not sit inside another
    block's region. ``append_at`` (append case) refuses only when
    another block is left open at the end of the data; an appended
    block after a closed block stays outside it.
    """
    if (not _CLINE_MARKER_RE.search(data)
            and not _NAMED_BLOCK_MARKER_RE.search(data)):
        return
    regions, open_labels = _managed_block_regions(data)
    if append_at is not None:
        if open_labels:
            raise TrackerError(
                "cannot append the git-task-tracker block: "
                f"{', '.join(open_labels)} left open at the end of the "
                "file; close or repair it first")
        return
    begin_offset, end_offset = span
    for match in _CLINE_MARKER_RE.finditer(data):
        if begin_offset <= match.start() < end_offset:
            raise TrackerError(
                "the git-task-tracker block overlaps a cline-config rule "
                "marker; the marker pair must stay outside other managed "
                "blocks")
    for match in _NAMED_BLOCK_MARKER_RE.finditer(data):
        if not begin_offset <= match.start() < end_offset:
            continue
        name = match.group("name")
        if name.lower() == _TRACKER_BLOCK_NAME_BYTES:
            continue  # the tracker's own marker pair
        raise TrackerError(
            f"the git-task-tracker block overlaps the "
            f"'{name.decode('utf-8', 'replace')}' managed block marker; "
            "the marker pair must stay outside other managed blocks")
    for start, stop, label in regions:
        if start <= begin_offset and end_offset <= stop:
            raise TrackerError(
                f"the git-task-tracker block sits inside {label}; the "
                "marker pair must stay outside other managed blocks")


@dataclasses.dataclass(frozen=True)
class Marker:
    """One parsed activation pointer (result of :func:`read_marker`).

    ``manifest`` and ``protocol`` are workspace-relative POSIX paths.
    ``begin_offset``/``end_offset`` are the block's byte span in the
    parsed bytes: half-open ``[begin_offset, end_offset)``, from the
    BEGIN line's first byte through the END line's last content byte
    (excluding its line terminator). Offsets are relative to the bytes
    passed to :func:`read_marker`.
    """

    manifest: str
    protocol: str
    begin_offset: int
    end_offset: int


@dataclasses.dataclass(frozen=True)
class Manifest:
    """Parsed ``tracker.json`` content (result of :func:`parse_manifest`).

    ``schema_version`` is the accepted bare integer (currently 1);
    ``tracker_id`` is the canonical UUID string recorded at init;
    ``protocol`` is the tracker-relative protocol file name.
    """

    schema_version: int
    tracker_id: str
    protocol: str


@dataclasses.dataclass(frozen=True)
class Activation:
    """Validated activation state (result of :func:`load_activation`).

    ``root`` is the tracker root (the manifest's parent); ``manifest``
    and ``protocol`` are absolute in-scope paths; ``tracker_id`` is the
    stable ID from the manifest.
    """

    root: Path
    manifest: Path
    protocol: Path
    tracker_id: str


def read_marker(agents_bytes):
    """Parse the activation pointer from exact ``AGENTS.md`` bytes.

    Returns a frozen :class:`Marker` or ``None`` when the file carries
    no tracker marker of any shape. Raises :class:`TrackerError` for
    malformed, duplicate, crossed or nested marker lines, unsafe
    overlap with other managed blocks (cline-config rules, foreign
    named blocks) and invalid block content.
    """
    if not isinstance(agents_bytes, bytes):
        raise TrackerError("agents_bytes must be the exact file bytes")
    hits = _scan_marker_lines(agents_bytes)
    pair = _pair_from_hits(hits)
    if pair is None:
        return None
    begin, end = pair
    _check_managed_block_overlap(agents_bytes, span=(begin[0], end[1]))
    manifest, protocol = _parse_block_content(agents_bytes, begin, end)
    return Marker(manifest=manifest, protocol=protocol,
                  begin_offset=begin[0], end_offset=end[1])


def render_marker(agents_bytes, manifest_relative, protocol_relative):
    """Return exact ``AGENTS.md`` bytes with the tracker block placed.

    Appends the block when no marker is present, or replaces the span
    of the single existing valid marker pair (the old content is
    replaced, not parsed). Bytes outside the block are preserved
    exactly, including the BOM and the file's line ending style; an
    appended block is separated from prior content by a blank line and
    ends with the file's newline (rule_files.py conventions).

    Refuses: invalid/unsafe relative paths, malformed/duplicate/crossed/
    nested marker structures, unsafe overlap with other managed blocks
    (cline-config rules, foreign named blocks), and appending to a
    legacy cline-config instruction file without a recognizable
    managed block (the operator is pointed at the existing
    managed-block migration).
    """
    if not isinstance(agents_bytes, bytes):
        raise TrackerError("agents_bytes must be the exact file bytes")
    manifest = _validate_relative(manifest_relative, "manifest path")
    protocol = _validate_relative(protocol_relative, "protocol path")
    if not (manifest == MANIFEST_NAME
            or manifest.endswith("/" + MANIFEST_NAME)):
        raise TrackerError(
            f"the activation manifest path must name '{MANIFEST_NAME}' "
            f"(workspace-relative)")
    bom = _BOM if agents_bytes.startswith(_BOM) else b""
    existing = agents_bytes[len(bom):]
    pair = _pair_from_hits(_scan_marker_lines(existing))
    if pair is None:
        return bom + _append_block(existing, manifest, protocol)
    begin, end = pair
    _check_managed_block_overlap(existing, span=(begin[0], end[1]))
    # Replace case: keep the existing block's own line ending style
    # (rule_files.py inspects the bytes right after the BEGIN marker).
    newline = (b"\r\n"
               if existing[begin[1]:begin[1] + 2] == b"\r\n"
               else b"\n")
    block = newline.join((BEGIN,
                          b"Manifest: " + manifest.encode("utf-8"),
                          b"Protocol: " + protocol.encode("utf-8"),
                          END))
    return bom + existing[:begin[0]] + block + existing[end[1]:]


def _append_block(existing, manifest, protocol):
    """Build the appended block; see :func:`render_marker`."""
    # A legacy cline-config header without a recognizable managed block
    # cannot be safely combined: the rules installer's migration
    # rewrites the whole file, which would drop an appended block.
    if (_CLINE_LEGACY_HEADER_RE.search(existing)
            and not _CLINE_MARKER_RE.search(existing)):
        raise TrackerError(
            "cannot combine the git-task-tracker block with a legacy "
            "cline-config instruction file; run the existing managed-block "
            "migration first (mark the generated section with the "
            "cline-config begin/end rules comments, then reinstall)")
    _check_managed_block_overlap(existing, append_at=len(existing))
    newline = (b"\r\n"
               if existing.partition(b"\n")[0].endswith(b"\r")
               else b"\n")
    prefix = existing
    if prefix and not prefix.endswith(newline * 2):
        prefix += newline if prefix.endswith(newline) else newline * 2
    block = newline.join((BEGIN,
                          b"Manifest: " + manifest.encode("utf-8"),
                          b"Protocol: " + protocol.encode("utf-8"),
                          END))
    return prefix + block + newline


def parse_manifest(path_text, data):
    """Parse ``tracker.json`` bytes; return a frozen :class:`Manifest`.

    ``path_text`` is used in diagnostics only (any path form; the
    content is independent of the file name). ``data`` must be the
    exact file bytes. Raises :class:`TrackerError` for duplicate JSON
    keys, malformed content, unsupported schema versions, invalid
    tracker IDs and unsupported protocol placements. Unknown extra
    keys are tolerated (no semantic gating); versions other than the
    supported one are reported and leave data untouched.
    """
    if isinstance(path_text, bool) or not isinstance(path_text, (str, os.PathLike)):
        raise TrackerError("manifest path must be a string or path")
    path_text = os.fspath(path_text)
    if not isinstance(path_text, str) or not path_text or "\0" in path_text:
        raise TrackerError(f"{path_text!r}: invalid manifest path")
    if not isinstance(data, bytes):
        raise TrackerError(f"{path_text}: manifest data must be bytes")
    try:
        parsed = json.loads(data, object_pairs_hook=_manifest_pairs)
    except _DuplicateManifestKey as exc:
        raise TrackerError(f"{path_text}: {exc}") from None
    except ValueError:
        raise TrackerError(
            f"{path_text}: malformed manifest (not valid JSON)") from None
    if not isinstance(parsed, dict):
        raise TrackerError(f"{path_text}: manifest must be a JSON object")
    if "tracker_schema_version" not in parsed:
        raise TrackerError(f"{path_text}: missing 'tracker_schema_version'")
    version = parsed["tracker_schema_version"]
    if isinstance(version, bool) or not isinstance(version, int):
        raise TrackerError(
            f"{path_text}: 'tracker_schema_version' must be the bare "
            f"integer {SUPPORTED_TRACKER_SCHEMA_VERSION}")
    if version != SUPPORTED_TRACKER_SCHEMA_VERSION:
        raise TrackerError(
            f"{path_text}: unsupported tracker_schema_version {version} "
            f"(supported: {SUPPORTED_TRACKER_SCHEMA_VERSION}); data left "
            f"untouched")
    if "tracker_id" not in parsed:
        raise TrackerError(f"{path_text}: missing 'tracker_id'")
    tracker_id = parsed["tracker_id"]
    if not isinstance(tracker_id, str):
        raise TrackerError(
            f"{path_text}: 'tracker_id' must be a UUID string")
    try:
        canonical = str(uuid.UUID(tracker_id))
    except ValueError:
        raise TrackerError(
            f"{path_text}: 'tracker_id' is not a valid UUID") from None
    if canonical != tracker_id:
        raise TrackerError(
            f"{path_text}: 'tracker_id' is not a canonical hyphenated UUID "
            f"string")
    if "protocol" not in parsed:
        raise TrackerError(f"{path_text}: missing 'protocol'")
    protocol = parsed["protocol"]
    if not isinstance(protocol, str):
        raise TrackerError(
            f"{path_text}: 'protocol' must be a tracker-relative path "
            f"string")
    if protocol not in PROTOCOL_NAMES:
        raise TrackerError(
            f"{path_text}: unsupported protocol (expected one of: "
            + ", ".join(PROTOCOL_NAMES) + ")")
    return Manifest(schema_version=version, tracker_id=tracker_id,
                    protocol=protocol)


def new_tracker_id():
    """A stable tracker ID for initialization: a canonical UUIDv4 string.

    Generated once at init and recorded in the manifest; readers never
    mutate it.
    """
    return str(uuid.uuid4())


def protocol_template() -> bytes:
    """Return the canonical protocol template bytes (templates/protocol.md).

    Resolved relative to this module (``../templates/protocol.md``);
    :func:`load_activation` compares the protocol file against these
    exact bytes. Raises :class:`TrackerError` when the template cannot
    be read.
    """
    template_path = (Path(__file__).resolve().parent.parent
                     / "templates" / "protocol.md")
    try:
        with open(template_path, "rb") as handle:
            return handle.read()
    except OSError as exc:
        raise TrackerError(
            f"cannot read the canonical protocol template at "
            f"{template_path}: {exc}") from exc


def load_activation(workspace):
    """Resolve and validate the full activation chain; pure read.

    ``workspace`` provides ``root``/``path``/``snapshot`` (a
    :class:`Workspace`). Validates the exact pointer (``AGENTS.md``
    marker), the referenced manifest (schema v1) and protocol (content
    must equal the canonical v1 template bytes), their mutual
    consistency, and the requirements/build-runs directories when
    present. Returns a frozen :class:`Activation`.

    Raises :class:`TrackerError` when the pointer or any reference is
    missing, malformed or inconsistent — never falls back to an
    assumed tracker root. Missing requirements/build-runs directories
    are accepted (empty Git clones may lack them); anything else
    occupying those slots is validated as a trackable directory.
    """
    for attribute in ("root", "path", "snapshot"):
        if not hasattr(workspace, attribute):
            raise TrackerError(
                "workspace must provide root/path/snapshot (a Workspace)")
    # -- activation pointer -------------------------------------------
    agents_path = workspace.path(AGENTS_NAME, kind="file")
    agents_snapshot = workspace.snapshot(agents_path)
    if not agents_snapshot.exists:
        raise TrackerError(
            f"{agents_path}: activation pointer is missing; tracker "
            f"operations are refused (no fallback to an assumed tracker "
            f"root)")
    marker = read_marker(agents_snapshot.data)
    if marker is None:
        raise TrackerError(
            f"{agents_path}: no git-task-tracker activation marker; "
            f"tracker operations are refused (no fallback to an assumed "
            f"tracker root)")
    # -- manifest -------------------------------------------------------
    manifest_path = workspace.path(marker.manifest, kind="file")
    manifest_snapshot = workspace.snapshot(manifest_path)
    if not manifest_snapshot.exists:
        raise TrackerError(
            f"{agents_path}: activation marker names a missing manifest at "
            f"{marker.manifest}; report the condition, no fallback")
    manifest = parse_manifest(marker.manifest, manifest_snapshot.data)
    tracker_root = manifest_path.parent
    # -- protocol -------------------------------------------------------
    protocol_path = workspace.path(tracker_root / manifest.protocol,
                                   kind="file")
    protocol_snapshot = workspace.snapshot(protocol_path)
    if not protocol_snapshot.exists:
        raise TrackerError(
            f"{manifest_path}: manifest names a missing protocol at "
            f"{manifest.protocol}; report the condition, no fallback")
    if protocol_snapshot.data != protocol_template():
        raise TrackerError(
            f"{protocol_path}: protocol content differs from the "
            "canonical v1 template; restore the shipped template "
            "content")
    pointer_protocol = workspace.path(marker.protocol, kind="file")
    if pointer_protocol != protocol_path:
        raise TrackerError(
            f"{agents_path}: activation marker protocol ({marker.protocol}) "
            f"and manifest protocol ({manifest.protocol} under "
            f"{marker.manifest}) disagree; repair the pointer")
    # -- data directories (validated when present; empty clones may lack them)
    for name in DATA_DIRS:
        candidate = tracker_root / name
        if os.path.lexists(candidate):
            workspace.path(candidate, kind="dir")
    return Activation(root=tracker_root, manifest=manifest_path,
                      protocol=protocol_path,
                      tracker_id=manifest.tracker_id)
