#!/usr/bin/env python3
"""Mediated schema-v2 completion gate for the optional
git-task-tracker skill.

Companion-phase slice (build-run DECISIONS item 8): final completion
stays in the existing companion workflow; the optional package supplies
the scoped mechanical gate and the single publication. The workflow
primary substantively verifies the acceptance and release evidence
beforehand — a verified ledger is an integrity check, not evidence
attestation. This command never publishes a release and never invents
release evidence; it only records the completion the workflow already
decided.

Contract summary
----------------
``complete_record(ws, manifest, tracker_root, spec, candidate, actor,
reason, next_action, *, timestamp=None)``
    Under one ``ws.locked()``: revalidate the explicit mediated context
    through :func:`build_context.load_context` (never a fallback),
    require a READY v2 feature, and gate the source stage on the
    record's own ``release_required`` flag — ``false`` requires the
    current delivery stage ``TESTING`` (READY FOR RELEASE does not
    apply; the builder records COMPLETE straight from verified
    TESTING), ``true`` requires ``READY FOR RELEASE`` with the stored
    ``Candidate revision`` tracking field equal to the supplied
    candidate. Then verify ``candidate`` is a string and a full
    lowercase 40/64-hex Git commit OID that exists as a commit object,
    and the canonical acceptance ledger ``build-runs/<ID>/ACCEPTANCE.md``
    against the exact record — specification digest, every required
    AC/RG row, the candidate revision, resolved review findings —
    through :func:`evidence.verify_ledger`, with ``require_release=True``
    only when ``release_required`` is true. Recheck the record
    snapshot, then render and publish exactly one COMPLETE
    delivery-status update — one history row, the recorded next action,
    and (for both release and no-release completions) the canonical
    ``Acceptance evidence`` relative link and the ``Candidate
    revision`` — through :func:`status_write.render_status` and one
    compare-and-swap :meth:`Workspace.publish`. A record already at
    COMPLETE fails the
    source-stage gate, so an exactly repeated completion adds no row.
    ``timestamp`` is None (current UTC) or the canonical UTC stamp
    ``YYYY-MM-DDTHH:MM:SSZ`` (strictly validated). Raises
    :class:`TrackerError` on every refusal; nothing is staged,
    committed, executed or released.
"""

import datetime
import os
import re
from pathlib import Path

# Sibling modules in the same scripts directory; the existing gates,
# renderer and error class are reused (not mirrored) so the completion
# gate is exactly the tracker's definitions. TrackerError is shared so
# callers match on one error class (see workspace.py).
from build_context import load_context
from evidence import verify_ledger
from status_write import render_status
from tracking import read_tracking
from transitions import Transition
from workspace import TrackerError

# Lowercase full 40/64-hex Git OID shape (mirrored from status_update.py;
# whole-value matching via fullmatch).
_FULL_SHA_RE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")

# The canonical UTC stamp ``YYYY-MM-DDTHH:MM:SSZ`` (the status history
# row shape; mirrored from status_update.py).
_TIMESTAMP_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")

# The canonical acceptance ledger filename (an activation.py
# CHECKPOINT_NAMES member; the same literal the tracker's release gate
# uses).
_LEDGER_NAME = "ACCEPTANCE.md"

# The single completion target. tracker.py's ``status`` refuses it
# (active-stage transitions only); recording it is this mediated
# gate's whole job.
_TARGET = "COMPLETE"


def _canonical_stamp(timestamp):
    """Canonical UTC stamp ``YYYY-MM-DDTHH:MM:SSZ`` for the history row
    (mirrored from status_update.py): ``timestamp`` is None (current
    UTC) or a string that must already be exactly the canonical stamp,
    so a passed stamp renders byte-identically."""
    if timestamp is None:
        moment = datetime.datetime.now(datetime.timezone.utc)
        return moment.strftime("%Y-%m-%dT%H:%M:%SZ")
    if not isinstance(timestamp, str) \
            or _TIMESTAMP_RE.fullmatch(timestamp) is None:
        raise TrackerError(
            "timestamp must be the canonical UTC stamp "
            "YYYY-MM-DDTHH:MM:SSZ")
    try:
        datetime.datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        raise TrackerError(
            "timestamp is not a real UTC date and time") from None
    return timestamp


def _single_line(value, what, path):
    """Validate one caller-supplied value as a non-empty single-line
    string (mirrored from transitions._single_line); the value is
    stripped and returned."""
    if not isinstance(value, str) or not value.strip():
        raise TrackerError(f"{path}: {what} must be a non-empty "
                           "single-line string")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        raise TrackerError(f"{path}: {what} contains a control "
                           "character or newline")
    return value.strip()


def _require_v2_ready_feature(record):
    """The feature-only, requirements-READY gate extended to the v2
    schema this completion slice owns (mirrored from
    build_context._require_feature_ready)."""
    if record.kind != "feature":
        raise TrackerError(
            f"{record.path}: completion is feature-only; product "
            "records are not build candidates")
    if record.requirements_status != "READY":
        raise TrackerError(
            f"{record.path}: completion requires requirements_status "
            f"READY (found {record.requirements_status})")
    if record.schema_version != 2:
        raise TrackerError(
            f"{record.path}: completion is the mediated schema-v2 "
            f"gate; v{record.schema_version} records retain the "
            "original workflow")


def _require_source_stage(record, candidate):
    """The source-stage gate driven by the record's own
    ``release_required`` flag (spec: "Transition contract" — when
    false, READY FOR RELEASE does not apply and the builder records
    COMPLETE straight from verified TESTING; when true, completion
    follows the recorded READY FOR RELEASE state for the verified
    candidate)."""
    delivery = record.delivery_normalized
    if record.release_required is False:
        if delivery != "TESTING":
            raise TrackerError(
                f"{record.path}: completion without release requires "
                f"the current delivery stage TESTING (found {delivery})")
    elif record.release_required is True:
        if delivery != "READY FOR RELEASE":
            raise TrackerError(
                f"{record.path}: release-scoped completion requires the "
                f"current delivery stage READY FOR RELEASE (found "
                f"{delivery})")
        stored = read_tracking(record).fields.get("Candidate revision",
                                                  "")
        if stored.strip() != candidate:
            raise TrackerError(
                f"{record.path}: the stored Candidate revision is not "
                "the supplied candidate; release-scoped completion is "
                "for the verified candidate only")
    else:
        raise TrackerError(
            f"{record.path}: completion requires an explicit "
            "release_required boolean (none recorded)")


def complete_record(ws, manifest, tracker_root, spec, candidate, actor,
                    reason, next_action, *, timestamp=None):
    """Gate and publish one mediated schema-v2 completion; see the
    module docstring. Returns the record as it was before publication.
    Raises :class:`TrackerError` on every refusal; the only write is
    the single compare-and-swap publication of the rendered record."""
    for attribute in ("root", "path", "snapshot", "git", "locked",
                      "publish"):
        if not hasattr(ws, attribute):
            raise TrackerError(
                "workspace must provide root/path/snapshot/git/locked/"
                "publish (a Workspace)")
    stamp = _canonical_stamp(timestamp)
    with ws.locked():
        # Revalidate the exact explicit context under the lock (never
        # a fallback to an assumed record or root).
        activation, _graph, record = load_context(
            ws, manifest, tracker_root, spec)
        _require_v2_ready_feature(record)
        # Type-check before the regex: a non-string candidate is a
        # refusal, never an uncaught TypeError from the matcher.
        if not isinstance(candidate, str) \
                or _FULL_SHA_RE.fullmatch(candidate) is None:
            raise TrackerError(
                f"{record.path}: candidate must be a full lowercase 40 "
                "or 64 character Git SHA")
        actor = _single_line(actor, "actor", record.path)
        reason = _single_line(reason, "reason", record.path)
        next_action = _single_line(next_action, "next action",
                                   record.path)
        _require_source_stage(record, candidate)
        # The candidate must be a real commit object (the same check
        # the tracker's release gate performs).
        if ws.git("cat-file", "-t", candidate).stdout.strip() != b"commit":
            raise TrackerError(f"{record.path}: candidate is not a commit")
        # The canonical acceptance ledger must verify against the exact
        # record and the exact candidate; release evidence is required
        # only when the record itself requires a release.
        ledger_path = ws.path(
            Path(activation.root) / "build-runs" / record.record_id
            / _LEDGER_NAME, kind="file")
        ledger = ws.snapshot(ledger_path)
        if not ledger.exists:
            raise TrackerError(
                f"{record.path}: missing acceptance ledger "
                f"build-runs/{record.record_id}/{_LEDGER_NAME}")
        verify_ledger(record, ledger.data, candidate,
                      require_release=record.release_required)
        # Recheck the record snapshot immediately before rendering and
        # publication; the compare-and-swap below binds these exact
        # bytes.
        snapshot = ws.snapshot(record.path)
        if not snapshot.exists or snapshot.data != record.raw:
            raise TrackerError(
                f"{record.path}: record changed since the context load; "
                "refusing to complete for stale bytes")
        # The COMPLETE target is refused by transitions.active_stage_change
        # (tracker status cannot record it); the mediated gate constructs
        # the transition directly for render_status.
        transition = Transition(
            previous=record.delivery_normalized,
            target=_TARGET,
            persisted=_TARGET,
            schema_version=record.schema_version,
            release_required=record.release_required,
            needs_dependencies=False,
            rework=False)
        # The COMPLETE tracking fields, for both release and no-release
        # completions: the recorded next action, the canonical
        # acceptance-evidence relative link (a Markdown link from the
        # record file to the verified ledger, relative to the record's
        # directory — the ``## Delivery tracking`` convention — derived
        # from the validated paths, never an assumed location) and the
        # candidate revision. They render into the same record bytes as
        # the single history row and are published by the same
        # compare-and-swap below, so no intermediate state exists.
        record_dir = (Path(ws.root) / record.path).parent
        evidence_target = Path(os.path.relpath(
            ledger_path, record_dir)).as_posix()
        fields = {
            "Next action": next_action,
            "Acceptance evidence": f"[{_LEDGER_NAME}]({evidence_target})",
            "Candidate revision": candidate,
        }
        data = render_status(
            record, transition, fields,
            timestamp=stamp, actor=actor, reason=reason)
        ws.publish(record.path, snapshot, data)
        return record
