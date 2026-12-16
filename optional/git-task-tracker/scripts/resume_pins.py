#!/usr/bin/env python3
"""Portable resume pins for the optional git-task-tracker skill.

Resume-phase slice (spec: "Handoff verification"; build-run DECISIONS
items 5 and 7): the machine-readable ``resume_pins.json`` that the
companion builder publishes next to ``HANDOFF.md``, and the strict
reader that verifies them on continuation. No Git branch/ancestry or
worktree drift checks, no CLI and no writer here: this module only
encodes the pins and verifies an existing pair.

Contract summary
----------------
``encode_pins(activation, record, handoff_bytes, branch, commit)``
    Deterministic UTF-8 JSON bytes (sorted keys, compact separators)
    with exactly the pins keys: ``resume_pins_schema_version`` (bare
    integer 1), ``tracker_id`` (from the activation), ``feature_id``
    (the record ID), ``spec_path`` (the exact canonical
    workspace-relative ``record.path``), ``spec_sha256``/``handoff_sha256``
    (lowercase SHA-256 of the exact record/handoff bytes), ``branch``
    and ``commit`` (a full lowercase 40/64-hex Git SHA). Identical
    inputs yield identical bytes.

``read_pins(ws, activation, record)``
    Verify one canonical checkpoint pair and return a frozen
    :class:`ResumePins`. Reads only the selected
    ``<activation.root>/build-runs/<record.record_id>/HANDOFF.md`` and
    its sibling ``resume_pins.json`` (both through ``ws.snapshot``, so
    the boundary rules apply) plus the record's own file at
    ``record.path`` for the drift gate; a data-provided path — in
    particular the pins' ``spec_path`` — is never followed, only
    compared. Verifies the pin identity (tracker ID, feature ID, spec
    path), refuses any snapshot drift of the record file from
    ``record.raw`` (the record must still carry exactly the parsed
    bytes), and requires both pinned digests to match the exact
    current bytes. Refuses malformed JSON, duplicate keys, non-standard
    constants, bad types, unsupported schema versions, a missing or
    legacy (pins-less) handoff, and workspace/Git boundary violations.
    Diagnostics name the scoped path and the expectation; they never
    echo raw pins content, handoff content or other opaque payload.

Unknown extra pins keys are tolerated without semantic gating (the
manifest convention); every documented key is required.
"""

import dataclasses
import hashlib
import json
import re
from pathlib import Path

# Sibling module in the same scripts directory; the TrackerError type is
# shared so callers match on one error class (see workspace.py).
from workspace import TrackerError

# Pins schema versions this reader accepts (spec: "Require pins schema
# v1").
RESUME_PINS_SCHEMA_VERSION = 1

# Defined checkpoint filenames under build-runs/<ID>/ (mirrored from
# activation.py CHECKPOINT_NAMES): the handoff and its pins sibling.
HANDOFF_NAME = "HANDOFF.md"
PINS_NAME = "resume_pins.json"

# The pins document keys, in schema order.
_PIN_KEYS = (
    "resume_pins_schema_version",
    "tracker_id",
    "feature_id",
    "spec_path",
    "spec_sha256",
    "handoff_sha256",
    "branch",
    "commit",
)

# Lowercase SHA-256 hex digest shape and full 40/64-hex Git OID shape
# (mirrored from status_update.py; whole-value matching via fullmatch).
_SHA256_RE = re.compile(r"[0-9a-f]{64}")
_FULL_SHA_RE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


@dataclasses.dataclass(frozen=True)
class ResumePins:
    """One validated ``resume_pins.json`` document.

    Every field is the exact pinned value; ``schema_version`` is the
    accepted bare integer (currently 1). The handoff bytes themselves
    are not carried: they are read through the normal builder path, and
    the pins are an integrity check, not evidence attestation.
    """

    schema_version: int
    tracker_id: str
    feature_id: str
    spec_path: str
    spec_sha256: str
    handoff_sha256: str
    branch: str
    commit: str


def _require_record_id(value, what):
    """One safe single path component for a record ID; return it.

    The inventory parser already validates the canonical ID shape; this
    light check refuses values that could not name one build-run
    directory component. Deeper boundary rules belong to
    ``Workspace.path``.
    """
    if not isinstance(value, str) or not value:
        raise TrackerError(f"{what} must be a non-empty string")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise TrackerError(f"{what}: control characters are not allowed")
    if "/" in value or "\\" in value:
        raise TrackerError(f"{what}: must be a single path component")
    if value in (".", "..") or value.startswith("."):
        raise TrackerError(f"{what}: unsafe path component")
    return value


def _require_relative_path(value, what):
    """Canonical workspace-relative POSIX path; return it unchanged.

    Mirrors the activation validator (a path is not opaque content, so
    it may appear in diagnostics): refuses empty values, control
    characters, backslashes, absolute paths, leading/trailing
    whitespace, empty ``.``/``..`` components and ``.git`` components.
    """
    if not isinstance(value, str) or not value:
        raise TrackerError(f"{what} must be a non-empty path string")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise TrackerError(f"{what}: control characters are not allowed")
    if "\\" in value:
        raise TrackerError(f"{what}: backslashes are not allowed "
                           f"(POSIX paths only)")
    if value != value.strip():
        raise TrackerError(f"{what}: leading/trailing whitespace is not "
                           f"allowed")
    if value.startswith("/"):
        raise TrackerError(f"{what}: must be relative to the workspace root")
    for part in value.split("/"):
        if not part:
            raise TrackerError(f"{what}: empty path component")
        if part in (".", ".."):
            raise TrackerError(f"{what}: '.'/'..' components are not allowed")
        if part.casefold() == ".git":
            raise TrackerError(f"{what}: '.git' metadata is not in scope")
    return value


def _require_branch(value, what):
    """A non-empty branch name free of control characters; return it.

    Full Git refname rules belong to the drift verifier (the next
    resume slice); the pins only need a safe, meaningful name.
    """
    if not isinstance(value, str) or not value:
        raise TrackerError(f"{what} must be a non-empty string")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise TrackerError(f"{what}: control characters are not allowed")
    return value


def _require_sha256(value, what):
    if not isinstance(value, str) or _SHA256_RE.fullmatch(value) is None:
        raise TrackerError(f"{what} must be a lowercase SHA-256 hex digest")
    return value


def _require_commit(value, what):
    if not isinstance(value, str) or _FULL_SHA_RE.fullmatch(value) is None:
        raise TrackerError(f"{what} must be a full lowercase 40 or 64 "
                           f"character Git SHA")
    return value


def encode_pins(activation, record, handoff_bytes, branch, commit):
    """Encode the deterministic ``resume_pins.json`` bytes; see above.

    ``activation`` provides ``tracker_id`` (a validated
    :class:`activation.Activation`); ``record`` provides ``record_id``,
    the canonical workspace-relative ``path`` and the exact ``raw``
    bytes (a parsed :class:`records.Record`); ``handoff_bytes`` are the
    exact handoff file bytes. Raises :class:`TrackerError` for invalid
    inputs; identical inputs always yield identical bytes.
    """
    if not hasattr(activation, "tracker_id"):
        raise TrackerError(
            "activation must provide tracker_id (an Activation)")
    for attribute in ("record_id", "path", "raw"):
        if not hasattr(record, attribute):
            raise TrackerError(
                "record must provide record_id/path/raw (a Record)")
    if not isinstance(activation.tracker_id, str) or not activation.tracker_id:
        raise TrackerError("activation tracker_id must be a non-empty string")
    record_id = _require_record_id(record.record_id, "record ID")
    spec_path = _require_relative_path(record.path, "record path")
    if not isinstance(record.raw, bytes):
        raise TrackerError("record raw must be the exact file bytes")
    if not isinstance(handoff_bytes, bytes):
        raise TrackerError("handoff_bytes must be the exact handoff bytes")
    branch = _require_branch(branch, "branch")
    commit = _require_commit(commit, "commit")
    pins = {
        "resume_pins_schema_version": RESUME_PINS_SCHEMA_VERSION,
        "tracker_id": activation.tracker_id,
        "feature_id": record_id,
        "spec_path": spec_path,
        "spec_sha256": hashlib.sha256(record.raw).hexdigest(),
        "handoff_sha256": hashlib.sha256(handoff_bytes).hexdigest(),
        "branch": branch,
        "commit": commit,
    }
    return json.dumps(pins, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def _parse_pins(pins_path, data):
    """Strictly parse the pins document; return the object.

    Mirrors the repository's strict JSON gates (duplicate keys,
    non-standard constants, decoder limits): refusals name the scoped
    path and the expectation, never the raw content.
    """
    def _no_repeated_keys(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise TrackerError(
                    f"{pins_path}: pins JSON must not repeat keys")
            obj[key] = value
        return obj

    def _no_constants(_name):
        raise TrackerError(
            f"{pins_path}: pins JSON must not carry non-standard "
            f"constants")

    try:
        parsed = json.loads(data, object_pairs_hook=_no_repeated_keys,
                            parse_constant=_no_constants)
    except json.JSONDecodeError:
        raise TrackerError(
            f"{pins_path}: malformed pins (not valid JSON)") from None
    except RecursionError:
        raise TrackerError(
            f"{pins_path}: pins JSON is nested too deeply") from None
    except ValueError as exc:
        # Python's integer digit limit makes the scanner raise a bare
        # ValueError for integers past the limit. The strictness hooks
        # raise TrackerError (a ValueError subclass) with clean messages
        # already, so re-raise those unchanged; never echo content.
        if isinstance(exc, TrackerError):
            raise
        raise TrackerError(
            f"{pins_path}: pins JSON integer exceeds the decoder's "
            f"digit limit") from None
    if not isinstance(parsed, dict):
        raise TrackerError(f"{pins_path}: pins must be a JSON object")
    return parsed


def read_pins(ws, activation, record):
    """Verify one canonical checkpoint pair; return :class:`ResumePins`.

    ``ws`` provides ``root``/``path``/``snapshot`` (a
    :class:`Workspace`); ``activation`` provides ``root``/``tracker_id``
    ; ``record`` provides ``record_id``/``path``/``raw``. Pure read: no
    working-tree, index or Git-metadata writes, and no branch or
    ancestry checks (the drift verifier owns those).
    """
    for attribute in ("root", "path", "snapshot"):
        if not hasattr(ws, attribute):
            raise TrackerError(
                "workspace must provide root/path/snapshot (a Workspace)")
    for attribute in ("root", "tracker_id"):
        if not hasattr(activation, attribute):
            raise TrackerError(
                "activation must provide root/tracker_id (an Activation)")
    for attribute in ("record_id", "path", "raw"):
        if not hasattr(record, attribute):
            raise TrackerError(
                "record must provide record_id/path/raw (a Record)")
    if not isinstance(activation.tracker_id, str) or not activation.tracker_id:
        raise TrackerError("activation tracker_id must be a non-empty string")
    record_id = _require_record_id(record.record_id, "record ID")
    spec_rel = _require_relative_path(record.path, "record path")
    if not isinstance(record.raw, bytes):
        raise TrackerError("record raw must be the exact file bytes")

    # -- the selected canonical pair (never a data-provided path) -----
    run_dir = Path(activation.root) / "build-runs" / record_id
    handoff_path = run_dir / HANDOFF_NAME
    pins_path = run_dir / PINS_NAME

    handoff = ws.snapshot(handoff_path)
    if not handoff.exists:
        raise TrackerError(
            f"{handoff_path}: handoff is missing; verified resume needs a "
            f"published handoff and pins")
    pins_snapshot = ws.snapshot(pins_path)
    if not pins_snapshot.exists:
        raise TrackerError(
            f"{pins_path}: resume pins are missing; a legacy handoff is "
            f"readable but cannot be verified")
    parsed = _parse_pins(pins_path, pins_snapshot.data)

    # -- structure and types ------------------------------------------
    for key in _PIN_KEYS:
        if key not in parsed:
            raise TrackerError(f"{pins_path}: missing '{key}'")
    version = parsed["resume_pins_schema_version"]
    if isinstance(version, bool) or not isinstance(version, int):
        raise TrackerError(
            f"{pins_path}: 'resume_pins_schema_version' must be the bare "
            f"integer {RESUME_PINS_SCHEMA_VERSION}")
    if version != RESUME_PINS_SCHEMA_VERSION:
        raise TrackerError(
            f"{pins_path}: unsupported resume_pins_schema_version "
            f"{version} (supported: {RESUME_PINS_SCHEMA_VERSION})")
    for key in ("tracker_id", "feature_id", "spec_path", "spec_sha256",
                "handoff_sha256", "branch", "commit"):
        if not isinstance(parsed[key], str):
            raise TrackerError(f"{pins_path}: '{key}' must be a string")
    _require_sha256(parsed["spec_sha256"], f"{pins_path}: 'spec_sha256'")
    _require_sha256(parsed["handoff_sha256"], f"{pins_path}: 'handoff_sha256'")
    _require_branch(parsed["branch"], f"{pins_path}: 'branch'")
    _require_commit(parsed["commit"], f"{pins_path}: 'commit'")

    # -- identity: the pins must bind this tracker, feature and spec --
    # Comparisons only; the values are never echoed and the pins'
    # spec_path is never followed as a file location.
    if parsed["tracker_id"] != activation.tracker_id:
        raise TrackerError(
            f"{pins_path}: pins bind a different tracker; refusing")
    if parsed["feature_id"] != record_id:
        raise TrackerError(
            f"{pins_path}: pins bind a different feature; refusing")
    if parsed["spec_path"] != spec_rel:
        raise TrackerError(
            f"{pins_path}: pins name a different spec path; refusing")

    # -- drift gate: the record must still carry exactly the parsed
    # bytes at its own canonical path (the inventory-owned location).
    spec_snapshot = ws.snapshot(spec_rel)
    if not spec_snapshot.exists:
        raise TrackerError(
            f"{spec_rel}: record file vanished; re-read the inventory "
            f"before resuming")
    if spec_snapshot.data != record.raw:
        raise TrackerError(
            f"{spec_rel}: record changed since the inventory read; re-read "
            f"the inventory before resuming")

    # -- both exact digests -------------------------------------------
    if parsed["spec_sha256"] != hashlib.sha256(record.raw).hexdigest():
        raise TrackerError(
            f"{pins_path}: 'spec_sha256' does not match the record bytes; "
            f"refusing")
    if parsed["handoff_sha256"] != hashlib.sha256(handoff.data).hexdigest():
        raise TrackerError(
            f"{pins_path}: 'handoff_sha256' does not match the handoff "
            f"bytes; refusing")

    return ResumePins(
        schema_version=version,
        tracker_id=parsed["tracker_id"],
        feature_id=parsed["feature_id"],
        spec_path=parsed["spec_path"],
        spec_sha256=parsed["spec_sha256"],
        handoff_sha256=parsed["handoff_sha256"],
        branch=parsed["branch"],
        commit=parsed["commit"],
    )
