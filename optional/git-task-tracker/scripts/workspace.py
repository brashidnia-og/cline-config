#!/usr/bin/env python3
"""Workspace boundary primitives for the optional git-task-tracker skill.

Foundation slice for AC-05 (worktree boundary), AC-07 (serialized,
non-clobbering writes) and AC-14 (separate repositories out of scope).
There is no init/CLI here: callers own approval, parent-directory
creation and lock hold. See ``DECISIONS.md`` items 2 and 4 in the
build-run state for this feature.

Contract summary
----------------
``Workspace(root)``
    Canonical real Git working-tree root. Rejects missing paths,
    non-directories, bare repositories, and any directory that is not
    the working-tree root itself (including ``.git`` and subdirectories).

``Workspace.git(*args, check=True)``
    Runs git in the selected worktree root and returns a
    ``subprocess.CompletedProcess`` with byte output. Ambient
    ``GIT_DIR``/``GIT_WORK_TREE`` (and the rest of the repo-pointer
    environment) are stripped, ``GIT_OPTIONAL_LOCKS=0`` keeps reads from
    writing index refresh state, and every invocation carries
    ``-c core.fsmonitor=false`` so a repository-configured fsmonitor
    hook never runs during tracker reads.

``Workspace.path(value, *, kind='file', trackable=True)``
    Absolute path for an in-scope file/dir that may be missing.
    Rejects ``..`` escapes (relative and absolute forms), ``.git``
    components case-insensitively, symlinks anywhere below the
    worktree, wrong kinds, nested repository/worktree/submodule
    boundaries (on-disk ``.git`` of any shape or a bare-repository
    layout; indexed gitlinks at the candidate or an ancestor only — a
    submodule sibling elsewhere does not block safe siblings), and —
    when ``trackable`` — destinations ignored by Git (directory targets
    are checked with a trailing slash).

``Workspace.snapshot(path)``
    Explicit optional :class:`Snapshot` (presence + exact bytes + mode)
    after revalidating the path boundary. The raw open is hardened:
    ``O_NOFOLLOW`` refuses a final-component symlink instead of
    escaping through it, and ``O_NONBLOCK`` means a FIFO cannot hang
    the read.

``Workspace.locked()``
    Exclusive flock on the worktree directory fd (repo precedent
    ``bin/lib/rule_files.py``); no lock file is created. Not reentrant;
    one acquisition must cover the whole read-modify-write.

``Workspace.publish(path, expected_snapshot, data)``
    Atomic compare-and-swap publication. The boundary and target state
    are revalidated before staging and again after the staged bytes are
    written, immediately before ``os.replace``/``os.link``; a changed
    target is refused with the path and retry advice, leaving the
    edited file untouched and staged temporaries cleaned up. Existing
    mode is preserved; a previously absent path is created without
    clobber (staged file + link). The caller must hold ``locked()`` and
    create validated parents first.

Reads are pure: no working-tree, index or metadata writes.
"""

import contextlib
import fcntl
import os
import stat
import subprocess
import tempfile
from pathlib import Path, PurePath

# Ambient Git environment that would redirect git away from the selected
# worktree. GIT_DIR/GIT_WORK_TREE are the named hazards; the rest share
# that class (index/common-dir/object redirection). Stripped per call.
_AMBIENT_GIT_ENV = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
)

# Index mode of a submodule gitlink entry (see ``git ls-files -s``).
GITLINK_MODE = "160000"

# Prefix for staged publication files (same-directory atomic replace).
_STAGE_PREFIX = ".git-task-tracker-"


class TrackerError(ValueError):
    """Boundary, validation or publication refusal inside a workspace.

    The message carries the offending path and, for changed-state
    refusals, retry advice. Callers should match on type, not text.
    """


class Snapshot:
    """Explicit optional file state captured by :meth:`Workspace.snapshot`.

    ``exists`` distinguishes "file was absent at approval" from "file was
    present"; ``data`` and ``mode`` are only meaningful when ``exists``.
    """

    __slots__ = ("exists", "data", "mode")

    def __init__(self, exists, data=None, mode=None):
        self.exists = exists
        self.data = data
        self.mode = mode

    def __repr__(self):
        if not self.exists:
            return "Snapshot(exists=False)"
        mode = f"{self.mode:#o}" if self.mode is not None else "none"
        # Deliberately reports the size, never the content.
        return (f"Snapshot(exists=True, "
                f"bytes={len(self.data or b'')}, mode={mode})")


class Workspace:
    """Validated access to one Git working tree.

    ``root`` is canonicalized to the real working-tree root; every
    operation resolves inside it and refuses boundary violations.
    """

    def __init__(self, root):
        if (root is None or isinstance(root, bool)
                or not isinstance(root, (str, PurePath))):
            raise TrackerError("workspace root must be a path string")
        candidate = Path(root)
        if not candidate.is_dir():
            raise TrackerError(f"{root}: not an existing directory")
        real = Path(os.path.realpath(candidate))
        bare = self._run_git(["rev-parse", "--is-bare-repository"],
                             real, check=False)
        if bare.returncode != 0:
            raise TrackerError(f"{root}: not a Git repository")
        if bare.stdout.strip() == b"true":
            raise TrackerError(
                f"{root}: bare repository; select the working-tree root")
        top = self._run_git(["rev-parse", "--show-toplevel"], real, check=True)
        printed = top.stdout.decode("utf-8", "replace").rstrip("\n")
        toplevel = Path(os.path.realpath(printed))
        if toplevel != real:
            raise TrackerError(
                f"{root}: not the working-tree root (Git resolves this to "
                f"{toplevel}); pass the worktree root itself")
        self.root = real

    # -- git -----------------------------------------------------------

    def _git_env(self):
        env = dict(os.environ)
        for name in _AMBIENT_GIT_ENV:
            env.pop(name, None)
        env["GIT_OPTIONAL_LOCKS"] = "0"
        return env

    def _run_git(self, args, cwd, check):
        try:
            # -c core.fsmonitor=false: a repository-configured fsmonitor
            # hook must never run during tracker reads.
            result = subprocess.run(
                ("git", "-c", "core.fsmonitor=false") + tuple(args),
                cwd=cwd, env=self._git_env(),
                capture_output=True)
        except FileNotFoundError as exc:
            raise TrackerError("git executable not found on PATH") from exc
        except OSError as exc:
            raise TrackerError(f"git failed to start: {exc}") from exc
        if check and result.returncode != 0:
            detail = result.stderr.decode("utf-8", "replace").strip()
            raise TrackerError(
                f"git {' '.join(args)} failed "
                f"(exit {result.returncode}): {detail}")
        return result

    def git(self, *args, check=True):
        """Run git in the selected worktree root; bytes in, bytes out.

        Returns ``subprocess.CompletedProcess`` with byte ``stdout`` and
        ``stderr``. With ``check=True`` a non-zero exit raises
        :class:`TrackerError` carrying git's stderr. The environment is
        hermetic: ambient repo-pointer variables are stripped,
        ``GIT_OPTIONAL_LOCKS=0`` prevents optional index locks and
        refresh writes on reads, and ``-c core.fsmonitor=false`` stops
        a repository-configured fsmonitor hook from running.
        """
        if not all(isinstance(a, str) for a in args):
            raise TrackerError("git arguments must be strings")
        return self._run_git(list(args), self.root, check)

    # -- boundary ------------------------------------------------------

    def path(self, value, *, kind="file", trackable=True):
        """Absolute in-scope path for a file (``kind='file'``) or dir.

        The target may be missing. Refuses: ``..`` escapes in both
        relative and absolute forms and absolute paths outside the
        root; ``.git`` components case-insensitively (``.GIT`` and
        friends, for case-insensitive filesystems such as macOS);
        symlinks in any component below the worktree (including
        dangling and the target itself); wrong kinds against an
        existing target; nested repository/worktree boundaries marked
        by an on-disk ``.git`` entry of any shape or a bare-repository
        layout; indexed submodule gitlinks at the target or its
        ancestors only; and, when ``trackable``, destinations ignored
        by Git (tracker destinations must be trackable; directory
        targets are checked with a trailing slash). ``trackable=False``
        skips only the ignore-rule check; all boundary checks still
        apply.
        """
        if kind not in ("file", "dir"):
            raise TrackerError(f"kind must be 'file' or 'dir', got {kind!r}")
        if (value is None or isinstance(value, bool)
                or not isinstance(value, (str, PurePath))):
            raise TrackerError("path value must be a string or path")
        text = str(value)
        if "\0" in text or not text.strip():
            raise TrackerError(f"{value!r}: empty or invalid path")
        candidate = Path(text)
        if candidate.is_absolute():
            try:
                rel = candidate.relative_to(self.root)
            except ValueError:
                raise TrackerError(
                    f"{text}: absolute path outside workspace {self.root}"
                ) from None
        else:
            rel = candidate
        # relative_to() keeps '..' components instead of refusing them,
        # so an absolute '<root>/../escape' would otherwise slip through
        # and resolve outside the workspace. Refuse '..' in both
        # branches.
        if ".." in rel.parts:
            raise TrackerError(f"{text}: '..' path escape is not allowed")
        if not rel.parts:
            # The workspace root itself is only valid as a directory target.
            if kind != "dir":
                raise TrackerError(f"{text}: workspace root is not a file")
            return self.root
        parts = rel.parts
        target = self.root.joinpath(*parts)
        for part in parts:
            if part.casefold() == ".git":
                raise TrackerError(
                    f"{text}: '.git' metadata is not in scope")
        # Symlink scan: every component below the (canonical) root,
        # including the target itself; dangling symlinks count.
        for i in range(1, len(parts) + 1):
            prefix = self.root.joinpath(*parts[:i])
            if os.path.islink(prefix):
                raise TrackerError(
                    f"{prefix}: symlink is not allowed in workspace paths")
        try:
            st = os.lstat(target)
        except FileNotFoundError:
            st = None
        except OSError as exc:
            raise TrackerError(f"{target}: cannot stat: {exc}") from exc
        # Nested repository/worktree boundary: any ancestor below the
        # root (or the directory target itself) carrying a repository
        # marker marks a separate repository or linked worktree.
        marker_indices = range(1, len(parts))
        if st is not None and stat.S_ISDIR(st.st_mode):
            marker_indices = range(1, len(parts) + 1)
        for i in marker_indices:
            prefix = self.root.joinpath(*parts[:i])
            if self._repo_boundary_marker(prefix):
                raise TrackerError(
                    f"{prefix}: nested Git repository/worktree boundary; "
                    f"out of scope")
        # Kind check against the existing target.
        if st is not None:
            if kind == "file" and not stat.S_ISREG(st.st_mode):
                raise TrackerError(f"{target}: not a regular file")
            if kind == "dir" and not stat.S_ISDIR(st.st_mode):
                raise TrackerError(f"{target}: not a directory")
        # Indexed submodule boundaries, where detectable: a gitlink at
        # the target or at any ancestor prefix (literal pathspecs so
        # values starting with '!' or ':' cannot be parsed as pathspec
        # magic). Pathspecs are prefix-matched, so ls-files can also
        # report gitlinks below the candidate; only gitlinks at the
        # candidate itself or an ancestor are boundaries — a submodule
        # sibling elsewhere under an ordinary parent must not block its
        # safe siblings.
        boundary_paths = {rel.as_posix()}
        boundary_paths.update(
            Path(*parts[:i]).as_posix() for i in range(1, len(parts)))
        pathspecs = [":(literal)" + p for p in sorted(boundary_paths)]
        listed = self.git("ls-files", "-s", "-z", "--", *pathspecs)
        for entry in listed.stdout.split(b"\0"):
            if not entry:
                continue
            meta, _, where = entry.partition(b"\t")
            fields = meta.split(b" ")
            if fields and fields[0].decode("ascii", "replace") == GITLINK_MODE:
                where_posix = where.decode("utf-8", "replace")
                if where_posix in boundary_paths:
                    raise TrackerError(
                        f"{text}: submodule/gitlink boundary at "
                        f"{where_posix}; out of scope")
        # Tracked-destination rule. check-ignore is index-aware: tracked
        # files are never reported as ignored, untracked matches are.
        # Directory targets are modelled with a trailing slash so a
        # directory-only ignore pattern ('blocked/') also matches a
        # not-yet-existing directory target.
        if trackable:
            ignore_target = rel.as_posix()
            if kind == "dir":
                ignore_target += "/"
            ignored = self.git("check-ignore", "-q", "--",
                               ignore_target, check=False)
            if ignored.returncode == 0:
                raise TrackerError(
                    f"{text}: ignored by Git; tracker destinations must be "
                    f"trackable")
            if ignored.returncode not in (0, 1):
                raise TrackerError(
                    f"git check-ignore failed for {text}: "
                    f"{ignored.stderr.decode('utf-8', 'replace').strip()}")
        return target

    @staticmethod
    def _repo_boundary_marker(prefix):
        """True if ``prefix`` carries a nested-repository boundary marker.

        A ``.git`` entry of any shape — directory, file or symlink —
        with ``lexists`` so even a dangling ``.git`` symlink marks the
        boundary; or a bare-repository layout (``HEAD`` plus
        ``objects/`` and ``refs/``).
        """
        if os.path.lexists(prefix / ".git"):
            return True
        return (os.path.lexists(prefix / "HEAD")
                and os.path.isdir(prefix / "objects")
                and os.path.isdir(prefix / "refs"))

    # -- state ---------------------------------------------------------

    def snapshot(self, path):
        """Capture the current file state after revalidating the boundary.

        Returns a :class:`Snapshot` that is explicit about absence and
        carries the exact bytes and permission bits. Pure read.
        """
        target = self.path(path)
        return self._read_snapshot(target)

    def _read_snapshot(self, target):
        try:
            # O_NOFOLLOW: a final-component symlink is refused instead of
            # escaping the workspace. O_NONBLOCK: a FIFO cannot hang the
            # open; the regular-file check below refuses it.
            fd = os.open(target,
                         os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW
                         | os.O_NONBLOCK)
        except FileNotFoundError:
            return Snapshot(exists=False)
        except OSError as exc:
            raise TrackerError(
                f"{target}: cannot open for snapshot: {exc}") from exc
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise TrackerError(f"{target}: not a regular file")
            stream = os.fdopen(fd, "rb")
            fd = -1
        except BaseException:
            if fd >= 0:
                os.close(fd)
            raise
        try:
            with stream:
                data = stream.read()
        except OSError as exc:
            raise TrackerError(
                f"{target}: cannot read for snapshot: {exc}") from exc
        return Snapshot(exists=True, data=data,
                        mode=stat.S_IMODE(st.st_mode))

    # -- cooperating writes --------------------------------------------

    @contextlib.contextmanager
    def locked(self):
        """Exclusive cooperating-write lock; no lock file (AC-07).

        flock on a directory fd of the worktree root — the same pattern
        as ``bin/lib/rule_files.py``. The lock lives as long as the
        context manager. It is per open-file-description and NOT
        reentrant: a second acquisition in the same process (or by
        another holder) blocks, so one acquisition must cover the whole
        read-modify-write.
        """
        fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def publish(self, path, expected_snapshot, data):
        """Atomically publish ``data`` at ``path`` under compare-and-swap.

        Caller preconditions: the cooperating lock (:meth:`locked`) is
        held, and validated parent directories already exist. The
        boundary and the current state are rechecked before staging and
        again after the staged bytes are written, immediately before
        ``os.replace``/``os.link`` — the staging window is where
        unrelated edits land, so a pre-staging check alone would leave
        it open. Any difference from ``expected_snapshot`` (presence,
        bytes or mode) raises :class:`TrackerError` with the path and
        retry advice: a changed or newly appeared file is never
        overwritten, the edited file is left untouched, and staged
        temporaries are cleaned up. Existing files keep their mode; a
        previously absent path is created atomically without clobber
        (staged file, then link), so readers never observe a partial
        file.
        """
        if not isinstance(expected_snapshot, Snapshot):
            raise TrackerError(
                "expected_snapshot must be a Snapshot from snapshot()")
        if not isinstance(data, bytes):
            raise TrackerError("data must be bytes")
        target = self.path(path)
        parent = target.parent
        if not parent.is_dir():
            raise TrackerError(
                f"{target}: parent directory is missing; create validated "
                f"parents under the lock before publishing")
        current = self._read_snapshot(target)
        if self._state_differs(current, expected_snapshot):
            raise self._changed(target, expected_snapshot, current)
        fd, staged = tempfile.mkstemp(prefix=_STAGE_PREFIX, dir=parent)
        staged_path = staged
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                if expected_snapshot.exists and expected_snapshot.mode is not None:
                    os.fchmod(stream.fileno(), expected_snapshot.mode)
            # Revalidate the boundary and the target state after the
            # staged bytes exist, immediately before the atomic
            # publication step. A refusal here leaves the target (and
            # any concurrent edit) untouched; the finally block removes
            # the staged temporary.
            target = self.path(path)
            parent = target.parent
            if not parent.is_dir():
                raise TrackerError(
                    f"{target}: parent directory is missing; create "
                    f"validated parents under the lock before publishing")
            current = self._read_snapshot(target)
            if self._state_differs(current, expected_snapshot):
                raise self._changed(target, expected_snapshot, current)
            if expected_snapshot.exists:
                os.replace(staged, target)
                staged = None
            else:
                # Atomic create without clobber: fails if the path
                # appeared between revalidation and link.
                os.link(staged, target)
                staged = None
                with contextlib.suppress(OSError):
                    # Target is complete; a leaked staged link is harmless.
                    Path(staged_path).unlink(missing_ok=True)
        except FileExistsError as exc:
            raise TrackerError(
                f"{target}: appeared since approval; refusing to clobber. "
                f"Re-read the file and retry with a fresh preview") from exc
        except OSError as exc:
            raise TrackerError(f"{target}: publish failed: {exc}") from exc
        finally:
            if staged is not None:
                with contextlib.suppress(OSError):
                    Path(staged).unlink(missing_ok=True)

    @staticmethod
    def _state_differs(current, expected):
        return (current.exists != expected.exists
                or (expected.exists
                    and (current.data != expected.data
                         or current.mode != expected.mode)))

    @staticmethod
    def _changed(target, expected, current):
        def describe(s):
            if not s.exists:
                return "absent"
            mode = f"{s.mode:#o}" if s.mode is not None else "none"
            return f"present ({len(s.data or b'')} bytes, mode {mode})"

        return TrackerError(
            f"{target}: changed since approval (expected {describe(expected)}, "
            f"found {describe(current)}); re-read the file and retry the "
            f"approved operation with a fresh preview")
