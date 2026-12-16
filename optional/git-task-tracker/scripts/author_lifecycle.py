#!/usr/bin/env python3
"""Requirements-author lifecycle renderer and companion helper.

``render_lifecycle(record, action, *, actor, reason, next_action,
timestamp, release_required=None, upgrade=False)`` is the pure
renderer for the explicit requirements-workflow actions
``ready``/``close``/``reopen`` on one parsed record (a
``records.parse_record`` result for the exact bytes to render). No CLI
and no publication: the author workflow owns the semantic
requirements/release checks before calling. It returns the whole
record bytes: exactly one escaped history row is appended via
``tracking.render_update`` (prior history preserved), the
``delivery_status``/``requirements_status``/schema scalars are edited in
place (spacing/quotes/endings preserved), and every other byte is
preserved exactly. The rendered bytes are re-parsed and the record
identity (path, kind, ID, tracker number, parent, dependencies, title)
plus the requested status are revalidated before returning.

``run_lifecycle(ws, manifest, tracker_root, spec, action, *, actor,
reason, next_action, release_required=None, upgrade=False,
token=None)`` is the small companion helper for the mediated CLI — no
general transaction abstraction; the loaded context and renderer
functions are reused. Preview (``token=None``) resolves
:func:`build_context.load_context`, refuses record bytes that drifted
from the parsed snapshot, renders at the current UTC stamp and returns
``(record_path, action, data, token)`` without writing. Apply
(``token=TOKEN``) takes the same arguments: under the cooperating
lock it re-resolves and re-renders at the token's stamp, requires
exact token equality and publishes one compare-and-swap write. The
approval token is the canonical ``stamp + "." + SHA-256`` of the
compact sorted-key JSON of the structured bindings (workspace root,
tracker ID and root, record ID and path, action and options, the
SHA-256 of the exact before/after bytes, the file mode and the
stamp); malformed, stale, different or unavailable-scope approvals
are refused before any write.

Actions:

* ``ready`` — only DRAFT/BACKLOG (v1 legacy ``DEFINING`` accepted, stays
  v1): v1 reports ``READY TO BUILD``, v2 ``READY FOR DEVELOPMENT``. A v2
  feature requires an explicit ``release_required`` bool (no default is
  inferred); products carry no feature release flag. Stale blocker
  fields are cleared. A fresh readiness re-takes the release decision:
  an explicit ``release_required`` replaces the stored DRAFT flag
  (including after reopening); a stale draft decision is not immutable.
* ``close`` — feature only, unfinished (not already CLOSED/COMPLETE);
  requirements_status is preserved; v2 goes to ``CLOSED``. A v1 record
  has no CLOSED spelling: close requires explicit ``upgrade=True``
  (prior history/status spelling preserved) and, on a READY v1 record,
  an explicit ``release_required`` bool. No implicit migration.
* ``reopen`` — feature only, currently CLOSED: sets DRAFT/BACKLOG so
  readiness must be repeated before delivery; stale blocker fields are
  cleared.

A draft whose tracking section carries no history table at all gets the
canonical table added (under its single ``### Status history`` heading
or, with the heading, at the end of the section); an existing or
malformed table is never rewritten. Every render refusal is a
:class:`workspace.TrackerError` carrying the path; a refused render
never writes.
"""

import dataclasses
import datetime
import hashlib
import json
import re

from build_context import load_context
from records import parse_record
from status_write import replace_value, split_lines
from tracking import read_tracking, render_update
from workspace import TrackerError

_ACTIONS = frozenset({"ready", "close", "reopen"})

# The canonical UTC status stamp of a history row; mirrors the
# status_update stamp contract (shape plus a real UTC date and time).
_TIMESTAMP_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")

# The canonical approval token shape: the UTC stamp, a dot and the 64
# lowercase hex characters of the binding digest (run_lifecycle).
_TOKEN_RE = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z\.[0-9a-f]{64}")

# Fence, heading and table shapes mirrored from tracking.py so the
# history-table detection matches its append contract exactly.
_FENCE_OPEN_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})(.*)$")
_STATUS_HISTORY_RE = re.compile(r"^###[ \t]+Status history[ \t]*$")
_HISTORY_COLUMNS = ["UTC timestamp", "From", "To", "Actor",
                    "Evidence / reason"]
_HISTORY_HEADER = "| " + " | ".join(_HISTORY_COLUMNS) + " |"
_HISTORY_SEPARATOR = "|---|---|---|---|---|"

# Blocker tracking fields cleared when a record re-enters an active
# lifecycle state (ready/reopen); values mirror status_update's
# unblocking clear (the "not recorded" convention).
_BLOCKER_CLEARS = {"Current blocker": "None", "Blocker owner": "",
                   "Unblocking criterion": "", "Blocked prior stage": ""}


def _open_fence(line):
    """Return ``(char, length)`` for a code fence opening line, or None."""
    match = _FENCE_OPEN_RE.match(line)
    if match is None:
        return None
    marker = match.group(1)
    return (marker[0], len(marker))


def _closes_fence(line, char, length):
    """True when ``line`` closes a fence opened as ``(char, length)``."""
    body = line.lstrip(" \t")
    run = 0
    while run < len(body) and body[run] == char:
        run += 1
    if run < length:
        return False
    rest = body[run:]
    return rest == "" or rest.strip(" \t") == ""


def _table_cells(line):
    """Cells of a Markdown table row, or None (shape mirror of tracking)."""
    text = line.strip()
    if len(text) < 2 or text[0] != "|" or text[-1] != "|":
        return None
    return [cell.strip() for cell in text[1:-1].split("|")]


def _single_line(name, value, path):
    """Validate one argument as a non-empty single-line string."""
    if not isinstance(value, str) or not value.strip():
        raise TrackerError(f"{path}: {name} must be a non-empty "
                           "single-line string")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        raise TrackerError(f"{path}: {name} contains a control "
                           "character or newline")
    return value.strip()


def _stamp(path, value):
    """Canonical UTC stamp ``YYYY-MM-DDTHH:MM:SSZ``; real date and time."""
    if not isinstance(value, str) \
            or _TIMESTAMP_RE.fullmatch(value) is None:
        raise TrackerError(f"{path}: timestamp must be the canonical UTC "
                           "stamp YYYY-MM-DDTHH:MM:SSZ")
    try:
        datetime.datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        raise TrackerError(f"{path}: timestamp is not a real UTC date "
                           "and time") from None
    return value


def _ensure_history_table(record):
    """Record bytes with the canonical history table when none exists.

    The five-column table (header + separator) is added only when it is
    completely absent: under the section's single ``### Status history``
    heading, or — with the heading — at the end of the section. An
    existing or malformed table is never rewritten; ``render_update``
    appends to a valid table and refuses a malformed one.
    """
    section = read_tracking(record)
    entries = split_lines(
        record.raw[section.start:section.end].decode("utf-8"))
    fence = None
    headings = []
    tables = []
    for index, (logical, _) in enumerate(entries):
        if fence is not None:
            if _closes_fence(logical, fence[0], fence[1]):
                fence = None
            continue
        opened = _open_fence(logical)
        if opened is not None:
            fence = opened
            continue
        if _STATUS_HISTORY_RE.match(logical):
            headings.append(index)
        elif _table_cells(logical) == _HISTORY_COLUMNS:
            tables.append(index)
    if tables:
        return record.raw
    if len(headings) == 1:
        anchor = headings[0]
        if not entries[anchor][1]:
            entries[anchor] = (entries[anchor][0], "\n")
        ending = entries[anchor][1]
        entries[anchor + 1:anchor + 1] = [
            ("", ending), (_HISTORY_HEADER, ending),
            (_HISTORY_SEPARATOR, ending)]
        new_section = "".join(logical + line_ending
                              for logical, line_ending in entries
                              ).encode("utf-8")
    else:
        if len(headings) > 1:
            raise TrackerError(
                f"{record.path}: cannot add a history table: expected "
                "exactly one '### Status history' heading")
        # Append the heading and table at the end of the section text.
        section_text = record.raw[section.start:section.end].decode(
            "utf-8")
        ending = "\n"
        if section_text.endswith("\r\n"):
            ending = "\r\n"
        elif section_text and not section_text.endswith("\n"):
            # The section's last line carries no ending; give it one.
            section_text += "\n"
        new_section = (section_text
                       + "### Status history" + ending
                       + "" + ending
                       + _HISTORY_HEADER + ending
                       + _HISTORY_SEPARATOR + ending).encode("utf-8")
    # Splice the updated section back into the untouched record bytes;
    # the bounds are line boundaries, so every other byte is preserved.
    return (record.raw[:section.start] + new_section
            + record.raw[section.end:])


def render_lifecycle(record, action, *, actor, reason, next_action,
                     timestamp, release_required=None, upgrade=False):
    """Render one lifecycle action; see the module docstring.

    ``actor``/``reason``/``next_action`` must be non-empty single-line
    strings (the history row and the ``Next action`` field);
    ``timestamp`` must be the canonical UTC stamp. Returns the exact
    rendered bytes; raises :class:`TrackerError` for every refusal.
    """
    path = record.path
    if not isinstance(action, str) or action not in _ACTIONS:
        raise TrackerError(f"{path}: lifecycle action must be one of: "
                           "close, ready, reopen")
    if not isinstance(upgrade, bool):
        raise TrackerError(f"{path}: 'upgrade' must be a bool")
    if release_required is not None \
            and not isinstance(release_required, bool):
        raise TrackerError(f"{path}: 'release_required' must be a bool")
    actor = _single_line("actor", actor, path)
    reason = _single_line("reason", reason, path)
    next_action = _single_line("next_action", next_action, path)
    timestamp = _stamp(path, timestamp)

    kind = record.kind
    schema = record.schema_version
    delivery = record.delivery_normalized
    requirements = record.requirements_status

    if action == "ready":
        if requirements != "DRAFT" or delivery != "BACKLOG":
            raise TrackerError(
                f"{path}: ready requires a DRAFT/BACKLOG record (got "
                f"{requirements!r}/{delivery!r})")
        if schema == 2 and kind == "feature":
            if not isinstance(release_required, bool):
                raise TrackerError(
                    f"{path}: ready on a v2 feature requires an explicit "
                    "release_required bool (no default is inferred)")
        elif release_required is not None or upgrade:
            raise TrackerError(
                f"{path}: release_required/upgrade are not applicable to "
                "ready on a v1 record or a product (products carry no "
                "feature release flag)")
        target = "READY TO BUILD" if schema == 1 \
            else "READY FOR DEVELOPMENT"
        target_requirements = "READY"
        target_schema = schema
        flag = release_required
        clears = True
    elif action == "close":
        if kind != "feature":
            raise TrackerError(f"{path}: close applies to feature records "
                               f"only (got kind {kind!r})")
        if delivery in ("CLOSED", "COMPLETE"):
            raise TrackerError(
                f"{path}: close requires unfinished work (the record is "
                f"already {delivery!r})")
        if schema == 1:
            if not upgrade:
                raise TrackerError(
                    f"{path}: v1 records have no CLOSED spelling; close "
                    "requires an explicit upgrade (upgrade=True); there "
                    "is no implicit migration")
            if requirements == "READY" \
                    and not isinstance(release_required, bool):
                raise TrackerError(
                    f"{path}: upgrading a READY v1 record requires an "
                    "explicit release_required bool")
        elif upgrade or release_required is not None:
            raise TrackerError(
                f"{path}: upgrade/release_required only apply to a v1 "
                "record upgrading to the v2-only CLOSED status")
        target = "CLOSED"
        target_requirements = requirements
        target_schema = 2
        flag = release_required
        clears = False
    else:
        if kind != "feature":
            raise TrackerError(f"{path}: reopen applies to feature records "
                               f"only (got kind {kind!r})")
        if delivery != "CLOSED":
            raise TrackerError(
                f"{path}: reopen requires a CLOSED feature (got "
                f"{delivery!r})")
        if upgrade or release_required is not None:
            raise TrackerError(
                f"{path}: upgrade/release_required are not applicable to "
                "reopen")
        target = "BACKLOG"
        target_requirements = "DRAFT"
        target_schema = schema
        flag = None
        clears = True

    # -- tracking section: one history row, stale blocker clears --------
    current = read_tracking(record).fields
    fields = {"Next action": next_action}
    if clears:
        for label, value in _BLOCKER_CLEARS.items():
            if label in current:
                fields[label] = value
    base = dataclasses.replace(record, raw=_ensure_history_table(record))
    data = render_update(base, fields, timestamp=timestamp,
                         previous=record.delivery_raw, target=target,
                         actor=actor, reason=reason)

    # -- frontmatter scalars (spacing/quotes/endings preserved) ---------
    entries = split_lines(data.decode("utf-8"))
    end = next((i for i in range(1, len(entries))
                if entries[i][0] == "---"), None)
    if end is None:
        raise TrackerError(f"{path}: malformed YAML frontmatter block")

    def _hits(prefix):
        return [i for i in range(1, end)
                if entries[i][0].startswith(prefix)]

    hits = _hits("delivery_status:")
    if len(hits) != 1:
        raise TrackerError(f"{path}: expected one frontmatter "
                           "'delivery_status' line")
    entries[hits[0]] = replace_value(entries[hits[0]], target)
    if target_requirements != requirements:
        hits = _hits("requirements_status:")
        if len(hits) != 1:
            raise TrackerError(f"{path}: expected one frontmatter "
                               "'requirements_status' line")
        entries[hits[0]] = replace_value(entries[hits[0]],
                                         target_requirements)
    if target_schema != schema:
        hits = _hits("requirements_schema_version:")
        if (len(hits) != 1
                or entries[hits[0]][0].split(":", 1)[1].strip()
                != str(schema)):
            raise TrackerError(f"{path}: frontmatter must declare bare "
                               f"'requirements_schema_version: {schema}'")
        entries[hits[0]] = replace_value(entries[hits[0]],
                                         str(target_schema))
    if flag is not None:
        hits = _hits("release_required:")
        if len(hits) > 1:
            raise TrackerError(f"{path}: expected one frontmatter "
                               "'release_required' line")
        if len(hits) == 1:
            stored = entries[hits[0]][0].split(":", 1)[1].strip()
            # A fresh readiness re-takes the release decision, so the
            # explicit value replaces a stored DRAFT flag (including
            # after reopening); a stale draft decision is not
            # immutable. Other actions keep the stored flag immutable.
            if stored != str(flag).lower() \
                    and not (action == "ready"
                             and requirements == "DRAFT"):
                raise TrackerError(
                    f"{path}: the record already declares a different "
                    "release_required; refusing to change it implicitly")
            entries[hits[0]] = replace_value(entries[hits[0]],
                                             str(flag).lower())
        else:
            eol = entries[end][1] or (entries[end - 1][1] if end > 1
                                      else "\n")
            entries.insert(end,
                           ("release_required: " + str(flag).lower(), eol))

    data = "".join(logical + tail for logical, tail in entries).encode("utf-8")

    # -- revalidate the rendered bytes ----------------------------------
    confirmed = parse_record(record.path, data)
    if action == "ready" and schema == 2 and kind == "feature":
        expected_flag = flag
    elif action == "close" and schema == 1:
        expected_flag = flag
    else:
        expected_flag = record.release_required
    if (any(getattr(confirmed, key) != getattr(record, key) for key in
            ("path kind record_id parent depends_on tracker_number "
             "title".split()))
            or confirmed.requirements_status != target_requirements
            or confirmed.delivery_raw != target
            or confirmed.delivery_normalized
            != ("READY FOR DEVELOPMENT" if action == "ready" else target)
            or confirmed.schema_version != target_schema
            or confirmed.release_required is not expected_flag):
        raise TrackerError(f"{path}: the rendered record does not match "
                           "the requested lifecycle action")
    return data


# -- companion lifecycle helper (preview / token-gated apply) ----------


def _split_token(token):
    """Split an approval token into ``(stamp, digest)``.

    The token is the canonical preview token: the UTC stamp, a dot and
    64 lowercase hex digest characters. A malformed token is refused
    without echoing its content.
    """
    if not isinstance(token, str) \
            or _TOKEN_RE.fullmatch(token) is None:
        raise TrackerError(
            "approval token must be the canonical preview token "
            "YYYY-MM-DDTHH:MM:SSZ followed by a dot and 64 lowercase "
            "hex digest characters")
    stamp, _, digest = token.rpartition(".")
    try:
        datetime.datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        raise TrackerError(
            "approval token stamp is not a real UTC date and time") \
            from None
    return stamp, digest


def _lifecycle_token(ws, activation, record, snapshot, data, action,
                     release_required, upgrade, stamp):
    """The canonical approval token ``stamp + "." + SHA-256``.

    The digest is the SHA-256 of the compact sorted-key JSON of the
    structured bindings: the workspace root, the tracker ID and root,
    the record ID and path, the action and its options, the SHA-256 of
    the exact before bytes and of the exact proposed bytes, the file
    mode and the stamp. Deterministic: identical inputs yield the
    identical token.
    """
    digest = {
        "workspace_root": str(ws.root),
        "tracker_root": str(activation.root),
        "tracker_id": activation.tracker_id,
        "record_id": record.record_id,
        "path": record.path,
        "action": action,
        "options": {"release_required": release_required,
                    "upgrade": bool(upgrade)},
        "timestamp": stamp,
        "before": hashlib.sha256(snapshot.data).hexdigest(),
        "mode": snapshot.mode,
        "after": hashlib.sha256(data).hexdigest(),
    }
    blob = json.dumps(digest, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")
    return f"{stamp}.{hashlib.sha256(blob).hexdigest()}"


def _resolve_render(ws, manifest, tracker_root, spec, action, *,
                    actor, reason, next_action, release_required,
                    upgrade, stamp):
    """Resolve the explicit context, refuse drifted record bytes and
    render the exact proposed bytes at ``stamp`` via
    :func:`render_lifecycle`. Returns
    ``(activation, record, snapshot, data)``. Pure read: no writes and
    no lock."""
    activation, _graph, record = load_context(
        ws, manifest, tracker_root, spec)
    snapshot = ws.snapshot(record.path)
    if not snapshot.exists or snapshot.data != record.raw:
        raise TrackerError(
            f"{record.path}: record changed since the context load; "
            "refusing to render lifecycle bytes for stale record")
    data = render_lifecycle(
        record, action, actor=actor, reason=reason,
        next_action=next_action, timestamp=stamp,
        release_required=release_required, upgrade=upgrade)
    return activation, record, snapshot, data


def run_lifecycle(ws, manifest, tracker_root, spec, action, *,
                  actor, reason, next_action,
                  release_required=None, upgrade=False, token=None):
    """Preview or apply one requirements-author lifecycle action; see
    the module docstring.

    ``token=None`` previews (no lock, no write): the current UTC stamp
    renders the proposal and the approval token is returned.
    ``token=TOKEN`` applies the same arguments: under the cooperating
    lock the context is re-resolved and re-rendered at the token's
    stamp, the recomputed token must equal the given token exactly and
    the rendered bytes are published by one compare-and-swap
    :meth:`workspace.Workspace.publish`. Returns
    ``(record_path, action, data, token)`` in both modes. Every
    refusal raises :class:`workspace.TrackerError`; no refusal writes.
    """
    for attribute in ("root", "path", "snapshot", "locked", "publish"):
        if not hasattr(ws, attribute):
            raise TrackerError(
                "workspace must provide root/path/snapshot/locked/"
                "publish (a Workspace)")
    if token is None:
        stamp = datetime.datetime.now(
            datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        activation, record, snapshot, data = _resolve_render(
            ws, manifest, tracker_root, spec, action,
            actor=actor, reason=reason, next_action=next_action,
            release_required=release_required, upgrade=upgrade,
            stamp=stamp)
        approval = _lifecycle_token(
            ws, activation, record, snapshot, data, action,
            release_required, upgrade, stamp)
        return record.path, action, data, approval
    stamp, _digest = _split_token(token)
    with ws.locked():
        activation, record, snapshot, data = _resolve_render(
            ws, manifest, tracker_root, spec, action,
            actor=actor, reason=reason, next_action=next_action,
            release_required=release_required, upgrade=upgrade,
            stamp=stamp)
        approval = _lifecycle_token(
            ws, activation, record, snapshot, data, action,
            release_required, upgrade, stamp)
        if approval != token:
            raise TrackerError(
                f"{record.path}: the approval token does not match the "
                "current lifecycle state; re-read the preview and retry "
                "with a fresh approval")
        ws.publish(record.path, snapshot, data)
        return record.path, action, data, token
