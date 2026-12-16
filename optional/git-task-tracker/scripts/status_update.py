"""Status proposal and approved publication for the git task tracker.

:func:`propose_status` and :func:`plan_status` are pure reads;
:func:`apply_status` is the single write entry point (compare-and-swap
publication under the cooperating lock). No CLI.

``propose_status(ws, activation, identifier, target, request, timestamp)``
    Resolve one identifier to a feature record, validate the requested
    stage transition and return ``(record, snapshot, new_bytes)`` for a
    later compare-and-swap publish: the parsed record, its current file
    snapshot (refusing drift from the parsed bytes) and the fully
    revised record bytes. The stored ``Blocked prior stage`` tracking
    field is the only authoritative prior for unblocking; a request
    carrying ``prior_stage`` is refused as an unknown key.

``plan_status(ws, identifier, target, request, timestamp=None)``
    Load the activation from the workspace, validate the transition
    through :func:`propose_status` and return a frozen
    :class:`StatusPlan`: the absolute record path, the bound record ID
    and target, the expected plan-time :class:`workspace.Snapshot`,
    the exact proposed bytes and the URL-safe base64 JSON approval
    token. ``timestamp`` is None (current UTC) or a string that must
    be exactly the canonical UTC stamp ``YYYY-MM-DDTHH:MM:SSZ``
    (strictly validated) so a passed stamp replays byte-identically.
    Pure read.

``apply_status(ws, identifier, target, request, approval)``
    Publish one approved status transition under a single
    ``ws.locked()``; returns ``(plan, replayed)`` where ``replayed``
    is True when the exact approved result already exists and nothing
    was written. Decodes the approval token strictly first (bounded
    canonical URL-safe base64 of strict canonical JSON — sorted keys,
    compact separators — carrying exactly the :func:`_status_token`
    keys, the bound schema version and operation, lowercase SHA-256
    digests, an integer mode and a valid canonical timestamp; decode
    errors never echo raw token content),
    then requires the approval's immutable bindings (workspace root,
    tracker root, tracker ID), the target and the canonical request
    digest to still hold; resolves the identifier through the fresh
    inventory/graph to the same canonical record ID/path; and gates
    on the exact snapshot (presence plus a raw match against the
    inventory read). If the current bytes digest to the token's
    ``after``, the mode is unchanged and the normalized status
    already is the target, the result is an exact replay and nothing
    is written. Otherwise the exact ``before`` digest and mode are
    required and :func:`plan_status` is rerun under the lock with the
    bound timestamp (rechecking every gate, Git and the ledger); the
    recomputed approval must equal the given token before one
    compare-and-swap ``ws.publish`` of the approved expected snapshot
    and bytes. Stale or incomplete state refuses safely with
    fresh-preview advice. The caller must not already hold the lock
    (flock is not reentrant).

Approval token (schema 1, operation ``status``): canonical JSON
(sorted keys, compact separators) with the keys ``schema``,
``operation``, ``workspace_root``, ``tracker_root``, ``tracker_id``,
``record_id``, ``path`` (workspace-relative), ``target``,
``timestamp``, ``before`` (SHA-256 of the exact current bytes),
``mode``, ``after`` (SHA-256 of the exact proposed bytes) and
``request`` (SHA-256 of the canonical request JSON) — the exact
bytes, mode and reason are bound without embedding raw request
content.

Gates (proposal/preview): drift; ``transitions`` validation; dependency
eligibility (any reason refuses when the transition needs
dependencies); the initial start reference (``branch@full-OID`` from an
attached branch; a detached or non-branch HEAD refuses); and
for ``READY FOR RELEASE`` a lowercase full 40/64-hex revision confirmed
by ``git cat-file -t`` as a commit plus the
``build-runs/<FEATURE-ID>/ACCEPTANCE.md`` ledger verified through
``evidence.verify_ledger``. Unblocking clears stale blocker metadata.
Pure read: every refusal is a :class:`workspace.TrackerError`; nothing
is written. :func:`apply_status` reruns the same gates under the lock
before its single publication.
"""

import base64
import dataclasses
import datetime
import hashlib
import json
import re
from pathlib import Path

from activation import load_activation
from eligibility import assess_graph, dependency_reasons
from evidence import verify_ledger
from graph import build_graph
from identity import resolve_feature
from records import load_records
from resume_drift import current_revision
from status_write import render_status
from tracking import read_tracking
from transitions import check_transition, transition_fields
from workspace import Snapshot, TrackerError

_FULL_SHA_RE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_START = ("READY FOR DEVELOPMENT", "IN DEVELOPMENT")

# Approval token schema version and the operation it binds (see
# :func:`_status_token`); the token shape mirrors draft.py's add token.
_APPROVAL_SCHEMA = 1
_OPERATION = "status"

# The canonical UTC status stamp ``YYYY-MM-DDTHH:MM:SSZ`` (the status
# history row shape); a passed stamp must match it exactly.
_TIMESTAMP_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")

# Bounded length (characters) of an approval token: the legitimate
# token is the compact deterministic JSON document of
# :func:`_status_token` (well under 1 KB even with long paths); the
# bound refuses pathological input before any decoding.
_MAX_APPROVAL_LEN = 8192

# The exact key set :func:`_status_token` emits; a decoded token
# must carry exactly these keys (kept in sync with its digest fields).
_APPROVAL_KEYS = frozenset({
    "schema", "operation", "workspace_root", "tracker_root",
    "tracker_id", "record_id", "path", "target", "timestamp",
    "before", "mode", "after", "request",
})

# Lowercase SHA-256 hex digest shape (the token's before/after/
# request fields); never echoes the offending value.
_SHA256_RE = re.compile(r"[0-9a-f]{64}")


def propose_status(ws, activation, identifier, target, request, timestamp):
    """Validate one status change; return (record, snapshot, new_bytes).

    ``request`` carries exactly the ``transitions.transition_fields``
    keys; a ``prior_stage`` key is refused as unknown — the stored
    ``Blocked prior stage`` tracking field is the only authoritative
    prior. Pure read; :class:`TrackerError` on every refusal.
    """
    if not all(hasattr(ws, attribute) for attribute in
               ("root", "path", "snapshot", "git")):
        raise TrackerError(
            "ws must provide root/path/snapshot/git (a Workspace)")
    if not hasattr(activation, "root"):
        raise TrackerError("activation must provide root (an Activation)")
    if not isinstance(target, str):
        raise TrackerError("target must be a string")
    if not isinstance(timestamp, str) or not timestamp.strip():
        raise TrackerError("timestamp must be a non-empty string")
    if not isinstance(request, dict):
        raise TrackerError("transition request must be a dict")

    dependency_graph = build_graph(
        load_records(ws, activation.root))
    record = resolve_feature(dependency_graph, identifier)

    # Drift gate: the file must still carry exactly the parsed bytes.
    snapshot = ws.snapshot(record.path)
    if not snapshot.exists:
        raise TrackerError(f"{record.path}: record vanished before proposal")
    if snapshot.data != record.raw:
        raise TrackerError(f"{record.path}: record changed since the "
                           "inventory read; retry the status proposal")
    # Fail fast on a missing/duplicated tracking section (the render
    # would refuse it anyway) before any external check. The stored
    # "Blocked prior stage" is the only authoritative prior for
    # unblocking: callers never supply it (a request carrying
    # 'prior_stage' is refused as an unknown key by transition_fields
    # below).
    prior_stage = read_tracking(record).fields.get("Blocked prior stage")

    transition_request = dict(request)
    upgrade = transition_request.get("upgrade", False)
    release_flag = transition_request.get("release_required")
    if not isinstance(upgrade, bool):
        raise TrackerError(f"{record.path}: 'upgrade' must be a bool")
    if release_flag is not None and not isinstance(release_flag, bool):
        raise TrackerError(f"{record.path}: 'release_required' must be a bool")
    transition = check_transition(
        record, target, prior_stage=prior_stage, upgrade=upgrade,
        release_required=release_flag)

    if transition.needs_dependencies:
        reasons = dependency_reasons(assess_graph(dependency_graph), record)
        if reasons:
            raise TrackerError(f"{record.path}: dependency refusal: "
                               + "; ".join(reasons))

    start_ref = None
    if (transition.previous, transition.target) == _START:
        # The shared helper resolves the real attached branch and the
        # full HEAD OID: ``git symbolic-ref --short`` alone abbreviates
        # a tag-attached HEAD and never enforces refs/heads/, so it
        # would accept a tag name as the branch. Detached or
        # non-branch HEADs refuse.
        branch, oid = current_revision(ws)
        start_ref = f"{branch}@{oid}"

    fields = transition_fields(record, transition, transition_request,
                               start_ref=start_ref)

    if transition.target == "READY FOR RELEASE":
        revision = transition_request.get("revision")
        if (not isinstance(revision, str)
                or _FULL_SHA_RE.fullmatch(revision) is None):
            raise TrackerError(f"{record.path}: revision must be a full "
                               "lowercase 40 or 64 character Git SHA")
        if ws.git("cat-file", "-t", revision).stdout.strip() != b"commit":
            raise TrackerError(f"{record.path}: revision is not a commit")
        ledger_path = (activation.root / "build-runs" / record.record_id
                       / "ACCEPTANCE.md")
        ledger = ws.snapshot(ledger_path)
        if not ledger.exists:
            raise TrackerError(f"{record.path}: missing acceptance ledger "
                               f"build-runs/{record.record_id}/ACCEPTANCE.md")
        verify_ledger(record, ledger.data, revision)

    if transition.previous == "BLOCKED":
        # Clear stale blocker metadata explicitly; omission would leave
        # the old values in place.
        fields["Current blocker"] = "None"
        fields["Blocker owner"] = ""
        fields["Unblocking criterion"] = ""
        fields["Blocked prior stage"] = ""

    new_bytes = render_status(record, transition, fields, timestamp=timestamp,
                              actor=transition_request["actor"],
                              reason=transition_request["reason"])
    return record, snapshot, new_bytes


@dataclasses.dataclass(frozen=True)
class StatusPlan:
    """Immutable result of :func:`plan_status`; pure preview.

    ``path`` is the absolute record path inside the workspace;
    ``record_id`` and ``target`` the bound identities and stage;
    ``expected`` the exact plan-time :class:`workspace.Snapshot` the
    record must still carry at apply time (presence plus exact bytes
    and mode); ``data`` the exact bytes to publish; ``approval`` the
    URL-safe base64 JSON token described in the module docstring.
    """

    path: Path
    record_id: str
    target: str
    expected: Snapshot
    data: bytes
    approval: str


def _canonical_timestamp(stamp):
    """Canonical UTC stamp ``YYYY-MM-DDTHH:MM:SSZ`` for the history row.

    ``stamp`` is None (current UTC) or a string that must already be
    exactly the canonical stamp: validated against the shape and a
    real UTC date and time, so a passed stamp replays byte-identically
    in the rendered record and the approval token. Sub-second
    precision is not part of the canonical stamp.
    """
    if stamp is None:
        moment = datetime.datetime.now(datetime.timezone.utc)
        return moment.strftime("%Y-%m-%dT%H:%M:%SZ")
    if not isinstance(stamp, str) \
            or _TIMESTAMP_RE.fullmatch(stamp) is None:
        raise TrackerError(
            "timestamp must be the canonical UTC stamp "
            "YYYY-MM-DDTHH:MM:SSZ")
    try:
        datetime.datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        raise TrackerError(
            "timestamp is not a real UTC date and time") from None
    return stamp


def _status_token(ws, activation, record, snapshot, data, target, request,
                  timestamp):
    """The URL-safe base64 JSON approval token; see module docstring.

    Binds the approval schema, the operation, the workspace root,
    tracker root and tracker ID, the canonical workspace-relative
    record path, the target stage and timestamp, the SHA-256 of the
    exact before bytes and file mode, the SHA-256 of the exact
    proposed bytes and the SHA-256 of the canonical request JSON
    (sorted keys, compact separators). Deterministic: no raw request
    content and no external state are embedded; identical inputs
    yield the identical token.
    """
    request_blob = json.dumps(request, sort_keys=True,
                              separators=(",", ":")).encode("utf-8")
    digest = {
        "schema": _APPROVAL_SCHEMA,
        "operation": _OPERATION,
        "workspace_root": str(ws.root),
        "tracker_root": str(activation.root),
        "tracker_id": activation.tracker_id,
        "record_id": record.record_id,
        "path": record.path,
        "target": target,
        "timestamp": timestamp,
        "before": hashlib.sha256(snapshot.data).hexdigest(),
        "mode": snapshot.mode,
        "after": hashlib.sha256(data).hexdigest(),
        "request": hashlib.sha256(request_blob).hexdigest(),
    }
    blob = json.dumps(digest, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(blob).decode("ascii")


def _decode_approval(approval):
    """Strictly decode a URL-safe base64 JSON approval token.

    Returns the digest mapping. The token must be bounded ASCII
    URL-safe base64 in canonical form (no stray characters, standard
    padding) of strict canonical JSON (no repeated keys, no
    non-standard constants, and the exact canonical serialization
    :func:`_status_token` emits — sorted keys, compact separators)
    carrying exactly the keys :func:`_status_token` emits, with the
    expected types: the bound schema version and operation, lowercase
    SHA-256 digests for ``before``/``after``/``request``, an integer
    ``mode`` and a valid canonical UTC ``timestamp``. Every refusal is
    a :class:`TrackerError` that never echoes raw token content.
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
    # compact sorted-key serialization the token schema emits, so the
    # exact-replay path can never accept a noncanonical variant of an
    # approved token.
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
                "record_id", "path", "target", "timestamp"):
        if not isinstance(parsed[key], str) or not parsed[key]:
            raise TrackerError(
                f"approval token field {key!r} must be a non-empty "
                f"string")
    for key in ("before", "after", "request"):
        digest_value = parsed[key]
        if not isinstance(digest_value, str) \
                or _SHA256_RE.fullmatch(digest_value) is None:
            raise TrackerError(
                f"approval token field {key!r} must be a lowercase "
                f"SHA-256 hex digest")
    mode = parsed["mode"]
    if isinstance(mode, bool) or not isinstance(mode, int):
        raise TrackerError(
            "approval token field 'mode' must be an integer")
    # The bound timestamp must be the canonical UTC stamp shape and a
    # real UTC date and time (the plan-time replay contract).
    _canonical_timestamp(parsed["timestamp"])
    return parsed


def plan_status(ws, identifier, target, request, timestamp=None):
    """Read-only preview of one status transition; see module docstring.

    Loads the activation from the workspace (never an assumed root),
    resolves the canonical timestamp (current UTC by default; a passed
    string must be exactly the canonical stamp for exact replay),
    validates the transition through :func:`propose_status` and binds
    the result with :func:`_status_token`. Returns a frozen
    :class:`StatusPlan`. Pure read: no working-tree, index, lock or
    Git-metadata writes; raises :class:`TrackerError` on every refusal.
    """
    activation = load_activation(ws)
    stamp = _canonical_timestamp(timestamp)
    record, snapshot, data = propose_status(
        ws, activation, identifier, target, request, stamp)
    approval = _status_token(ws, activation, record, snapshot, data,
                             target, request, stamp)
    return StatusPlan(path=ws.root / record.path,
                      record_id=record.record_id,
                      target=target,
                      expected=snapshot,
                      data=data,
                      approval=approval)


def apply_status(ws, identifier, target, request, approval):
    """Publish one approved status transition; see module docstring.

    ``ws`` provides ``root``/``path``/``snapshot``/``git``/``locked``/
    ``publish`` (a :class:`Workspace`); ``identifier``/``target``/
    ``request`` the previewed transition inputs; ``approval`` the
    URL-safe base64 JSON token from :func:`plan_status`. Holds the
    cooperating lock for the whole read-modify-write; the caller must
    not already hold it (flock is not reentrant). Returns
    ``(plan, replayed)``: ``replayed`` is True when the exact approved
    result already exists and nothing was written. Raises
    :class:`TrackerError` for every refusal; stale or incomplete state
    carries fresh-preview advice. No retry rows or execute evidence
    are added: the only write is the single approved compare-and-swap
    publication of the rendered record.
    """
    for attribute in ("root", "path", "snapshot", "git", "locked",
                      "publish"):
        if not hasattr(ws, attribute):
            raise TrackerError(
                "workspace must provide root/path/snapshot/git/locked/"
                "publish (a Workspace)")
    if not isinstance(target, str):
        raise TrackerError("target must be a string")
    if not isinstance(request, dict):
        raise TrackerError("transition request must be a dict")
    digest = _decode_approval(approval)

    with ws.locked():
        # -- reload the activation from the workspace (never an assumed
        # root) and require the approval's immutable bindings.
        activation = load_activation(ws)
        if str(ws.root) != digest["workspace_root"]:
            raise TrackerError(
                "the approval binds a different workspace root; "
                "re-preview in the selected workspace")
        if (str(activation.root) != digest["tracker_root"]
                or activation.tracker_id != digest["tracker_id"]):
            raise TrackerError(
                "the approval binds a different tracker root or "
                "tracker ID; re-preview")

        # -- the target and the canonical request digest must still
        # hold; the request is only digested, never reinterpreted.
        if target != digest["target"]:
            raise TrackerError(
                "the approval binds a different target stage; "
                "re-preview")
        try:
            request_blob = json.dumps(request, sort_keys=True,
                                      separators=(",", ":")).encode(
                                          "utf-8")
        except (TypeError, ValueError) as exc:
            raise TrackerError(
                "the transition request is not canonical JSON; "
                "re-preview") from exc
        if hashlib.sha256(request_blob).hexdigest() \
                != digest["request"]:
            raise TrackerError(
                "the approval binds a different request; re-preview")

        # -- the current feature via the fresh inventory/graph: the
        # identifier must still resolve to the bound record identity
        # and canonical workspace-relative path.
        graph = build_graph(load_records(ws, activation.root))
        record = resolve_feature(graph, identifier)
        if record.record_id != digest["record_id"] \
                or record.path != digest["path"]:
            raise TrackerError(
                f"{digest['path']}: the identifier no longer resolves "
                f"to the approved record ({digest['record_id']}); "
                f"re-preview")

        # -- drift gate: the file must still carry exactly the parsed
        # bytes (the lock excludes cooperating writers).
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
        if (current == digest["after"]
                and snapshot.mode == digest["mode"]
                and record.delivery_normalized == target):
            # Exact replay: the approved result already exists byte
            # for byte (same mode, target stage already normalized);
            # nothing is written. The plan describes that state.
            return (StatusPlan(path=ws.root / record.path,
                               record_id=record.record_id,
                               target=target,
                               expected=snapshot,
                               data=snapshot.data,
                               approval=approval), True)

        # -- otherwise the exact approved before state (bytes digest
        # and mode) is required; anything else is stale.
        if current != digest["before"] or snapshot.mode != digest["mode"]:
            raise TrackerError(
                f"{record.path}: the record is no longer in the "
                f"approved before state (or its mode changed); the "
                f"approval is stale; re-run plan_status for a fresh "
                f"preview")

        # -- rerun the full validation under the lock with the bound
        # timestamp (byte-identical replay), require the exact
        # approval (rechecking every gate, Git and the ledger) and
        # publish once, compare-and-swap against the approved
        # expected snapshot.
        fresh = plan_status(ws, identifier, target, request,
                            timestamp=digest["timestamp"])
        if fresh.approval != approval:
            raise TrackerError(
                f"{record.path}: the re-run plan no longer matches "
                f"the approval; re-preview (a fresh plan is "
                f"required)")
        ws.publish(fresh.path, snapshot, fresh.data)
        return (fresh, False)
