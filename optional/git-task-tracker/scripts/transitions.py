"""Stage-transition rules for the git task tracker (active work only)."""
import dataclasses

from workspace import TrackerError

ACTIVE_STAGES = frozenset({"READY FOR DEVELOPMENT", "IN DEVELOPMENT",
                           "READY FOR REVIEW", "TESTING", "READY FOR RELEASE"})
CLOSED_STAGES = frozenset({"CLOSED", "COMPLETE"})
V1_PRIOR_ALIASES = {"READY TO BUILD": "READY FOR DEVELOPMENT",
                    "IN PROGRESS": "IN DEVELOPMENT"}
_V1_PERSISTED = {canonical: v1 for v1, canonical in V1_PRIOR_ALIASES.items()}
_ALLOWED = {"READY FOR DEVELOPMENT": {"IN DEVELOPMENT"},
            "IN DEVELOPMENT": {"READY FOR REVIEW"},
            "READY FOR REVIEW": {"TESTING", "IN DEVELOPMENT"},
            "TESTING": {"READY FOR REVIEW", "READY FOR RELEASE", "IN DEVELOPMENT"},
            "READY FOR RELEASE": {"TESTING", "IN DEVELOPMENT"}}


@dataclasses.dataclass(frozen=True)
class Transition:
    """Validated stage change; ``persisted`` is spelled for ``schema_version``."""

    previous: str
    target: str
    persisted: str
    schema_version: int
    release_required: bool | None
    needs_dependencies: bool
    rework: bool


def active_stage_change(source, target, prior_stage=None):
    """Raise TrackerError unless source -> target is an allowed active-stage move."""
    if source in CLOSED_STAGES or target in CLOSED_STAGES:
        raise TrackerError(f"Stage {source!r} -> {target!r} involves a closed/complete stage.")
    if source == target:
        raise TrackerError(f"No stage change: {source!r} -> {target!r}.")
    if source == "BLOCKED":
        prior = V1_PRIOR_ALIASES.get(prior_stage, prior_stage) if prior_stage else None
        if prior not in ACTIVE_STAGES or target != prior:
            raise TrackerError(f"BLOCKED can only restore its exact prior stage "
                               f"(prior_stage={prior_stage!r}, target={target!r}).")
        return
    if source not in ACTIVE_STAGES:
        raise TrackerError(f"Unsupported source stage {source!r}.")
    if target != "BLOCKED" and target not in _ALLOWED[source]:
        raise TrackerError(f"Unsupported transition {source!r} -> {target!r}; "
                           f"allowed targets: {sorted(_ALLOWED[source])}.")


def check_transition(record, target, *, prior_stage=None, upgrade=False,
                     release_required=None):
    """Validate record -> target; return the frozen Transition or raise TrackerError."""
    if record.kind != "feature" or record.requirements_status != "READY":
        raise TrackerError(f"{record.path}: transitions require a READY feature record "
                           f"(got {record.kind!r}/{record.requirements_status!r}).")
    try:
        active_stage_change(record.delivery_normalized, target, prior_stage)
    except TrackerError as exc:
        raise TrackerError(f"{record.path}: {exc}") from exc
    previous = record.delivery_normalized
    if record.schema_version == 2:
        if upgrade or release_required is not None:
            raise TrackerError(f"{record.path}: upgrade/release_required only apply to "
                               "v1 records upgrading to a v2-only target.")
        if target == "READY FOR RELEASE" and record.release_required is not True:
            raise TrackerError(f"{record.path}: READY FOR RELEASE requires "
                               "release_required true.")
        version, flag, persisted = 2, record.release_required, target
    elif target == "READY FOR RELEASE":
        if not upgrade or release_required is not True:
            raise TrackerError(f"{record.path}: {target!r} is v2-only; upgrade needs "
                               "upgrade=True and release_required=true.")
        version, flag, persisted = 2, True, target
    else:
        if upgrade or release_required is not None:
            raise TrackerError(f"{record.path}: upgrade/release_required not needed for "
                               f"v1-expressible target {target!r}.")
        version, flag, persisted = 1, None, _V1_PERSISTED.get(target, target)
    # Spec: recheck prerequisites before entering development — every
    # entry into IN DEVELOPMENT, the initial start and rework returns
    # alike — or release-ready, and when resuming a previously READY
    # stage (unblocking).
    needs = (previous == "BLOCKED" or target == "READY FOR RELEASE"
             or target == "IN DEVELOPMENT")
    rework = ((target == "IN DEVELOPMENT"
               and previous in ("READY FOR REVIEW", "TESTING", "READY FOR RELEASE"))
              or (previous == "READY FOR RELEASE" and target == "TESTING"))
    return Transition(previous, target, persisted, version, flag, needs, rework)


# Request key -> canonical ``## Delivery tracking`` field label. Only keys
# applicable to the transition under validation are mapped and returned.
_REQUEST_FIELD_LABELS = {
    "next_action": "Next action",
    "evidence": "Acceptance evidence",
    "check": "Acceptance check",
    "blocker": "Current blocker",
    "owner": "Blocker owner",
    "unblocking_criterion": "Unblocking criterion",
    "superseded_evidence": "Superseded evidence",
    "revision": "Candidate revision",
}
# Control keys consumed by the caller (history row / check_transition /
# unblock gate), never persisted as tracking fields.
_CONTROL_STRING_KEYS = frozenset({"actor", "reason"})
_CONTROL_BOOL_KEYS = frozenset({"upgrade", "release_required",
                                "requirements_change_pending"})
_REQUEST_KEYS = frozenset(_REQUEST_FIELD_LABELS) | _CONTROL_STRING_KEYS | _CONTROL_BOOL_KEYS
# Cleared tracking fields are omitted from the returned dict (the
# "not recorded" convention: tracker.py reports absent/empty as
# "not recorded"); the signature stays dict[str, str].


def _single_line(key, value, path):
    """Validate one request value as a non-empty single-line string."""
    if not isinstance(value, str) or not value.strip():
        raise TrackerError(f"{path}: request key {key!r} must be a "
                           "non-empty single-line string.")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        raise TrackerError(f"{path}: request key {key!r} contains a "
                           "control character or newline.")
    return value.strip()


def transition_fields(record, transition, request, *, start_ref=None):
    """Build the ``## Delivery tracking`` field updates for one transition.

    Returns a ``dict[str, str]`` mapping canonical field labels to values
    for the caller's renderer (e.g. ``tracking.render_update``). Rules:

    - ``request`` is a dict; unknown keys and malformed values (non-strings,
      empty/whitespace-only, control characters or newlines) raise
      :class:`TrackerError` carrying ``record.path`` only, never the value.
    - ``actor``/``reason``/``next_action`` are always required; the first
      two are validated for the history row but not returned (the caller
      passes them to the renderer), while ``next_action`` is always
      persisted as ``Next action``.
    - Initial ``READY FOR DEVELOPMENT`` -> ``IN DEVELOPMENT`` requires the
      caller-verified ``start_ref`` (stored as ``Start reference``).
    - Entering ``READY FOR REVIEW`` requires ``evidence`` (``Acceptance
      evidence``); ``TESTING`` requires ``check`` (``Acceptance check``);
      ``READY FOR RELEASE`` requires ``evidence`` (``Acceptance evidence``)
      and ``revision`` (``Candidate revision``; Git/ledger verification is
      the later caller's job).
    - ``BLOCKED`` requires ``blocker``/``owner``/``unblocking_criterion``
      (stored as ``Current blocker``/``Blocker owner``/``Unblocking
      criterion``) plus ``Blocked prior stage`` from ``record.delivery_raw``.
    - Unblocking requires ``evidence`` (``Unblocking evidence``), refuses
      ``requirements_change_pending`` true, and clears the blocker fields
      (omitted from the result; "not recorded" convention).
    - A rework target requires ``superseded_evidence`` (``Superseded
      evidence``).
    - Request keys not applicable to the transition are refused rather
      than silently dropped. Metadata is data only: values are never
      interpreted, and control characters/newlines are rejected.
    """
    path = record.path
    if not isinstance(request, dict):
        raise TrackerError(f"{path}: transition request must be a dict.")
    unknown = set(request) - _REQUEST_KEYS
    if unknown:
        raise TrackerError(f"{path}: unknown transition request "
                           f"key(s): {sorted(unknown)}.")
    for key in sorted(_CONTROL_BOOL_KEYS & request.keys()):
        if not isinstance(request[key], bool):
            raise TrackerError(f"{path}: request key {key!r} must be a bool.")
    consumed = set(_CONTROL_STRING_KEYS) | set(_CONTROL_BOOL_KEYS)
    for key in sorted(_CONTROL_STRING_KEYS):
        if key not in request:
            raise TrackerError(f"{path}: transition request requires {key!r}.")
        _single_line(key, request[key], path)
        consumed.add(key)
    if "next_action" not in request:
        raise TrackerError(f"{path}: transition request requires 'next_action'.")
    consumed.add("next_action")
    fields = {"Next action": _single_line("next_action", request["next_action"], path)}

    previous, target = transition.previous, transition.target
    if previous == "BLOCKED":
        # Unblocking: clear blocker fields (omitted = not recorded), keep
        # only the unblocking evidence.
        if request.get("requirements_change_pending") is True:
            raise TrackerError(f"{path}: unblocking is refused while "
                               "requirements_change_pending is true.")
        if "evidence" not in request:
            raise TrackerError(f"{path}: unblocking requires 'evidence' "
                               "(Unblocking evidence).")
        consumed.add("evidence")
        fields["Unblocking evidence"] = _single_line("evidence", request["evidence"], path)
        for key in ("blocker", "owner", "unblocking_criterion"):
            if key in request:
                raise TrackerError(f"{path}: request key {key!r} is not "
                                   "applicable while unblocking from BLOCKED.")
    elif target == "BLOCKED":
        required = ("blocker", "owner", "unblocking_criterion")
        for key in required:
            if key not in request:
                raise TrackerError(f"{path}: entering BLOCKED requires {key!r}.")
            consumed.add(key)
        labels = ("Current blocker", "Blocker owner", "Unblocking criterion")
        for key, label in zip(required, labels):
            fields[label] = _single_line(key, request[key], path)
        fields["Blocked prior stage"] = record.delivery_raw
    else:
        if transition.rework:
            if "superseded_evidence" not in request:
                raise TrackerError(f"{path}: rework requires "
                                   "'superseded_evidence' (Superseded evidence).")
            consumed.add("superseded_evidence")
            fields["Superseded evidence"] = _single_line(
                "superseded_evidence", request["superseded_evidence"], path)
        if previous == "READY FOR DEVELOPMENT" and target == "IN DEVELOPMENT":
            if start_ref is None:
                raise TrackerError(f"{path}: initial start requires a "
                                   "caller-verified start_ref (Start reference).")
            fields["Start reference"] = _single_line("start_ref", start_ref, path)
        applicable = {
            "READY FOR REVIEW": ("evidence",),
            "TESTING": ("check",),
            "READY FOR RELEASE": ("evidence", "revision"),
        }.get(target, ())
        for key in applicable:
            if key not in request:
                raise TrackerError(f"{path}: {target!r} requires {key!r}.")
            consumed.add(key)
        if "evidence" in applicable:
            fields["Acceptance evidence"] = _single_line("evidence", request["evidence"], path)
        if "check" in applicable:
            fields["Acceptance check"] = _single_line("check", request["check"], path)
        if "revision" in applicable:
            fields["Candidate revision"] = _single_line("revision", request["revision"], path)
        for key in ("blocker", "owner", "unblocking_criterion", "superseded_evidence"):
            if key in request and key not in consumed:
                raise TrackerError(f"{path}: request key {key!r} is not "
                                   f"applicable to {previous!r} -> {target!r}.")
    leftover = set(request) - consumed
    if leftover:
        raise TrackerError(f"{path}: request key(s) {sorted(leftover)} are "
                           "not applicable to this transition.")
    return fields
