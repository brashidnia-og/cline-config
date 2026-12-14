#!/usr/bin/env python3
"""Command-line entry point for the mediated builder companion.

Companion-phase slice (build-run DECISIONS items 5 and 8): the
mediated builder receives the explicit workspace-relative manifest,
tracker root and spec path from the tracker handoff, and this entry
point wraps the existing scoped checks and publication without any
new gate logic.

``check-context --manifest PATH --tracker-root PATH --spec PATH``
    Resolve and revalidate the explicit context through
    :func:`build_context.load_context` (pure read). Prints the
    workspace-relative manifest, tracker root and spec (the exact
    canonical values the handoff supplied), the canonical record ID,
    the workspace-relative ``build-runs/<ID>`` run directory and the
    normalized delivery status.

``preflight --manifest PATH --tracker-root PATH --spec PATH``
    The same context report after :func:`build_context.preflight_build`
    gates a mediated build (feature-only, requirements READY, fresh
    start or verified resume). Pure read: nothing is written, staged,
    committed or locked, and no builder is started.

``publish-pins --manifest PATH --tracker-root PATH --spec PATH``
    Publish ``resume_pins.json`` next to the finalized canonical
    ``HANDOFF.md`` through :func:`build_context.publish_pins` and
    print the local pins path; nothing is staged or committed.

``evidence-context --manifest PATH --tracker-root PATH --spec PATH``
    Read-only evidence context for a v2 READY feature record: prints
    the exact :func:`evidence.specification_digest` and the
    :func:`evidence.required_evidence_ids` AC/RG IDs the v2 evidence
    ledger must cover. A v1 record retains the original workflow and
    is refused here rather than required to carry a v2 ledger.

``complete --manifest PATH --tracker-root PATH --spec PATH
    --candidate OID --actor NAME --reason TEXT --next-action TEXT``
    The mediated schema-v2 completion gate
    (:func:`completion.complete_record`): under the cooperating lock it
    requires a READY v2 feature at its source stage (``TESTING``
    without release; ``READY FOR RELEASE`` with the matching stored
    Candidate revision with release), verifies the candidate commit and
    the canonical acceptance ledger, and publishes exactly one COMPLETE
    delivery-status update. The workflow primary must substantively
    verify the evidence beforehand; this command never publishes a
    release and never invents release evidence.

``lifecycle {ready,close,reopen} --manifest PATH --tracker-root PATH
    --spec PATH --actor NAME --reason TEXT --next-action TEXT
    [--release-required {true,false}] [--upgrade] [--apply TOKEN]``
    The requirements-author lifecycle slice: preview resolves
    :func:`build_context.load_context`, refuses drifted record bytes,
    renders :func:`author_lifecycle.render_lifecycle` at the current
    UTC stamp and prints the exact proposed UTF-8 bytes with the
    ``Approval:`` token; nothing is written. ``--apply TOKEN`` takes the
    same arguments: under the cooperating lock it re-resolves and
    re-renders at the token's stamp, requires exact token equality and
    publishes one compare-and-swap write
    (:func:`author_lifecycle.run_lifecycle`). This is the
    requirements-author workflow, not the tracker's delivery-status
    command.

``add-product --manifest PATH --tracker-root PATH
    (--slug SLUG | --apply TOKEN)``
    Create one new standalone v2 product record through the shared
    draft mechanics (:func:`draft.plan_draft`/:func:`draft.apply_draft`
    with the explicit product kind): both forms read the exact draft
    record bytes from stdin. ``--slug SLUG`` previews: the explicit
    context, the workspace-relative destination, both identities
    (``#N`` and the canonical record ID), the exact proposed UTF-8
    draft and the ``Approval:`` token are printed; nothing is written
    and no spec path exists before the preview — the approved
    destination printed here becomes the spec path for the mediated
    builder after apply. ``--apply TOKEN`` publishes the approved
    draft under the cooperating lock and reports the local addition or
    an already-recorded replay; nothing is staged or committed.
    ``--manifest``/``--tracker-root`` are the explicit mediated
    context, validated against the workspace activation before the
    preview/apply (:func:`build_context.validate_activation_context`).

``backfill --manifest PATH --tracker-root PATH ID [ID ...]
    [--apply TOKEN]``
    Additive tracker-number backfill for named existing records
    (:func:`backfill.plan_backfill`/:func:`backfill.apply_backfill`):
    the positional IDs resolve through the canonical identity
    resolver to distinct unnumbered records. Preview allocates from
    the one shared tracker-number sequence and prints every bound
    change — record ID, ``#number``, workspace-relative path and the
    exact per-record bytes — with the ``Approval:`` token; nothing is
    written. ``--apply TOKEN`` takes the same selection: under the
    cooperating lock it publishes exactly the approved plan (the
    pending numbers must still be the next allocation of the shared
    sequence) and reports each record as applied or already recorded;
    nothing is staged or committed.

``add-epic --manifest PATH --tracker-root PATH --spec PRODUCT-PATH
    --title TEXT --goal TEXT [--upgrade] [--apply TOKEN]``
    Add one ``### Epic index`` row to a product PRD through the
    mechanical epic-create plan/apply
    (:func:`epic_create.plan_epic`/:func:`epic_create.apply_epic`).
    The preview resolves the explicit context to one unique product
    record, allocates the epic number from the one shared
    tracker-number sequence and prints the product record ID, the
    ``#number``, the workspace-relative path and the exact proposed
    UTF-8 bytes with the ``Approval:`` token; nothing is written.
    Schema v1 product records need the explicit ``--upgrade`` (v1 ->
    v2 frontmatter normalization as part of the row); v2 records
    refuse it. ``--apply TOKEN`` takes the same title/goal/upgrade
    inputs: under the cooperating lock it revalidates and publishes
    exactly the approved plan, reporting the local change or an
    already-recorded replay; nothing is staged or committed.

``link-epic --manifest PATH --tracker-root PATH --spec PRODUCT-PATH
    --feature ID --epic EPIC [--depends-on DEPENDENCIES]
    [--apply TOKEN]``
    Link one feature record to one epic (or explicitly no epic) of
    one product PRD through the mechanical epic-link plan/apply
    (:func:`epic_link.plan_link`/:func:`epic_link.apply_link`).
    ``--feature`` is a canonical ``FEATURE-`` ID or an exact unique
    bare/``#`` tracker number; ``--epic`` is ``none`` (explicitly
    ungrouped) or an exact positive bare/``#`` epic number.
    ``--depends-on`` is a comma-separated list of ``FEATURE-`` IDs
    (``none`` is an explicit empty set; omitted defers to the
    feature's own ``depends_on`` declaration). The preview prints
    both records' exact current and proposed bytes with their record
    IDs and workspace-relative paths, plus the ``Approval:`` token;
    nothing is written. ``--apply TOKEN`` takes the same request:
    under the cooperating lock it publishes only the pending
    side(s) — feature parent first, PRD second — and reports the
    applied result or an exact replay; nothing is staged or
    committed.

Every subcommand requires the explicit canonical workspace-relative
``--manifest``/``--tracker-root``/``--spec`` paths (never a fallback
to an assumed record or root) — ``add-product`` takes only
``--manifest``/``--tracker-root`` because its record does not exist
before the preview; ``--workspace`` selects the Git worktree and
defaults to the actual current directory. Any :class:`TrackerError` or
:class:`OSError` is reported as a concise stderr diagnostic with a
nonzero exit status.
"""

import argparse
import os
import re
import sys

# The installed package lives inside the project worktree itself, so the
# entry point must not let sibling imports write bytecode into it
# (build-run DECISIONS item 2; mirrors tracker.py). Set before any
# sibling import.
sys.dont_write_bytecode = True

from author_lifecycle import run_lifecycle  # noqa: E402
from backfill import apply_backfill, plan_backfill  # noqa: E402
from build_context import (  # noqa: E402
    load_context,
    preflight_build,
    publish_pins,
    validate_activation_context,
)
from completion import complete_record  # noqa: E402
from draft import apply_draft, plan_draft  # noqa: E402
from epic_create import apply_epic, plan_epic  # noqa: E402
from epic_link import apply_link, plan_link  # noqa: E402
from evidence import required_evidence_ids, specification_digest  # noqa: E402
from workspace import TrackerError, Workspace  # noqa: E402

PROG = "companion.py"

EXIT_OK = 0
EXIT_ERROR = 1


def _rel(path, ws):
    """Workspace-relative POSIX display path for an in-workspace path."""
    try:
        return path.relative_to(ws.root).as_posix()
    except ValueError:
        return str(path)


def _print_exact_bytes(data):
    """Print the exact record bytes as UTF-8 text (the approval
    target), terminating an unterminated final line so the next label
    starts on its own line."""
    text = data.decode("utf-8")
    print(text, end="")
    if not text.endswith("\n"):
        print()


# Canonical decimal shape of a bare/``#``-prefixed number, mirroring
# identity's identifier rule (``7`` or ``#7``, never ``07``, ``#007``,
# ``0`` or ``# 7``).
_EPIC_BARE_INT_RE = re.compile(r"^[0-9]+$")


def _workspace(args):
    """Validate the selected worktree root (default: the actual CWD)."""
    selected = args.workspace if args.workspace is not None else os.getcwd()
    return Workspace(selected)


def _read_stdin_draft():
    """The exact draft record bytes piped on stdin (binary, untouched)."""
    draft = sys.stdin.buffer.read()
    if not draft:
        raise TrackerError(
            "no draft bytes on stdin; pipe the exact proposed record "
            "bytes (e.g. cat draft.md | companion.py add-product "
            "--slug ...)")
    return draft


def _parse_epic_number(text):
    """The ``--epic`` value: ``none`` (explicitly ungrouped) or an
    exact positive bare/``#``-prefixed epic number in the canonical
    decimal spelling (mirrors identity's identifier rule). The
    downstream epic gates remain the authority; this only maps the
    CLI value to the integer/None the mechanical APIs bind."""
    if text == "none":
        return None
    body = text.removeprefix("#")
    number = None
    if _EPIC_BARE_INT_RE.match(body) is not None:
        number = int(body)
    if number is None or number < 1 or str(number) != body:
        raise TrackerError(
            f"{text!r}: epic must be 'none' or an exact positive "
            f"bare/# epic number")
    return number


def _parse_depends_on(text):
    """The ``--depends-on`` value: a comma-separated list of
    ``FEATURE-`` IDs (surrounding whitespace per entry is trimmed; an
    empty segment is a parse error). Entry shape validation stays with
    the epic-link dependency gate; ``none`` yields the explicit empty
    tuple and an absent argument stays ``None`` (the feature's own
    ``depends_on`` declaration is the authority)."""
    if text == "none":
        return ()
    entries = tuple(entry.strip() for entry in text.split(","))
    if any(not entry for entry in entries):
        raise TrackerError(
            f"{text!r}: depends-on must be comma-separated FEATURE- "
            f"IDs with no empty segment (or 'none' for an explicit "
            f"empty set)")
    return entries


def _run_dir(ws, activation, record):
    """The canonical build-run directory ``build-runs/<record ID>``
    under the activated tracker root, validated through ``ws.path``
    (``kind='dir'``) before it is reported, so a nested or symlink run
    path can never become an authorized write destination (mirrored
    from :func:`build_context.publish_pins`)."""
    return ws.path(activation.root / "build-runs" / record.record_id,
                   kind="dir")


def _print_context(ws, activation, args, record):
    """The shared context report for ``check-context``/``preflight``:
    the validated explicit paths, the canonical record ID, the run
    directory and the normalized delivery status."""
    print(f"Manifest: {args.manifest}")
    print(f"Tracker root: {args.tracker_root}")
    print(f"Spec: {args.spec}")
    print(f"Record ID: {record.record_id}")
    print(f"Run directory: {_rel(_run_dir(ws, activation, record), ws)}")
    print(f"Delivery status: {record.delivery_normalized}")


def cmd_check_context(args):
    ws = _workspace(args)
    activation, _graph, record = load_context(
        ws, args.manifest, args.tracker_root, args.spec)
    _print_context(ws, activation, args, record)
    # Pure read: nothing is written, staged, committed or locked.
    return EXIT_OK


def cmd_preflight(args):
    ws = _workspace(args)
    activation, _graph, record = preflight_build(
        ws, args.manifest, args.tracker_root, args.spec)
    _print_context(ws, activation, args, record)
    # Pure read: the gates never write, stage, commit or start a builder.
    return EXIT_OK


def cmd_publish_pins(args):
    ws = _workspace(args)
    pins_path = publish_pins(
        ws, args.manifest, args.tracker_root, args.spec)
    print(f"Resume pins: {_rel(pins_path, ws)}")
    print("Published locally; nothing is staged or committed.")
    return EXIT_OK


def cmd_evidence_context(args):
    ws = _workspace(args)
    _activation, _graph, record = load_context(
        ws, args.manifest, args.tracker_root, args.spec)
    if record.kind != "feature":
        raise TrackerError(
            f"{record.path}: evidence context is feature-only; product "
            f"records are not build candidates")
    if record.requirements_status != "READY":
        raise TrackerError(
            f"{record.path}: evidence context requires requirements_"
            f"status READY (found {record.requirements_status})")
    if record.schema_version != 2:
        raise TrackerError(
            f"{record.path}: v{record.schema_version} records retain the "
            f"original workflow; refusing to require a v2 evidence ledger "
            f"for them")
    digest = specification_digest(record)
    ids = required_evidence_ids(record)
    print(f"Specification SHA-256: {digest}")
    print("Required evidence IDs:")
    for ident in ids:
        print(f"  {ident}")
    # Pure read: nothing is written, staged, committed or locked.
    return EXIT_OK


def cmd_complete(args):
    ws = _workspace(args)
    record = complete_record(
        ws, args.manifest, args.tracker_root, args.spec,
        args.candidate, args.actor, args.reason, args.next_action)
    print(f"Record: {record.path}")
    print("Completed locally; nothing is staged or committed. No "
          "release is published by this command.")
    return EXIT_OK


def cmd_lifecycle(args):
    ws = _workspace(args)
    release_required = None
    if args.release_required is not None:
        release_required = args.release_required == "true"
    path, action, data, token = run_lifecycle(
        ws, args.manifest, args.tracker_root, args.spec, args.action,
        actor=args.actor, reason=args.reason,
        next_action=args.next_action,
        release_required=release_required, upgrade=args.upgrade,
        token=args.apply)
    print(f"Workspace: {ws.root}")
    print(f"Record: {path}")
    print(f"Action: {action}")
    if args.apply is None:
        # Preview only: the rendered bytes are the exact approval
        # target; nothing is written and no lock is taken.
        print("Proposed record (exact UTF-8 bytes; the approval binds "
              "these exact bytes):")
        text = data.decode("utf-8")
        print(text, end="")
        if not text.endswith("\n"):
            print()
        print("Preview only; nothing was written.")
        print(f"Approval: {token}")
    else:
        print("Applied locally; nothing is staged or committed.")
    return EXIT_OK


def cmd_add_product(args):
    """``add-product``: one new standalone product record through the
    shared draft mechanics with the explicit product kind. The
    explicit mediated context is validated against the workspace
    activation before the preview/apply; there is no spec path before
    the preview — the approved destination printed here becomes the
    spec path for the mediated builder after apply."""
    ws = _workspace(args)
    draft = _read_stdin_draft()
    activation, _root_rel = validate_activation_context(
        ws, args.manifest, args.tracker_root)
    if args.slug is not None:
        # Preview only: the plan is a pure read; nothing is written
        # and no lock is taken. The approval token binds this exact
        # plan (operation ``add-product``).
        plan = plan_draft(ws, activation, draft, args.slug,
                          kind="product")
        print(f"Workspace: {ws.root}")
        print(f"Manifest: {args.manifest}")
        print(f"Tracker root: {args.tracker_root}")
        print(f"Destination: {_rel(plan.path, ws)}")
        print(f"Tracker number: #{plan.number}")
        print(f"Record ID: {plan.record_id}")
        print("Proposed draft (exact UTF-8 bytes; the approval binds "
              "these exact bytes):")
        text = plan.data.decode("utf-8")
        print(text, end="")
        if not text.endswith("\n"):
            print()
        print("Preview only; nothing was written.")
        print(f"Approval: {plan.approval}")
        return EXIT_OK
    # Apply: reconstruct and rebind the approval under the cooperating
    # lock, then publish (or report the already-recorded replay).
    plan, replayed = apply_draft(ws, draft, args.apply, kind="product")
    print(f"Workspace: {ws.root}")
    print(f"Destination: {_rel(plan.path, ws)}")
    print(f"Tracker number: #{plan.number}")
    print(f"Record ID: {plan.record_id}")
    if replayed:
        print("Already recorded: the exact approved result exists; "
              "nothing was written (replay).")
    else:
        print("Added locally; nothing is staged or committed.")
    return EXIT_OK


def cmd_backfill(args):
    """``backfill``: additive tracker-number backfill for named
    existing records. Preview prints every bound change — record ID,
    ``#number``, path and the exact per-record bytes — with the
    Approval token; apply publishes the approved plan under the
    cooperating lock and reports each record as applied or already
    recorded (replay). Nothing is ever staged or committed."""
    ws = _workspace(args)
    identifiers = list(args.identifiers)
    if args.apply is None:
        # Preview only: the plan is a pure read; nothing is written
        # and no lock is taken. The approval token binds this exact
        # plan (operation ``backfill``).
        plan = plan_backfill(ws, args.manifest, args.tracker_root,
                             identifiers)
        print(f"Workspace: {ws.root}")
        print(f"Manifest: {args.manifest}")
        print(f"Tracker root: {args.tracker_root}")
        print(f"Backfill preview: {len(plan.changes)} record(s) in "
              f"stable inventory order")
        for index, change in enumerate(plan.changes):
            if index:
                print()
            print(f"Record ID: {change.record_id}")
            print(f"Tracker number: #{change.number}")
            print(f"Path: {change.relative}")
            print(f"Bytes: {len(change.data)} (exact UTF-8 bytes of "
                  f"the approved result)")
            print("Proposed record (exact UTF-8 bytes; the approval "
                  "binds these exact bytes):")
            text = change.data.decode("utf-8")
            print(text, end="")
            if not text.endswith("\n"):
                print()
        print("Preview only; nothing was written.")
        print(f"Approval: {plan.approval}")
        return EXIT_OK
    # Apply: republish exactly the approved plan under the cooperating
    # lock; pending numbers are revalidated against the shared number
    # sequence before any write, already-numbered records replay.
    plan, replayed = apply_backfill(
        ws, args.manifest, args.tracker_root, identifiers, args.apply)
    print(f"Workspace: {ws.root}")
    recorded = set(replayed)
    applied = 0
    for change in plan.changes:
        print(f"Record ID: {change.record_id}")
        print(f"Tracker number: #{change.number}")
        print(f"Path: {change.relative}")
        if change.record_id in recorded:
            print("Status: already recorded (the exact approved "
                  "result exists; replay, nothing was written)")
        else:
            applied += 1
            print("Status: applied")
    print(f"Backfill complete: {applied} applied, {len(replayed)} "
          f"already recorded; nothing is staged or committed.")
    return EXIT_OK


def cmd_add_epic(args):
    """``add-epic``: one new ``### Epic index`` row in a product PRD
    through the mechanical epic-create plan/apply. Preview prints the
    bound product identity, the allocated epic number, the path and
    the exact proposed bytes with the Approval token; apply publishes
    the approved plan under the cooperating lock and reports the local
    change or an exact replay. Nothing is ever staged or committed."""
    ws = _workspace(args)
    if args.apply is None:
        # Preview only: the plan is a pure read; nothing is written
        # and no lock is taken. The approval token binds this exact
        # plan (operation ``epic``).
        plan = plan_epic(ws, args.manifest, args.tracker_root,
                         args.spec, args.title, args.goal,
                         upgrade=args.upgrade)
        print(f"Workspace: {ws.root}")
        print(f"Manifest: {args.manifest}")
        print(f"Tracker root: {args.tracker_root}")
        print(f"Product: {_rel(plan.path, ws)}")
        print(f"Record ID: {plan.record_id}")
        print(f"Epic number: #{plan.number}")
        print("Proposed record (exact UTF-8 bytes; the approval binds "
              "these exact bytes):")
        _print_exact_bytes(plan.data)
        print("Preview only; nothing was written.")
        print(f"Approval: {plan.approval}")
        return EXIT_OK
    # Apply: reconstruct and rebind the approval under the cooperating
    # lock, then publish (or report the already-recorded replay).
    plan, replayed = apply_epic(ws, args.manifest, args.tracker_root,
                                args.spec, args.title, args.goal,
                                args.apply, upgrade=args.upgrade)
    print(f"Workspace: {ws.root}")
    print(f"Product: {_rel(plan.path, ws)}")
    print(f"Record ID: {plan.record_id}")
    print(f"Epic number: #{plan.number}")
    if replayed:
        print("Already recorded: the exact approved result exists; "
              "nothing was written (replay).")
    else:
        print("Added locally; nothing is staged or committed.")
    return EXIT_OK


def _print_link_side(label, record_id, path, before, after, ws):
    """One side of a link preview: the bound record identity, the
    workspace-relative path and the exact current/proposed bytes."""
    print(f"{label} record: {record_id}")
    print(f"{label} path: {_rel(path, ws)}")
    print(f"{label} current bytes (exact UTF-8):")
    _print_exact_bytes(before)
    print(f"{label} proposed bytes (exact UTF-8; the approval binds "
          f"these exact bytes):")
    _print_exact_bytes(after)


def cmd_link_epic(args):
    """``link-epic``: one feature-to-epic membership link through the
    mechanical epic-link plan/apply. Preview prints both records'
    exact before/after contents with their identities and paths plus
    the Approval token; apply publishes only the pending side(s)
    under the cooperating lock (feature parent first, PRD second) and
    reports the applied result or an exact replay. Nothing is ever
    staged or committed."""
    ws = _workspace(args)
    epic_number = _parse_epic_number(args.epic)
    depends_on = (None if args.depends_on is None
                  else _parse_depends_on(args.depends_on))
    if args.apply is None:
        # Preview only: the plan is a pure read; nothing is written
        # and no lock is taken. The approval token binds this exact
        # plan (operation ``link``).
        plan = plan_link(ws, args.manifest, args.tracker_root,
                         args.spec, args.feature, epic_number,
                         depends_on=depends_on)
        print(f"Workspace: {ws.root}")
        print(f"Manifest: {args.manifest}")
        print(f"Tracker root: {args.tracker_root}")
        _print_link_side("Feature", plan.feature_record_id,
                         plan.feature_path, plan.feature_before,
                         plan.feature_after, ws)
        print()
        _print_link_side("Product", plan.product_record_id,
                         plan.product_path, plan.product_before,
                         plan.product_after, ws)
        print("Preview only; nothing was written.")
        print(f"Approval: {plan.approval}")
        return EXIT_OK
    # Apply: reconstruct and rebind the approval under the cooperating
    # lock, publish only the pending side(s), or report the exact
    # replay when both records already carry the approved result.
    plan, replayed = apply_link(
        ws, args.manifest, args.tracker_root, args.spec, args.feature,
        epic_number, args.apply, depends_on=depends_on)
    print(f"Workspace: {ws.root}")
    print(f"Feature record: {plan.feature_record_id}")
    print(f"Feature path: {_rel(plan.feature_path, ws)}")
    print(f"Product record: {plan.product_record_id}")
    print(f"Product path: {_rel(plan.product_path, ws)}")
    if replayed:
        print("Link status: already recorded (both records already "
              "carry the exact approved result; replay, nothing was "
              "written)")
    else:
        published = []
        if plan.feature_before != plan.feature_after:
            published.append("feature record")
        if plan.product_before != plan.product_after:
            published.append("product record")
        print("Link status: applied locally (" + " and ".join(published)
              + " published; nothing is staged or committed)")
    return EXIT_OK


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog=PROG,
        description="Mediated builder companion CLI (check-context, "
                    "preflight, publish-pins, evidence-context, "
                    "complete, lifecycle, add-product, backfill, "
                    "add-epic and link-epic).")
    parser.add_argument(
        "--workspace", metavar="PATH", default=None,
        help="Git working-tree root to operate on; must be the "
             "worktree root itself (defaults to the current directory)")
    subparsers = parser.add_subparsers(dest="command", required=True)

    def add_context_arguments(sub):
        """The explicit mediated context every subcommand requires."""
        sub.add_argument(
            "--manifest", metavar="PATH", required=True,
            help="canonical workspace-relative manifest path (must be "
                 "exactly what the workspace activation names)")
        sub.add_argument(
            "--tracker-root", metavar="PATH", required=True,
            help="canonical workspace-relative tracker root path (must "
                 "match the activation manifest location)")
        sub.add_argument(
            "--spec", metavar="PATH", required=True,
            help="canonical workspace-relative spec path resolving to "
                 "one unambiguous inventory record")

    check_parser = subparsers.add_parser(
        "check-context",
        help="Resolve and revalidate the explicit context (read-only)")
    add_context_arguments(check_parser)
    check_parser.set_defaults(handler=cmd_check_context)

    preflight_parser = subparsers.add_parser(
        "preflight",
        help="Gate a mediated build on the explicit context (read-only)")
    add_context_arguments(preflight_parser)
    preflight_parser.set_defaults(handler=cmd_preflight)

    pins_parser = subparsers.add_parser(
        "publish-pins",
        help="Publish resume pins next to the finalized handoff")
    add_context_arguments(pins_parser)
    pins_parser.set_defaults(handler=cmd_publish_pins)

    evidence_parser = subparsers.add_parser(
        "evidence-context",
        help="Print the exact spec digest and required evidence IDs "
             "for the v2 evidence ledger (read-only)")
    add_context_arguments(evidence_parser)
    evidence_parser.set_defaults(handler=cmd_evidence_context)

    complete_parser = subparsers.add_parser(
        "complete",
        help="Record one mediated schema-v2 completion from the "
             "verified source stage (writes one COMPLETE update)")
    add_context_arguments(complete_parser)
    complete_parser.add_argument(
        "--candidate", metavar="OID", required=True,
        help="full lowercase 40/64-hex Git commit OID of the verified "
             "candidate the acceptance ledger proves")
    complete_parser.add_argument(
        "--actor", metavar="NAME", required=True,
        help="the completion actor recorded in the history row "
             "(non-empty single-line)")
    complete_parser.add_argument(
        "--reason", metavar="TEXT", required=True,
        help="the completion reason recorded in the history row "
             "(non-empty single-line)")
    complete_parser.add_argument(
        "--next-action", metavar="TEXT", required=True,
        help="the next action recorded as the tracking field after "
             "completion (non-empty single-line)")
    complete_parser.set_defaults(handler=cmd_complete)

    lifecycle_parser = subparsers.add_parser(
        "lifecycle",
        help="Preview or apply one requirements-author lifecycle "
             "action (ready/close/reopen)")
    lifecycle_parser.add_argument(
        "action", metavar="{ready,close,reopen}",
        choices=("ready", "close", "reopen"),
        help="the lifecycle action to preview or apply")
    add_context_arguments(lifecycle_parser)
    lifecycle_parser.add_argument(
        "--actor", metavar="NAME", required=True,
        help="the lifecycle actor recorded in the history row "
             "(non-empty single-line)")
    lifecycle_parser.add_argument(
        "--reason", metavar="TEXT", required=True,
        help="the lifecycle reason recorded in the history row "
             "(non-empty single-line)")
    lifecycle_parser.add_argument(
        "--next-action", metavar="TEXT", required=True,
        help="the next action recorded as the tracking field "
             "(non-empty single-line)")
    lifecycle_parser.add_argument(
        "--release-required", metavar="{true,false}",
        choices=("true", "false"), default=None,
        help="the explicit v2 feature release decision (required for "
             "ready on a v2 feature; not applicable to reopen)")
    lifecycle_parser.add_argument(
        "--upgrade", action="store_true",
        help="explicitly upgrade a v1 record to the v2-only CLOSED "
             "spelling (close only; no implicit migration)")
    lifecycle_parser.add_argument(
        "--apply", metavar="TOKEN", default=None,
        help="the Approval token from a lifecycle preview; applies "
             "exactly that approved plan under the cooperating lock")
    lifecycle_parser.set_defaults(handler=cmd_lifecycle)

    add_product_parser = subparsers.add_parser(
        "add-product",
        help="Preview one new standalone product record, or apply the "
             "approved one (draft bytes always come from stdin)")
    add_product_parser.add_argument(
        "--manifest", metavar="PATH", required=True,
        help="canonical workspace-relative manifest path (must be "
             "exactly what the workspace activation names)")
    add_product_parser.add_argument(
        "--tracker-root", metavar="PATH", required=True,
        help="canonical workspace-relative tracker root path (must "
             "match the activation manifest location)")
    add_product_mode = add_product_parser.add_mutually_exclusive_group(
        required=True)
    add_product_mode.add_argument(
        "--slug", metavar="SLUG", default=None,
        help="preview the product draft read from stdin and name the "
             "destination slug (kebab-case, e.g. my-product); writes "
             "nothing")
    add_product_mode.add_argument(
        "--apply", metavar="TOKEN", default=None,
        help="the Approval token from an add-product preview; publishes "
             "the same draft bytes read from stdin (requires explicit "
             "user approval; replays when the result already exists)")
    add_product_parser.set_defaults(handler=cmd_add_product)

    backfill_parser = subparsers.add_parser(
        "backfill",
        help="Preview or apply additive tracker-number backfill for "
             "named existing records")
    backfill_parser.add_argument(
        "identifiers", metavar="ID", nargs="+",
        help="canonical FEATURE-/PRODUCT- record IDs (or exact #numbers) "
             "of the existing unnumbered records to backfill")
    backfill_parser.add_argument(
        "--manifest", metavar="PATH", required=True,
        help="canonical workspace-relative manifest path (must be "
             "exactly what the workspace activation names)")
    backfill_parser.add_argument(
        "--tracker-root", metavar="PATH", required=True,
        help="canonical workspace-relative tracker root path (must "
             "match the activation manifest location)")
    backfill_parser.add_argument(
        "--apply", metavar="TOKEN", default=None,
        help="the Approval token from a backfill preview; applies "
             "exactly that approved plan under the cooperating lock "
             "(requires explicit user approval; replays records "
             "already in the approved state)")
    backfill_parser.set_defaults(handler=cmd_backfill)

    add_epic_parser = subparsers.add_parser(
        "add-epic",
        help="Preview one new Epic index row in a product PRD, or "
             "apply the approved one")
    add_epic_parser.add_argument(
        "--manifest", metavar="PATH", required=True,
        help="canonical workspace-relative manifest path (must be "
             "exactly what the workspace activation names)")
    add_epic_parser.add_argument(
        "--tracker-root", metavar="PATH", required=True,
        help="canonical workspace-relative tracker root path (must "
             "match the activation manifest location)")
    add_epic_parser.add_argument(
        "--spec", metavar="PRODUCT-PATH", required=True,
        help="canonical workspace-relative product PRD path resolving "
             "to one unambiguous product record")
    add_epic_parser.add_argument(
        "--title", metavar="TEXT", required=True,
        help="the epic title cell (non-empty single-line; pipes are "
             "escaped by the renderer)")
    add_epic_parser.add_argument(
        "--goal", metavar="TEXT", required=True,
        help="the epic goal cell (non-empty single-line; pipes are "
             "escaped by the renderer)")
    add_epic_parser.add_argument(
        "--upgrade", action="store_true",
        help="explicitly upgrade a v1 product record to the v2-only "
             "epic grouping as part of the row (no implicit "
             "migration; v2 records refuse this)")
    add_epic_parser.add_argument(
        "--apply", metavar="TOKEN", default=None,
        help="the Approval token from an add-epic preview; applies "
             "exactly that approved plan under the cooperating lock "
             "(requires explicit user approval; replays when the "
             "result already exists)")
    add_epic_parser.set_defaults(handler=cmd_add_epic)

    link_epic_parser = subparsers.add_parser(
        "link-epic",
        help="Preview or apply one feature-to-epic membership link "
             "in a product PRD")
    link_epic_parser.add_argument(
        "--manifest", metavar="PATH", required=True,
        help="canonical workspace-relative manifest path (must be "
             "exactly what the workspace activation names)")
    link_epic_parser.add_argument(
        "--tracker-root", metavar="PATH", required=True,
        help="canonical workspace-relative tracker root path (must "
             "match the activation manifest location)")
    link_epic_parser.add_argument(
        "--spec", metavar="PRODUCT-PATH", required=True,
        help="canonical workspace-relative product PRD path resolving "
             "to one unambiguous product record")
    link_epic_parser.add_argument(
        "--feature", metavar="ID", required=True,
        help="canonical FEATURE- record ID or exact unique bare/# "
             "tracker number of the feature to link")
    link_epic_parser.add_argument(
        "--epic", metavar="EPIC", required=True,
        help="the epic to link: 'none' (explicitly ungrouped) or an "
             "exact positive bare/# epic number (e.g. 3 or #3)")
    link_epic_parser.add_argument(
        "--depends-on", metavar="DEPENDENCIES", default=None,
        help="comma-separated FEATURE- IDs for the linked row; 'none' "
             "is an explicit empty set; omitted defers to the "
             "feature's own depends_on declaration")
    link_epic_parser.add_argument(
        "--apply", metavar="TOKEN", default=None,
        help="the Approval token from a link-epic preview; applies "
             "exactly that approved plan under the cooperating lock "
             "(requires explicit user approval; replays when the "
             "result already exists)")
    link_epic_parser.set_defaults(handler=cmd_link_epic)

    args = parser.parse_args(argv)
    try:
        return args.handler(args)
    except (TrackerError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
