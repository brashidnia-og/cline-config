#!/usr/bin/env python3
"""Scoped builder context and resume-pin publication for the optional
git-task-tracker skill.

Companion-phase slice (build-run DECISIONS items 5 and 8; spec
"Interfaces and data" — Build records and destination handoff): the
mediated builder receives the explicit workspace-relative manifest,
tracker root and spec path from the tracker handoff (the ``resume``
offer names exactly these), and this module owns the mechanical
validation, the build preflight and the ``resume_pins.json``
publication that accompanies a finalized ``HANDOFF.md``.

Contract summary
----------------
``validate_activation_context(ws, manifest, tracker_root)``
    The explicit manifest/tracker-root activation validation shared by
    the mediated context entry points (``load_context`` and the
    companion ``add-product`` command, which has no spec path because
    its record does not exist before the preview): canonical
    workspace-relative POSIX paths, boundary-validated through
    ``ws.path`` and matched against the ``activation.load_activation``
    chain (never a fallback to an assumed root). Returns
    ``(activation, root_rel)``. Pure read.

``load_context(ws, manifest, tracker_root, spec)``
    Resolve and revalidate the explicit context: every argument is a
    canonical workspace-relative POSIX path (the whole value ``.`` is
    accepted for the tracker root), boundary-validated through
    ``ws.path``, matched against the ``activation.load_activation``
    chain (the manifest and root must be exactly what the workspace
    activation marker names) and against a unique unambiguous inventory
    record at the spec path. Product records resolve too (later author
    reuse); there is never a fallback to an assumed record or root.
    Returns ``(activation, graph, record)``. Pure read.

``preflight_build(ws, manifest, tracker_root, spec)``
    The same tuple, gated for a mediated build — feature records only,
    requirements ``READY``, and either a fresh start (``READY FOR
    DEVELOPMENT`` with established dependency eligibility and a real
    attached branch/HEAD) or a resume (an active resumable ``IN
    DEVELOPMENT`` / ``READY FOR REVIEW`` / ``TESTING`` stage with
    dependency eligibility, the published pins verification and the
    Git drift check). Never runs a builder and never writes.

``publish_pins(ws, manifest, tracker_root, spec)``
    Publish ``resume_pins.json`` next to the finalized canonical
    ``HANDOFF.md`` under the cooperating write lock: the exact context
    is revalidated under ``ws.locked``, only an active READY feature
    qualifies, the pins record the current branch/HEAD and the exact
    handoff bytes (the branch/HEAD is the baseline the later resume
    drift check verifies against), and publication is a
    compare-and-swap against the old pins state with a no-op replay
    for identical bytes. Returns the absolute pins path. Old pins and
    clean code are never required to emit new pins; drift is verified
    on later resume.
"""

from pathlib import Path

# Sibling modules in the same scripts directory; existing constants and
# gates are reused (not mirrored) so the companion gates are exactly the
# tracker's definitions. TrackerError is shared so callers match on one
# error class (see workspace.py).
from activation import MANIFEST_NAME, load_activation
from eligibility import assess_graph, dependency_reasons
from graph import build_graph
from records import load_records
from resume_drift import current_revision, verify_drift
from resume_pins import HANDOFF_NAME, PINS_NAME, encode_pins, read_pins
from workspace import TrackerError

# The active resumable delivery stages (spec: "Handoff verification"
# and the resume offer; mirrored from tracker.py's resume stage gate).
# ``records`` normalizes the legacy IN PROGRESS spelling at the read
# boundary, so the canonical names are the whole stage gate.
_ACTIVE_RESUMABLE_STAGES = frozenset(
    ("IN DEVELOPMENT", "READY FOR REVIEW", "TESTING"))


def _require_workspace(ws, attributes):
    """Refuse a workspace that does not provide the needed operations."""
    for attribute in attributes:
        if not hasattr(ws, attribute):
            raise TrackerError(
                f"workspace must provide {'/'.join(attributes)} "
                f"(a Workspace)")


def _canonical_relative(value, what):
    """Canonical workspace-relative POSIX path text; return it.

    Mirrors the companion contract (build-run DECISIONS item 8): the
    mediated destination is supplied explicitly, so only a relative
    POSIX path is accepted. Refuses absolute forms, backslashes,
    control characters, leading/trailing whitespace, empty, ``.``/
    ``..`` components and ``.git`` metadata. The whole value ``.`` (the
    workspace root itself) is accepted for a root argument. Full
    Workspace boundary validation (escapes, symlinks, kinds, nested
    repositories, ignored destinations) follows in ``ws.path``.
    """
    if not isinstance(value, str) or not value:
        raise TrackerError(f"{what} must be a non-empty path string")
    if value != value.strip():
        raise TrackerError(f"{what}: leading/trailing whitespace is not "
                           f"allowed")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise TrackerError(f"{what}: control characters are not allowed")
    if "\\" in value:
        raise TrackerError(f"{what}: backslashes are not allowed (POSIX "
                           f"paths only)")
    if value.startswith("/"):
        raise TrackerError(f"{what}: must be relative to the workspace root")
    if value == ".":
        return value
    for part in value.split("/"):
        if not part:
            raise TrackerError(f"{what}: empty path component")
        if part == ".":
            raise TrackerError(f"{what}: '.' path components are not "
                               f"allowed")
        if part == "..":
            raise TrackerError(f"{what}: '..' path escape is not allowed")
        if part.casefold() == ".git":
            raise TrackerError(f"{what}: '.git' metadata is not in scope")
    return value


def _rel(ws, path):
    """Workspace-relative POSIX display form of an in-workspace path."""
    try:
        return path.relative_to(Path(ws.root)).as_posix()
    except ValueError:
        return str(path)


def _require_feature_ready(record, purpose):
    """The feature-only, requirements-READY gate shared by the build
    entry points; ``purpose`` names the caller in the diagnostics."""
    if record.kind != "feature":
        raise TrackerError(
            f"{record.path}: {purpose} is feature-only; product records "
            f"are not build candidates")
    if record.requirements_status != "READY":
        raise TrackerError(
            f"{record.path}: {purpose} requires requirements_status "
            f"READY (found {record.requirements_status})")


def validate_activation_context(ws, manifest, tracker_root):
    """The explicit manifest/tracker-root activation validation; see the
    module docstring. Returns ``(activation, root_rel)`` where
    ``root_rel`` is the canonicalized tracker root for the inventory
    readers. Pure read; never falls back to an assumed root.
    """
    _require_workspace(ws, ("root", "path", "snapshot"))
    manifest_rel = _canonical_relative(manifest, "manifest path")
    root_rel = _canonical_relative(tracker_root, "tracker root")
    if manifest_rel.rsplit("/", 1)[-1] != MANIFEST_NAME:
        raise TrackerError(
            f"{manifest_rel}: the explicit manifest path must name "
            f"'{MANIFEST_NAME}'")
    manifest_path = ws.path(manifest_rel, kind="file")
    root_path = ws.path(root_rel, kind="dir")

    # -- activation chain (no fallback to an assumed root) ------------
    activation = load_activation(ws)
    if manifest_path != activation.manifest:
        raise TrackerError(
            f"{manifest_rel}: the explicit manifest does not match the "
            f"workspace activation marker (names "
            f"{_rel(ws, activation.manifest)}); refusing")
    if root_path != activation.root:
        raise TrackerError(
            f"{root_rel}: the explicit tracker root does not match the "
            f"activation manifest location ({_rel(ws, activation.root)}); "
            f"refusing")
    return activation, root_rel


def load_context(ws, manifest, tracker_root, spec):
    """Resolve and revalidate the explicit mediated context; see the
    module docstring. Returns ``(activation, graph, record)`` where
    ``record`` is the unique unambiguous inventory record at the exact
    canonical spec path (feature or product). Pure read: no writes, no
    lock. Raises :class:`TrackerError` when an argument is not a
    canonical workspace-relative path, when the manifest/tracker root
    disagree with the workspace activation, when the spec resolves to
    no unique record, or for any boundary violation along the way.
    """
    activation, root_rel = validate_activation_context(
        ws, manifest, tracker_root)
    spec_rel = _canonical_relative(spec, "spec path")
    spec_path = ws.path(spec_rel, kind="file")

    # -- unique inventory record at the exact spec path ---------------
    inventory = load_records(ws, root_rel)
    graph = build_graph(inventory)
    want = spec_path.relative_to(Path(ws.root)).as_posix()
    matches = [record for record in inventory.records
               if record.path == want]
    if not matches:
        raise TrackerError(
            f"{spec_rel}: does not resolve to a unique inventory record "
            f"under {root_rel}; the spec must name one unambiguous "
            f"record (no fallback)")
    if len(matches) > 1:
        raise TrackerError(
            f"{spec_rel}: resolves to {len(matches)} inventory records; "
            f"ambiguous, refusing")
    return activation, graph, matches[0]


def preflight_build(ws, manifest, tracker_root, spec):
    """Gate a mediated build on the explicit context; see the module
    docstring. Returns the :func:`load_context` tuple unchanged. Pure
    read: the gates never write, take the cooperating lock, stage,
    commit or start a builder.
    """
    _require_workspace(ws, ("root", "path", "snapshot", "git"))
    activation, graph, record = load_context(
        ws, manifest, tracker_root, spec)
    _require_feature_ready(record, "builder preflight")
    delivery = record.delivery_normalized
    if (delivery != "READY FOR DEVELOPMENT"
            and delivery not in _ACTIVE_RESUMABLE_STAGES):
        raise TrackerError(
            f"{record.path}: builder preflight requires delivery READY "
            f"FOR DEVELOPMENT (fresh start) or an active resumable stage "
            f"(IN DEVELOPMENT, READY FOR REVIEW, TESTING); found "
            f"{delivery}")
    reasons = dependency_reasons(assess_graph(graph), record)
    if reasons:
        raise TrackerError(
            f"{record.path}: dependency eligibility is not established: "
            + "; ".join(reasons))
    if delivery == "READY FOR DEVELOPMENT":
        # Fresh start: a real attached branch/HEAD is required (the
        # helper refuses a detached or non-branch HEAD).
        current_revision(ws)
    else:
        # Resume: the published pins must verify and the workspace must
        # still match the pinned revision.
        pins = read_pins(ws, activation, record)
        verify_drift(ws, activation, graph, pins)
    return activation, graph, record


def _recheck_before_publish(ws, record, handoff_path, handoff, revision):
    """Record and handoff drift check plus the revision check, run
    immediately before publication.

    The pins bind the exact record and handoff bytes and the branch/
    HEAD baseline, so a source or revision change since the context
    load would emit stale pins. Byte-exact comparisons (a mode change
    does not move the digests); any drift refuses the publication.
    """
    spec = ws.snapshot(record.path)
    if not spec.exists or spec.data != record.raw:
        raise TrackerError(
            f"{record.path}: record changed since the context load; "
            f"refusing to publish pins for stale bytes (re-read the "
            f"inventory and retry)")
    fresh = ws.snapshot(handoff_path)
    if not fresh.exists or fresh.data != handoff.data:
        raise TrackerError(
            f"{_rel(ws, handoff_path)}: handoff changed since the "
            f"snapshot; refusing to publish pins for stale bytes")
    if current_revision(ws) != revision:
        raise TrackerError(
            "the branch/HEAD moved since the pins baseline was read; "
            "refusing to publish pins for a stale revision")


def publish_pins(ws, manifest, tracker_root, spec):
    """Publish the resume pins next to the finalized handoff; see the
    module docstring. Returns the absolute pins path. The whole
    read-modify-write runs under the cooperating write lock. Raises
    :class:`TrackerError` when the context is invalid, the record is
    not an active READY feature, the canonical ``HANDOFF.md`` is
    missing, a source or the revision drifted before publication, or
    the old pins state changed under the compare-and-swap.
    """
    _require_workspace(ws, ("root", "path", "snapshot", "git",
                            "locked", "publish"))
    with ws.locked():
        # Revalidate the exact explicit context under the lock.
        activation, _graph, record = load_context(
            ws, manifest, tracker_root, spec)
        _require_feature_ready(record, "resume-pin publication")
        if record.delivery_normalized not in _ACTIVE_RESUMABLE_STAGES:
            raise TrackerError(
                f"{record.path}: resume-pin publication requires an "
                f"active resumable stage (IN DEVELOPMENT, READY FOR "
                f"REVIEW, TESTING) after the checkpoint is finalized; "
                f"found {record.delivery_normalized}")
        # -- the finalized canonical handoff must exist ----------------
        run_dir = Path(activation.root) / "build-runs" / record.record_id
        handoff_path = run_dir / HANDOFF_NAME
        handoff = ws.snapshot(handoff_path)
        if not handoff.exists:
            raise TrackerError(
                f"{_rel(ws, handoff_path)}: HANDOFF.md must exist; "
                f"resume pins are published after the builder finalizes "
                f"the checkpoint")
        pins_path = ws.path(run_dir / PINS_NAME, kind="file")
        # -- the revision baseline the pins record --------------------
        branch, head = current_revision(ws)
        data = encode_pins(activation, record, handoff.data, branch, head)
        # -- CAS target: the old pins state ---------------------------
        pins_snapshot = ws.snapshot(pins_path)
        # Drift check on the pinned sources and the revision, just
        # before publication.
        _recheck_before_publish(ws, record, handoff_path, handoff,
                                (branch, head))
        if pins_snapshot.exists and pins_snapshot.data == data:
            # Replay: the identical pins are already published.
            return pins_path
        ws.publish(pins_path, pins_snapshot, data)
        return pins_path
