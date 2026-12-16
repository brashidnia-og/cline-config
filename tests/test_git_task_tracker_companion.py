#!/usr/bin/env python3
"""Companion integrated fixtures for the optional git-task-tracker skill.

Proves the AC-10/AC-12/AC-13/RG-03 integrated flow end to end through the
real, offline subprocess CLIs: the complete optional package is copied into
a disposable isolated install directory, and only that copy runs against a
disposable repository whose tracker root is the custom path ``src`` with
ordinary code under ``src``. The flow initializes, adds a feature with an
explicit no-prerequisite declaration, takes it through the approved
requirements-ready lifecycle, gates a fresh (pins-less) preflight, records
an approved start, finalizes a canonical HANDOFF, publishes resume pins
through the companion, and resumes through the installed CLI.

Asserted along the way:
- no default ``product/work`` tree is ever created (the whole flow writes
  only under the activated custom root);
- a mismatched explicit context (manifest / tracker root / spec / a
  default-tree destination) refuses with a nonzero exit and writes nothing;
- pin and code drift under the custom root — untracked, staged, unstaged
  and committed code — each withholds the verified handoff (the custom
  root cannot hide a changed code file there);
- a checkpoint-only descendant commit, a fresh same-branch local clone and
  a cross-read legacy v1 record (RG-03) all stay usable;
- missing (legacy) pins and changed handoff/spec bytes withhold;
- a BLOCKED feature is informational (blocker and prior stage, no
  recommendation, successful exit).

Every case drives the real installed subprocess CLIs (``tracker.py`` and
``companion.py`` from the copied package) over disposable Git repositories
with a hermetic HOME (:class:`InitCliFixture`). Git commits happen only
inside those disposable fixtures; the cline-config source tree and all
concurrent user changes are never touched.

Run with:
    python -m unittest discover -s tests -p 'test_git_task_tracker_companion.py' -v
"""

import json
import os
import shutil
import subprocess
import sys
import types
import unittest
from pathlib import Path

from test_git_task_tracker_init import InitCliFixture, snapshot_tree

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "optional" / "git-task-tracker"

# The custom tracker root used throughout, plus ordinary code under it.
CUSTOM_ROOT = "src"
MANIFEST_REL = "src/tracker.json"
CODE_REL = "src/app.py"

FEATURE_ID = "FEATURE-COMPANION-FLOW"
FEATURE_SLUG = "companion-flow"

# The canonical lifecycle approval token: a UTC stamp, a dot and 64
# lowercase hex digest characters (author_lifecycle._TOKEN_RE).
LIFECYCLE_TOKEN_RE = (r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z"
                      r"\.[0-9a-f]{64}")


def draft_bytes(record_id):
    """The one draft shape ``add`` accepts: a v2 standalone DRAFT/BACKLOG
    feature carrying an explicit no-prerequisite declaration
    (``depends_on: []``); the tracker number is not prefilled."""
    lines = ["---",
             "requirements_schema_version: 2", "kind: feature",
             f"id: {record_id}", "requirements_status: DRAFT",
             "delivery_status: BACKLOG", "parent_product: none",
             "depends_on: []",
             "---", "", f"# Feature: {record_id}", "",
             "## Delivery tracking", "", "- **Current blocker:** None"]
    return ("\n".join(lines) + "\n").encode("utf-8")


# A compact canonical HANDOFF fixture following the builder's restart
# contract (build-state.md): why/where, done, pending, risks, how to
# continue and the integrity check. Its exact bytes are what the resume
# pins bind; the content itself is never executed.
HANDOFF_FIXTURE = (
    f"# HANDOFF: {FEATURE_ID}\n"
    "\n"
    "## Why/where\n"
    "- Repo: disposable companion fixture; branch: main\n"
    f"- Spec: src/requirements/<dated>-{FEATURE_SLUG}.md ({FEATURE_ID})\n"
    "\n"
    "## Done\n"
    "- Tracker initialized at the custom root src; feature added with an\n"
    "  explicit no-prerequisite declaration; requirements gate passed.\n"
    "\n"
    "## Pending\n"
    "- Continue implementation; owned files under src; acceptance per spec.\n"
    "\n"
    "## Risks\n"
    "- None unresolved.\n"
    "\n"
    "## How to continue\n"
    "- Re-read this handoff, STATE.md and the spec before editing.\n"
    "\n"
    "## Integrity check\n"
    "- Compare working tree, spec and branch SHA before any edit.\n"
)

# A legacy schema-v1 feature record for the RG-03 cross-read: real dated
# filename, v1 delivery spelling, a status history table. It carries no
# tracker_number so it never participates in the v2 allocation sequence.
LEGACY_V1_NAME = "20261101T000000Z-legacy-v1.md"
LEGACY_V1_RECORD = (
    "---\n"
    "requirements_schema_version: 1\n"
    "kind: feature\n"
    "id: FEATURE-LEGACY-V1\n"
    "requirements_status: READY\n"
    'delivery_status: "IN PROGRESS"\n'
    "parent_product: none\n"
    "depends_on: []\n"
    "---\n"
    "\n"
    "# Feature: Legacy v1\n"
    "\n"
    "## Delivery tracking\n"
    "\n"
    "- **Current blocker:** None\n"
    "\n"
    "### Status history\n"
    "\n"
    "| UTC timestamp | From | To | Actor | Evidence / reason |\n"
    "|---|---|---|---|---|\n"
    "| 2026-11-01T00:00:00Z | DEFINING | READY TO BUILD | fixture | v1 gate |\n"
    "| 2026-11-02T00:00:00Z | READY TO BUILD | IN PROGRESS | fixture | start |\n"
).encode("utf-8")


class CompanionFlowFixture(InitCliFixture):
    """Shared companion-flow helpers; the fixture base, not a TestCase."""

    # -- the isolated installed copy ------------------------------------

    def install_package(self):
        """Copy the entire optional package into a disposable isolated
        install directory (bytecode/cache dirs excluded) and return the
        installed scripts directory. Idempotent within one fixture; the
        install directory lives under the disposable temp base, never
        inside the cline-config source tree."""
        dest = self.base / "installed" / "git-task-tracker"
        scripts = dest / "scripts"
        if not scripts.is_dir():
            shutil.copytree(
                PACKAGE, dest,
                ignore=shutil.ignore_patterns("__pycache__", ".ruff_cache"))
        return scripts

    def run_installed(self, script, workspace, *args, stdin=b"", expected=0):
        """Run one installed-copy CLI (``tracker.py``/``companion.py``)
        offline against ``workspace``; assert the exit status."""
        scripts = self.install_package()
        env = dict(os.environ)
        env["GIT_OPTIONAL_LOCKS"] = "0"
        env["PYTHONPYCACHEPREFIX"] = str(self.base / "pycache")
        result = subprocess.run(
            (sys.executable, str(scripts / script), "--workspace",
             str(workspace), *args),
            cwd=str(workspace), env=env, capture_output=True, input=stdin)
        out = result.stdout.decode("utf-8", "replace")
        err = result.stderr.decode("utf-8", "replace")
        self.assertEqual(
            result.returncode, expected,
            f"{script} {' '.join(args)} in {workspace}: exit "
            f"{result.returncode} (expected {expected})\n"
            f"stdout:\n{out}\nstderr:\n{err}")
        return out, err

    # -- small output helpers -------------------------------------------

    @staticmethod
    def line_value(out, prefix):
        """The value of the first ``prefix``-headed line."""
        for line in out.splitlines():
            if line.startswith(prefix):
                return line[len(prefix):]
        raise AssertionError(f"no {prefix!r} line in output:\n{out}")

    def token(self, out):
        """The ``Approval:`` token of a preview (shape checked by the
        caller, which knows the command's token scheme)."""
        value = self.line_value(out, "Approval: ")
        self.assertTrue(value, "empty approval token")
        return value

    def context_args(self, spec_rel):
        """The explicit mediated context every companion subcommand
        requires (the canonical workspace-relative paths)."""
        return ["--manifest", MANIFEST_REL, "--tracker-root", CUSTOM_ROOT,
                "--spec", spec_rel]

    def assert_installed_refused(self, script, workspace, args, fragment,
                                 stdin=b""):
        """The installed CLI refuses with ``fragment`` on stderr (empty
        stdout, nonzero exit) and writes nothing to the worktree or Git."""
        tree_before = snapshot_tree(workspace)
        git_before = self.snapshot_git(workspace)
        out, err = self.run_installed(script, workspace, *args,
                                      stdin=stdin, expected=1)
        self.assertEqual(out, "")
        self.assertIn(fragment, err)
        self.assert_tree_equal(tree_before, snapshot_tree(workspace))
        self.assertEqual(git_before, self.snapshot_git(workspace))

    def assert_resume_withheld(self, repo, record_id, fragment):
        """``resume`` withholds the verified handoff (nonzero exit, a
        scoped diagnosis naming ``fragment``) and changes nothing."""
        tree_before = snapshot_tree(repo)
        git_before = self.snapshot_git(repo)
        out, _ = self.run_installed("tracker.py", repo, "resume", record_id,
                                    expected=1)
        self.assertIn("Verified handoff: withheld", out)
        self.assertIn(fragment, out)
        self.assert_tree_equal(tree_before, snapshot_tree(repo))
        self.assertEqual(git_before, self.snapshot_git(repo))
        return out

    # -- the integrated flow --------------------------------------------

    def seed_repo(self, name):
        """A disposable repo with ordinary code under the custom root."""
        repo = self.make_repo(name)
        code = repo / CODE_REL
        code.parent.mkdir(parents=True)
        code.write_text("def app():\n    return 1\n", encoding="utf-8")
        return repo

    def init_and_commit(self, repo):
        """Preview+apply ``init --root src``, then commit the code and the
        tracker scaffolding so activation/manifest/protocol/code are clean
        (never a drift source) when the resume pins are published."""
        out, _ = self.run_installed("tracker.py", repo, "init",
                                    "--root", CUSTOM_ROOT)
        token = self.token(out)
        self.run_installed("tracker.py", repo, "init", "--root", CUSTOM_ROOT,
                           "--apply", token)
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-qm", "base code + tracker scaffolding")

    def add_feature(self, repo, record_id=FEATURE_ID, slug=FEATURE_SLUG):
        """Preview+apply ``add``; return the workspace-relative spec path."""
        draft = draft_bytes(record_id)
        out, _ = self.run_installed("tracker.py", repo, "add",
                                    "--slug", slug, stdin=draft)
        token = self.token(out)
        out, _ = self.run_installed("tracker.py", repo, "add",
                                    "--apply", token, stdin=draft)
        return self.line_value(out, "Destination: ")

    def lifecycle_ready(self, repo, ctx):
        """Preview+apply the companion requirements-ready lifecycle with
        an explicit no-release decision."""
        args = ["lifecycle", "ready", *ctx,
                "--actor", "companion-fixture",
                "--reason", "requirements gate passed",
                "--next-action", "start development",
                "--release-required", "false"]
        out, _ = self.run_installed("companion.py", repo, *args)
        token = self.token(out)
        self.assertRegex(token, LIFECYCLE_TOKEN_RE)
        self.run_installed("companion.py", repo, *args, "--apply", token)

    def start_development(self, repo, record_id):
        """Preview+apply the approved start (READY FOR DEVELOPMENT ->
        IN DEVELOPMENT) with the strict stdin request."""
        request = json.dumps({"actor": "companion-fixture",
                              "reason": "starting development",
                              "next_action": "implement"}).encode("utf-8")
        out, _ = self.run_installed("tracker.py", repo, "status", record_id,
                                    "--to", "IN DEVELOPMENT", stdin=request)
        token = self.token(out)
        self.run_installed("tracker.py", repo, "status", record_id,
                           "--to", "IN DEVELOPMENT", "--apply", token,
                           stdin=request)

    def write_handoff(self, repo, record_id):
        """Finalize the canonical HANDOFF fixture under the run
        directory; return its workspace-relative path."""
        run_dir = repo / CUSTOM_ROOT / "build-runs" / record_id
        run_dir.mkdir(parents=True, exist_ok=True)
        handoff_rel = f"{CUSTOM_ROOT}/build-runs/{record_id}/HANDOFF.md"
        (repo / handoff_rel).write_text(HANDOFF_FIXTURE, encoding="utf-8")
        return handoff_rel

    def build_flow(self, name, record_id=FEATURE_ID, slug=FEATURE_SLUG):
        """Run the complete integrated flow through published pins and
        return a namespace of the resulting paths/identities."""
        repo = self.seed_repo(name)
        self.init_and_commit(repo)
        spec_rel = self.add_feature(repo, record_id, slug)
        ctx = self.context_args(spec_rel)
        self.lifecycle_ready(repo, ctx)
        self.start_development(repo, record_id)
        handoff_rel = self.write_handoff(repo, record_id)
        out, _ = self.run_installed("companion.py", repo, "publish-pins", *ctx)
        self.assertIn(f"Resume pins: {CUSTOM_ROOT}/build-runs/{record_id}/"
                      "resume_pins.json", out)
        pinned_head = self.git(repo, "rev-parse",
                               "HEAD").stdout.decode().strip()
        return types.SimpleNamespace(
            repo=repo, record_id=record_id, spec_rel=spec_rel, ctx=ctx,
            run_dir_rel=f"{CUSTOM_ROOT}/build-runs/{record_id}",
            handoff_rel=handoff_rel,
            pins_rel=f"{CUSTOM_ROOT}/build-runs/{record_id}/resume_pins.json",
            branch="main", pinned_head=pinned_head)


class CompanionFlowTests(CompanionFlowFixture, unittest.TestCase):
    """The AC-10/12/13/RG-03 integrated flow and its boundaries."""

    def test_installed_copy_custom_root_flow_resume(self):
        """AC-10/12/13: the installed copy alone drives the full custom-root
        flow; every read stays pure; only the custom root is written."""
        repo = self.seed_repo("companion-flow")
        # -- AC-13: the installed copy is isolated from the cline-config
        #    source tree; only it runs (cwd is the disposable repo, and the
        #    script path lives under the temp base, never under ROOT).
        scripts = self.install_package()
        self.assertTrue(str(scripts).startswith(str(self.base) + os.sep))
        self.assertFalse(str(scripts).startswith(str(ROOT) + os.sep))
        # -- init at the custom root, then commit code + scaffolding ----
        tree_before = snapshot_tree(repo)
        git_before = self.snapshot_git(repo)
        out, _ = self.run_installed("tracker.py", repo, "init",
                                    "--root", CUSTOM_ROOT)
        init_token = self.token(out)
        self.run_installed("tracker.py", repo, "init", "--root", CUSTOM_ROOT,
                           "--apply", init_token)
        self.assertFalse((repo / "product").exists())
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-qm", "base code + tracker scaffolding")
        self.assertTrue((repo / MANIFEST_REL).is_file())
        self.assertTrue((repo / "AGENTS.md").is_file())

        # -- add with an explicit no-prerequisite declaration -----------
        spec_rel = self.add_feature(repo)
        self.assertTrue((repo / spec_rel).is_file())
        self.assertFalse((repo / "product").exists())
        ctx = self.context_args(spec_rel)

        # -- approved requirements-ready lifecycle ---------------------
        self.lifecycle_ready(repo, ctx)
        record_bytes = (repo / spec_rel).read_bytes()
        self.assertIn(b"requirements_status: READY", record_bytes)
        self.assertIn(b"delivery_status: READY FOR DEVELOPMENT", record_bytes)

        # -- AC-10: a fresh preflight with no pins gates the build, and
        #    it is a pure read (nothing written, staged or committed).
        tree_before = snapshot_tree(repo)
        git_before = self.snapshot_git(repo)
        out, _ = self.run_installed("companion.py", repo, "preflight", *ctx)
        self.assertIn("Delivery status: READY FOR DEVELOPMENT", out)
        self.assertIn(f"Run directory: {CUSTOM_ROOT}/build-runs/"
                      f"{FEATURE_ID}", out)
        self.assert_tree_equal(tree_before, snapshot_tree(repo))
        self.assertEqual(git_before, self.snapshot_git(repo))

        # -- AC-10: ``next`` lists the eligible feature and stays pure.
        tree_before = snapshot_tree(repo)
        git_before = self.snapshot_git(repo)
        out, _ = self.run_installed("tracker.py", repo, "next")
        self.assertIn("eligible", out)
        self.assertIn(spec_rel, out)
        self.assertIn("Eligible candidates: 1", out)
        self.assert_tree_equal(tree_before, snapshot_tree(repo))
        self.assertEqual(git_before, self.snapshot_git(repo))

        # -- approved start --------------------------------------------
        self.start_development(repo, FEATURE_ID)
        self.assertIn(b"delivery_status: IN DEVELOPMENT",
                      (repo / spec_rel).read_bytes())

        # -- finalize the handoff and publish the pins -----------------
        self.write_handoff(repo, FEATURE_ID)
        self.assertTrue((repo / CUSTOM_ROOT / "build-runs" / FEATURE_ID /
                         "HANDOFF.md").is_file())
        out, _ = self.run_installed("companion.py", repo, "publish-pins", *ctx)
        self.assertIn(f"Resume pins: {CUSTOM_ROOT}/build-runs/{FEATURE_ID}/"
                      "resume_pins.json", out)
        pins_path = repo / CUSTOM_ROOT / "build-runs" / FEATURE_ID / \
            "resume_pins.json"
        self.assertTrue(pins_path.is_file())
        pins = json.loads(pins_path.read_bytes())
        self.assertEqual(FEATURE_ID, pins["feature_id"])
        self.assertEqual(spec_rel, pins["spec_path"])
        self.assertEqual("main", pins["branch"])

        # -- AC-12: resume through the installed CLI offers the verified
        #    handoff (pure read; names the mediated destinations).
        head = self.git(repo, "rev-parse",
                        "HEAD").stdout.decode().strip()
        tree_before = snapshot_tree(repo)
        git_before = self.snapshot_git(repo)
        out, _ = self.run_installed("tracker.py", repo, "resume", FEATURE_ID)
        self.assertIn("Verified handoff: available", out)
        self.assertIn(f"Manifest:     {MANIFEST_REL}", out)
        self.assertIn("Tracker root: src", out)
        self.assertIn(f"Spec:         {spec_rel}", out)
        self.assertIn("Branch:       main", out)
        self.assertIn(f"Commit:       {head}", out)
        self.assertIn("Dependency eligibility: verified", out)
        self.assert_tree_equal(tree_before, snapshot_tree(repo))
        self.assertEqual(git_before, self.snapshot_git(repo))

        # -- AC-13/RG-03: the whole flow wrote only under src; no default
        #    tree exists anywhere.
        self.assertFalse((repo / "product").exists())
        self.assertFalse((repo / "product" / "work").exists())

    def test_mismatched_context_refuses_without_writes(self):
        """AC-13: a mismatched explicit destination/context refuses with a
        nonzero exit and creates no default tree or other write."""
        flow = self.build_flow("companion-mismatch")
        repo = flow.repo
        # A wrong tracker root (the default tree, never activated).
        self.assert_installed_refused(
            "companion.py", repo,
            ["check-context", "--manifest", MANIFEST_REL,
             "--tracker-root", "product/work", "--spec", flow.spec_rel],
            "tracker root does not match")
        # A manifest that is not the activation's manifest.
        self.assert_installed_refused(
            "companion.py", repo,
            ["check-context", "--manifest", "product/work/tracker.json",
             "--tracker-root", CUSTOM_ROOT, "--spec", flow.spec_rel],
            "manifest does not match")
        # A spec that resolves to no inventory record.
        self.assert_installed_refused(
            "companion.py", repo,
            ["check-context", *self.context_args(
                "src/requirements/20991231T000000Z-nowhere.md")],
            "does not resolve to a unique inventory record")
        # A preflight on the mismatched destination also refuses.
        self.assert_installed_refused(
            "companion.py", repo,
            ["preflight", "--manifest", MANIFEST_REL,
             "--tracker-root", "product/work", "--spec", flow.spec_rel],
            "tracker root does not match")
        # No default tree was created by any rejected destination.
        self.assertFalse((repo / "product").exists())

    def test_pin_and_code_drift_refusals(self):
        """AC-12: untracked/staged/unstaged/committed code under the custom
        root withholds the verified handoff; the custom root cannot hide a
        changed code file there."""
        flow = self.build_flow("companion-drift")
        repo = flow.repo
        code = repo / CODE_REL
        original_code = code.read_bytes()
        drift = repo / "src" / "drift.py"

        # Untracked code under the custom root.
        with self.subTest(case="untracked"):
            drift.write_text("x = 1\n", encoding="utf-8")
            try:
                out = self.assert_resume_withheld(
                    repo, flow.record_id, "not a recognized tracker artifact")
                self.assertIn("src/drift.py", out)
                self.assertIn("untracked", out)
            finally:
                drift.unlink()

        # Staged code under the custom root.
        with self.subTest(case="staged"):
            drift.write_text("x = 1\n", encoding="utf-8")
            self.git(repo, "add", "src/drift.py")
            try:
                out = self.assert_resume_withheld(
                    repo, flow.record_id, "not a recognized tracker artifact")
                self.assertIn("src/drift.py", out)
                self.assertIn("staged", out)
            finally:
                self.git(repo, "reset", "-q", "--", "src/drift.py")
                drift.unlink()

        # Unstaged change to committed code under the custom root.
        with self.subTest(case="unstaged"):
            code.write_text("def app():\n    return 2\n", encoding="utf-8")
            try:
                out = self.assert_resume_withheld(
                    repo, flow.record_id, "not a recognized tracker artifact")
                self.assertIn(CODE_REL, out)
                self.assertIn("unstaged", out)
            finally:
                code.write_bytes(original_code)

        # Committed code drift: the pinned commit stays an ancestor, but the
        # committed tree difference touches a non-artifact path.
        with self.subTest(case="committed"):
            drifted = self.build_flow("companion-drift-committed")
            drifted_code = drifted.repo / CODE_REL
            drifted_code.write_text("def app():\n    return 3\n",
                                    encoding="utf-8")
            self.git(drifted.repo, "add", "-A")
            self.git(drifted.repo, "commit", "-qm", "committed code drift")
            out = self.assert_resume_withheld(
                drifted.repo, drifted.record_id,
                "not a recognized tracker artifact")
            self.assertIn(CODE_REL, out)
            self.assertIn("committed", out)

    def test_checkpoint_only_descendant_allowed(self):
        """AC-12: a commit that changes only a recognized checkpoint file
        advances HEAD past the pinned commit but still verifies."""
        flow = self.build_flow("companion-checkpoint")
        repo = flow.repo
        state_rel = f"{flow.run_dir_rel}/STATE.md"
        (repo / state_rel).write_text("# State\n\ncheckpoint-only commit\n",
                                      encoding="utf-8")
        self.git(repo, "add", state_rel)
        self.git(repo, "commit", "-qm", "checkpoint-only descendant")
        # HEAD advanced past the pinned commit; the pinned commit is still
        # an ancestor and the only committed difference is a checkpoint.
        new_head = self.git(repo, "rev-parse",
                            "HEAD").stdout.decode().strip()
        self.assertNotEqual(flow.pinned_head, new_head)
        out, _ = self.run_installed("tracker.py", repo, "resume",
                                    flow.record_id)
        self.assertIn("Verified handoff: available", out)
        self.assertIn(f"Commit:       {flow.pinned_head}", out)

    def test_fresh_same_branch_local_clone_allowed(self):
        """AC-12: a fresh same-branch local clone of the published state
        still verifies the handoff."""
        flow = self.build_flow("companion-clone")
        repo = flow.repo
        # Commit the published checkpoint artifacts (all recognized
        # tracker artifacts) so a local clone carries them.
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-qm", "published checkpoint artifacts")
        clone = self.base / "clone"
        self.git(self.base, "clone", "-q", str(repo), str(clone))
        self.assertEqual("main", self.git(
            clone, "symbolic-ref", "--short", "HEAD").stdout.decode().strip())
        out, _ = self.run_installed("tracker.py", clone, "resume",
                                    flow.record_id)
        self.assertIn("Verified handoff: available", out)
        self.assertIn(f"Commit:       {flow.pinned_head}", out)

    def test_legacy_and_changed_bytes_withheld(self):
        """AC-12: missing (legacy) pins and changed handoff/spec bytes each
        withhold the verified handoff."""
        flow = self.build_flow("companion-withheld")
        repo = flow.repo
        pins_path = repo / flow.pins_rel
        handoff_path = repo / flow.handoff_rel
        spec_path = repo / flow.spec_rel
        pins_bytes = pins_path.read_bytes()
        handoff_bytes = handoff_path.read_bytes()
        spec_bytes = spec_path.read_bytes()

        # Legacy handoff with no pins: readable but not verifiable.
        with self.subTest(case="legacy-pins-missing"):
            pins_path.unlink()
            try:
                out = self.assert_resume_withheld(
                    repo, flow.record_id, "resume pins are missing")
                self.assertIn("legacy handoff is readable", out)
            finally:
                pins_path.write_bytes(pins_bytes)

        # Changed handoff bytes: the pinned handoff digest no longer matches.
        with self.subTest(case="changed-handoff"):
            handoff_path.write_bytes(handoff_bytes + b"\nEdited.\n")
            try:
                out = self.assert_resume_withheld(
                    repo, flow.record_id, "'handoff_sha256' does not match")
            finally:
                handoff_path.write_bytes(handoff_bytes)

        # Changed spec bytes: the pinned spec digest no longer matches.
        with self.subTest(case="changed-spec"):
            spec_path.write_bytes(
                spec_bytes.replace(
                    b"# Feature: FEATURE-COMPANION-FLOW",
                    b"# Feature: FEATURE-COMPANION-FLOW (edited)"))
            try:
                out = self.assert_resume_withheld(
                    repo, flow.record_id, "'spec_sha256' does not match")
            finally:
                spec_path.write_bytes(spec_bytes)

    def test_blocked_feature_informational(self):
        """AC-12: a BLOCKED feature is informational — the blocker and prior
        stage are shown, no recommendation is offered, exit stays success."""
        repo = self.seed_repo("companion-blocked")
        self.init_and_commit(repo)
        spec_rel = self.add_feature(repo, "FEATURE-BLOCKED-FLOW",
                                    "blocked-flow")
        ctx = self.context_args(spec_rel)
        self.lifecycle_ready(repo, ctx)
        request = json.dumps({"actor": "companion-fixture",
                              "reason": "waiting on a gate",
                              "next_action": "unblock then continue",
                              "blocker": "external review pending",
                              "owner": "companion-fixture",
                              "unblocking_criterion": "review resolved"}
                             ).encode("utf-8")
        out, _ = self.run_installed("tracker.py", repo, "status",
                                    "FEATURE-BLOCKED-FLOW", "--to", "BLOCKED",
                                    stdin=request)
        token = self.token(out)
        self.run_installed("tracker.py", repo, "status", "FEATURE-BLOCKED-FLOW",
                           "--to", "BLOCKED", "--apply", token, stdin=request)
        tree_before = snapshot_tree(repo)
        git_before = self.snapshot_git(repo)
        out, _ = self.run_installed("tracker.py", repo, "resume",
                                    "FEATURE-BLOCKED-FLOW")
        self.assertIn("Delivery: BLOCKED", out)
        self.assertIn("Current blocker: external review pending", out)
        self.assertIn("Blocked prior stage: READY FOR DEVELOPMENT", out)
        self.assertIn("Verified handoff: withheld - delivery status is "
                      "BLOCKED", out)
        self.assertNotIn("Verified handoff: available", out)
        self.assert_tree_equal(tree_before, snapshot_tree(repo))
        self.assertEqual(git_before, self.snapshot_git(repo))

    def test_legacy_v1_record_cross_read_without_migration(self):
        """RG-03: a legacy v1 record stays readable and unmodified beside a
        newly created tracker record; no migration, no second tree."""
        repo = self.seed_repo("companion-legacy")
        self.init_and_commit(repo)
        legacy_rel = f"{CUSTOM_ROOT}/requirements/{LEGACY_V1_NAME}"
        (repo / legacy_rel).write_bytes(LEGACY_V1_RECORD)
        # A newly created tracker record through the real CLI.
        spec_rel = self.add_feature(repo)
        # The v1 record's bytes are untouched (no implicit migration).
        self.assertEqual(LEGACY_V1_RECORD, (repo / legacy_rel).read_bytes())
        self.assertIn(b"requirements_schema_version: 1",
                      (repo / legacy_rel).read_bytes())
        out, _ = self.run_installed("tracker.py", repo, "list")
        self.assertIn(legacy_rel, out)
        self.assertIn(spec_rel, out)
        # Both records coexist under the custom root; no default tree.
        self.assertFalse((repo / "product").exists())


if __name__ == "__main__":
    unittest.main()
