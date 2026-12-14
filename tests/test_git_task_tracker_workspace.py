#!/usr/bin/env python3
"""Workspace boundary fixtures for the optional git-task-tracker skill.

Covers the foundation slice for AC-05 (worktree boundary), AC-07
(cooperating, non-clobbering writes) and AC-14 (separate repositories
out of scope). All fixtures use real, disposable Git repositories under
a temporary directory with a hermetic HOME; the product repository is
read-only here. No init/CLI behaviour is exercised — that is a later
slice.

Contract under test (optional/git-task-tracker/scripts/workspace.py):
  * Workspace(root) accepts only the canonical real working-tree root
    and refuses missing paths, files, bare repos, subdirectories and
    the .git directory;
  * git() runs hermetically in the selected root (ambient GIT_DIR/
    GIT_WORK_TREE stripped, GIT_OPTIONAL_LOCKS=0, core.fsmonitor
    disabled, byte output) and pure reads leave index metadata
    untouched;
  * path() refuses '..' escapes in both relative and absolute forms,
    .git components case-insensitively, symlinks below the worktree,
    wrong kinds, nested repository/worktree/submodule boundaries
    (on-disk .git of any shape or a bare-repository layout; indexed
    gitlinks at the candidate or its ancestors only), ignored
    destinations (directory targets checked with a trailing slash)
    unless trackable=False;
  * snapshot() is explicit about absence and carries bytes + mode; the
    raw read refuses a final-component symlink (O_NOFOLLOW) and cannot
    hang on a FIFO (O_NONBLOCK);
  * locked() serializes cooperating writers without a lock file;
  * publish() is an atomic compare-and-swap: it preserves modes,
    creates absent paths without clobber, refuses changed targets
    with path + retry advice — including edits landing during the
    staging window, which is revalidated immediately before
    os.replace/os.link — and never overwrites unrelated edits.
"""

import importlib.util
import os
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]

# Load the module under test directly from the optional package, the
# same way the installer fixtures load bin/lib/optional_skill.py.
# Bytecode caching is suppressed for the load so the source tree stays
# clean (DECISIONS.md item 2: the installed package lives inside the
# worktree).
_spec = importlib.util.spec_from_file_location(
    "git_task_tracker_workspace_fixture",
    ROOT / "optional" / "git-task-tracker" / "scripts" / "workspace.py")
workspace_mod = importlib.util.module_from_spec(_spec)
_prev_dont_write_bytecode = sys.dont_write_bytecode
sys.dont_write_bytecode = True
try:
    _spec.loader.exec_module(workspace_mod)
finally:
    sys.dont_write_bytecode = _prev_dont_write_bytecode

TrackerError = workspace_mod.TrackerError
Snapshot = workspace_mod.Snapshot
Workspace = workspace_mod.Workspace


def _hermetic_env():
    """Environment for fixture git construction, free of repo pointers."""
    env = dict(os.environ)
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(name, None)
    return env


def git_setup(cwd, *args, check=True):
    """Raw git for fixture construction (independent of code under test).

    Carries ``-c core.fsmonitor=false`` so a repository-configured
    fsmonitor hook (set by the fsmonitor test) never runs during
    fixture construction either.
    """
    result = subprocess.run(("git", "-c", "core.fsmonitor=false") + args,
                            cwd=cwd, env=_hermetic_env(),
                            capture_output=True)
    if check and result.returncode != 0:
        raise AssertionError(
            f"git {args} in {cwd} failed: "
            f"{result.stderr.decode('utf-8', 'replace').strip()}")
    return result


class WorkspaceFixtureMixin:
    """Disposable temp workspace with a hermetic HOME for git config."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="tracker-ws-test-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        home = self.base / "home"
        home.mkdir()
        patch = mock.patch.dict(os.environ, {
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(home / ".config"),
        })
        patch.start()
        self.addCleanup(patch.stop)

    def make_repo(self, name):
        root = self.base / name
        root.mkdir()
        git_setup(root, "init", "-q")
        return root


class WorkspaceRootTests(WorkspaceFixtureMixin, unittest.TestCase):
    """AC-05: the workspace argument must be the real working-tree root."""

    def test_valid_root(self):
        root = self.make_repo("roots")
        ws = Workspace(root)
        self.assertEqual(ws.root, Path(os.path.realpath(root)))

    def test_root_through_symlink_canonicalizes(self):
        root = self.make_repo("symroot")
        link = self.base / "symroot-link"
        os.symlink(root, link)
        ws = Workspace(link)
        self.assertEqual(ws.root, Path(os.path.realpath(root)))

    def test_missing_file_and_nonrepo_roots(self):
        plain = self.base / "plain"
        plain.mkdir()
        afile = self.base / "afile"
        afile.write_bytes(b"x")
        for bad in (self.base / "missing", plain, afile):
            with self.subTest(bad=str(bad)):
                with self.assertRaises(TrackerError):
                    Workspace(bad)

    def test_bad_root_types(self):
        for bad in (None, 5, True):
            with self.subTest(bad=bad):
                with self.assertRaises(TrackerError):
                    Workspace(bad)

    def test_bare_repo_refused(self):
        bare = self.base / "bare"
        bare.mkdir()
        git_setup(bare, "init", "-q", "--bare")
        with self.assertRaises(TrackerError) as ctx:
            Workspace(bare)
        self.assertIn("bare", str(ctx.exception))

    def test_nonroot_directory_refused(self):
        root = self.make_repo("nonroot")
        sub = root / "sub"
        sub.mkdir()
        with self.assertRaises(TrackerError) as ctx:
            Workspace(sub)
        self.assertIn("working-tree root", str(ctx.exception))
        with self.assertRaises(TrackerError):
            Workspace(root / ".git")

    def test_linked_worktree_is_an_independent_root(self):
        main = self.make_repo("main")
        linked = self.base / "linked"
        git_setup(main, "worktree", "add", "-q", str(linked))
        ws_main = Workspace(main)
        ws_linked = Workspace(linked)
        self.assertEqual(ws_linked.root, Path(os.path.realpath(linked)))
        # A publication in the linked worktree changes only that worktree.
        (linked / "notes").mkdir()
        ws_linked.publish("notes/x.md", ws_linked.snapshot("notes/x.md"),
                          b"hello")
        self.assertEqual((linked / "notes" / "x.md").read_bytes(), b"hello")
        self.assertFalse((main / "notes").exists())
        self.assertEqual(ws_main.git("status", "--porcelain").stdout, b"")


class PathBoundaryTests(WorkspaceFixtureMixin, unittest.TestCase):
    """AC-05/AC-14: in-scope resolution and boundary refusals."""

    def setUp(self):
        super().setUp()
        self.root = self.make_repo("paths")
        self.ws = Workspace(self.root)

    def test_in_scope_paths_may_be_missing(self):
        expected = self.root / "product" / "work" / "tracker.json"
        self.assertEqual(self.ws.path("product/work/tracker.json"), expected)
        self.assertEqual(self.ws.path(str(expected)), expected)
        self.assertEqual(self.ws.path(expected), expected)
        self.assertEqual(self.ws.path("product/work", kind="dir"),
                         self.root / "product" / "work")

    def test_root_as_target(self):
        self.assertEqual(self.ws.path(".", kind="dir"), self.ws.root)
        with self.assertRaises(TrackerError):
            self.ws.path(".")
        with self.assertRaises(TrackerError):
            self.ws.path("")
        with self.assertRaises(TrackerError):
            self.ws.path("a\0b")

    def test_escapes_and_outside_absolute_paths(self):
        for value in ("../outside.md", "a/../../outside.md",
                      str(self.base / "elsewhere" / "x.md")):
            with self.subTest(value=value):
                with self.assertRaises(TrackerError):
                    self.ws.path(value)

    def test_dot_git_components_case_insensitive(self):
        # '.git' metadata is refused case-insensitively: macOS and
        # other case-insensitive filesystems can carry '.GIT'.
        for value in (".git", ".GIT", ".Git/config", "product/.gIt/x",
                      str(self.root / "PRODUCT" / ".GIT" / "x")):
            with self.subTest(value=value):
                with self.assertRaises(TrackerError):
                    self.ws.path(value)

    def test_absolute_paths_with_dotdot_are_rejected(self):
        # relative_to() keeps '..' components instead of refusing
        # them, so the absolute branch must reject them too; otherwise
        # '<root>/../escape' resolves outside the workspace (and
        # '<root>/sub/../x.md' is accepted with a sloppy in-root
        # resolution). The refusal must be the explicit boundary
        # check, not an incidental git error.
        for value in (str(self.root / ".." / "outside.md"),
                      str(self.root / "sub" / ".." / "x.md")):
            with self.subTest(value=value):
                with self.assertRaises(TrackerError) as ctx:
                    self.ws.path(value)
                self.assertIn("path escape is not allowed",
                              str(ctx.exception))
        # A lexically messy absolute path that relative_to() cannot
        # match at all is refused as outside the workspace.
        with self.assertRaises(TrackerError):
            self.ws.path(str(self.base / ".." / self.root.name / "x.md"))
        with self.assertRaises(TrackerError):
            self.ws.publish(str(self.root / ".." / "outside.md"),
                            Snapshot(False), b"data")
        self.assertFalse((self.base / "outside.md").exists())

    def test_symlinks_below_worktree_refused(self):
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "target.md").write_bytes(b"x")
        os.symlink(outside / "target.md", self.root / "file-link")
        os.symlink(outside, self.root / "dir-link")
        os.symlink(self.base / "nowhere", self.root / "dangling")
        for value in ("file-link", "dir-link/x.md", "dangling"):
            with self.subTest(value=value):
                with self.assertRaises(TrackerError):
                    self.ws.path(value)
        # trackable=False waives only the ignore rule, never the
        # symlink boundary.
        with self.assertRaises(TrackerError):
            self.ws.path("file-link", trackable=False)

    def test_wrong_kind_refused(self):
        (self.root / "dir").mkdir()
        (self.root / "file.md").write_bytes(b"x")
        with self.assertRaises(TrackerError):
            self.ws.path("dir")                    # dir as file
        with self.assertRaises(TrackerError):
            self.ws.path("file.md", kind="dir")    # file as dir
        self.assertEqual(self.ws.path("file.md"), self.root / "file.md")
        self.assertEqual(self.ws.path("dir", kind="dir"),
                         self.root / "dir")
        with self.assertRaises(TrackerError):
            self.ws.path("file.md", kind="symlink")
        with self.assertRaises(TrackerError):
            self.ws.path(5)
        with self.assertRaises(TrackerError):
            self.ws.path(None)

    def test_nested_separate_repository_is_out_of_scope(self):
        # AC-14: a separate Git repository nested inside the workspace is
        # out of scope; nothing is written in either repository.
        inner = self.root / "libs" / "nested"
        inner.mkdir(parents=True)
        git_setup(inner, "init", "-q")
        (inner / "existing.md").write_bytes(b"keep")
        before = sorted(p.relative_to(self.root).as_posix()
                        for p in self.root.rglob("*"))
        with self.assertRaises(TrackerError):
            self.ws.path("libs/nested/existing.md")
        with self.assertRaises(TrackerError):
            self.ws.path("libs/nested", kind="dir")
        with self.assertRaises(TrackerError):
            self.ws.publish("libs/nested/new.md", Snapshot(False), b"data")
        after = sorted(p.relative_to(self.root).as_posix()
                       for p in self.root.rglob("*"))
        self.assertEqual(before, after)
        # The nested repository is its own valid workspace, unaffected.
        ws_inner = Workspace(inner)
        self.assertEqual(ws_inner.root, Path(os.path.realpath(inner)))
        inner_status = ws_inner.git("status", "--porcelain").stdout.decode()
        self.assertIn("existing.md", inner_status)
        self.assertNotIn("new.md", inner_status)

    def test_nested_linked_worktree_is_a_boundary(self):
        git_setup(self.root, "worktree", "add", "-q", "inner")
        with self.assertRaises(TrackerError):
            self.ws.path("inner/notes.md")
        with self.assertRaises(TrackerError):
            self.ws.path("inner", kind="dir")

    def test_dangling_git_symlink_marks_boundary(self):
        # lexists, not exists: a dangling '.git' symlink still marks a
        # nested boundary (and must not be followed as an escape).
        sub = self.root / "sub"
        sub.mkdir()
        os.symlink(self.base / "nowhere", sub / ".git")
        with self.assertRaises(TrackerError):
            self.ws.path("sub/x.md")
        with self.assertRaises(TrackerError):
            self.ws.path("sub", kind="dir")
        # The marker is checked for ancestors below the root only; an
        # unrelated path is unaffected.
        self.assertEqual(self.ws.path("other.md"), self.root / "other.md")

    def test_nested_bare_repository_is_out_of_scope(self):
        # A nested bare repository (HEAD + objects/ + refs/, no .git)
        # is a separate repository and out of scope.
        bare = self.root / "libs" / "bare.git"
        git_setup(self.root, "init", "-q", "--bare", str(bare))
        for value, kind in (("libs/bare.git", "dir"),
                            ("libs/bare.git/HEAD", "file"),
                            ("libs/bare.git/refs/heads/main", "file"),
                            ("libs/bare.git/objects", "dir")):
            with self.subTest(value=value):
                with self.assertRaises(TrackerError):
                    self.ws.path(value, kind=kind)
        with self.assertRaises(TrackerError):
            self.ws.publish("libs/bare.git/config", Snapshot(False), b"x")
        # Safe siblings under an ordinary parent are unaffected.
        self.assertEqual(self.ws.path("libs/safe.md"),
                         self.root / "libs" / "safe.md")

    def test_indexed_gitlink_is_a_boundary(self):
        git_setup(self.root, "update-index", "--add", "--cacheinfo",
                  "160000," + "1" * 40 + ",vendor")
        with self.assertRaises(TrackerError):
            self.ws.path("vendor")
        with self.assertRaises(TrackerError):
            self.ws.path("vendor/deep/x.md")
        # Unrelated paths are unaffected by the gitlink elsewhere.
        self.assertEqual(self.ws.path("other.md"), self.root / "other.md")
        # A checked-out submodule is refused as a nested repository too.
        vendor = self.root / "vendor"
        vendor.mkdir()
        (vendor / ".git").write_text("gitdir: ../.git/modules/vendor\n")
        with self.assertRaises(TrackerError):
            self.ws.path("vendor/sub/x.md")

    def test_sibling_gitlink_does_not_block_safe_siblings(self):
        # ls-files pathspecs are prefix-matched, so a gitlink below an
        # ordinary parent can appear in results for a sibling query.
        # Only gitlinks at the candidate itself or an ancestor are
        # boundaries; a submodule elsewhere must not block safe
        # siblings.
        git_setup(self.root, "update-index", "--add", "--cacheinfo",
                  "160000," + "1" * 40 + ",vendor/sub")
        with self.assertRaises(TrackerError):
            self.ws.path("vendor/sub")
        with self.assertRaises(TrackerError):
            self.ws.path("vendor/sub/x.md")
        with self.assertRaises(TrackerError):
            self.ws.publish("vendor/sub/x.md", Snapshot(False), b"data")
        # Safe siblings and the ordinary parent directory are allowed.
        self.assertEqual(self.ws.path("vendor/safe.md"),
                         self.root / "vendor" / "safe.md")
        self.assertEqual(self.ws.path("vendor", kind="dir"),
                         self.root / "vendor")

    def test_ignored_destinations_must_be_trackable(self):
        (self.root / ".gitignore").write_text("scratch/\n*.log\n")
        (self.root / "scratch").mkdir()
        with self.assertRaises(TrackerError):
            self.ws.path("scratch/x.md")          # missing file, ignored dir
        with self.assertRaises(TrackerError):
            self.ws.path("scratch", kind="dir")   # existing ignored dir
        with self.assertRaises(TrackerError):
            self.ws.path("missing.log")           # nonexistent, matches
        # trackable=False waives only the ignore rule.
        self.assertEqual(self.ws.path("scratch/x.md", trackable=False),
                         self.root / "scratch" / "x.md")
        self.assertEqual(self.ws.path("missing.log", trackable=False),
                         self.root / "missing.log")
        # A tracked file matching a pattern stays trackable: check-ignore
        # is index-aware.
        (self.root / "tracked.log").write_bytes(b"x")
        git_setup(self.root, "add", "-f", "tracked.log")
        self.assertEqual(self.ws.path("tracked.log"),
                         self.root / "tracked.log")

    def test_directory_ignore_check_uses_trailing_slash(self):
        # kind='dir' is modelled for git with a trailing slash, so a
        # directory-only ignore pattern ('blocked/') also matches a
        # not-yet-existing directory target.
        (self.root / ".gitignore").write_text("blocked/\n")
        with self.assertRaises(TrackerError):
            self.ws.path("blocked", kind="dir")     # absent, ignored dir
        (self.root / "blocked").mkdir()
        with self.assertRaises(TrackerError):
            self.ws.path("blocked", kind="dir")     # existing, ignored
        with self.assertRaises(TrackerError):
            self.ws.path("blocked/x.md")            # file under it
        # trackable=False waives the ignore rule only.
        self.assertEqual(
            self.ws.path("blocked", kind="dir", trackable=False),
            self.root / "blocked")
        # Index-awareness retained: a tracked file under an ignored
        # directory stays trackable.
        (self.root / "blocked" / "kept.md").write_bytes(b"x")
        git_setup(self.root, "add", "-f", "blocked/kept.md")
        self.assertEqual(self.ws.path("blocked/kept.md"),
                         self.root / "blocked" / "kept.md")

    def test_publish_refuses_ignored_destination(self):
        (self.root / ".gitignore").write_text("ignored/\n")
        with self.assertRaises(TrackerError):
            self.ws.publish("ignored/x.md", Snapshot(False), b"data")

    def test_publish_refuses_escape_and_symlink_targets(self):
        with self.assertRaises(TrackerError):
            self.ws.publish("../x.md", Snapshot(False), b"data")
        os.symlink(self.base, self.root / "linkdir")
        with self.assertRaises(TrackerError):
            self.ws.publish("linkdir/x.md", Snapshot(False), b"data")

    def test_publish_rejects_bad_argument_types(self):
        with self.assertRaises(TrackerError):
            self.ws.publish("x.md", None, b"data")
        with self.assertRaises(TrackerError):
            self.ws.publish("x.md", Snapshot(False), "text")


class SnapshotTests(WorkspaceFixtureMixin, unittest.TestCase):
    """Explicit optional state capture with boundary rechecks."""

    def setUp(self):
        super().setUp()
        self.root = self.make_repo("snapshots")
        self.ws = Workspace(self.root)

    def test_absent_state_is_explicit(self):
        snap = self.ws.snapshot("gone.md")
        self.assertFalse(snap.exists)
        self.assertIsNone(snap.data)
        self.assertIsNone(snap.mode)

    def test_bytes_and_mode_captured(self):
        target = self.root / "rec.md"
        target.write_bytes(b"content")
        os.chmod(target, 0o640)
        snap = self.ws.snapshot("rec.md")
        self.assertTrue(snap.exists)
        self.assertEqual(snap.data, b"content")
        self.assertEqual(snap.mode, 0o640)
        # The repr reports size and mode, never content.
        self.assertIn("bytes=7", repr(snap))
        self.assertNotIn("content", repr(snap))

    def test_directory_target_refused(self):
        (self.root / "dir").mkdir()
        with self.assertRaises(TrackerError):
            self.ws.snapshot("dir")

    def test_boundary_rechecked_at_snapshot_time(self):
        target = self.root / "rec.md"
        target.write_bytes(b"v1")
        self.assertTrue(self.ws.snapshot("rec.md").exists)
        target.unlink()
        os.symlink(self.base, self.root / "rec.md")
        with self.assertRaises(TrackerError):
            self.ws.snapshot("rec.md")

    def test_read_refuses_symlink_and_fifo_without_escape_or_hang(self):
        # The raw read is hardened against the final component:
        # O_NOFOLLOW refuses a symlink instead of escaping through it,
        # and O_NONBLOCK means opening a FIFO cannot hang before the
        # regular-file check refuses it. The boundary step is stubbed
        # so the hardened read path itself is exercised (path() would
        # normally refuse these first).
        outside = self.base / "outside.md"
        outside.write_bytes(b"secret")
        os.symlink(outside, self.root / "link.md")
        with mock.patch.object(self.ws, "path",
                               return_value=self.root / "link.md"):
            with self.assertRaises(TrackerError):
                self.ws.snapshot("link.md")
        self.assertEqual(outside.read_bytes(), b"secret")
        os.mkfifo(self.root / "pipe")
        # Run in a daemon thread with a deadline: without O_NONBLOCK
        # the open blocks forever instead of failing, so a regression
        # shows up as a clean timeout rather than a hung suite (the
        # daemon flag lets the process exit even with the blocked
        # thread left behind).
        outcome = {}

        def read_pipe():
            try:
                with mock.patch.object(self.ws, "path",
                                       return_value=self.root / "pipe"):
                    self.ws.snapshot("pipe")
                outcome["value"] = "accepted"
            except TrackerError as exc:
                outcome["value"] = str(exc)
            except BaseException as exc:  # surfaced through assertions
                outcome["value"] = repr(exc)

        thread = threading.Thread(target=read_pipe, daemon=True)
        thread.start()
        thread.join(timeout=10)
        self.assertFalse(thread.is_alive(),
                         "FIFO read hung (missing O_NONBLOCK)")
        self.assertIn("not a regular file", outcome.get("value", ""))


class PublishTests(WorkspaceFixtureMixin, unittest.TestCase):
    """AC-07: atomic compare-and-swap publication, modes, no clobber."""

    def setUp(self):
        super().setUp()
        self.root = self.make_repo("publish")
        self.ws = Workspace(self.root)
        self.parent = self.root / "product" / "work"
        self.parent.mkdir(parents=True)
        self.rel = "product/work/rec.md"

    def leftbehind(self):
        return sorted(p.name for p in self.parent.iterdir())

    def test_create_requires_existing_parent(self):
        # A deeper target whose parent was never created must be
        # refused clearly instead of failing inside the staged write.
        rel = "product/work/deeper/rec.md"
        snap = self.ws.snapshot(rel)
        with self.assertRaises(TrackerError) as ctx:
            self.ws.publish(rel, snap, b"data")
        self.assertIn("parent", str(ctx.exception))
        self.assertEqual(self.leftbehind(), [])

    def test_create_then_update_preserves_mode_and_completeness(self):
        absent = self.ws.snapshot(self.rel)
        self.assertFalse(absent.exists)
        self.ws.publish(self.rel, absent, b"v1")
        target = self.parent / "rec.md"
        self.assertEqual(target.read_bytes(), b"v1")
        self.assertEqual(self.leftbehind(), ["rec.md"])
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
        # Update: new bytes, preserved mode, no staged leftovers.
        os.chmod(target, 0o640)
        snap = self.ws.snapshot(self.rel)
        self.ws.publish(self.rel, snap, b"v2-longer-content")
        self.assertEqual(target.read_bytes(), b"v2-longer-content")
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o640)
        self.assertEqual(self.leftbehind(), ["rec.md"])

    def test_edit_after_snapshot_refused_and_preserved(self):
        snap = self.ws.snapshot(self.rel)   # absent
        (self.parent / "rec.md").write_bytes(b"unrelated edit")
        with self.assertRaises(TrackerError) as ctx:
            self.ws.publish(self.rel, snap, b"approved data")
        message = str(ctx.exception)
        self.assertIn(self.rel, message.replace(str(self.root), ""))
        self.assertIn("retry", message)
        self.assertEqual((self.parent / "rec.md").read_bytes(),
                         b"unrelated edit")
        self.assertEqual(self.leftbehind(), ["rec.md"])

    def test_appeared_after_absent_snapshot_no_clobber(self):
        other = self.root / "other.md"
        snap = self.ws.snapshot("other.md")
        self.assertFalse(snap.exists)
        other.write_bytes(b"external")
        with self.assertRaises(TrackerError) as ctx:
            self.ws.publish("other.md", snap, b"approved")
        self.assertIn("retry", str(ctx.exception))
        self.assertEqual(other.read_bytes(), b"external")
        self.assertEqual(sorted(p.name for p in self.root.iterdir()
                                if p.name.startswith(".git-task-tracker-")),
                         [])

    def test_deleted_or_mode_changed_after_snapshot_refused(self):
        other = self.root / "other.md"
        other.write_bytes(b"v1")
        os.chmod(other, 0o640)
        # Deleted after approval: refused, not recreated.
        snap = self.ws.snapshot("other.md")
        other.unlink()
        with self.assertRaises(TrackerError):
            self.ws.publish("other.md", snap, b"approved")
        self.assertFalse(other.exists())
        # Mode changed after approval: refused (mode is part of the
        # expected state), and the new mode is untouched.
        other.write_bytes(b"v1")
        os.chmod(other, 0o640)
        snap = self.ws.snapshot("other.md")
        os.chmod(other, 0o600)
        with self.assertRaises(TrackerError):
            self.ws.publish("other.md", snap, b"approved")
        self.assertEqual(stat.S_IMODE(other.stat().st_mode), 0o600)
        self.assertEqual(other.read_bytes(), b"v1")


class PublishStagingWindowTests(WorkspaceFixtureMixin, unittest.TestCase):
    """AC-07: edits landing during the staging window are revalidated.

    publish() rechecks the boundary and the expected state after the
    staged bytes are written, immediately before os.replace/os.link.
    The deterministic 'user edit during staging' hook fires right
    after the staged temporary is created.
    """

    def setUp(self):
        super().setUp()
        self.root = self.make_repo("staging-window")
        self.ws = Workspace(self.root)
        self.parent = self.root / "product"
        self.parent.mkdir(parents=True)
        self.rel = "product/rec.md"
        self.target = self.parent / "rec.md"

    def during_staging(self, mutation):
        """Context manager running ``mutation`` right after the staged
        temporary file is created — the deterministic staging window."""
        real_mkstemp = tempfile.mkstemp

        def patched(prefix="", dir=None, **kwargs):
            fd, path = real_mkstemp(prefix=prefix, dir=dir, **kwargs)
            mutation(Path(path))
            return fd, path

        return mock.patch.object(workspace_mod.tempfile, "mkstemp",
                                 new=patched)

    def staged_leftovers(self):
        return [p.name for p in self.parent.iterdir()
                if p.name.startswith(workspace_mod._STAGE_PREFIX)]

    def test_user_edit_during_staging_refused_and_preserved(self):
        self.target.write_bytes(b"v1")
        snap = self.ws.snapshot(self.rel)

        def mutate(_staged):
            # Unrelated user edit lands while the approved bytes are
            # being staged: bytes AND mode change.
            self.target.write_bytes(b"user edit during staging")
            os.chmod(self.target, 0o640)

        with self.during_staging(mutate):
            with self.assertRaises(TrackerError) as ctx:
                self.ws.publish(self.rel, snap, b"approved data")
        self.assertIn("retry", str(ctx.exception))
        # The unrelated edit survives untouched; no staged leftover.
        self.assertEqual(self.target.read_bytes(),
                         b"user edit during staging")
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o640)
        self.assertEqual(self.staged_leftovers(), [])

    def test_file_appearing_during_staging_not_clobbered(self):
        snap = self.ws.snapshot(self.rel)   # absent at approval

        def mutate(_staged):
            self.target.write_bytes(b"appeared during staging")

        with self.during_staging(mutate):
            with self.assertRaises(TrackerError) as ctx:
                self.ws.publish(self.rel, snap, b"approved")
        message = str(ctx.exception)
        # Refused by the post-staging revalidation, before os.link.
        self.assertIn("changed since approval", message)
        self.assertIn("retry", message)
        self.assertEqual(self.target.read_bytes(),
                         b"appeared during staging")
        self.assertEqual(self.staged_leftovers(), [])

    def test_boundary_change_during_staging_revalidated(self):
        snap = self.ws.snapshot(self.rel)   # absent at approval

        def mutate(_staged):
            # A symlink lands on the target while staging: the
            # post-staging path() revalidation must refuse it.
            os.symlink(self.base, self.target)

        with self.during_staging(mutate):
            with self.assertRaises(TrackerError) as ctx:
                self.ws.publish(self.rel, snap, b"approved")
        self.assertIn("symlink", str(ctx.exception))
        self.assertTrue(self.target.is_symlink())
        self.assertEqual(self.staged_leftovers(), [])


class ConcurrencyTests(WorkspaceFixtureMixin, unittest.TestCase):
    """AC-07: cooperating writers serialize; stale writes are rejected."""

    def test_two_publishers_serialize_without_lost_update(self):
        root = self.make_repo("concurrent")
        ws = Workspace(root)
        parent = root / "product" / "work"
        parent.mkdir(parents=True)
        (parent / "log.md").write_bytes(b"")
        rel = "product/work/log.md"
        root_before = sorted(p.name for p in root.iterdir())
        barrier = threading.Barrier(2)
        events = []
        errors = []
        lock = threading.Lock()

        def writer(marker):
            try:
                barrier.wait(timeout=10)
                with ws.locked():
                    entered = time.monotonic()
                    snap = ws.snapshot(rel)
                    ws.publish(rel, snap, snap.data + marker)
                    time.sleep(0.05)
                    exited = time.monotonic()
                    with lock:
                        events.append((marker, entered, exited))
            except BaseException as exc:  # surfaced through assertions
                with lock:
                    errors.append((marker, exc))

        threads = [threading.Thread(target=writer, args=(m,))
                   for m in (b"aa", b"bb")]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20)
            self.assertFalse(t.is_alive(), "writer thread did not finish")
        self.assertEqual(errors, [], f"unexpected writer errors: {errors}")
        # No lock file is created: the lock is flock on the worktree
        # directory fd only.
        self.assertEqual(sorted(p.name for p in root.iterdir()),
                         root_before)
        # Serialized read-modify-write: both appends survive, in lock
        # order. Without the lock one CAS would be lost.
        self.assertIn((parent / "log.md").read_bytes(),
                      (b"aabb", b"bbaa"))
        # Mutual exclusion: the hold intervals never overlap.
        self.assertEqual(len(events), 2)
        (first, _, first_exit), (second, second_enter, _) = sorted(
            events, key=lambda e: e[1])
        self.assertLess(first_exit, second_enter)

    def test_competing_publish_rejects_stale_snapshot(self):
        root = self.make_repo("stale")
        ws = Workspace(root)
        parent = root / "product"
        parent.mkdir(parents=True)
        (parent / "rec.md").write_bytes(b"base")
        rel = "product/rec.md"
        barrier = threading.Barrier(2)
        outcomes = {}

        def publisher(name, data):
            try:
                # Both capture the same pre-contention state, then the
                # barrier makes them race for the lock.
                snap = ws.snapshot(rel)
                barrier.wait(timeout=10)
                with ws.locked():
                    ws.publish(rel, snap, data)
                    outcomes[name] = "published"
            except TrackerError as exc:
                outcomes[name] = ("conflict", str(exc))
            except BaseException as exc:
                outcomes[name] = ("error", repr(exc))

        threads = [
            threading.Thread(target=publisher, args=("one", b"first-approved")),
            threading.Thread(target=publisher, args=("two", b"second-approved")),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20)
            self.assertFalse(t.is_alive(), "publisher thread did not finish")
        published = sorted(k for k, v in outcomes.items()
                           if v == "published")
        conflicted = [k for k, v in outcomes.items()
                      if isinstance(v, tuple) and v[0] == "conflict"]
        self.assertEqual(len(published), 1, f"outcomes: {outcomes}")
        self.assertEqual(len(conflicted), 1, f"outcomes: {outcomes}")
        winner = published[0]
        expected = (b"first-approved" if winner == "one"
                    else b"second-approved")
        self.assertEqual((parent / "rec.md").read_bytes(), expected)
        self.assertIn("retry", outcomes[conflicted[0]][1])


class GitInvocationTests(WorkspaceFixtureMixin, unittest.TestCase):
    """Hermetic git() and pure-read guarantees."""

    def test_git_check_modes_and_byte_output(self):
        ws = Workspace(self.make_repo("checkmodes"))
        ok = ws.git("rev-parse", "--is-bare-repository", check=False)
        self.assertEqual(ok.returncode, 0)
        self.assertEqual(ok.stdout.strip(), b"false")
        self.assertIsInstance(ok.stderr, bytes)
        bad = ws.git("rev-parse", "--verify", "no-such-ref-xyz", check=False)
        self.assertNotEqual(bad.returncode, 0)
        with self.assertRaises(TrackerError):
            ws.git("rev-parse", "--verify", "no-such-ref-xyz")
        with self.assertRaises(TrackerError):
            ws.git(b"rev-parse")

    def test_git_strips_ambient_repo_environment(self):
        root = self.make_repo("ambient")
        other = self.make_repo("other")
        ws = Workspace(root)
        with mock.patch.dict(os.environ, {
                "GIT_DIR": str(other / ".git"),
                "GIT_WORK_TREE": str(other)}):
            result = ws.git("rev-parse", "--show-toplevel")
        # Even with the process cwd inside another repository, git runs
        # in the selected worktree root.
        self.assertEqual(
            Path(os.path.realpath(result.stdout.decode().strip())), ws.root)

    def test_pure_reads_do_not_write_index_metadata(self):
        root = self.make_repo("reads")
        (root / "a.md").write_bytes(b"a")
        git_setup(root, "add", "a.md")
        index = root / ".git" / "index"
        before = index.stat().st_mtime_ns
        ws = Workspace(root)
        ws.git("status", "--porcelain")
        ws.git("ls-files", "-s")
        ws.git("check-ignore", "-q", "--", "a.md", check=False)
        ws.path("a.md")
        ws.snapshot("a.md")
        after = index.stat().st_mtime_ns
        self.assertEqual(before, after, "reads must not refresh/write index")
        self.assertFalse((root / ".git" / "index.lock").exists())
        first = ws.git("status", "--porcelain").stdout
        second = ws.git("status", "--porcelain").stdout
        self.assertEqual(first, second)
        # Real, stable status output: the staged file is reported.
        self.assertIn(b"a.md", first)

    def test_git_subcommands_disable_fsmonitor(self):
        # A repository-configured fsmonitor hook must not run during
        # tracker reads: every git subcommand carries
        # -c core.fsmonitor=false.
        root = self.make_repo("fsmonitor")
        (root / "a.md").write_bytes(b"a")
        git_setup(root, "add", "a.md")
        marker = self.base / "fsmonitor-ran"
        hook = self.base / "fsmonitor-hook.sh"
        hook.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
        hook.chmod(0o755)
        git_setup(root, "config", "core.fsmonitor", str(hook))
        ws = Workspace(root)
        # Sanity: the fixture hook does run for plain git reads, so a
        # missing -c override would be caught below.
        plain = subprocess.run(("git", "status", "--porcelain"), cwd=root,
                               env=_hermetic_env(), capture_output=True)
        self.assertEqual(plain.returncode, 0)
        self.assertTrue(marker.exists(),
                        "fixture fsmonitor hook did not run")
        marker.unlink()
        # Workspace git calls must not trigger it.
        ws.git("status", "--porcelain")
        ws.git("ls-files", "-s")
        ws.path("a.md")
        ws.snapshot("a.md")
        self.assertFalse(
            marker.exists(),
            "fsmonitor hook ran despite core.fsmonitor=false")


if __name__ == "__main__":
    unittest.main()
