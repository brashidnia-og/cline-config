import hashlib
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

from activation import (AGENTS_NAME, CHECKPOINT_NAMES, DATA_DIRS,
                        DEFAULT_ROOT, MANIFEST_NAME, PROTOCOL_NAMES,
                        SUPPORTED_TRACKER_SCHEMA_VERSION, load_activation,
                        new_tracker_id, parse_manifest, protocol_template,
                        read_marker, render_marker)
from records import load_records
from workspace import Snapshot, TrackerError

# Run-directory shape under build-runs; mirrors records._FEATURE_ID_RE
# so adoption only recognizes FEATURE-* run directories.
_RUN_ID_RE = re.compile(r"^FEATURE-[A-Z0-9]+(?:-[A-Z0-9]+)*$")

# Approval token shape: a canonical lowercase UUID, ':' and the 64-digit
# lowercase hex digest of the deterministic preview.
_APPROVAL_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    r":[0-9a-f]{64}")


@dataclass(frozen=True)
class Change:
    """One planned file mutation (immutable preview carrier).

    ``path`` is the absolute target; ``expected`` is the exact
    plan-time :class:`~workspace.Snapshot` the file must still carry at
    apply time — presence plus exact bytes and mode (the snapshot itself
    carries the absence when the target must still be absent); ``data``
    is the exact bytes to write. Apply must refuse when the on-disk
    state differs from ``expected``.
    """

    path: Path
    expected: Snapshot
    data: bytes


@dataclass(frozen=True)
class InitPlan:
    """Immutable result of :func:`plan_initialization`; pure preview.

    ``root`` is the resolved absolute tracker root; ``tracker_id`` the
    canonical UUID the manifest will carry; ``approval`` the approval
    token ``tracker_id + ':' + sha256hex`` over the deterministic
    preview digest; ``directories`` the ordered absolute paths of the
    missing directories to create (shallowest first); ``changes`` the
    ordered file mutations to apply (protocol, manifest, then the
    ``AGENTS.md`` marker last); ``preserved`` every existing
    unmodified adoption input (scaffold, requirement records and
    checkpoints) plus ``AGENTS.md``, without duplicate paths.
    """

    root: Path
    tracker_id: str
    approval: str
    directories: tuple
    changes: tuple
    preserved: tuple


def select_root(ws, root, agents_bytes):
    """Return the resolved absolute tracker root Path for this worktree.

    When an activation marker is present in ``agents_bytes``, the existing
    activation declaration is authoritative: an explicit ``root`` must resolve
    to the active root, otherwise a TrackerError naming the existing root is
    raised. Without a marker, ``root`` (or DEFAULT_ROOT) is chosen, but a
    second tracker is refused when the default location already holds tracker
    artifacts (the manifest as file/dir/symlink, or files inside the default
    data directories). No writes are performed here.
    """
    if read_marker(agents_bytes) is not None:
        active = load_activation(ws)
        if root is None:
            return active.root
        requested = ws.path(root, kind='dir')
        if requested != active.root:
            raise TrackerError(
                f"Tracker already active at {active.root}; "
                f"refusing conflicting root {requested}"
            )
        return active.root

    chosen = ws.path(DEFAULT_ROOT if root is None else root, kind='dir')
    default_root = ws.path(DEFAULT_ROOT, kind='dir', trackable=False)
    if chosen == default_root:
        return chosen

    occupied = os.path.lexists(default_root / MANIFEST_NAME)
    if not occupied:
        for name in DATA_DIRS:
            try:
                data_dir = ws.path(default_root / name, kind="dir",
                                   trackable=False)
            except TrackerError:
                # Symlink, wrong kind or other unsafe/inaccessible
                # target: treat the default location as occupied.
                occupied = True
                break
            try:
                if os.listdir(data_dir):
                    occupied = True
                    break
            except FileNotFoundError:
                # Vanished between checks; not occupied.
                pass
    if occupied:
        raise TrackerError(
            f"Tracker already initialized at {default_root}; "
            f"refusing second tracker at {chosen}"
        )
    return chosen


def adoption_inputs(ws, root):
    """Capture the on-disk inputs for a bounded adoption preview.

    Returns an absolute ``Path`` -> ``Snapshot`` map for the tracker
    scaffold (``tracker.json``, ``README.md``, ``TRACKER-PROTOCOL.md``,
    ``BOARD.md``; absent files are included with ``exists=False``), every
    valid requirements record, and the existing recognized checkpoint
    files under valid ``FEATURE-*`` run directories. Pure read; never
    follows symlinks and never reads arbitrary nested support content.

    Raises :class:`TrackerError` when the root or the data directories
    violate workspace boundary rules (including Git ignore rules), when
    requirement records carry diagnostics, or when a record changes on
    disk during the preview.
    """
    root_dir = ws.path(root, kind="dir")
    for name in DATA_DIRS:
        # Validate even when absent so ignore rules are caught early.
        try:
            ws.path(root_dir / name, kind="dir")
        except TrackerError as exc:
            raise TrackerError(f"data directory {name}: {exc}") from exc

    inputs = {}
    for name in (MANIFEST_NAME,) + PROTOCOL_NAMES + ("BOARD.md",):
        target = root_dir / name
        inputs[target] = ws.snapshot(target)

    inventory = load_records(ws, root)
    if inventory.diagnostics:
        details = "; ".join(f"{d.path}: {d.message}"
                            for d in inventory.diagnostics)
        raise TrackerError(f"requirements diagnostics: {details}")
    for record in inventory.records:
        canonical = ws.root / record.path
        snapshot = ws.snapshot(canonical)
        if snapshot.data != record.raw:
            raise TrackerError(f"{record.path}: changed during preview")
        inputs[canonical] = snapshot

    runs_dir = root_dir / "build-runs"
    try:
        run_entries = sorted(os.scandir(runs_dir), key=lambda e: e.name)
    except (FileNotFoundError, NotADirectoryError):
        run_entries = []
    except OSError as exc:
        raise TrackerError(f"cannot list {runs_dir}: {exc}") from exc
    for entry in run_entries:
        if not _RUN_ID_RE.match(entry.name):
            continue
        run_dir = runs_dir / entry.name
        # Refuse symlink or wrong-type run directories through the
        # workspace boundary rules before reading known files.
        ws.path(run_dir, kind="dir")
        for name in CHECKPOINT_NAMES:
            target = run_dir / name
            snapshot = ws.snapshot(target)
            if snapshot.exists:
                inputs[target] = snapshot
    return inputs


def plan_initialization(ws, root=None, tracker_id=None):
    """Build the immutable initialization preview for this worktree.

    Pure read: snapshots ``AGENTS.md``, selects the root via
    :func:`select_root`, collects :func:`adoption_inputs`, resolves the
    manifest/protocol placement, and returns a frozen :class:`InitPlan`.
    No writes; raises :class:`TrackerError` on any boundary, adoption or
    ownership violation.

    Placement without an existing manifest: a missing README is written
    with the canonical template; an exact-template README is reused; an
    unowned existing README is preserved and the protocol falls back to
    ``TRACKER-PROTOCOL.md``. An existing noncanonical selected protocol,
    or an unowned fallback protocol file, is refused even when the
    README choice would otherwise ignore the fallback. An existing
    valid manifest is authoritative: it controls the tracker id and the
    protocol basename and is preserved; an explicitly passed
    ``tracker_id`` must match it.

    ``approval`` is ``tracker_id + ':' + sha256`` over a deterministic
    JSON digest of the workspace root, tracker root, tracker id, the
    workspace-relative paths, old mode/bytes hashes of the adoption
    inputs plus ``AGENTS.md``, the exact planned output hashes and the
    missing-directory list. With an explicitly passed ``tracker_id`` it
    is reproducible across runs while the inputs and the placement
    decision are unchanged; without one, each preview rotates the id.
    """
    agents_target = ws.path(ws.root / AGENTS_NAME)
    agents_snapshot = ws.snapshot(agents_target)
    agents_bytes = agents_snapshot.data if agents_snapshot.exists else b""

    root = select_root(ws, root, agents_bytes)
    adoption = adoption_inputs(ws, root)

    template = protocol_template()
    manifest_target = root / MANIFEST_NAME
    fallback_target = root / PROTOCOL_NAMES[1]
    manifest_snapshot = adoption[manifest_target]
    fallback_snapshot = adoption[fallback_target]
    changes = []

    if manifest_snapshot.exists:
        # The existing valid manifest controls the UUID and protocol
        # basename, and is preserved.
        manifest = parse_manifest(str(manifest_target),
                                  manifest_snapshot.data)
        if tracker_id is not None and str(tracker_id) != manifest.tracker_id:
            raise TrackerError(
                f"explicit tracker id {tracker_id} does not match the "
                f"existing manifest ({manifest.tracker_id})"
            )
        tracker_id = manifest.tracker_id
        protocol_name = manifest.protocol
        protocol_target = root / protocol_name
        protocol_snapshot = adoption[protocol_target]
        if protocol_snapshot.exists:
            if protocol_snapshot.data != template:
                raise TrackerError(
                    f"{protocol_target}: existing protocol is not the "
                    f"canonical template; refusing"
                )
        else:
            changes.append(Change(protocol_target, protocol_snapshot,
                                  template))
    else:
        # An unowned fallback is refused even when the README choice
        # would otherwise ignore it.
        if fallback_snapshot.exists and fallback_snapshot.data != template:
            raise TrackerError(
                f"{fallback_target}: unowned fallback protocol file; "
                f"refusing to initialize over it"
            )
        readme_target = root / PROTOCOL_NAMES[0]
        readme_snapshot = adoption[readme_target]
        if not readme_snapshot.exists:
            protocol_name = PROTOCOL_NAMES[0]
            changes.append(Change(readme_target, readme_snapshot,
                                  template))
        elif readme_snapshot.data == template:
            protocol_name = PROTOCOL_NAMES[0]
        else:
            # Unowned README: preserve it and fall back to the
            # canonical protocol file.
            protocol_name = PROTOCOL_NAMES[1]
            if not fallback_snapshot.exists:
                changes.append(Change(fallback_target, fallback_snapshot,
                                      template))
        if tracker_id is None:
            tracker_id = new_tracker_id()
        planned_manifest = {
            "tracker_schema_version": SUPPORTED_TRACKER_SCHEMA_VERSION,
            "tracker_id": str(tracker_id),
            "protocol": protocol_name,
        }
        manifest_bytes = (json.dumps(planned_manifest, sort_keys=True,
                                     indent=2) + "\n").encode("utf-8")
        # Round-trip through the parser: the passed preview id must be
        # a canonical UUID and the placement must be supported.
        parse_manifest(str(manifest_target), manifest_bytes)
        changes.append(Change(manifest_target, manifest_snapshot,
                              manifest_bytes))

    manifest_relative = manifest_target.relative_to(ws.root).as_posix()
    protocol_relative = (root / protocol_name).relative_to(
        ws.root).as_posix()
    rendered = render_marker(agents_bytes, manifest_relative,
                             protocol_relative)
    if rendered != agents_bytes:
        changes.append(Change(agents_target, agents_snapshot, rendered))

    # Missing directories to create: trackable ancestors of the root
    # (the chain ends at the root itself), then the data directories.
    rel_parts = root.relative_to(ws.root).parts
    candidates = [ws.root.joinpath(*rel_parts[:count])
                  for count in range(1, len(rel_parts) + 1)]
    candidates.extend(root / name for name in DATA_DIRS)
    directories = []
    for candidate in candidates:
        validated = ws.path(candidate, kind="dir")
        if not os.path.isdir(validated):
            directories.append(validated)

    # Every existing adoption input (scaffold, requirement records,
    # checkpoints) and AGENTS.md left unmodified, without duplicate
    # paths.
    written = {change.path for change in changes}
    preserved = []
    seen = set()
    for target in sorted(adoption):
        if (adoption[target].exists and target not in written
                and target not in seen):
            seen.add(target)
            preserved.append(target)
    if (agents_snapshot.exists and agents_target not in written
            and agents_target not in seen):
        seen.add(agents_target)
        preserved.append(agents_target)

    def relative(target):
        return target.relative_to(ws.root).as_posix()

    input_entries = []
    for target in sorted(adoption):
        snapshot = adoption[target]
        entry = {"path": relative(target), "exists": snapshot.exists}
        if snapshot.exists:
            entry["mode"] = snapshot.mode
            entry["sha256"] = hashlib.sha256(snapshot.data).hexdigest()
        input_entries.append(entry)
    entry = {"path": relative(agents_target),
             "exists": agents_snapshot.exists}
    if agents_snapshot.exists:
        entry["mode"] = agents_snapshot.mode
        entry["sha256"] = hashlib.sha256(agents_snapshot.data).hexdigest()
    input_entries.append(entry)
    output_entries = [
        {"path": relative(change.path),
         "sha256": hashlib.sha256(change.data).hexdigest()}
        for change in changes
    ]
    digest = {
        "workspace_root": str(ws.root),
        "tracker_root": str(root),
        "tracker_id": tracker_id,
        "inputs": input_entries,
        "outputs": output_entries,
        "directories": [relative(directory) for directory in directories],
    }
    blob = json.dumps(digest, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")
    approval = f"{tracker_id}:{hashlib.sha256(blob).hexdigest()}"

    return InitPlan(root=root, tracker_id=tracker_id, approval=approval,
                    directories=tuple(directories),
                    changes=tuple(changes),
                    preserved=tuple(preserved))


def apply_initialization(ws, root, approval):
    """Apply an approved initialization plan; return the applied plan.

    Validates ``approval`` as the exact ``<tracker uuid>:<64 lowercase
    hex digits>`` token produced by :func:`plan_initialization`, then
    holds the cooperating lock for the whole read-modify-write: the plan
    is recomputed with the token's UUID, and a stale approval is
    refused with fresh-preview advice before any write (when the
    recomputation itself is refused, the refusal reason is carried and
    nothing is written). Each missing directory is revalidated through
    ``ws.path(kind='dir')`` and created in order; a directory that
    appeared since the preview is refused as stale instead of being
    written into. Every ordered change is published with
    :meth:`Workspace.publish` against its exact plan-time snapshot, so
    the ``AGENTS.md`` activation is written last. After the writes the
    activation chain is reloaded and must resolve to the planned root
    and tracker id; apply never reports success on an invalid result. A
    matching no-op plan writes nothing.
    """
    if (not isinstance(approval, str)
            or _APPROVAL_RE.fullmatch(approval) is None):
        raise TrackerError(
            "approval must be the exact '<tracker uuid>:<64 lowercase "
            "hex digits>' token from a fresh preview; refusing")
    tracker_id = approval.split(":", 1)[0]

    with ws.locked():
        try:
            fresh = plan_initialization(ws, root, tracker_id=tracker_id)
        except TrackerError as exc:
            raise TrackerError(
                f"approval is stale; the plan cannot be recomputed "
                f"({exc}); re-run the preview and approve a fresh plan"
            ) from exc
        if fresh.approval != approval:
            raise TrackerError(
                "approval is stale: the workspace changed since the "
                "approved preview; re-run the preview and approve a "
                "fresh plan")
        for directory in fresh.directories:
            validated = ws.path(directory, kind="dir")
            if os.path.isdir(validated):
                raise TrackerError(
                    f"{validated}: appeared since approval; refusing to "
                    "initialize into it; re-run the preview and approve "
                    "a fresh plan")
            try:
                os.mkdir(validated)
            except FileExistsError as exc:
                raise TrackerError(
                    f"{validated}: appeared since approval; refusing to "
                    "initialize into it; re-run the preview and approve "
                    "a fresh plan") from exc
            except OSError as exc:
                raise TrackerError(
                    f"{validated}: cannot create directory: {exc}") from exc
        for change in fresh.changes:
            ws.publish(change.path, change.expected, change.data)
        activation = load_activation(ws)
        if (activation.root != fresh.root
                or activation.tracker_id != fresh.tracker_id):
            raise TrackerError(
                f"apply did not produce the approved tracker: "
                f"activation resolves to {activation.root} "
                f"({activation.tracker_id}), expected {fresh.root} "
                f"({fresh.tracker_id}); refusing to report success")
    return fresh
