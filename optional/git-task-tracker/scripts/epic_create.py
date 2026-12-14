"""Epic index row creator for the optional git-task-tracker skill.

Pure renderer: adds exactly one ``### Epic index`` row to a product
record's PRD (the "Product feature index" contract slice parsed by
``product_index.parse_product``). An existing Epic index table gets one
appended data row (an empty table — header and separator only — is
supported); when no Epic index exists, a new canonical section is
inserted just before the record's ``## Delivery tracking`` heading.
All other bytes (Feature index, delivery history, line endings incl.
CRLF) are preserved verbatim via ``status_write.split_lines`` /
``replace_value``. Pipes in title/goal are escaped per
``product_index`` cell rules; newlines and empty title/goal are
refused.

Schema v1 records refuse Epic grouping and must be upgraded first
(``upgrade=True``): frontmatter ``requirements_schema_version``
becomes 2 and the legacy ``delivery_status`` spelling is normalized in
place (``record.delivery_normalized``), while delivery history keeps
its original bytes. Schema v2 records refuse ``upgrade=True``.

After rendering, the bytes are reparsed (``records.parse_record`` plus
``product_index.parse_product``) and must differ from the input by
exactly one epic index row, with the feature index and schema
contract intact, else a workspace :class:`TrackerError` is raised.

Mechanical plan/apply (no CLI)
------------------------------
``plan_epic(ws, manifest, tracker_root, spec, title, goal, *,
upgrade=False)``
    Pure read: the explicit :func:`build_context.load_context` check
    resolves ``spec`` to one unique product record, the shared
    ``identity.next_number`` sequence allocates the epic number over
    the fresh inventory/graph pair, and :func:`render_epic` produces
    the exact proposed bytes (the drift gate refuses a file that
    changed since the inventory read). Returns a frozen
    :class:`EpicPlan` (absolute path, record ID, number, exact bytes,
    approval token).

``apply_epic(ws, manifest, tracker_root, spec, title, goal, token, *,
upgrade=False)``
    Publishes one approved plan under a single ``ws.locked()`` and
    returns ``(plan, replayed)``. Decodes the token strictly first
    (canonical URL-safe base64 JSON, exact keys/types, never echoing
    raw token content), then under the lock revalidates the approval
    bindings (workspace root, tracker root, tracker ID, product
    path/ID, number, title/goal digests, upgrade flag, before/after
    byte digests and mode). An exact replay (current bytes digest to
    the approved ``after`` with the same mode) is only accepted when
    ``graph.numbers[number]`` still uniquely names this epic's PRD.
    Otherwise the exact ``before`` state is required; the full plan is
    rerun under the lock and must reproduce the given token before one
    compare-and-swap ``ws.publish``. Stale state refuses with
    fresh-preview advice. The caller must not already hold the lock.

Approval token (schema 1, operation ``epic``): canonical JSON (sorted
keys, compact separators) binding ``workspace_root``/``tracker_root``/
``tracker_id`` (scope), the product ``path`` and ``record_id``,
``number``, ``before``/``after`` (SHA-256 of the exact current/proposed
bytes), ``mode``, ``title``/``goal`` (SHA-256 digests; raw content is
never embedded) and ``upgrade``.

Planner and publication wiring beyond this mechanical slice are later
work.
"""

import base64
import dataclasses
import hashlib
import json
import re
from pathlib import Path

import build_context
import records
import product_index
import status_write
from graph import build_graph
from identity import next_number
from workspace import TrackerError

_DELIVERY_HEADING_RE = re.compile(r"^##[ \t]+Delivery tracking[ \t]*$")
_EPIC_ROW = "| {} | {} | {} |"
_EPIC_HEADER = "| ID | Title | Goal |"
_EPIC_SEPARATOR = "| --- | --- | --- |"


def _fail(path_text, condition):
    """Raise the shared TrackerError: path plus condition."""
    raise TrackerError(f"{path_text}: {condition}")


def _cell(text):
    """Escape pipes for a product_index table cell."""
    return text.replace("|", "\\|")


def _check_text(path_text, field, value):
    """Refuse non-string, empty/blank and newline-bearing cell text."""
    if not isinstance(value, str) or not value.strip():
        _fail(path_text, f"{field} must be a non-empty string")
    if "\n" in value or "\r" in value:
        _fail(path_text, f"{field} must not contain newlines")


def _upgrade_frontmatter(entries, path_text, normalized):
    """In-place v1 -> v2 frontmatter edit (same entry count)."""
    end = next((i for i in range(1, len(entries))
                if entries[i][0] == "---"), None)
    if end is None:
        _fail(path_text, "malformed YAML frontmatter block")
    hits = [i for i in range(1, end)
            if entries[i][0].startswith("requirements_schema_version:")]
    if (len(hits) != 1
            or entries[hits[0]][0].split(":", 1)[1].strip() != "1"):
        _fail(path_text, "frontmatter must declare bare "
                         "'requirements_schema_version: 1'")
    entries[hits[0]] = status_write.replace_value(entries[hits[0]], "2")
    hits = [i for i in range(1, end)
            if entries[i][0].startswith("delivery_status:")]
    if len(hits) != 1:
        _fail(path_text, "expected one frontmatter 'delivery_status' line")
    entries[hits[0]] = status_write.replace_value(entries[hits[0]],
                                                  normalized)


def _find_tracking(lines):
    """0-based index of the real ``## Delivery tracking`` heading
    outside fenced code (fence tracking mirrors records.py), else None."""
    fence = None
    for index, line in enumerate(lines):
        if fence is not None:
            body = line.lstrip(" \t")
            rest = body.lstrip(fence[0])
            if len(body) - len(rest) >= fence[1] and not rest.strip(" \t"):
                fence = None
            continue
        opened = product_index._FENCE_OPEN_RE.match(line)
        if opened is not None:
            fence = (opened.group(1)[0], len(opened.group(1)))
        elif _DELIVERY_HEADING_RE.match(line):
            return index
    return None


def _epic_table_end(lines, heading_index, path_text):
    """``(last_line_index, column_map)`` for the Epic table under
    ``heading_index``; ``last_line_index`` is the 0-based index of the
    last table line (the separator row when the table holds no data
    rows)."""
    rows, column_map = product_index._table_rows(
        lines, heading_index, path_text, "epic index",
        product_index._EPIC_COLUMNS)
    if rows:
        return rows[-1][0] - 1, column_map
    index = heading_index + 1
    while index < len(lines) and not lines[index].strip():
        index += 1
    return index + 1, column_map


def _epic_row(column_map, number, title, goal):
    """One appended row in the table's parsed column order (the column
    order is free; ``column_map`` maps each canonical name to its
    position)."""
    cells = {"id": str(number), "title": _cell(title), "goal": _cell(goal)}
    order = [name for _position, name in sorted(
        (position, name) for name, position in column_map.items())]
    return "| " + " | ".join(cells[name] for name in order) + " |"


def _tail_at(entries, index):
    """Line ending for the line at ``index``, terminating an
    unterminated final line so an appended row starts on its own line."""
    tail = entries[index][1]
    if not tail:
        entries[index] = (entries[index][0], "\n")
        return "\n"
    return tail


def _eol_for_insert(entries, index):
    """Line ending for lines inserted before ``index`` (CRLF preserved
    from the surrounding record)."""
    if entries[index][1]:
        return entries[index][1]
    if index > 0 and entries[index - 1][1]:
        return entries[index - 1][1]
    return "\n"


def _prove(record, before, data, number, title, goal, upgraded, path_text):
    """Reparse the rendered bytes; only one epic row may have been
    added. Returns ``data`` unchanged on success."""
    after_record = records.parse_record(path_text, data)
    after = product_index.parse_product(after_record)
    old_rows = {(epic.number, epic.title, epic.goal)
                for epic in before.epics}
    new_rows = {(epic.number, epic.title, epic.goal)
                for epic in after.epics}
    if (len(new_rows) != len(old_rows) + 1
            or new_rows - old_rows != {(number, title, goal)}):
        _fail(path_text, "rendered record does not add exactly one "
                         "epic index row")

    def features(index):
        return {(row.record_id, row.requirements_path, row.depends_on,
                 row.epic_number) for row in index.features}

    if features(after) != features(before):
        _fail(path_text, "rendered record changed the feature index")
    if upgraded:
        if (after_record.schema_version != 2
                or after_record.delivery_raw != record.delivery_normalized
                or after_record.delivery_normalized
                != record.delivery_normalized):
            _fail(path_text, "rendered record does not match the approved "
                             "v1 -> v2 upgrade")
    elif after_record.schema_version != record.schema_version:
        _fail(path_text, "rendered record changed the schema version")
    return data


def render_epic(record, number, title, goal, *, upgrade=False):
    """Render record bytes with one new Epic index row; see the module
    docstring. Raises the workspace :class:`TrackerError` on refusal."""
    index = product_index.parse_product(record)
    path_text = record.path
    if record.schema_version == 1:
        if not upgrade:
            _fail(path_text, "Epic grouping is schema v2 only; v1 records "
                             "need an explicit upgrade first")
    elif upgrade:
        _fail(path_text, "schema v2 records cannot request an upgrade")
    if isinstance(number, bool) or not isinstance(number, int) or number < 1:
        _fail(path_text, "epic number must be a positive integer")
    _check_text(path_text, "title", title)
    _check_text(path_text, "goal", goal)
    if any(epic.number == number for epic in index.epics):
        _fail(path_text, f"duplicate epic ID {number}")

    entries = status_write.split_lines(record.raw.decode("utf-8"))
    lines = [logical for logical, _tail in entries]
    if upgrade:
        _upgrade_frontmatter(entries, path_text,
                             record.delivery_normalized)
    row = _EPIC_ROW.format(number, _cell(title), _cell(goal))
    _, epic_headings = product_index._find_headings(lines)
    if epic_headings:
        end, column_map = _epic_table_end(lines, epic_headings[0],
                                          path_text)
        row = _epic_row(column_map, number, title, goal)
        entries.insert(end + 1, (row, _tail_at(entries, end)))
    else:
        tracking = _find_tracking(lines)
        if tracking is None:
            _fail(path_text, "missing the '## Delivery tracking' section "
                             "(cannot place a new Epic index)")
        eol = _eol_for_insert(entries, tracking)
        block = ["### Epic index", "", _EPIC_HEADER, _EPIC_SEPARATOR,
                 row, ""]
        entries[tracking:tracking] = [(text, eol) for text in block]
    data = "".join(logical + tail for logical, tail in entries).encode(
        "utf-8")
    return _prove(record, index, data, number, title, goal, upgrade,
                  path_text)


# -- mechanical plan/apply (no CLI) ------------------------------------

# Approval token schema version and operation.
_APPROVAL_SCHEMA = 1
_OPERATION = "epic"

# Bounded length (characters) of an approval token: the legitimate
# token is the compact deterministic JSON document of
# :func:`_approval_token`; the bound refuses pathological input before
# any decoding (mirrors draft.py/status_update.py).
_MAX_APPROVAL_LEN = 8192

# The exact key set :func:`_approval_token` emits; a decoded token
# must carry exactly these keys.
_APPROVAL_KEYS = frozenset({
    "schema", "operation", "workspace_root", "tracker_root",
    "tracker_id", "path", "record_id", "number", "before", "mode",
    "after", "title", "goal", "upgrade",
})

# Lowercase SHA-256 hex digest shape; never echoes the offending value.
_SHA256_RE = re.compile(r"[0-9a-f]{64}")


@dataclasses.dataclass(frozen=True)
class EpicPlan:
    """Immutable result of :func:`plan_epic`; pure preview.

    ``path`` is the absolute PRD path inside the workspace;
    ``record_id`` and ``number`` the bound product identity and the
    allocated epic number; ``data`` the exact bytes to publish;
    ``approval`` the URL-safe base64 JSON token described in the
    module docstring (for the later CLI).
    """

    path: Path
    record_id: str
    number: int
    data: bytes
    approval: str


def _digest(text):
    """SHA-256 hex digest of the UTF-8 encoding of ``text``."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _approval_token(ws, activation, record, snapshot, data, number,
                    title, goal, upgrade):
    """The URL-safe base64 JSON approval token; see module docstring.

    Binds the scope (workspace root, tracker root, tracker ID), the
    product path/ID, the allocated number, the exact before/after byte
    digests and mode, the title/goal digests and the upgrade flag.
    Deterministic: no raw title/goal content and no external state are
    embedded; identical inputs yield the identical token.
    """
    digest = {
        "schema": _APPROVAL_SCHEMA,
        "operation": _OPERATION,
        "workspace_root": str(ws.root),
        "tracker_root": str(activation.root),
        "tracker_id": activation.tracker_id,
        "path": record.path,
        "record_id": record.record_id,
        "number": number,
        "before": hashlib.sha256(snapshot.data).hexdigest(),
        "mode": snapshot.mode,
        "after": hashlib.sha256(data).hexdigest(),
        "title": _digest(title),
        "goal": _digest(goal),
        "upgrade": bool(upgrade),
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
    :func:`_approval_token` emits — sorted keys, compact separators)
    carrying exactly the keys :func:`_approval_token` emits, with the
    expected types: the bound schema version and operation, lowercase
    SHA-256 digests, an integer number/mode and a boolean upgrade.
    Every refusal is a :class:`TrackerError` that never echoes raw
    token content (mirrors draft.py/status_update.py).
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
                "path", "record_id"):
        if not isinstance(parsed[key], str) or not parsed[key]:
            raise TrackerError(
                f"approval token field {key!r} must be a non-empty "
                f"string")
    for key in ("before", "after", "title", "goal"):
        digest_value = parsed[key]
        if not isinstance(digest_value, str) \
                or _SHA256_RE.fullmatch(digest_value) is None:
            raise TrackerError(
                f"approval token field {key!r} must be a lowercase "
                f"SHA-256 hex digest")
    number = parsed["number"]
    if isinstance(number, bool) or not isinstance(number, int) \
            or number < 1:
        raise TrackerError(
            "approval token field 'number' must be a positive integer")
    mode = parsed["mode"]
    if isinstance(mode, bool) or not isinstance(mode, int):
        raise TrackerError(
            "approval token field 'mode' must be an integer")
    if not isinstance(parsed["upgrade"], bool):
        raise TrackerError(
            "approval token field 'upgrade' must be a boolean")
    return parsed


def _require_product(record):
    """Epic creation is product-only; name the offending kind."""
    if record.kind != "product":
        raise TrackerError(
            f"{record.path}: epic creation requires a product record "
            f"(found kind {record.kind!r})")


def _resolved_context(ws, manifest, tracker_root, spec):
    """The explicit build_context check plus the numbering pair.

    ``build_context.load_context`` validates the manifest/tracker root
    against the workspace activation and resolves ``spec`` to one
    unique inventory record. The shared allocation needs the inventory
    :func:`identity.next_number` inspects, so a fresh consistent
    (inventory, graph) pair is loaded for the numbering step; plan is
    a preview and :func:`apply_epic` reruns everything under the lock.
    """
    activation, _graph, record = build_context.load_context(
        ws, manifest, tracker_root, spec)
    _require_product(record)
    inventory = records.load_records(ws, activation.root)
    graph = build_graph(inventory)
    number = next_number(inventory, graph)
    return activation, record, number


def plan_epic(ws, manifest, tracker_root, spec, title, goal, *,
              upgrade=False):
    """Read-only preview of one epic row; see module docstring.

    ``ws`` provides ``root``/``path``/``snapshot`` (a
    :class:`Workspace`); ``manifest``/``tracker_root`` the explicit
    activation inputs and ``spec`` the PRD path, all mediated through
    :func:`build_context.load_context` (never an assumed root). Pure
    read: no working-tree, index, lock or Git-metadata writes; raises
    :class:`TrackerError` on every refusal.
    """
    for attribute in ("root", "path", "snapshot"):
        if not hasattr(ws, attribute):
            raise TrackerError(
                "workspace must provide root/path/snapshot (a Workspace)")
    activation, record, number = _resolved_context(
        ws, manifest, tracker_root, spec)
    # Drift gate: the file must still carry exactly the parsed bytes.
    snapshot = ws.snapshot(record.path)
    if not snapshot.exists:
        raise TrackerError(
            f"{record.path}: record vanished before plan")
    if snapshot.data != record.raw:
        raise TrackerError(
            f"{record.path}: record changed since the inventory read; "
            f"retry the epic plan")
    data = render_epic(record, number, title, goal, upgrade=upgrade)
    approval = _approval_token(ws, activation, record, snapshot, data,
                               number, title, goal, upgrade)
    return EpicPlan(path=ws.root / record.path,
                    record_id=record.record_id,
                    number=number,
                    data=data,
                    approval=approval)


def apply_epic(ws, manifest, tracker_root, spec, title, goal, token, *,
               upgrade=False):
    """Publish one approved epic row; see module docstring.

    ``ws`` provides ``root``/``path``/``snapshot``/``locked``/
    ``publish`` (a :class:`Workspace`); the mediated context and the
    previewed ``title``/``goal``/``upgrade`` inputs; ``token`` the
    URL-safe base64 JSON approval from :func:`plan_epic`. Holds the
    cooperating lock for the whole read-modify-write; the caller must
    not already hold it (flock is not reentrant). Returns
    ``(plan, replayed)``: ``replayed`` is True when the exact approved
    result already exists and nothing was written. Raises
    :class:`TrackerError` for every refusal; stale state carries
    fresh-preview advice. The only write is the single approved
    compare-and-swap publication of the rendered PRD.
    """
    for attribute in ("root", "path", "snapshot", "locked", "publish"):
        if not hasattr(ws, attribute):
            raise TrackerError(
                "workspace must provide root/path/snapshot/locked/"
                "publish (a Workspace)")
    if not isinstance(title, str) or not isinstance(goal, str):
        raise TrackerError("title and goal must be strings")
    digest = _decode_approval(token)
    # The passed request must still carry exactly what the approval
    # binds; the digests are only compared, never reinterpreted.
    if _digest(title) != digest["title"] \
            or _digest(goal) != digest["goal"]:
        raise TrackerError(
            "the approval binds a different title or goal; re-preview")
    if upgrade != digest["upgrade"]:
        raise TrackerError(
            "the approval binds a different upgrade flag; re-preview")
    number = digest["number"]

    with ws.locked():
        # -- the explicit context must still hold and resolve to the
        # bound product record.
        activation, _graph, record = build_context.load_context(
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
        if (record.record_id != digest["record_id"]
                or record.path != digest["path"]):
            raise TrackerError(
                f"{digest['path']}: the spec no longer resolves to "
                f"the approved record ({digest['record_id']}); "
                f"re-preview")

        # -- drift gate and the exact before/after state.
        snapshot = ws.snapshot(record.path)
        if not snapshot.exists:
            raise TrackerError(
                f"{record.path}: record vanished before apply; retry "
                f"with a fresh preview")
        if snapshot.data != record.raw:
            raise TrackerError(
                f"{record.path}: record changed since the inventory "
                f"read; retry with a fresh preview")
        current = hashlib.sha256(snapshot.data).hexdigest()
        if current == digest["after"] and snapshot.mode == digest["mode"]:
            # Exact replay: only when the number still uniquely names
            # this epic's PRD in the fresh graph (a record or epic row
            # that now collides withholds the number and refuses the
            # replay; mirrors draft.py).
            inventory = records.load_records(ws, activation.root)
            graph = build_graph(inventory)
            if graph.numbers.get(number) == ("epic", record.path):
                return (EpicPlan(path=ws.root / record.path,
                                 record_id=record.record_id,
                                 number=number,
                                 data=snapshot.data,
                                 approval=token), True)
            raise TrackerError(
                f"{record.path}: the approved epic number no longer "
                f"uniquely names this PRD; refusing the replay; "
                f"re-preview")
        if current != digest["before"] or snapshot.mode != digest["mode"]:
            raise TrackerError(
                f"{record.path}: the record is no longer in the "
                f"approved before state (or its mode changed); the "
                f"approval is stale; re-run plan_epic for a fresh "
                f"preview")

        # -- rerun the full plan under the lock (rechecking every
        # gate and the allocation) and require the exact token before
        # one compare-and-swap publication of the approved expected
        # snapshot.
        fresh = plan_epic(ws, manifest, tracker_root, spec, title,
                          goal, upgrade=upgrade)
        if fresh.approval != token:
            raise TrackerError(
                f"{record.path}: the re-run plan no longer matches "
                f"the approval; re-preview (a fresh plan is "
                f"required)")
        ws.publish(fresh.path, snapshot, fresh.data)
        return (fresh, False)
