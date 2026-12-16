#!/usr/bin/env python3
"""Command-line entry point for the optional git-task-tracker skill.

This slice provides seven subcommands.

``init [--root PATH] [--apply TOKEN]``
    Preview the initialization plan: resolved workspace and tracker
    locations, every planned directory/file creation or update, every
    preserved file, the no-op case, and the ``Approval:`` token. The
    preview writes nothing. With ``--apply TOKEN`` the approved plan is
    applied under the cooperating lock: the actual disposition is
    reported, the writes are local working-tree changes only (nothing
    is staged or committed), and the protocol/activation marker is
    revalidated before success is reported.

``add (--slug SLUG | --apply TOKEN)``
    Create one new standalone v2 feature record. Both forms read the
    exact draft record bytes from stdin. ``--slug SLUG`` previews: the
    workspace-relative destination, both identities (``#N`` and the
    canonical record ID), the exact proposed UTF-8 draft and the
    ``Approval:`` token are printed; nothing is written. ``--apply
    TOKEN`` publishes the approved draft under the cooperating lock and
    reports the local addition or an already-recorded replay; nothing is
    staged or committed.

``list [--format {text,markdown}]``
    Read-only listing of the requirement inventory over the shared read
    path (activation, records, dependency graph, eligibility
    assessment). Text format prints one line per record in stable dated
    inventory order: the text ID (``#N`` plus the canonical record ID
    when a tracker number is uniquely assigned), kind, requirements
    status, canonical delivery status and the workspace-relative path.
    Markdown format renders the task board. Diagnostics are reported;
    the exit status is 1 when any diagnostic exists.

``next``
    Read-only feature-only candidate listing over the same shared read
    path: one line per feature candidate in stable global inventory
    order with an inline status (``eligible``, ``blocked``, or
    ``undecidable`` only when no authoritative dependency declaration
    exists and nothing else blocks the record — no graph problem, no
    structural problem, and the record's own requirements/delivery
    gates pass; defective PRD rows, DRAFT and other gate failures are
    ``blocked``) followed by indented reasons, then summary counts and
    the graph diagnostics. An empty candidate list is successful; the
    exit status is 1 only when structural diagnostics exist.

``status ID [--to TARGET [--apply TOKEN]]``
    Read-only report for one requirement record (feature or product):
    the canonical record ID plus the ``#N`` tracker number when the
    number is uniquely assigned to this record, the workspace-relative
    path, the requirements status and the normalized delivery status,
    then the ``## Delivery tracking`` fields — current blocker, next
    action, blocked prior stage when recorded, the
    ``<record path>#status-history`` history location, acceptance
    evidence and branches (an absent field is labeled ``not
    recorded``). The identifier is resolved through
    :func:`identity.resolve_record`: canonical ``FEATURE-``/``PRODUCT-``
    IDs and unique bare/``#`` tracker numbers; missing, ambiguous and
    epic references are refused.
    With ``--to TARGET`` the mutation mode previews one approved
    delivery-stage transition: the transition request JSON object is
    read from stdin (strictly parsed — malformed, repeated-key,
    non-object and wrongly typed payloads are refused without echoing
    them) and the workspace-relative record path, the target, the
    exact proposed record bytes and the ``Approval:`` token are
    printed; nothing is written. With ``--apply TOKEN`` (always with
    ``--to``) the same request JSON is piped again and the approved
    transition is published under the cooperating lock, reporting the
    local publication or an exact replay; nothing is staged or
    committed. Without ``--to`` the report is a pure read: nothing is
    written, and ``--apply`` without ``--to`` is refused.

``resume ID``
    Read-only resume report for one feature record: the canonical
    identities, requirements/delivery statuses and recorded
    delivery-tracking progress (current blocker, next action,
    recorded blocked prior stage, acceptance evidence, branches,
    ``<record path>#status-history`` history location) plus the
    workspace-relative canonical ``build-runs/<ID>/HANDOFF.md`` and
    ``build-runs/<ID>/ACCEPTANCE.md`` checkpoint paths. The
    identifier is resolved through :func:`identity.resolve_feature`
    (feature records only). A verified builder handoff is offered
    only for a READY feature at ``IN DEVELOPMENT`` (legacy ``IN
    PROGRESS``), ``READY FOR REVIEW`` or ``TESTING`` where the
    dependency eligibility (:func:`eligibility.dependency_reasons`,
    not the candidate stage gate), :func:`resume_pins.read_pins`
    and :func:`resume_drift.verify_drift` all pass; the offer names
    the workspace-relative manifest, tracker root and spec paths
    plus the pinned branch and full commit OID, and links the exact
    handoff/evidence paths instead of dumping handoff content. A
    missing, legacy, mismatched or stale handoff or pins, or any
    drift, produces a scoped diagnosis and a nonzero exit with the
    recommendation withheld; unestablished dependency eligibility
    does the same. ``BLOCKED`` shows the blocker and prior stage
    with no recommendation; ``READY FOR RELEASE`` is informational
    (the recorded next action only); every other state carries no
    builder offer. Nothing from a handoff is ever executed and no
    builder is started; the command never writes, stages, commits
    or takes the cooperating lock.

``validate [--root PATH]``
    Read-only report of the activation state (pointer, manifest,
    protocol, tracker id) and the dependency-graph diagnostics (the
    inventory diagnostics plus PRD resolution, missing/ambiguous
    prerequisites, dependency cycles and record-level block reasons).
    Nonzero when activation is invalid or diagnostics exist.
    ``--root`` scopes an inventory diagnosis when activation is missing
    or incomplete; there is never a fallback to an assumed active
    tracker root.

``--workspace`` selects the Git worktree and defaults to the actual
current directory; it must be the working-tree root itself (validated
by :class:`workspace.Workspace`). Any :class:`TrackerError` or
:class:`OSError` is reported as a concise stderr diagnostic with a
nonzero exit status.
"""

import argparse
import json
import os
import sys
from pathlib import Path

# The installed package lives inside the project worktree itself, so the
# entry point must not let sibling imports write bytecode into it
# (build-run DECISIONS item 2). Set before any sibling import.
sys.dont_write_bytecode = True

from activation import load_activation  # noqa: E402
from board import display_id, render_board  # noqa: E402
from draft import apply_draft, plan_draft  # noqa: E402
from eligibility import (  # noqa: E402
    assess_graph,
    candidate_reasons,
    dependency_reasons,
)
from graph import build_graph  # noqa: E402
from identity import resolve_feature, resolve_record  # noqa: E402
from initialization import (  # noqa: E402
    apply_initialization,
    plan_initialization,
)
from records import load_records  # noqa: E402
from resume_drift import verify_drift  # noqa: E402
from resume_pins import HANDOFF_NAME, read_pins  # noqa: E402
from status_update import apply_status, plan_status  # noqa: E402
from tracking import read_tracking  # noqa: E402
from workspace import TrackerError, Workspace  # noqa: E402

PROG = "tracker.py"

EXIT_OK = 0
EXIT_ERROR = 1

# The delivery stages from which ``resume`` may offer a verified
# builder handoff (spec: "Offer a verified build handoff only for a
# READY feature that is IN DEVELOPMENT (legacy IN PROGRESS), READY FOR
# REVIEW, or TESTING"). ``records`` normalizes the legacy IN PROGRESS
# spelling at the read boundary and refuses an active delivery stage
# without requirements READY, so the canonical names are the whole
# stage gate.
_RESUME_ACTIVE_STAGES = frozenset(
    ("IN DEVELOPMENT", "READY FOR REVIEW", "TESTING"))


def _rel(path, ws):
    """Workspace-relative POSIX display path for an in-workspace path."""
    try:
        return path.relative_to(ws.root).as_posix()
    except ValueError:
        return str(path)


def _workspace(args):
    """Validate the selected worktree root (default: the actual CWD)."""
    selected = args.workspace if args.workspace is not None else os.getcwd()
    return Workspace(selected)


def _read_graph(ws):
    """Shared read path: activation, record inventory, dependency graph.

    :func:`eligibility.assess_graph` extends this for the commands that
    need the eligibility assessment. Pure read: no writes anywhere.
    """
    activation = load_activation(ws)
    inventory = load_records(ws, activation.root)
    return build_graph(inventory)


def _identifier(graph, record):
    """Text listing ID: ``#N`` when a tracker number is uniquely
    assigned to this record, plus the canonical record ID so both stay
    visible; the canonical record ID alone otherwise."""
    identifier = display_id(graph, record)
    if identifier != record.record_id:
        return f"{identifier} {record.record_id}"
    return identifier


def _print_disposition(plan, ws):
    """Print the plan's planned/actual disposition, ordered as applied."""
    for directory in plan.directories:
        print(f"create directory {_rel(directory, ws)}")
    for change in plan.changes:
        verb = "update" if change.expected.exists else "create"
        print(f"{verb} {_rel(change.path, ws)}")
    for target in plan.preserved:
        print(f"preserve {_rel(target, ws)}")


def _is_noop(plan):
    return not plan.directories and not plan.changes


def cmd_init(args):
    ws = _workspace(args)
    if args.apply is None:
        plan = plan_initialization(ws, root=args.root)
        print(f"Workspace: {ws.root}")
        print(f"Tracker root: {plan.root}")
        _print_disposition(plan, ws)
        if _is_noop(plan):
            print("No changes: the plan is already fully in place (no-op).")
        print("Preview only; nothing was written.")
        print(f"Approval: {plan.approval}")
        return EXIT_OK
    applied = apply_initialization(ws, root=args.root, approval=args.apply)
    print(f"Workspace: {ws.root}")
    print(f"Tracker root: {applied.root}")
    _print_disposition(applied, ws)
    if _is_noop(applied):
        print("No changes applied: the workspace already matches the "
              "approved plan (no-op).")
    else:
        print("Applied local working-tree changes only; nothing is staged "
              "or committed.")
    # Protocol/marker validation is required before reporting success:
    # the activation chain must resolve to the planned tracker.
    activation = load_activation(ws)
    print("Activation verified.")
    print(f"  Tracker root: {_rel(activation.root, ws)}")
    print(f"  Manifest:     {_rel(activation.manifest, ws)}")
    print(f"  Protocol:     {_rel(activation.protocol, ws)}")
    print(f"  Tracker ID:   {activation.tracker_id}")
    return EXIT_OK


def _read_stdin_draft():
    """The exact draft record bytes piped on stdin (binary, untouched)."""
    draft = sys.stdin.buffer.read()
    if not draft:
        raise TrackerError(
            "no draft bytes on stdin; pipe the exact proposed record "
            "bytes (e.g. cat draft.md | tracker.py add --slug ...)")
    return draft


def _read_stdin_request():
    """The strict transition request JSON object piped on stdin.

    Mutation modes only. Empty input, invalid UTF-8, malformed JSON,
    repeated keys, non-standard constants, excessive nesting and
    non-object payloads are refused without echoing any payload
    content; value types are validated by the transition rules
    (:mod:`status_update`/:mod:`transitions`).
    """
    raw = sys.stdin.buffer.read()
    if not raw.strip():
        raise TrackerError(
            "no request JSON on stdin; pipe the transition request "
            "object (the status preview shows its exact fields)")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise TrackerError(
            "the transition request must be UTF-8 JSON") from None

    def _no_repeated_keys(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise TrackerError(
                    "the transition request JSON must not repeat keys")
            obj[key] = value
        return obj

    def _no_constants(_name):
        raise TrackerError(
            "the transition request JSON must not carry non-standard "
            "constants")

    try:
        request = json.loads(text, object_pairs_hook=_no_repeated_keys,
                             parse_constant=_no_constants)
    except json.JSONDecodeError:
        raise TrackerError(
            "the transition request must be strict JSON") from None
    except RecursionError:
        raise TrackerError(
            "the transition request JSON is nested too deeply") from None
    except ValueError as exc:
        # Python's integer digit limit (sys.set_int_max_str_digits) makes
        # the scanner raise a bare ValueError for integers past the
        # limit. The strictness hooks raise TrackerError (a ValueError
        # subclass) with clean messages already, so re-raise those
        # unchanged; never echo any payload content.
        if isinstance(exc, TrackerError):
            raise
        raise TrackerError(
            "the transition request JSON integer exceeds the decoder's "
            "digit limit") from None
    if not isinstance(request, dict):
        raise TrackerError(
            "the transition request must be a JSON object")
    return request


def cmd_add(args):
    ws = _workspace(args)
    draft = _read_stdin_draft()
    if args.slug is not None:
        # Preview only: the plan is a pure read; nothing is written and
        # no lock is taken. The approval token binds this exact plan.
        activation = load_activation(ws)
        plan = plan_draft(ws, activation, draft, args.slug)
        print(f"Workspace: {ws.root}")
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
    plan, replayed = apply_draft(ws, draft, args.apply)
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


def _print_diagnostics(diagnostics):
    """Print diagnostic lines in the inventory-diagnostic style."""
    if diagnostics:
        for diagnostic in diagnostics:
            print(f"diagnostic {diagnostic.path}: {diagnostic.message}")
    else:
        print("diagnostics: none")


def _print_inventory(label, inventory):
    print(f"Requirement records under {label}: "
          f"{len(inventory.records)}")
    _print_diagnostics(inventory.diagnostics)


def cmd_validate(args):
    ws = _workspace(args)
    try:
        activation = load_activation(ws)
    except TrackerError as exc:
        # An invalid or missing activation is the reported condition, not
        # a crash: report it and exit nonzero. Without an explicit --root
        # there is no fallback scan of an assumed tracker root.
        print(f"Workspace: {ws.root}")
        print(f"Activation: invalid - {exc}")
        if args.root is None:
            print("No inventory scan performed: pass --root to diagnose a "
                  "specific tracker root.")
            return EXIT_ERROR
        inventory = load_records(ws, args.root)
        _print_inventory(_rel(Path(args.root), ws), inventory)
        return EXIT_ERROR
    if args.root is not None:
        raise TrackerError(
            "--root is only for scoped diagnosis when activation is "
            "missing or invalid; the active tracker is valid")
    print(f"Workspace: {ws.root}")
    print("Activation: valid")
    print(f"  Tracker root: {_rel(activation.root, ws)}")
    print(f"  Manifest:     {_rel(activation.manifest, ws)}")
    print(f"  Protocol:     {_rel(activation.protocol, ws)}")
    print(f"  Tracker ID:   {activation.tracker_id}")
    # assess_graph extends the graph diagnostics with PRD resolution,
    # missing/ambiguous prerequisites, dependency cycles and
    # record-level block reasons; the activation and scoped
    # partial-diagnosis behavior above is unchanged.
    inventory = load_records(ws, activation.root)
    graph = build_graph(inventory)
    assessment = assess_graph(graph)
    print(f"Requirement records under "
          f"{_rel(activation.root, ws)}: {len(graph.by_id)}")
    _print_diagnostics(assessment.diagnostics)
    return EXIT_ERROR if assessment.diagnostics else EXIT_OK


def cmd_list(args):
    ws = _workspace(args)
    assessment = assess_graph(_read_graph(ws))
    if args.format == "markdown":
        # The board renders the diagnostics itself; print verbatim.
        print(render_board(assessment), end="")
    else:
        for record in assessment.graph.by_id.values():
            print(f"{_identifier(assessment.graph, record)}  "
                  f"{record.kind}  {record.requirements_status}  "
                  f"{record.delivery_normalized}  {record.path}")
        _print_diagnostics(assessment.diagnostics)
    return EXIT_ERROR if assessment.diagnostics else EXIT_OK


def cmd_next(args):
    ws = _workspace(args)
    assessment = assess_graph(_read_graph(ws))
    graph = assessment.graph
    # One pass in stable global inventory order: every feature
    # candidate prints its inline status (eligible, blocked, or
    # undecidable — only when no authoritative dependency declaration
    # exists and nothing else blocks the record: no graph problem, no
    # structural problem, and the record's own requirements/delivery
    # gates pass; defective PRD rows, DRAFT and other gate failures
    # are blocked) followed by indented reasons, so eligible, blocked
    # and undecidable candidates mix in the global feature order
    # instead of grouping by status.
    counts = {"eligible": 0, "blocked": 0, "undecidable": 0}
    for record in graph.by_id.values():
        if record.kind != "feature":
            continue
        reasons = candidate_reasons(assessment, record)
        if not reasons:
            status = "eligible"
        elif (graph.dependencies.get(record.record_id) is None
                and record.record_id not in graph.problems
                and record.record_id
                not in assessment.structural_problems
                and record.requirements_status == "READY"
                and record.delivery_normalized
                == "READY FOR DEVELOPMENT"):
            status = "undecidable"
        else:
            status = "blocked"
        counts[status] += 1
        print(f"{_identifier(graph, record)}  {status}  {record.path}")
        for reason in reasons:
            print(f"    - {reason}")
    print(f"Eligible candidates: {counts['eligible']}")
    print(f"Blocked candidates: {counts['blocked']}")
    print(f"Undecidable candidates: {counts['undecidable']}")
    _print_diagnostics(assessment.diagnostics)
    # An empty candidate list is a successful outcome; only structural
    # diagnostics make the exit status nonzero.
    return EXIT_ERROR if assessment.diagnostics else EXIT_OK


def cmd_status(args):
    ws = _workspace(args)
    if args.apply is not None and args.to is None:
        # There is no apply without a previewed transition.
        raise TrackerError(
            "status --apply requires --to TARGET: preview the "
            "transition with --to before applying its approval token")
    if args.to is None:
        # Read-only report: the pure read path, unchanged.
        graph = _read_graph(ws)
        record = resolve_record(graph, args.identifier)
        fields = read_tracking(record).fields

        def reported(label):
            """The tracking field value, or ``not recorded`` when
            absent."""
            value = fields.get(label, "")
            return value if value.strip() else "not recorded"

        # Canonical ID plus the #N tracker number when the number is
        # uniquely assigned to this record (the shared listing
        # spelling).
        print(_identifier(graph, record))
        print(f"  Path: {record.path}")
        print(f"  Requirements: {record.requirements_status}")
        print(f"  Delivery: {record.delivery_normalized}")
        print(f"  Current blocker: {reported('Current blocker')}")
        print(f"  Next action: {reported('Next action')}")
        prior = fields.get("Blocked prior stage", "")
        if prior.strip():
            print(f"  Blocked prior stage: {prior}")
        print(f"  Status history: {record.path}#status-history")
        print(f"  Acceptance evidence: {reported('Acceptance evidence')}")
        print(f"  Branches: {reported('Branches')}")
        # Pure read: the report never writes, stages or commits.
        return EXIT_OK
    # Mutation mode: the transition request JSON comes from stdin
    # (strict; refusals never echo the payload).
    request = _read_stdin_request()
    if args.apply is None:
        # Preview only: the plan is a pure read; nothing is written and
        # no lock is taken. The approval token binds this exact plan.
        plan = plan_status(ws, args.identifier, args.to, request)
        print(f"Workspace: {ws.root}")
        print(f"Record: {_rel(plan.path, ws)}")
        print(f"Target: {plan.target}")
        print("Proposed record (exact UTF-8 bytes; the approval binds "
              "these exact bytes):")
        text = plan.data.decode("utf-8")
        print(text, end="")
        if not text.endswith("\n"):
            print()
        print("Preview only; nothing was written.")
        print(f"Approval: {plan.approval}")
        return EXIT_OK
    # Apply: recheck the approval under the cooperating lock and
    # publish (or report the already-recorded replay).
    plan, replayed = apply_status(ws, args.identifier, args.to, request,
                                  args.apply)
    print(f"Workspace: {ws.root}")
    print(f"Record: {_rel(plan.path, ws)}")
    print(f"Target: {plan.target}")
    if replayed:
        print("Already recorded: the exact approved result exists; "
              "nothing was written (replay).")
    else:
        print("Applied locally; nothing is staged or committed.")
    return EXIT_OK


def _resume_scoped(exc, ws):
    """One verification refusal as a scoped display message.

    The verification modules name the scoped path in their
    diagnostics; the workspace-root prefix is made workspace-relative
    here so the CLI never prints an absolute path (the display
    convention of this entry point). The message content is the
    refusal itself and is never reinterpreted.
    """
    text = str(exc)
    root_prefix = str(ws.root).rstrip("/") + "/"
    return text.replace(root_prefix, "")


def _resume_handoff_offer(ws, activation, graph, record):
    """Dependency gate, pins and drift; offer the verified handoff or
    diagnose scoped with a nonzero exit.

    Pure read: :func:`eligibility.dependency_reasons`,
    :func:`resume_pins.read_pins` and :func:`resume_drift.verify_drift`
    never write, take the cooperating lock or execute anything; the
    offer itself runs nothing from the handoff and starts no builder.
    """
    reasons = dependency_reasons(assess_graph(graph), record)
    if reasons:
        print("Verified handoff: withheld - dependency eligibility is "
              "not established")
        for reason in reasons:
            print(f"    - {reason}")
        return EXIT_ERROR
    try:
        pins = read_pins(ws, activation, record)
    except TrackerError as exc:
        print(f"Verified handoff: withheld - "
              f"{_resume_scoped(exc, ws)}")
        return EXIT_ERROR
    try:
        verify_drift(ws, activation, graph, pins)
    except TrackerError as exc:
        print(f"Verified handoff: withheld - "
              f"{_resume_scoped(exc, ws)}")
        return EXIT_ERROR
    # All three gates pass: the offer names the explicit mediated
    # destinations (the companion builder takes them from the tracker
    # handoff; build-run DECISIONS item 8) and links the exact
    # handoff/evidence paths instead of dumping opaque content.
    print("Verified handoff: available - the pins verify and the "
          "workspace matches the pinned revision")
    print(f"  Manifest:     {_rel(activation.manifest, ws)}")
    print(f"  Tracker root: {_rel(activation.root, ws)}")
    print(f"  Spec:         {record.path}")
    print(f"  Branch:       {pins.branch}")
    print(f"  Commit:       {pins.commit}")
    print("  Dependency eligibility: verified")
    print("Nothing was executed from the handoff; running a builder or "
          "a release requires a separate explicit request.")
    return EXIT_OK


def cmd_resume(args):
    ws = _workspace(args)
    activation = load_activation(ws)
    graph = build_graph(load_records(ws, activation.root))
    record = resolve_feature(graph, args.identifier)
    fields = read_tracking(record).fields

    def reported(label):
        """The tracking field value, or ``not recorded`` when absent."""
        value = fields.get(label, "")
        return value if value.strip() else "not recorded"

    # Canonical identities, statuses and recorded progress (the
    # read-only report shape of ``status``), plus the canonical
    # workspace-relative checkpoint paths. The handoff and ledger
    # content is never dumped and never executed: the pins are an
    # integrity check, not evidence attestation.
    print(_identifier(graph, record))
    print(f"  Path: {record.path}")
    print(f"  Requirements: {record.requirements_status}")
    print(f"  Delivery: {record.delivery_normalized}")
    print(f"  Current blocker: {reported('Current blocker')}")
    print(f"  Next action: {reported('Next action')}")
    prior = fields.get("Blocked prior stage", "").strip()
    if prior or record.delivery_normalized == "BLOCKED":
        print(f"  Blocked prior stage: {prior or 'not recorded'}")
    print(f"  Status history: {record.path}#status-history")
    print(f"  Acceptance evidence: {reported('Acceptance evidence')}")
    print(f"  Branches: {reported('Branches')}")
    run_dir = Path(activation.root) / "build-runs" / record.record_id
    print(f"  Handoff: {_rel(run_dir / HANDOFF_NAME, ws)}")
    print(f"  Acceptance ledger: {_rel(run_dir / 'ACCEPTANCE.md', ws)}")

    delivery = record.delivery_normalized
    if (record.requirements_status == "READY"
            and delivery in _RESUME_ACTIVE_STAGES):
        return _resume_handoff_offer(ws, activation, graph, record)
    if delivery == "BLOCKED":
        # The blocker and prior stage above are the whole result: a
        # blocked feature gets no recommendation.
        print("Verified handoff: withheld - delivery status is BLOCKED; "
              "no recommendation is offered for a blocked feature")
        # Pure read: nothing is written, staged, committed or locked.
        return EXIT_OK
    if delivery == "READY FOR RELEASE":
        # Informational only: the release action is the recorded next
        # action; running a builder or a release is a separate
        # explicit request. No pin or drift verification is attempted.
        print("Release readiness: informational only - the recorded "
              "next action above is the release action; running a "
              "builder or a release requires a separate explicit "
              "request")
        return EXIT_OK
    print(f"Verified handoff: not offered - requirements "
          f"{record.requirements_status}, delivery {delivery}; no "
          f"builder handoff applies to this state")
    # Pure read: nothing is written, staged, committed or locked.
    return EXIT_OK


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog=PROG,
        description="Git task tracker CLI (init, add, list, next, "
                    "status, resume and validate).")
    parser.add_argument(
        "--workspace", metavar="PATH", default=None,
        help="Git working-tree root to operate on; must be the "
             "worktree root itself (defaults to the current directory)")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init_parser = subparsers.add_parser(
        "init",
        help="Preview tracker initialization, or apply an approved plan")
    init_parser.add_argument(
        "--root", metavar="PATH", default=None,
        help="tracker root inside the workspace (default: the active "
             "tracker root, else product/work)")
    init_parser.add_argument(
        "--apply", metavar="TOKEN", default=None,
        help="the Approval token from a preview; applies exactly that "
             "approved plan (requires explicit user approval)")
    init_parser.set_defaults(handler=cmd_init)

    add_parser = subparsers.add_parser(
        "add",
        help="Preview one new standalone feature record, or apply the "
             "approved one (draft bytes always come from stdin)")
    add_mode = add_parser.add_mutually_exclusive_group(required=True)
    add_mode.add_argument(
        "--slug", metavar="SLUG", default=None,
        help="preview the draft read from stdin and name the "
             "destination slug (kebab-case, e.g. my-feature); writes "
             "nothing")
    add_mode.add_argument(
        "--apply", metavar="TOKEN", default=None,
        help="the Approval token from an add preview; publishes the "
             "same draft bytes read from stdin (requires explicit user "
             "approval; replays when the result already exists)")
    add_parser.set_defaults(handler=cmd_add)

    list_parser = subparsers.add_parser(
        "list",
        help="List the requirement inventory (read-only)")
    list_parser.add_argument(
        "--format", choices=("text", "markdown"), default="text",
        help="output format: plain text lines (default) or the "
             "Markdown task board")
    list_parser.set_defaults(handler=cmd_list)

    next_parser = subparsers.add_parser(
        "next",
        help="List development candidates (read-only)")
    next_parser.set_defaults(handler=cmd_next)

    status_parser = subparsers.add_parser(
        "status",
        help="Report one record's status; preview and apply approved "
             "delivery-stage transitions (read-only without --to)")
    status_parser.add_argument(
        "identifier", metavar="ID",
        help="canonical FEATURE-/PRODUCT- record ID or a unique "
             "bare/# tracker number (e.g. FEATURE-042 or #7)")
    status_parser.add_argument(
        "--to", metavar="TARGET", default=None,
        help="preview one delivery-stage transition to TARGET; the "
             "transition request JSON object is read from stdin "
             "(writes nothing)")
    status_parser.add_argument(
        "--apply", metavar="TOKEN", default=None,
        help="the Approval token from a status preview; requires --to "
             "and the same request JSON on stdin; publishes the "
             "approved transition under the cooperating lock (requires "
             "explicit user approval; replays when the result already "
             "exists)")
    status_parser.set_defaults(handler=cmd_status)

    resume_parser = subparsers.add_parser(
        "resume",
        help="Read-only resume report for one feature; verified "
             "builder-handoff offer with pin and drift checks")
    resume_parser.add_argument(
        "identifier", metavar="ID",
        help="canonical FEATURE- record ID or a unique bare/# tracker "
             "number (e.g. FEATURE-042 or #7)")
    resume_parser.set_defaults(handler=cmd_resume)

    validate_parser = subparsers.add_parser(
        "validate",
        help="Report activation state and dependency-graph diagnostics "
             "(read-only)")
    validate_parser.add_argument(
        "--root", metavar="PATH", default=None,
        help="scoped diagnosis of a specific tracker root; only used "
             "when activation is missing or invalid")
    validate_parser.set_defaults(handler=cmd_validate)

    args = parser.parse_args(argv)
    try:
        return args.handler(args)
    except (TrackerError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
