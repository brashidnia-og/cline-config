#!/usr/bin/env python3
"""Git drift verification for the optional git-task-tracker skill.

Resume-phase slice (spec: "Handoff verification"; build-run DECISIONS
items 5 and 7): the path-by-path Git gate that runs after
``resume_pins.read_pins`` on continuation, once the pins' branch and
commit are known. It verifies the recorded revision is still the resume
point and that nothing but recognized tracker artifacts changed around
it.

Contract summary
----------------
``current_revision(ws)``
    Return ``(branch, head)`` for the selected worktree. The branch is
    read from the full ``refs/heads/`` symbolic ref (``git symbolic-ref
    HEAD``) with the prefix stripped, so a tag or other ref attached to
    HEAD can never be mistaken for a branch; a detached or non-branch
    HEAD is refused. ``head`` is the full commit OID ``git rev-parse
    --verify HEAD`` resolves to.

``verify_drift(ws, activation, graph, pins)``
    Raise :class:`TrackerError` unless the workspace matches the pins
    exactly:

    * the current attached branch equals ``pins.branch``;
    * ``pins.commit`` is a full lowercase 40/64-hex Git OID and exists
      as a commit object that is HEAD or an ancestor of HEAD;
    * the committed tree difference (pinned tree vs HEAD), the staged
      index changes, the unstaged worktree changes and the untracked
      files are each enumerated (``git diff --name-status -z`` and
      ``git status --porcelain=v1 -z`` with rename and
      ignore-submodule shortcuts disabled; ``--no-ext-diff`` and
      ``--no-textconv`` on the committed diff) and every changed path
      is exactly one of: the activation manifest or protocol path, a
      canonical record path of the current graph, or one of
      ``activation.CHECKPOINT_NAMES`` directly under
      ``build-runs/<valid graph feature ID>/``;
    * unmerged entries, type-change entries and symlink or gitlink
      paths are refused rather than exempted: a symlink or gitlink mode
      at a changed artifact path is refused in the HEAD tree, in the
      pinned tree (for committed changes) and in the index (for
      worktree changes);
    * any indexed path carrying a skip-worktree or assume-unchanged
      index flag withholds resume — not only a tracker artifact: an
      ordinary non-artifact code change hidden from porcelain is the
      dangerous case. Git hides that path's worktree drift from the
      status enumeration this gate relies on, and the flags are never
      edited automatically.

    Never an entire directory is exempted: a custom tracker root such
    as ``src/`` cannot hide a changed code file there. Exempt
    candidates are revalidated through ``Workspace.path``, so a symlink,
    nested repository or submodule boundary at an artifact path is a
    refusal, not an exemption. Diagnostics name the scoped path and the
    expectation; they never echo pins content, raw logs or file bytes.

Pure read: no working-tree, index or Git-metadata writes, and no lock
(the cooperating-write lock belongs to writers; see
``Workspace.locked``).
"""

import os
import re
from pathlib import Path

# Sibling modules in the same scripts directory. CHECKPOINT_NAMES is
# imported (not mirrored) so the exempt checkpoint set is exactly the
# activation module's definition; TrackerError and the gitlink mode are
# shared so callers match on one error class and one mode value (see
# workspace.py).
from activation import CHECKPOINT_NAMES
from workspace import GITLINK_MODE, TrackerError

# Lowercase full 40/64-hex Git OID shape (mirrored from resume_pins.py;
# whole-value matching via fullmatch).
_FULL_SHA_RE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")

# The only ref prefix that names a branch; anything else attached to
# HEAD (a tag, for example) must not be mistaken for one.
_BRANCH_PREFIX = "refs/heads/"

# Tree mode of a committed symlink (ls-tree/ls-files); a path carrying
# it is a boundary object, never an exemptible artifact.
_SYMLINK_MODE = "120000"


def current_revision(ws):
    """Return ``(branch, head)`` for the selected worktree; pure read.

    The branch is the full ``refs/heads/`` symbolic ref with the prefix
    stripped, so a tag or other ref attached to HEAD can never be
    mistaken for a branch. A detached HEAD, a HEAD attached to a
    non-branch ref, or an unreadable/invalid HEAD raises
    :class:`TrackerError`. ``ws`` provides ``git`` (a
    :class:`Workspace`).
    """
    if not hasattr(ws, "git"):
        raise TrackerError("workspace must provide git (a Workspace)")
    ref = ws.git("symbolic-ref", "HEAD", check=False)
    if ref.returncode != 0:
        raise TrackerError(
            "detached or unreadable HEAD; verified resume needs an "
            "attached branch (git symbolic-ref HEAD failed)")
    full = ref.stdout.decode("utf-8", "replace").strip()
    if not full.startswith(_BRANCH_PREFIX):
        raise TrackerError(
            "HEAD is attached to a non-branch ref; verified resume needs "
            "an attached branch (a tag cannot name one)")
    branch = full[len(_BRANCH_PREFIX):]
    if not branch:
        raise TrackerError(
            "HEAD is attached to an invalid branch ref; refusing")
    head = ws.git("rev-parse", "--verify", "HEAD") \
        .stdout.decode("utf-8", "replace").strip()
    if _FULL_SHA_RE.fullmatch(head) is None:
        raise TrackerError("HEAD is not a full commit OID")
    return branch, head


def verify_drift(ws, activation, graph, pins):
    """Verify the workspace against the pins; return ``None`` or raise.

    Raises :class:`TrackerError` for any mismatch or boundary violation
    (see the module docstring). ``ws`` provides ``root``/``git``/``path``
    (a :class:`Workspace`); ``activation`` provides ``root``/
    ``manifest``/``protocol`` (an :class:`activation.Activation`);
    ``graph`` provides ``by_id`` (a :class:`graph.Graph`); ``pins``
    provides ``branch`` and ``commit`` (a
    :class:`resume_pins.ResumePins`). Pure read; diagnostics never echo
    pins content, raw logs or file bytes.
    """
    for attribute in ("root", "git", "path"):
        if not hasattr(ws, attribute):
            raise TrackerError(
                "workspace must provide root/git/path (a Workspace)")
    for attribute in ("root", "manifest", "protocol"):
        if not hasattr(activation, attribute):
            raise TrackerError(
                "activation must provide root/manifest/protocol "
                "(an Activation)")
    if not hasattr(graph, "by_id"):
        raise TrackerError("graph must provide by_id (a Graph)")
    for attribute in ("branch", "commit"):
        if not hasattr(pins, attribute):
            raise TrackerError(
                "pins must provide branch/commit (ResumePins from "
                "resume_pins.read_pins)")
    if not isinstance(pins.branch, str) or not pins.branch:
        raise TrackerError("pins branch must be a non-empty string")
    if not isinstance(pins.commit, str) or not pins.commit:
        raise TrackerError("pins commit must be a non-empty string")
    if _FULL_SHA_RE.fullmatch(pins.commit) is None:
        raise TrackerError(
            "pins commit must be a full 40/64-hex lowercase Git OID; "
            "refusing")

    branch, head = current_revision(ws)
    if branch != pins.branch:
        raise TrackerError(
            f"the current branch '{branch}' does not match the pinned "
            f"branch; refusing")

    # -- the recorded revision: exists as a commit, HEAD or an ancestor
    kind = ws.git("cat-file", "-t", pins.commit, check=False)
    if kind.returncode != 0:
        raise TrackerError(
            "the pinned commit does not exist in this repository; "
            "refusing")
    if kind.stdout.strip() != b"commit":
        raise TrackerError(
            "the pinned revision is not a commit object; refusing")
    ancestry = ws.git("merge-base", "--is-ancestor", pins.commit, head,
                      check=False)
    if ancestry.returncode == 1:
        raise TrackerError(
            "the pinned commit is neither HEAD nor an ancestor of HEAD; "
            "refusing")
    if ancestry.returncode != 0:
        detail = ancestry.stderr.decode("utf-8", "replace").strip()
        raise TrackerError(
            f"cannot verify the pinned commit's ancestry (git merge-base "
            f"failed: {detail}); refusing")

    # -- drift: committed tree difference, then index and worktree ----
    exempt = _exemption_check(ws, activation, graph)
    # A skip-worktree/assume-unchanged flag hides its path's worktree
    # drift from the status enumeration below, so the flag check runs
    # first: while any indexed path is flagged the enumeration itself
    # is not trustworthy (an ordinary non-artifact change hidden from
    # porcelain is the dangerous case).
    _check_index_flags(ws)
    _check_committed_diff(ws, exempt, head, pins.commit)
    _check_worktree(ws, exempt, head)


# -- drift gates --------------------------------------------------------


def _exemption_check(ws, activation, graph):
    """Return ``is_exempt(rel)`` for one workspace-relative path.

    True only for the exact recognized tracker artifacts: the
    activation manifest and protocol, canonical record paths in the
    graph, and one of ``CHECKPOINT_NAMES`` directly under
    ``build-runs/<feature ID>/`` of a valid graph feature. Never a
    whole directory — a custom tracker root such as ``src/`` cannot
    exempt unrelated files there. Record paths are taken as the
    inventory's canonical workspace-relative POSIX paths; a non-canonical
    form simply never matches a git-reported path (the safe direction:
    refusal, not exemption).
    """
    manifest_rel = _relative_under_root(ws.root, activation.manifest)
    protocol_rel = _relative_under_root(ws.root, activation.protocol)
    records = set()
    features = set()
    for record in graph.by_id.values():
        records.add(str(record.path))
        if record.kind == "feature":
            features.add(record.record_id)
    checkpoint_dirs = set()
    for feature_id in features:
        rel = _relative_under_root(
            ws.root, Path(activation.root) / "build-runs" / feature_id)
        if rel is not None:
            checkpoint_dirs.add(rel + "/")
    names = frozenset(CHECKPOINT_NAMES)

    def is_exempt(rel):
        if rel == manifest_rel or rel == protocol_rel:
            return True
        if rel in records:
            return True
        for prefix in checkpoint_dirs:
            if rel.startswith(prefix) and rel[len(prefix):] in names:
                return True
        return False

    return is_exempt


def _relative_under_root(root, path):
    """Workspace-relative POSIX form of an absolute path, or ``None``.

    ``None`` when the path escapes ``root``: it can then never match a
    git-reported workspace-relative path, so nothing is exempted for it.
    """
    try:
        rel = os.path.relpath(path, root)
    except ValueError:
        return None
    if rel == ".." or rel.startswith(".." + os.sep):
        return None
    return Path(rel).as_posix()


def _decode_path(raw):
    """Strict UTF-8 decode of a git-reported path for comparison.

    A path that is not valid UTF-8 cannot equal any recognized artifact
    path, so it is refused; the raw bytes are never echoed.
    """
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise TrackerError(
            "a changed path is not valid UTF-8 and cannot be a "
            "recognized tracker artifact; refusing") from None


def _check_committed_diff(ws, exempt, head, pinned):
    """Gate every path that differs between the pinned tree and HEAD."""
    listed = ws.git(
        "diff", "--name-status", "-z", "--no-renames",
        "--ignore-submodules=none", "--no-ext-diff", "--no-textconv",
        pinned, head)
    chunks = listed.stdout.split(b"\0")
    if chunks and chunks[-1] == b"":
        chunks.pop()
    if len(chunks) % 2 != 0:
        raise TrackerError(
            "git diff output is malformed (expected status/path pairs); "
            "refusing")
    for index in range(0, len(chunks), 2):
        status = chunks[index]
        rel = _decode_path(chunks[index + 1])
        _gate_path(ws, exempt, head, rel, "committed",
                   typechange=status.startswith(b"T"), pinned=pinned)


def _check_worktree(ws, exempt, head):
    """Gate staged, unstaged and untracked paths via porcelain-v1 -z.

    One record per path carries the index status (X), the worktree
    status (Y) and the untracked marker, so an index change cannot
    disappear in a worktree-only comparison.
    """
    listed = ws.git(
        "status", "--porcelain=v1", "-z", "--no-renames",
        "--ignore-submodules=none", "--untracked-files=all")
    for chunk in listed.stdout.split(b"\0"):
        if not chunk:
            continue
        if len(chunk) < 4 or chunk[2:3] != b" ":
            raise TrackerError(
                "git status output is malformed (expected 'XY <path>'); "
                "refusing")
        xy = chunk[:2]
        rel = _decode_path(chunk[3:])
        if _is_unmerged(xy):
            raise TrackerError(
                f"{rel}: unmerged entry; verified resume needs a "
                f"resolved merge")
        _gate_path(ws, exempt, head, rel, _category(xy),
                   typechange=b"T" in xy, check_index=True)


def _is_unmerged(xy):
    """True for a porcelain-v1 unmerged (conflicted) entry.

    The unmerged pairs are UU, AA and DD plus the U/D/A combinations
    with the other side; any 'U' flag or a same-side A/D pair is
    unmerged.
    """
    x, y = xy[:1], xy[1:2]
    return (x == b"U" or y == b"U"
            or (x == b"A" and y == b"A")
            or (x == b"D" and y == b"D"))


def _category(xy):
    """Human category of one porcelain entry for diagnostics."""
    if xy == b"??":
        return "untracked"
    parts = []
    if xy[:1] != b" ":
        parts.append("staged")
    if xy[1:2] != b" ":
        parts.append("unstaged")
    return "/".join(parts) if parts else "changed"


def _gate_path(ws, exempt, head, rel, category, typechange,
               pinned=None, check_index=False):
    """One changed path through the artifact gate; raise on drift.

    The path must be exactly a recognized tracker artifact. Exempt
    candidates are revalidated through ``Workspace.path`` (symlink,
    nested repository and submodule boundaries are refusals, not
    exemptions) and refused outright when they are a type change or
    carry a symlink/gitlink mode in the HEAD tree, in ``pinned`` (the
    pinned tree, for committed changes) or in the index
    (``check_index``, for worktree changes).
    """
    if not exempt(rel):
        raise TrackerError(
            f"{rel}: changed {category} path is not a recognized tracker "
            f"artifact; refusing")
    if typechange:
        raise TrackerError(
            f"{rel}: type change ({category}) at a tracker artifact path; "
            f"refusing instead of exempting")
    ws.path(rel)
    _refuse_boundary_mode(rel, _tree_mode(ws, head, rel), "committed")
    if pinned is not None:
        _refuse_boundary_mode(rel, _tree_mode(ws, pinned, rel),
                              "pinned tree")
    if check_index:
        _refuse_boundary_mode(rel, _index_mode(ws, rel), "index")


def _refuse_boundary_mode(rel, mode, source):
    """Refuse a symlink/gitlink mode at an artifact path.

    ``source`` names where the mode was found for diagnostics; the
    HEAD-tree wording stays "committed" so existing callers matching
    on the message keep working.
    """
    if mode == _SYMLINK_MODE:
        raise TrackerError(
            f"{rel}: {source} symlink at a tracker artifact path; "
            f"refusing instead of exempting")
    if mode == GITLINK_MODE:
        raise TrackerError(
            f"{rel}: {source} submodule/gitlink at a tracker artifact "
            f"path; refusing instead of exempting")


def _tree_mode(ws, tree, rel):
    """First field of ``git ls-tree <tree-ish> -- rel``; ``''`` if absent.

    A literal pathspec keeps values starting with '-' or ':' from being
    parsed as option or pathspec magic (the workspace.py convention).
    """
    listed = ws.git("ls-tree", tree, "--", ":(literal)" + rel)
    line = listed.stdout.split(b"\n", 1)[0]
    if not line:
        return ""
    return line.split(b" ", 1)[0].decode("ascii", "replace")


def _index_mode(ws, rel):
    """Mode field of ``git ls-files -s`` for the exact path; ``''`` if absent.

    The literal pathspec keeps values starting with '-' or ':' from
    being parsed as option or pathspec magic, and each NUL-terminated
    entry is compared against the exact path bytes, so a near match
    never counts as this path.
    """
    listed = ws.git("ls-files", "-s", "-z", "--", ":(literal)" + rel)
    want = rel.encode("utf-8")
    for chunk in listed.stdout.split(b"\0"):
        if not chunk:
            continue
        meta, _, path = chunk.partition(b"\t")
        if path != want:
            continue
        return meta.split(b" ", 1)[0].decode("ascii", "replace")
    return ""


def _check_index_flags(ws):
    """Refuse resume while any indexed path carries an index flag.

    ``git ls-files -v -z`` is a read-only scan: a skip-worktree ('S')
    or assume-unchanged (lowercase tag) flag makes Git hide that
    path's worktree state from the status enumeration the drift gate
    relies on. Any flagged path withholds resume, not only a tracker
    artifact: an ordinary non-artifact code change hidden from
    porcelain is exactly the dangerous case an artifact-only exemption
    would miss. The flags are never edited automatically.
    """
    listed = ws.git("ls-files", "-v", "-z")
    for chunk in listed.stdout.split(b"\0"):
        if not chunk:
            continue
        tag = chunk[:1]
        if not (tag == b"S" or b"a" <= tag <= b"z"):
            continue
        try:
            rel = chunk[2:].decode("utf-8")
        except UnicodeDecodeError:
            # Not valid UTF-8: the raw bytes are never echoed, but a
            # flagged path whose identity cannot be read still hides
            # its worktree state from the enumeration, so resume is
            # withheld like any other flagged path.
            raise TrackerError(
                "a skip-worktree/assume-unchanged flag sits on an "
                "indexed path with non-UTF-8 bytes; verified resume "
                "needs a trustworthy index; refusing (clear the flag "
                "manually)") from None
        raise TrackerError(
            f"{rel}: skip-worktree/assume-unchanged flag on an indexed "
            f"path; Git hides that path's worktree drift from the "
            f"status enumeration the drift gate relies on; refusing "
            f"(clear the flag manually)")