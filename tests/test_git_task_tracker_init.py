#!/usr/bin/env python3
"""CLI fixtures for the git-task-tracker ``init``/``validate`` slice.

Covers AC-03 (clean-repo preview/apply/no-op), AC-04 (in-place adoption
of compact v1 records, legacy checkpoints, README/BOARD, CRLF AGENTS.md
with an unrelated managed block, mode preservation), AC-05 (fresh custom
root; refusals for an active/conflicting tracker, an occupied default,
symlink, ignored, bare and nested boundaries, malformed/duplicate marker
lines and unsupported manifests), AC-06 (an input edit after preview
makes the approved token stale, and an injected publication failure
before activation leaves a whole scaffold that fails closed until a
fresh preview/apply seals it), AC-07 (a deterministic barrier race: two
applies of one token, one succeeds and the other is refused stale),
AC-14 (a separate repository outside the workspace writes nothing to
either repository) and RG-02/RG-04 (the real profile installer and
tracker init share AGENTS.md in both orders, preserving exact bytes and
modes including CRLF).

Every case drives the real subprocess CLI
(``tracker.py --workspace REPO init [--root PATH] [--apply TOKEN]``)
against a disposable Git repository with a hermetic HOME, asserts the
exit status and exact stdout/stderr, and compares byte/mode/mtime
snapshots of the working tree plus the index, HEAD, refs, config and
status of the repository's Git metadata. Preview, refusal and no-op
cases must leave every snapshot untouched; apply cases must leave the
index, staged diff and HEAD untouched (nothing is staged or committed).

Run with:
    python -m unittest discover -s tests -p 'test_git_task_tracker_init.py' -v
"""

import contextlib
import importlib.util
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "optional" / "git-task-tracker" / "scripts"
TRACKER = SCRIPTS / "tracker.py"

# Load the package's modules in-process for the failure-injection and
# barrier tests, the same way the records/workspace fixtures do: each
# module is registered under its plain sibling name so the package's
# 'from workspace import ...'-style sibling imports resolve to the very
# module objects the fixtures assert against (one TrackerError class).
# Bytecode caching is suppressed for the loads so the source tree stays
# clean, and the previous sys.modules state is restored afterwards.
_prev_dont_write_bytecode = sys.dont_write_bytecode
_saved_sibling_modules = {
    name: sys.modules.get(name)
    for name in ("workspace", "records", "activation", "initialization")}
sys.dont_write_bytecode = True
try:
    def _load_sibling(name):
        spec = importlib.util.spec_from_file_location(
            name, SCRIPTS / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        return module

    workspace_mod = _load_sibling("workspace")
    records_mod = _load_sibling("records")
    activation_mod = _load_sibling("activation")
    initialization_mod = _load_sibling("initialization")
finally:
    sys.dont_write_bytecode = _prev_dont_write_bytecode
    for _name, _previous in _saved_sibling_modules.items():
        if _previous is None:
            sys.modules.pop(_name, None)
        else:
            sys.modules[_name] = _previous

# Approval token shape: canonical lowercase UUID ':' 64 lowercase hex.
APPROVAL_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    r":[0-9a-f]{64}")


def snapshot_tree(root):
    """Path -> (kind, data, mode, mtime_ns) for everything under root.

    The repository's own ``.git`` directory is excluded at every level
    (Git metadata is captured separately by the fixture). Regular-file
    entries carry exact bytes, permission bits and mtime, so any write,
    clobber or touch is detected. Directory mtimes are captured but the
    apply-path helpers ignore them, since they legitimately move when
    advertised files appear inside them.
    """
    root = Path(root)
    state = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d != ".git")
        for name in list(dirnames) + filenames:
            path = Path(dirpath) / name
            st = path.lstat()
            rel = path.relative_to(root).as_posix()
            if stat.S_ISLNK(st.st_mode):
                state[rel] = ("link", os.readlink(path).encode(),
                              stat.S_IMODE(st.st_mode), st.st_mtime_ns)
            elif stat.S_ISDIR(st.st_mode):
                state[rel] = ("dir", None,
                              stat.S_IMODE(st.st_mode), st.st_mtime_ns)
            elif stat.S_ISREG(st.st_mode):
                state[rel] = ("file", path.read_bytes(),
                              stat.S_IMODE(st.st_mode), st.st_mtime_ns)
            else:
                state[rel] = ("other", None,
                              stat.S_IMODE(st.st_mode), st.st_mtime_ns)
    return state


class InitCliFixture:
    """Disposable repos, hermetic HOME and the real-CLI runner."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="tracker-init-test-")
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

    def git(self, cwd, *args, check=True):
        """Hermetic git for fixture construction and inspection."""
        env = dict(os.environ)
        for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
            env.pop(name, None)
        env["GIT_OPTIONAL_LOCKS"] = "0"
        result = subprocess.run(
            ("git", "-c", "core.fsmonitor=false") + args,
            cwd=str(cwd), env=env, capture_output=True)
        if check and result.returncode != 0:
            raise AssertionError(
                f"git {args} in {cwd} failed: "
                f"{result.stderr.decode('utf-8', 'replace').strip()}")
        return result

    def make_repo(self, name):
        root = self.base / name
        root.mkdir()
        self.git(root, "init", "-q", "--template=", "-b", "main")
        self.git(root, "config", "user.name", "Tracker Fixture")
        self.git(root, "config", "user.email",
                 "tracker-fixture@example.invalid")
        return root

    def commit_all(self, repo, message="base"):
        (repo / ".committed").write_bytes(b"committed\n")
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-qm", message)

    def run_cli(self, workspace, *args, expected=0):
        """Run the real tracker CLI; assert the exit status."""
        env = dict(os.environ)
        env["GIT_OPTIONAL_LOCKS"] = "0"
        result = subprocess.run(
            (sys.executable, str(TRACKER), "--workspace",
             str(workspace), *args),
            cwd=str(workspace), env=env, capture_output=True)
        out = result.stdout.decode("utf-8", "replace")
        err = result.stderr.decode("utf-8", "replace")
        self.assertEqual(
            result.returncode, expected,
            f"tracker.py {' '.join(args)} in {workspace}: exit "
            f"{result.returncode} (expected {expected})\n"
            f"stdout:\n{out}\nstderr:\n{err}")
        return out, err

    def run_installer(self, repo, profile="full", *extra_args):
        """Run the real profile installer offline in project mode.

        Mirrors the installer-suite environment: the hermetic HOME from
        setUp, OPENCODE_CONFIG_DIR inside the fixture, a dead LLM_URL
        (best-effort model refreshes must warn, never block) and
        PYTHONPYCACHEPREFIX so no bytecode lands in the repository.
        """
        env = dict(os.environ)
        env["OPENCODE_CONFIG_DIR"] = str(self.base / "occonfig")
        env["LLM_URL"] = "http://127.0.0.1:1/v1"
        env["PYTHONPYCACHEPREFIX"] = str(self.base / "pycache")
        script = ROOT / "bin" / f"install-{profile}.sh"
        result = subprocess.run(
            ["bash", str(script), "--skip-mcp", "--project", str(repo),
             *extra_args],
            cwd=str(self.base), env=env, capture_output=True, text=True,
            timeout=300)
        self.assertEqual(
            result.returncode, 0,
            f"install-{profile}.sh failed:\n{result.stdout}\n"
            f"{result.stderr}")
        return result

    def approval_token(self, stdout):
        for line in stdout.splitlines():
            if line.startswith("Approval: "):
                token = line[len("Approval: "):]
                self.assertTrue(
                    APPROVAL_RE.fullmatch(token),
                    f"malformed approval token: {token!r}")
                return token
        self.fail("no 'Approval:' token in CLI output")

    def snapshot_git(self, root):
        """Index, Git metadata and porcelain state of one repository."""
        git_dir = Path(root) / ".git"

        def read_bytes(path):
            try:
                return path.read_bytes()
            except (FileNotFoundError, NotADirectoryError):
                return None

        refs = {}
        refs_dir = git_dir / "refs"
        if refs_dir.is_dir():
            for dirpath, _dirs, files in os.walk(refs_dir):
                for name in files:
                    path = Path(dirpath) / name
                    refs[path.relative_to(git_dir).as_posix()] = \
                        path.read_bytes()
        return {
            "index": read_bytes(git_dir / "index"),
            "head": read_bytes(git_dir / "HEAD"),
            "config": read_bytes(git_dir / "config"),
            "packed_refs": read_bytes(git_dir / "packed-refs"),
            "refs": refs,
            "status": self.git(root, "status", "--porcelain").stdout,
            "ls_files": self.git(root, "ls-files", "-s", "-z").stdout,
            "staged_diff": self.git(root, "diff", "--cached").stdout,
        }

    def assert_tree_equal(self, before, after):
        self.assertEqual(before, after, "working tree snapshot changed")

    def assert_preexisting_unchanged(self, before, after, skip=()):
        """Every pre-existing entry keeps kind/data/mode (files also mtime)."""
        for key, value in before.items():
            if key in skip:
                continue
            self.assertIn(key, after, f"pre-existing path vanished: {key}")
            actual = after[key]
            self.assertEqual(
                actual[:3], value[:3], f"kind/data/mode changed: {key}")
            if value[0] == "file":
                self.assertEqual(actual[3], value[3],
                                 f"mtime changed: {key}")

    def assert_refused(self, workspace, args, message, with_git=True,
                       message_on="stderr"):
        """CLI refuses with ``message`` and writes nothing.

        ``init`` reports refusals on stderr; ``validate`` reports an
        invalid activation on stdout (``message_on`` selects the stream).
        """
        tree_before = snapshot_tree(workspace)
        git_before = self.snapshot_git(workspace) if with_git else None
        out, err = self.run_cli(workspace, *args, expected=1)
        if message_on == "stderr":
            self.assertEqual(out, "")
            self.assertIn(message, err)
        else:
            self.assertIn(message, out)
        self.assert_tree_equal(tree_before, snapshot_tree(workspace))
        if with_git:
            self.assertEqual(git_before, self.snapshot_git(workspace))

    @staticmethod
    def announced_creates(stdout):
        """Workspace-relative paths the preview announced for creation."""
        announced = []
        for line in stdout.splitlines():
            for prefix in ("create directory ", "create "):
                if line.startswith(prefix):
                    announced.append(line[len(prefix):])
                    break
        return set(announced)


# -- fixture documents ---------------------------------------------------

# Compact v1 requirement record: real dated filename, v1 delivery
# spelling ("IN PROGRESS" normalizes to IN DEVELOPMENT at read time; the
# record bytes stay untouched), a status history table and an additive
# tracker_number.
RECORD_NAME = "20261201T000000Z-adopt-fixture.md"
COMPACT_V1_RECORD = (
    "---\n"
    "requirements_schema_version: 1\n"
    "kind: feature\n"
    "id: FEATURE-ADOPT-1\n"
    "requirements_status: READY\n"
    'delivery_status: "IN PROGRESS"\n'
    "parent_product: none\n"
    "tracker_number: 3\n"
    "---\n"
    "\n"
    "# Feature: Adoption fixture\n"
    "\n"
    "## Delivery tracking\n"
    "\n"
    "- **Current blocker:** None\n"
    "\n"
    "### Status history\n"
    "\n"
    "| UTC timestamp | From | To | Actor | Evidence / reason |\n"
    "|---|---|---|---|---|\n"
    "| 2026-12-01T00:00:00Z | DEFINING | READY TO BUILD | fixture | v1 gate |\n"
    "| 2026-12-02T00:00:00Z | READY TO BUILD | IN PROGRESS | fixture | start |\n"
).encode("utf-8")

LEGACY_CHECKPOINTS = {
    "STATE.md": b"legacy state\n",
    "PHASE_LOG.md": b"legacy phase\n",
    "HANDOFF.md": b"legacy handoff\n",
    "resume_pins.json": b'{"pins": []}\n',
}

# CRLF AGENTS.md carrying an unrelated (closed) managed block and ordinary
# rules; the tracker block must be appended with CRLF endings, leaving
# every original byte in place.
AGENTS_CRLF = (
    "# Project agents\r\n"
    "\r\n"
    "<!-- BEGIN MANAGED BLOCK: unrelated-thing -->\r\n"
    "keep this block\r\n"
    "<!-- END MANAGED BLOCK: unrelated-thing -->\r\n"
    "\r\n"
    "## Rules\r\n"
    "\r\n"
    "- be nice\r\n"
).encode("utf-8")

TRACKER_BLOCK_CRLF = (
    b"<!-- BEGIN MANAGED BLOCK: git-task-tracker -->\r\n"
    b"Manifest: product/work/tracker.json\r\n"
    b"Protocol: product/work/TRACKER-PROTOCOL.md\r\n"
    b"<!-- END MANAGED BLOCK: git-task-tracker -->\r\n"
)


class CleanRepoInitTests(InitCliFixture, unittest.TestCase):
    """AC-03: preview pure, exact approved apply, second pass no-op."""

    def test_preview_pure_apply_exact_then_noop_and_validate_readonly(self):
        repo = self.make_repo("clean")
        (repo / "tracked.txt").write_bytes(b"tracked\n")
        self.git(repo, "add", "tracked.txt")
        self.git(repo, "commit", "-qm", "initial")

        tree_before = snapshot_tree(repo)
        git_before = self.snapshot_git(repo)
        self.assertEqual(git_before["status"], b"")  # fixture sanity

        out, _ = self.run_cli(repo, "init")
        self.assertIn("Preview only; nothing was written.", out)
        self.assertIn(f"Tracker root: "
                      f"{Path(os.path.realpath(repo)) / 'product/work'}",
                      out)
        token = self.approval_token(out)
        announced = self.announced_creates(out)
        self.assertTrue(announced, "preview announced no creations")
        # AC-03: the preview writes nothing anywhere.
        self.assert_tree_equal(tree_before, snapshot_tree(repo))
        self.assertEqual(git_before, self.snapshot_git(repo))

        out, _ = self.run_cli(repo, "init", "--apply", token)
        self.assertIn("Applied local working-tree changes only; nothing is "
                      "staged or committed.", out)
        self.assertIn("Activation verified.", out)
        tree_after = snapshot_tree(repo)
        git_after = self.snapshot_git(repo)
        # Exactly the announced paths appeared; pre-existing files keep
        # bytes, mode and mtime.
        self.assertEqual(announced, set(tree_after) - set(tree_before))
        for rel in announced:
            self.assertTrue((repo / rel).exists(), f"missing {rel}")
        self.assert_preexisting_unchanged(tree_before, tree_after)
        # The index, staged diff, HEAD and refs are untouched: nothing
        # is staged or committed; only untracked entries appear.
        self.assertEqual(git_after["index"], git_before["index"])
        self.assertEqual(git_after["ls_files"], git_before["ls_files"])
        self.assertEqual(git_after["staged_diff"], b"")
        self.assertEqual(git_after["head"], git_before["head"])
        self.assertEqual(git_after["refs"], git_before["refs"])
        self.assertEqual(git_after["status"].decode().splitlines(),
                         ["?? AGENTS.md", "?? product/"])
        manifest = json.loads(
            (repo / "product/work/tracker.json").read_bytes())
        self.assertEqual(manifest["tracker_id"], token.split(":", 1)[0])
        self.assertEqual(manifest["protocol"], "README.md")

        # AC-03: a second preview/apply is a no-op (same tracker id).
        out2, _ = self.run_cli(repo, "init")
        self.assertIn("No changes: the plan is already fully in place "
                      "(no-op).", out2)
        token2 = self.approval_token(out2)
        self.assertEqual(token2.split(":", 1)[0], token.split(":", 1)[0])
        out3, _ = self.run_cli(repo, "init", "--apply", token2)
        self.assertIn("No changes applied: the workspace already matches "
                      "the approved plan (no-op).", out3)
        self.assert_tree_equal(tree_after, snapshot_tree(repo))
        self.assertEqual(git_after, self.snapshot_git(repo))

        # validate is read-only and reports the applied activation.
        outv, _ = self.run_cli(repo, "validate")
        self.assertIn("Activation: valid", outv)
        self.assertIn(f"Tracker ID:   {token2.split(':', 1)[0]}", outv)
        self.assertIn("Requirement records under product/work: 0", outv)
        self.assertIn("diagnostics: none", outv)
        self.assert_tree_equal(tree_after, snapshot_tree(repo))
        self.assertEqual(git_after, self.snapshot_git(repo))


class AdoptionCliTests(InitCliFixture, unittest.TestCase):
    """AC-04: adopt v1 records/checkpoints, README/BOARD, CRLF AGENTS."""

    def test_adopts_in_place_preserving_bytes_modes_and_user_edits(self):
        repo = self.make_repo("adopt")
        (repo / "docs").mkdir()
        (repo / "docs/notes.md").write_bytes(b"notes v1\n")
        work = repo / "product/work"
        run_dir = work / "build-runs" / "FEATURE-ADOPT-1"
        run_dir.mkdir(parents=True)
        (work / "requirements").mkdir()
        (work / "requirements" / RECORD_NAME).write_bytes(
            COMPACT_V1_RECORD)
        for name, data in LEGACY_CHECKPOINTS.items():
            (run_dir / name).write_bytes(data)
        (work / "BOARD.md").write_bytes(b"# Board\n\nlegacy board rows\n")
        # Unowned README: preserved as-is; the protocol falls back to
        # TRACKER-PROTOCOL.md.
        (work / "README.md").write_bytes(b"# My README\n\nunowned\n")
        agents = repo / "AGENTS.md"
        agents.write_bytes(AGENTS_CRLF)
        os.chmod(agents, 0o640)
        os.chmod(run_dir / "STATE.md", 0o640)
        self.commit_all(repo)
        # Uncommitted user edits: one unstaged modification, one staged
        # addition. Apply must preserve both and stage nothing.
        (repo / "docs/notes.md").write_bytes(b"notes v2 uncommitted\n")
        (repo / "staged.txt").write_bytes(b"staged new\n")
        self.git(repo, "add", "staged.txt")

        tree_before = snapshot_tree(repo)
        git_before = self.snapshot_git(repo)
        self.assertIn(b"A  staged.txt", git_before["status"])

        out, _ = self.run_cli(repo, "init")
        self.assertIn("preserve product/work/README.md", out)
        self.assertIn("preserve product/work/BOARD.md", out)
        self.assertIn(f"preserve product/work/requirements/{RECORD_NAME}",
                      out)
        for name in LEGACY_CHECKPOINTS:
            self.assertIn(
                f"preserve product/work/build-runs/FEATURE-ADOPT-1/{name}",
                out)
        self.assertIn("update AGENTS.md", out)
        self.assertIn("create product/work/tracker.json", out)
        self.assertIn("create product/work/TRACKER-PROTOCOL.md", out)
        self.assertNotIn("create directory", out)  # nothing is missing
        token = self.approval_token(out)
        # Preview is pure even with existing records and checkpoints.
        self.assert_tree_equal(tree_before, snapshot_tree(repo))
        self.assertEqual(git_before, self.snapshot_git(repo))

        out, _ = self.run_cli(repo, "init", "--apply", token)
        self.assertIn("Activation verified.", out)
        tree_after = snapshot_tree(repo)
        git_after = self.snapshot_git(repo)
        # Every pre-existing byte, mode and file mtime is preserved
        # (AGENTS.md is the one updated file, checked below).
        self.assert_preexisting_unchanged(tree_before, tree_after,
                                          skip=("AGENTS.md",))
        # AGENTS.md keeps its bytes plus only the CRLF tracker block,
        # and its mode.
        self.assertEqual(
            (repo / "AGENTS.md").read_bytes(),
            AGENTS_CRLF + b"\r\n" + TRACKER_BLOCK_CRLF)
        self.assertEqual(stat.S_IMODE(os.lstat(agents).st_mode), 0o640)
        manifest = json.loads((work / "tracker.json").read_bytes())
        self.assertEqual(manifest["protocol"], "TRACKER-PROTOCOL.md")
        self.assertEqual(manifest["tracker_id"], token.split(":", 1)[0])
        # Git metadata untouched; the uncommitted user edits survive.
        self.assertEqual(git_after["index"], git_before["index"])
        self.assertEqual(git_after["ls_files"], git_before["ls_files"])
        self.assertEqual(git_after["staged_diff"], git_before["staged_diff"])
        self.assertEqual(git_after["head"], git_before["head"])
        status = git_after["status"].decode().splitlines()
        for entry in (" M AGENTS.md", " M docs/notes.md", "A  staged.txt",
                      "?? product/work/TRACKER-PROTOCOL.md",
                      "?? product/work/tracker.json"):
            self.assertIn(entry, status)

        # validate reads the adopted records and stays read-only.
        outv, _ = self.run_cli(repo, "validate")
        self.assertIn("Activation: valid", outv)
        self.assertIn("Requirement records under product/work: 1", outv)
        self.assertIn("diagnostics: none", outv)
        self.assert_tree_equal(tree_after, snapshot_tree(repo))
        self.assertEqual(git_after, self.snapshot_git(repo))


class CustomRootCliTests(InitCliFixture, unittest.TestCase):
    """AC-05: a fresh custom root initializes cleanly."""

    def test_custom_root_preview_apply_validate(self):
        repo = self.make_repo("custom")
        (repo / "x.txt").write_bytes(b"x\n")
        self.git(repo, "add", "x.txt")
        self.git(repo, "commit", "-qm", "initial")
        git_before = self.snapshot_git(repo)

        out, _ = self.run_cli(repo, "init", "--root", "custom/tracker")
        self.assertIn(f"Tracker root: "
                      f"{Path(os.path.realpath(repo)) / 'custom/tracker'}",
                      out)
        self.assertIn("create directory custom/tracker", out)
        token = self.approval_token(out)

        out, _ = self.run_cli(repo, "init", "--root", "custom/tracker",
                              "--apply", token)
        self.assertIn("Activation verified.", out)
        self.assertTrue(
            (repo / "custom/tracker/tracker.json").is_file())
        self.assertTrue(
            (repo / "custom/tracker/README.md").is_file())
        agents = (repo / "AGENTS.md").read_text()
        self.assertIn("Manifest: custom/tracker/tracker.json", agents)
        self.assertIn("Protocol: custom/tracker/README.md", agents)
        outv, _ = self.run_cli(repo, "validate")
        self.assertIn("Activation: valid", outv)
        self.assertIn("Tracker root: custom/tracker", outv)
        # Nothing staged or committed for the custom root either.
        git_after = self.snapshot_git(repo)
        self.assertEqual(git_after["index"], git_before["index"])
        self.assertEqual(git_after["staged_diff"], b"")
        self.assertEqual(git_after["head"], git_before["head"])


class RefusalCliTests(InitCliFixture, unittest.TestCase):
    """AC-05/AC-14: refusals name the condition and write nothing."""

    def test_symlink_root_refused(self):
        repo = self.make_repo("sym")
        (repo / "real").mkdir()
        os.symlink(repo / "real", repo / "linkdir")
        self.assert_refused(repo, ("init", "--root", "linkdir/tracker"),
                            "symlink is not allowed in workspace paths")
        self.assert_refused(repo, ("init", "--root", "linkdir"),
                            "symlink is not allowed in workspace paths")

    def test_ignored_destination_refused(self):
        repo = self.make_repo("ign")
        (repo / ".gitignore").write_bytes(b"scratch/\n")
        self.git(repo, "add", ".gitignore")
        self.git(repo, "commit", "-qm", "ignore rules")
        self.assert_refused(
            repo, ("init", "--root", "scratch"),
            "ignored by Git; tracker destinations must be trackable")

    def test_bare_repo_refused(self):
        bare = self.base / "bare"
        self.git(self.base, "init", "-q", "--bare", str(bare))
        # A bare repository has no worktree metadata to snapshot beyond
        # the tree itself; the tracker must refuse before any write.
        tree_before = snapshot_tree(bare)
        out, err = self.run_cli(bare, "init", expected=1)
        self.assertEqual(out, "")
        self.assertIn("bare repository; select the working-tree root", err)
        self.assert_tree_equal(tree_before, snapshot_tree(bare))

    def test_nested_repo_root_refused_without_writes_either_repo(self):
        outer = self.make_repo("nest")
        (outer / "a.txt").write_bytes(b"a\n")
        self.git(outer, "add", "a.txt")
        self.git(outer, "commit", "-qm", "base")
        nested = outer / "nested"
        nested.mkdir()
        self.git(nested, "init", "-q", "--template=", "-b", "main")
        self.git(nested, "config", "user.name", "Tracker Fixture")
        self.git(nested, "config", "user.email",
                 "tracker-fixture@example.invalid")
        (nested / "b.txt").write_bytes(b"b\n")
        self.git(nested, "add", "b.txt")
        self.git(nested, "commit", "-qm", "nested base")

        outer_tree = snapshot_tree(outer)  # also covers nested worktree
        outer_git = self.snapshot_git(outer)
        nested_git = self.snapshot_git(nested)
        out, err = self.run_cli(outer, "init", "--root", "nested",
                                expected=1)
        self.assertEqual(out, "")
        self.assertIn("nested Git repository/worktree boundary; out of "
                      "scope", err)
        self.assert_tree_equal(outer_tree, snapshot_tree(outer))
        self.assertEqual(outer_git, self.snapshot_git(outer))
        self.assertEqual(nested_git, self.snapshot_git(nested))

    def test_separate_repo_root_outside_workspace_refused(self):
        """AC-14: a separate existing repository is out of scope; both
        repositories keep every byte."""
        outer = self.make_repo("ac14-outer")
        (outer / "a.txt").write_bytes(b"a\n")
        self.git(outer, "add", "a.txt")
        self.git(outer, "commit", "-qm", "base")
        other = self.make_repo("ac14-other")
        (other / "b.txt").write_bytes(b"b\n")
        self.git(other, "add", "b.txt")
        self.git(other, "commit", "-qm", "other base")

        outer_tree = snapshot_tree(outer)
        outer_git = self.snapshot_git(outer)
        other_tree = snapshot_tree(other)
        other_git = self.snapshot_git(other)
        out, err = self.run_cli(outer, "init", "--root", str(other),
                                expected=1)
        self.assertEqual(out, "")
        self.assertIn("absolute path outside workspace", err)
        self.assert_tree_equal(outer_tree, snapshot_tree(outer))
        self.assertEqual(outer_git, self.snapshot_git(outer))
        self.assert_tree_equal(other_tree, snapshot_tree(other))
        self.assertEqual(other_git, self.snapshot_git(other))

    def test_active_tracker_refuses_conflicting_root(self):
        repo = self.make_repo("act")
        (repo / "d.txt").write_bytes(b"d\n")
        self.git(repo, "add", "d.txt")
        self.git(repo, "commit", "-qm", "base")
        out, _ = self.run_cli(repo, "init")
        token = self.approval_token(out)
        self.run_cli(repo, "init", "--apply", token)

        # The active root is known, so the full refusal message is
        # deterministic.
        real = Path(os.path.realpath(repo))
        self.assert_refused(
            repo, ("init", "--root", "other"),
            f"Tracker already active at {real / 'product/work'}; refusing "
            f"conflicting root {real / 'other'}")
        # The active root itself remains addressable (no-op preview).
        out, _ = self.run_cli(repo, "init", "--root", "product/work")
        self.assertIn("No changes: the plan is already fully in place "
                      "(no-op).", out)

    def test_occupied_default_refuses_second_tracker(self):
        repo = self.make_repo("occ")
        requirements = repo / "product/work/requirements"
        requirements.mkdir(parents=True)
        (requirements / RECORD_NAME).write_bytes(COMPACT_V1_RECORD)
        self.assert_refused(repo, ("init", "--root", "custom"),
                            "refusing second tracker")
        # The default root itself is still the adoption target.
        out, _ = self.run_cli(repo, "init")
        self.assertIn("Tracker root: "
                      f"{Path(os.path.realpath(repo)) / 'product/work'}",
                      out)
        self.assertIn(f"preserve product/work/requirements/{RECORD_NAME}",
                      out)

    def test_mis_cased_marker_line_refused(self):
        """AC-05: a loose marker shape that is not the exact marker bytes
        is malformed; init refuses before any write."""
        repo = self.make_repo("mis-cased")
        (repo / "AGENTS.md").write_bytes(
            b"# Rules\r\n"
            b"<!-- begin managed block: git-task-tracker -->\r\n"
            b"Manifest: product/work/tracker.json\r\n"
            b"Protocol: product/work/README.md\r\n"
            b"<!-- end managed block: git-task-tracker -->\r\n"
            b"- be nice\r\n")
        self.assert_refused(
            repo, ("init",),
            "malformed git-task-tracker marker line")

    def test_duplicate_marker_blocks_refused(self):
        """AC-05: two complete tracker blocks are refused as duplicates."""
        repo = self.make_repo("dup-marker")
        block = (
            b"<!-- BEGIN MANAGED BLOCK: git-task-tracker -->\r\n"
            b"Manifest: product/work/tracker.json\r\n"
            b"Protocol: product/work/README.md\r\n"
            b"<!-- END MANAGED BLOCK: git-task-tracker -->\r\n")
        (repo / "AGENTS.md").write_bytes(block + b"\r\n" + block)
        self.assert_refused(
            repo, ("init",),
            "duplicate git-task-tracker marker blocks")

    def test_unsupported_manifest_schema_refused(self):
        """AC-05: a manifest carrying an unsupported schema version is
        refused with the expectation named; the data is untouched."""
        repo = self.make_repo("schema2")
        work = repo / "product/work"
        work.mkdir(parents=True)
        (work / "tracker.json").write_bytes(
            b'{\n'
            b'  "tracker_schema_version": 2,\n'
            b'  "tracker_id": "0f5d3a1c-2b4e-4a7d-9c8e-1f2a3b4c5d6e",\n'
            b'  "protocol": "README.md"\n'
            b'}\n')
        self.assert_refused(
            repo, ("init",),
            "unsupported tracker_schema_version 2")

    def test_duplicate_manifest_key_refused(self):
        """AC-05: duplicate JSON keys in the manifest are refused."""
        repo = self.make_repo("dup-key")
        work = repo / "product/work"
        work.mkdir(parents=True)
        (work / "tracker.json").write_bytes(
            b'{\n'
            b'  "tracker_schema_version": 1,\n'
            b'  "tracker_schema_version": 1,\n'
            b'  "tracker_id": "0f5d3a1c-2b4e-4a7d-9c8e-1f2a3b4c5d6e",\n'
            b'  "protocol": "README.md"\n'
            b'}\n')
        self.assert_refused(repo, ("init",), "duplicate manifest key")

    def test_validate_fresh_repo_reports_invalid_without_writes(self):
        repo = self.make_repo("fresh")
        (repo / "a.txt").write_bytes(b"a\n")
        self.git(repo, "add", "a.txt")
        self.git(repo, "commit", "-qm", "base")
        self.assert_refused(repo, ("validate",), "Activation: invalid",
                            message_on="stdout")


# The exact activation block appended to a CRLF file for the default
# root when the protocol is placed at README.md (a fresh workspace has
# no unowned README to preserve, unlike the AC-04 adoption fixture).
FRESH_README_TRACKER_BLOCK_CRLF = (
    b"<!-- BEGIN MANAGED BLOCK: git-task-tracker -->\r\n"
    b"Manifest: product/work/tracker.json\r\n"
    b"Protocol: product/work/README.md\r\n"
    b"<!-- END MANAGED BLOCK: git-task-tracker -->\r\n"
)


class RecoveryCliTests(InitCliFixture, unittest.TestCase):
    """AC-06: stale approvals and an interrupted apply recover."""

    def test_input_edit_after_preview_makes_token_stale_and_writes_nothing(
            self):
        repo = self.make_repo("stale")
        record = repo / "product/work/requirements" / RECORD_NAME
        record.parent.mkdir(parents=True)
        record.write_bytes(COMPACT_V1_RECORD)
        self.commit_all(repo)

        out, _ = self.run_cli(repo, "init")
        token = self.approval_token(out)

        # AC-06: an adoption input changes after the preview; the
        # approved token is stale and apply writes nothing (the refusal
        # check covers the whole working tree and Git state).
        edited = COMPACT_V1_RECORD.replace(
            b"| fixture | v1 gate |", b"| fixture | edited |")
        record.write_bytes(edited)
        self.assert_refused(
            repo, ("init", "--apply", token),
            "approval is stale: the workspace changed since the "
            "approved preview")

        # Recovery: a fresh preview approves the compatible setup; the
        # user's edited record bytes survive the apply untouched.
        out2, _ = self.run_cli(repo, "init")
        token2 = self.approval_token(out2)
        self.assertNotEqual(token, token2)
        out2, _ = self.run_cli(repo, "init", "--apply", token2)
        self.assertIn("Activation verified.", out2)
        self.assertEqual(edited, record.read_bytes())
        outv, _ = self.run_cli(repo, "validate")
        self.assertIn("Activation: valid", outv)

    def test_publish_failure_before_activation_fails_closed_then_fresh_apply_seals(
            self):
        repo = self.make_repo("inject")
        record = repo / "product/work/requirements" / RECORD_NAME
        record.parent.mkdir(parents=True)
        record.write_bytes(COMPACT_V1_RECORD)
        agents = repo / "AGENTS.md"
        agents.write_bytes(AGENTS_CRLF)
        os.chmod(agents, 0o640)
        self.commit_all(repo)

        out, _ = self.run_cli(repo, "init")
        token = self.approval_token(out)
        tracker_id = token.split(":", 1)[0]

        # In-process apply with Workspace.publish failing on the
        # AGENTS.md activation write — the last ordered change — after
        # the whole scaffold (protocol + manifest) is published.
        ws = workspace_mod.Workspace(str(repo))
        real_publish = workspace_mod.Workspace.publish
        attempted = []

        def flaky_publish(self, path, expected, data):
            attempted.append(Path(path).name)
            if Path(path).name == "AGENTS.md":
                raise workspace_mod.TrackerError(
                    "injected publish failure before activation")
            return real_publish(self, path, expected, data)

        with mock.patch.object(workspace_mod.Workspace, "publish",
                               flaky_publish):
            with self.assertRaises(workspace_mod.TrackerError) as ctx:
                initialization_mod.apply_initialization(ws, None, token)
        self.assertIn("injected publish failure", str(ctx.exception))
        self.assertEqual("AGENTS.md", attempted[-1])

        # AC-06: the scaffold is whole, the activation never landed, and
        # premature tracker operations fail closed.
        manifest = json.loads(
            (repo / "product/work/tracker.json").read_bytes())
        self.assertEqual(tracker_id, manifest["tracker_id"])
        self.assertEqual(
            activation_mod.protocol_template(),
            (repo / "product/work/README.md").read_bytes())
        self.assertEqual(AGENTS_CRLF, agents.read_bytes())
        self.assert_refused(repo, ("validate",), "Activation: invalid",
                            message_on="stdout")

        # A fresh preview seals the same root with the same tracker id
        # (the published manifest is authoritative); the only planned
        # mutation left is the AGENTS.md activation update.
        out2, _ = self.run_cli(repo, "init")
        token2 = self.approval_token(out2)
        self.assertEqual(tracker_id, token2.split(":", 1)[0])
        mutations = set()
        for line in out2.splitlines():
            for prefix in ("create directory ", "create ", "update "):
                if line.startswith(prefix):
                    mutations.add(line[len(prefix):])
                    break
        self.assertEqual({"AGENTS.md"}, mutations)
        out2, _ = self.run_cli(repo, "init", "--apply", token2)
        self.assertIn("Activation verified.", out2)
        self.assertIn(f"Tracker ID:   {tracker_id}", out2)

        # The activation write appends CRLF-style to the existing file
        # and preserves its mode; the adopted record bytes survive.
        self.assertEqual(
            AGENTS_CRLF + b"\r\n" + FRESH_README_TRACKER_BLOCK_CRLF,
            agents.read_bytes())
        self.assertEqual(0o640, stat.S_IMODE(os.lstat(agents).st_mode))
        self.assertEqual(COMPACT_V1_RECORD, record.read_bytes())
        outv, _ = self.run_cli(repo, "validate")
        self.assertIn("Activation: valid", outv)


class IsolationCliTests(InitCliFixture, unittest.TestCase):
    """AC-05/AC-14: activations never leak into sibling worktrees or
    separate repositories."""

    def test_linked_worktree_is_independent_of_main_activation(self):
        main = self.make_repo("wt-main")
        self.commit_all(main)
        sibling = self.base / "wt-sibling"
        self.git(main, "worktree", "add", "-q", "--detach", str(sibling))
        sibling_tree = snapshot_tree(sibling)
        sibling_git = self.snapshot_git(sibling)

        out, _ = self.run_cli(main, "init")
        token = self.approval_token(out)
        self.run_cli(main, "init", "--apply", token)

        # The sibling linked worktree keeps every byte and its Git state;
        # the activation exists only in the main worktree.
        self.assert_tree_equal(sibling_tree, snapshot_tree(sibling))
        self.assertEqual(sibling_git, self.snapshot_git(sibling))
        self.assert_refused(sibling, ("validate",), "Activation: invalid",
                            message_on="stdout")
        outv, _ = self.run_cli(main, "validate")
        self.assertIn("Activation: valid", outv)

    def test_apply_in_one_repo_writes_nothing_in_separate_repo(self):
        """AC-14 complement: a successful init in one repository leaves a
        separate existing repository byte- and Git-identical."""
        first = self.make_repo("iso-first")
        self.commit_all(first)
        second = self.make_repo("iso-second")
        self.commit_all(second)
        second_tree = snapshot_tree(second)
        second_git = self.snapshot_git(second)

        out, _ = self.run_cli(first, "init")
        token = self.approval_token(out)
        self.run_cli(first, "init", "--apply", token)

        self.assert_tree_equal(second_tree, snapshot_tree(second))
        self.assertEqual(second_git, self.snapshot_git(second))
        self.assertTrue(
            (first / "product/work/tracker.json").is_file())


class ApplyRaceCliTests(InitCliFixture, unittest.TestCase):
    """AC-07: two cooperating applies of one token serialize on the
    worktree lock — exactly one applies, the other is refused stale. A
    barrier releases both threads at the lock boundary; no sleeps."""

    def test_two_applies_of_same_token_one_applies_one_stale(self):
        repo = self.make_repo("race")
        self.commit_all(repo)
        out, _ = self.run_cli(repo, "init")
        token = self.approval_token(out)
        tracker_id = token.split(":", 1)[0]

        ws = workspace_mod.Workspace(str(repo))
        barrier = threading.Barrier(2)
        real_locked = workspace_mod.Workspace.locked

        @contextlib.contextmanager
        def gated_locked(self):
            barrier.wait(timeout=30)
            with real_locked(self):
                yield

        outcomes = []

        def apply_once():
            try:
                outcomes.append(
                    ("applied", initialization_mod.apply_initialization(
                        ws, None, token)))
            except workspace_mod.TrackerError as exc:
                outcomes.append(("stale", exc))

        with mock.patch.object(workspace_mod.Workspace, "locked",
                               gated_locked):
            threads = [threading.Thread(target=apply_once)
                       for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=60)
                self.assertFalse(thread.is_alive(),
                                 "apply thread did not finish")

        self.assertEqual(2, len(outcomes))
        self.assertEqual(["applied", "stale"],
                         sorted(kind for kind, _ in outcomes))
        for kind, payload in outcomes:
            if kind == "stale":
                self.assertIn("approval is stale", str(payload))

        # Exactly one activation landed: valid chain, one marker block,
        # no leaked staged temporaries.
        outv, _ = self.run_cli(repo, "validate")
        self.assertIn("Activation: valid", outv)
        self.assertIn(f"Tracker ID:   {tracker_id}", outv)
        agents_bytes = (repo / "AGENTS.md").read_bytes()
        self.assertEqual(
            1,
            agents_bytes.count(b"BEGIN MANAGED BLOCK: git-task-tracker"))
        self.assertEqual([], list(repo.rglob(".git-task-tracker-*")))


class InstallOrderCliTests(InitCliFixture, unittest.TestCase):
    """RG-02/RG-04: the profile rules installer and tracker init share
    AGENTS.md in both orders; exact bytes and modes survive."""

    def test_install_then_init_preserves_installer_bytes(self):
        repo = self.make_repo("order-a")
        # A user CRLF AGENTS.md with a non-default mode: the installer
        # and the tracker each append their managed block without
        # touching any existing byte.
        agents = repo / "AGENTS.md"
        agents.write_bytes(
            b"# Project agents\r\n"
            b"\r\n"
            b"## Rules\r\n"
            b"\r\n"
            b"- be nice\r\n")
        os.chmod(agents, 0o640)
        self.commit_all(repo)

        self.run_installer(repo)
        installer_agents = agents.read_bytes()
        installer_mode = stat.S_IMODE(os.lstat(agents).st_mode)
        self.assertIn(b"<!-- cline-config:begin rules -->",
                      installer_agents)
        self.assertEqual(0o640, installer_mode)
        claude = repo / "CLAUDE.md"
        self.assertTrue(claude.is_file(),
                        "the installer must create CLAUDE.md")
        claude_bytes = claude.read_bytes()
        claude_mode = stat.S_IMODE(os.lstat(claude).st_mode)

        out, _ = self.run_cli(repo, "init")
        self.assertIn("update AGENTS.md", out)
        token = self.approval_token(out)
        out, _ = self.run_cli(repo, "init", "--apply", token)
        self.assertIn("Activation verified.", out)

        # The installer-written bytes — including its managed rule block
        # — are preserved exactly; the tracker block is appended in the
        # file's CRLF style and the mode survives.
        self.assertEqual(
            installer_agents + b"\r\n" + FRESH_README_TRACKER_BLOCK_CRLF,
            agents.read_bytes())
        self.assertEqual(installer_mode,
                         stat.S_IMODE(os.lstat(agents).st_mode))
        # Tracker init never touches the installer-owned CLAUDE.md.
        self.assertEqual(claude_bytes, claude.read_bytes())
        self.assertEqual(claude_mode,
                         stat.S_IMODE(os.lstat(claude).st_mode))
        outv, _ = self.run_cli(repo, "validate")
        self.assertIn("Activation: valid", outv)

    def test_init_then_reinstall_preserves_tracker_block_bytes(self):
        repo = self.make_repo("order-b")
        agents = repo / "AGENTS.md"
        agents.write_bytes(
            b"# Project agents\r\n"
            b"\r\n"
            b"- be nice\r\n")
        os.chmod(agents, 0o640)
        self.commit_all(repo)

        out, _ = self.run_cli(repo, "init")
        token = self.approval_token(out)
        self.run_cli(repo, "init", "--apply", token)
        agents_after_init = agents.read_bytes()
        self.assertEqual(
            b"# Project agents\r\n\r\n- be nice\r\n" + b"\r\n"
            + FRESH_README_TRACKER_BLOCK_CRLF, agents_after_init)
        self.assertEqual(0o640, stat.S_IMODE(os.lstat(agents).st_mode))

        # RG-02: a profile reinstall appends its own managed block after
        # the tracker block; the tracker-written bytes and mode survive.
        self.run_installer(repo)
        agents_after_reinstall = agents.read_bytes()
        self.assertTrue(
            agents_after_reinstall.startswith(agents_after_init),
            "reinstall must preserve the tracker-written AGENTS.md bytes")
        self.assertEqual(0o640,
                         stat.S_IMODE(os.lstat(agents).st_mode))
        self.assertIn(FRESH_README_TRACKER_BLOCK_CRLF,
                      agents_after_reinstall)

        # A second reinstall is byte-stable (the rule block update case
        # reports unchanged and writes nothing).
        self.run_installer(repo)
        self.assertEqual(agents_after_reinstall, agents.read_bytes())

        # The activation survives the reinstall: valid, and a fresh init
        # preview is a no-op.
        outv, _ = self.run_cli(repo, "validate")
        self.assertIn("Activation: valid", outv)
        out, _ = self.run_cli(repo, "init")
        self.assertIn("No changes: the plan is already fully in place "
                      "(no-op).", out)


if __name__ == "__main__":
    unittest.main()
