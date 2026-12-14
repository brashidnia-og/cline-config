#!/usr/bin/env python3
"""Installer helper for the ``git-task-tracker`` optional skill.

Owns the sync logic for installing or removing a single optional skill into a
parent skill directory. It is self-contained and uses only the Python standard
library so a Bash caller can invoke it directly.

Ownership model
---------------
A target skill directory (``<destination>/git-task-tracker``) is *owned* by
this helper only when it is a real directory containing the marker file
:data:`MARKER_NAME` as a regular file whose bytes equal :data:`MARKER_BYTES`.
Everything else is *unowned* and is never modified: an existing file, a
symlink, an unmarked directory, or a marker that is itself a symlink. Ownership
is rechecked immediately before any removal or replacement.

Behaviour summary
-----------------
* ``enabled=False`` (opt-out): remove an owned target; do nothing when absent
  or unowned. The source directory is not required.
* ``enabled=True`` (opt-in): install/refresh the whole source (including the
  marker) into the destination. An unowned target is a conflict and is
  preserved. ``dry=True`` performs no writes at all.
* OpenCode project mode: a global namesake is discoverable only when it is a
  directory containing a SKILL.md. When one exists, the project copy is not
  created: an identical or mismatch is reported and an obsolete owned project
  copy is removed. If the project destination resolves to the same path as any
  global destination, it is reported as a conflict and skipped. Global copies
  are never modified by this helper.
"""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
from pathlib import Path

# Skill identity. The source directory is ``optional/<NAME>`` relative to the
# repository root (two levels up from this file: bin/lib -> bin -> repo root).
NAME = "git-task-tracker"

# Exact unique marker filename and marker bytes. A target is owned only when it
# is a directory containing MARKER_NAME as a regular file whose content equals
# MARKER_BYTES exactly. Kept distinct from the profile-skill marker used by
# multitool.py (".cline-config-managed") so the two installers cannot mistake
# each other's targets for their own.
MARKER_NAME = ".cline-config-optional-managed"
MARKER_BYTES = b"Managed by cline-config optional skills.\n"

# Ownership classification results returned by :func:`_classify`.
ABSENT = "absent"
OWNED = "owned"
UNOWNED = "unowned"


def _note(message: str) -> None:
    """Print an indented status line."""
    print(f"  {message}")


def _source_dir() -> Path:
    """Return the repository source directory for this skill.

    Raises:
        FileNotFoundError: if the source directory or its SKILL.md is missing.
    """
    repo_root = Path(__file__).resolve().parents[2]
    source = repo_root / "optional" / NAME
    if not source.is_dir():
        raise FileNotFoundError(
            f"source skill directory not found: {source}; "
            "ensure the repository checkout includes optional/" + NAME
        )
    if not (source / "SKILL.md").is_file():
        raise FileNotFoundError(
            f"source skill is missing SKILL.md: {source / 'SKILL.md'}"
        )
    return source


def _classify(target: Path) -> str:
    """Classify *target* as :data:`ABSENT`, :data:`OWNED`, or :data:`UNOWNED`."""
    if target.is_symlink():
        return UNOWNED
    if not target.exists():
        return ABSENT
    if target.is_file():
        return UNOWNED
    if target.is_dir():
        marker = target / MARKER_NAME
        if marker.is_symlink() or not marker.is_file():
            return UNOWNED
        try:
            if marker.read_bytes() == MARKER_BYTES:
                return OWNED
        except OSError:
            return UNOWNED
        return UNOWNED
    return UNOWNED


def _remove(target: Path, dry: bool) -> None:
    """Remove an owned *target*, or report the planned removal under dry-run.

    Ownership is rechecked immediately before removing so a path that changed
    after classification (e.g. a newly appeared file or unowned directory) is
    never removed.
    """
    if dry:
        _note(f"[dry-run] remove {target}")
        return
    if _classify(target) == OWNED:
        if target.is_symlink() or target.is_file():
            target.unlink()
        elif target.is_dir():
            shutil.rmtree(target)
        _note(f"removed {target}")
    else:
        _note(f"skipped: {target} is no longer an owned target; leaving it untouched")


def _tree_snapshot(root: Path) -> dict:
    """Return ``{relpath: bytes}`` for files under *root*, ignoring the marker.

    Used only to decide whether a project copy would be identical to a global
    namesake. The management marker is excluded so a marker/no-marker
    difference is not reported as content drift. Symlinked entries are never
    followed; they are recorded as ``None`` so they can never compare equal
    and the copy is reported as a mismatch, not identical.
    """
    snapshot: dict = {}
    if not root.is_dir():
        return snapshot
    for path in sorted(root.rglob("*")):
        if path.name == MARKER_NAME and path.parent == root:
            continue
        rel = path.relative_to(root).as_posix()
        if path.is_symlink():
            snapshot[rel] = None
            continue
        if not path.is_file():
            continue
        try:
            snapshot[rel] = path.read_bytes()
        except OSError:
            snapshot[rel] = None
    return snapshot


def _contents_identical(a: Path, b: Path) -> bool:
    """True when the skill content of *a* and *b* matches (marker excluded)."""
    return _tree_snapshot(a) == _tree_snapshot(b)


def _is_opencode(tool: str) -> bool:
    """Case-insensitive check for the OpenCode project tool target."""
    return tool.strip().lower() == "opencode"


def _same_resolved_path(a: Path, b: Path) -> bool:
    """True when *a* and *b* resolve to the same path, symlinks included."""
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return False


def _discover_namesake(global_destinations) -> Path | None:
    """Return the first discoverable global namesake path, else ``None``.

    A namesake is discoverable only when ``<global>/<NAME>`` is a directory
    containing a SKILL.md file; a bare directory without one is not
    discoverable. Global copies are only ever read here; this helper never
    writes to them.
    """
    for gd in global_destinations:
        candidate = Path(gd) / NAME
        if candidate.is_dir() and (candidate / "SKILL.md").is_file():
            return candidate
    return None


def _handle_global_namesake(
    target: Path, namesake: Path, source: Path, state: str, dry: bool
) -> None:
    """Handle OpenCode project mode when a global namesake already exists."""
    identical = _contents_identical(source, namesake)
    label = "identical" if identical else "mismatch"
    _note(
        f"opencode: global {NAME} at {namesake} is {label} to source; "
        "skipping project copy"
    )
    if state == OWNED:
        # An owned project copy is now redundant; remove it.
        _remove(target, dry)
    elif state == UNOWNED:
        _note(f"conflict: {target} exists but is not managed; leaving it untouched")


def _install(source: Path, target: Path, dry: bool) -> None:
    """Install or refresh the skill at *target*, staging the source first.

    Ownership is rechecked immediately before replacing so a target that
    changed after classification (e.g. a newly appeared file or unowned
    directory) is never unlinked or removed.
    """
    if dry:
        _note(f"[dry-run] install/refresh {NAME} at {target}")
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    staged = Path(tempfile.mkdtemp(prefix=f".{NAME}-", dir=target.parent))
    try:
        shutil.copytree(source, staged, dirs_exist_ok=True)
        (staged / MARKER_NAME).write_bytes(MARKER_BYTES)
        if _classify(target) == UNOWNED:
            _note(f"conflict: {target} is not managed; leaving it untouched")
            return
        if target.is_symlink() or target.is_file():
            target.unlink()
        elif target.is_dir():
            shutil.rmtree(target)
        staged.rename(target)
    finally:
        if staged.exists():
            shutil.rmtree(staged, ignore_errors=True)


def sync_tracker(
    destination: Path,
    enabled: bool,
    dry: bool,
    tool: str,
    global_destinations: tuple[Path, ...] = (),
) -> None:
    """Sync the ``git-task-tracker`` optional skill into *destination*.

    Args:
        destination: Parent skill directory to install into.
        enabled: ``False`` removes an owned target; ``True`` installs/refreshes.
        dry: Report planned actions without any writes.
        tool: Target tool identifier; ``opencode`` enables the
            global-namesake project-mode behaviour.
        global_destinations: Parent skill directories to check for an existing
            global namesake (OpenCode project mode only). Never modified.
    """
    destination = Path(destination)
    target = destination / NAME
    state = _classify(target)

    # Conflict guard: if the project destination is the same location as any
    # global destination (directly or via symlinks), never remove or replace
    # it — doing so would destroy the global skill. Applies even on opt-out.
    for gd in global_destinations:
        if _same_resolved_path(destination, Path(gd)):
            _note(
                f"conflict: destination {destination} resolves to global "
                f"destination {gd}; leaving it untouched"
            )
            return

    if not enabled:
        # Opt-out: remove only an owned target; absent/unowned do nothing.
        # The source directory is not needed on this path.
        if state == OWNED:
            _remove(target, dry)
        return

    # OpenCode project mode defers to a discoverable global namesake.
    if _is_opencode(tool):
        namesake = _discover_namesake(global_destinations)
        if namesake is not None:
            _handle_global_namesake(target, namesake, _source_dir(), state, dry)
            return

    # Standard install/refresh path.
    if state == UNOWNED:
        _note(f"conflict: {target} exists but is not managed; leaving it untouched")
        return
    _install(_source_dir(), target, dry)


def _main(argv=None) -> None:
    parser = argparse.ArgumentParser(
        prog="optional_skill.py",
        description="Install or remove the git-task-tracker optional skill.",
    )
    parser.add_argument(
        "destination", type=Path, help="Parent skill directory to install into."
    )
    parser.add_argument(
        "tool", help="Target tool identifier (e.g. opencode)."
    )
    parser.add_argument(
        "--enabled",
        action="store_true",
        help="Opt in to install/refresh (required to create the skill).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report planned actions without writing anything.",
    )
    parser.add_argument(
        "--global-destination",
        action="append",
        default=[],
        type=Path,
        metavar="DIR",
        help="Global parent skill directory to check for a namesake (repeatable).",
    )
    args = parser.parse_args(argv)
    try:
        sync_tracker(
            destination=args.destination,
            enabled=args.enabled,
            dry=args.dry_run,
            tool=args.tool,
            global_destinations=tuple(args.global_destination),
        )
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    _main()
