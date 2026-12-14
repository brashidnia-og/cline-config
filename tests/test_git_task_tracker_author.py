#!/usr/bin/env python3
"""Durable author-workflow fixtures for the optional git-task-tracker
skill: the AC-19 allocation sequence, the AC-20 additive backfill and
the AC-21 recoverable feature-to-epic link.

Three bounded fixture classes, each over disposable Git repositories
with a hermetic HOME (:class:`InitCliFixture`) and the real, offline
subprocess CLIs (``tracker.py`` / ``companion.py``) plus in-process
plan/apply APIs with an injected :meth:`Workspace.publish` failure:

* :class:`AllocationSequenceTests` (AC-19): the real companion+tracker
  CLIs allocate a starting product, an epic and a feature in one
  increasing tracker-number sequence; exact replays of each approval
  report the same item and number and stay pure; a closed feature keeps
  its number while the sequence continues past it; and an independent
  number collision refuses a new allocation naming the conflicting
  paths.
* :class:`BackfillInterruptionTests` (AC-20): an explicit v1 backfill
  previews only the selected records' additive ``tracker_number`` bytes
  (no schema migration, no default-root change), a canceled preview is
  pure, an injected failure after one published file leaves a partial
  backfill whose exact replay continues the same approved mapping, and
  a changed file or a used number refuses without re-allocating (the
  user's bytes survive).
* :class:`EpicLinkRecoveryTests` (AC-21): the real approved link
  preview carries both records; an injected failure after the feature
  parent publication leaves the partial association dependency-
  ineligible (``next`` blocks it); the unchanged exact replay completes
  only the missing PRD row; and an intervening PRD edit is preserved
  and refuses the stale replay (a fresh preview is required).

Every case asserts its exit status / returned flags and compares
byte/mode/mtime working-tree snapshots (plus the repository's Git
metadata where a CLI runs); previews and refusals leave every snapshot
untouched. No sleeps, no threads: contention and interruption are
modeled deterministically (plan-before-apply and an injected publish
failure). The cline-config source tree and all concurrent user changes
are never touched.

Run with:
    python -m unittest discover -s tests -p 'test_git_task_tracker_author.py' -v
"""

import importlib.util
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from test_git_task_tracker_init import InitCliFixture, snapshot_tree

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "optional" / "git-task-tracker" / "scripts"
TRACKER = SCRIPTS / "tracker.py"
COMPANION = SCRIPTS / "companion.py"

# The default tracker root and its manifest (the activation chain names
# exactly these; the companion subcommands require them explicitly).
DEFAULT_ROOT = "product/work"
MANIFEST_REL = "product/work/tracker.json"

# In-process loads: each sibling is registered under its plain name so
# the package's sibling imports resolve to these very module objects (one
# TrackerError class); the prior sys.modules state is restored and
# bytecode writes are suppressed (the package lives in the worktree).
# The load order is the sibling-import dependency order.
_IN_PROCESS_MODULES = (
    "workspace", "tracking", "records", "product_index", "graph",
    "activation", "identity", "status_write", "eligibility",
    "resume_drift", "resume_pins", "draft", "build_context",
    "backfill", "epic_link")
_prev_dont_write_bytecode = sys.dont_write_bytecode
_saved_modules = {name: sys.modules.get(name)
                  for name in _IN_PROCESS_MODULES}
sys.dont_write_bytecode = True
_loaded = {}
try:
    def _load(name):
        spec = importlib.util.spec_from_file_location(
            name, SCRIPTS / f"{name}.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
        _loaded[name] = mod
        return mod

    workspace_mod = _load("workspace")
    for _name in _IN_PROCESS_MODULES[1:]:
        _load(_name)
finally:
    sys.dont_write_bytecode = _prev_dont_write_bytecode
    for _name, _saved in _saved_modules.items():
        if _saved is None:
            sys.modules.pop(_name, None)
        else:
            sys.modules[_name] = _saved

TrackerError = workspace_mod.TrackerError
Workspace = workspace_mod.Workspace
# The in-process entry points, bound from the loaded module objects (the
# loaded siblings keep working after the sys.modules restore because
# their own globals reference these very objects).
plan_backfill = _loaded["backfill"].plan_backfill
apply_backfill = _loaded["backfill"].apply_backfill
plan_link = _loaded["epic_link"].plan_link
apply_link = _loaded["epic_link"].apply_link


# -- fixture document bytes --------------------------------------------

def product_draft_bytes(record_id):
    """A new standalone v2 product draft: DRAFT/BACKLOG, a parseable
    (empty) PRD Feature index and no epic rows — the only shape
    ``add-product`` accepts."""
    lines = ["---",
             "requirements_schema_version: 2", "kind: product",
             f"id: {record_id}", "requirements_status: DRAFT",
             "delivery_status: BACKLOG", "parent_product: none",
             "---", "", f"# Product: {record_id}", "",
             "### Feature index", "",
             "| Feature ID | Requirements path | Depends on | Status |",
             "|---|---|---|---|", "",
             "## Delivery tracking", "", "- **Current blocker:** None"]
    return ("\n".join(lines) + "\n").encode("utf-8")


def feature_draft_bytes(record_id, depends_on=None, number=None):
    """A new standalone v2 feature draft (DRAFT/BACKLOG); ``depends_on``
    None keeps the declaration absent, ``()``/a tuple is the explicit
    declaration. ``number`` adds an explicit ``tracker_number`` (used for
    the independent-collision record)."""
    lines = ["---",
             "requirements_schema_version: 2", "kind: feature",
             f"id: {record_id}", "requirements_status: DRAFT",
             "delivery_status: BACKLOG", "parent_product: none"]
    if depends_on is not None:
        lines.append("depends_on: " +
                     ("[]" if not depends_on
                      else "[" + ", ".join(depends_on) + "]"))
    if number is not None:
        lines.append(f"tracker_number: {number}")
    lines += ["---", "", f"# Feature: {record_id}", "",
              "## Delivery tracking", "", "- **Current blocker:** None"]
    return ("\n".join(lines) + "\n").encode("utf-8")


# A legacy schema-v1 feature (no tracker_number): the backfill must number
# it additively without upgrading its schema version.
LEGACY_V1_BYTES = (
    "---\n"
    "requirements_schema_version: 1\n"
    "kind: feature\n"
    "id: FEATURE-LEGACY\n"
    "requirements_status: DRAFT\n"
    "delivery_status: DEFINING\n"
    "parent_product: none\n"
    "---\n"
    "\n"
    "# Feature: Legacy\n"
    "\n"
    "## Delivery tracking\n"
    "\n"
    "- **Current blocker:** None\n"
).encode("utf-8")

# A second unnumbered v2 feature for the multi-record backfill.
SECOND_V2_BYTES = (
    "---\n"
    "requirements_schema_version: 2\n"
    "kind: feature\n"
    "id: FEATURE-SECOND\n"
    "requirements_status: DRAFT\n"
    "delivery_status: BACKLOG\n"
    "parent_product: none\n"
    "---\n"
    "\n"
    "# Feature: Second\n"
    "\n"
    "## Delivery tracking\n"
    "\n"
    "- **Current blocker:** None\n"
).encode("utf-8")

# The AC-21 product PRD: schema v2, requirements READY (a valid parent
# for an eligible linked feature), an empty Feature index (the link
# appends the first row), an Epic index holding epic #1 and the delivery
# section.
LINK_PRODUCT_REL = "product/work/requirements/20260101T000000Z-link-product.md"
LINK_FEATURE_REL = "product/work/requirements/20260102T000000Z-linked-feature.md"
LINK_PRODUCT_BYTES = (
    "---\n"
    "requirements_schema_version: 2\n"
    "kind: product\n"
    "id: PRODUCT-LINK\n"
    "requirements_status: READY\n"
    "delivery_status: IN DEVELOPMENT\n"
    "parent_product: none\n"
    "---\n"
    "\n"
    "# Product: Link fixture\n"
    "\n"
    "### Feature index\n"
    "\n"
    "| Feature ID | Requirements path | Depends on | Status |\n"
    "|---|---|---|---|\n"
    "\n"
    "### Epic index\n"
    "\n"
    "| ID | Title | Goal |\n"
    "|---|---|---|\n"
    "| 1 | Core epic | Ship the core |\n"
    "\n"
    "## Delivery tracking\n"
    "\n"
    "- **Current blocker:** None\n"
).encode("utf-8")
# The AC-21 feature: READY / READY FOR DEVELOPMENT, standalone, explicit
# empty dependency declaration and an explicit no-release decision, so it
# is otherwise eligible once the link is complete.
LINK_FEATURE_BYTES = (
    "---\n"
    "requirements_schema_version: 2\n"
    "kind: feature\n"
    "id: FEATURE-LINKED\n"
    "requirements_status: READY\n"
    "delivery_status: READY FOR DEVELOPMENT\n"
    "parent_product: none\n"
    "depends_on: []\n"
    "release_required: false\n"
    "---\n"
    "\n"
    "# Feature: Linked\n"
    "\n"
    "## Delivery tracking\n"
    "\n"
    "- **Current blocker:** None\n"
).encode("utf-8")


class AuthorFixture(InitCliFixture):
    """Shared author-workflow helpers; the fixture base, not a TestCase."""

    # -- the real CLIs (tracker + companion) ---------------------------

    def _run_script(self, script, workspace, *args, stdin=b"", expected=0):
        """Run one package CLI offline against ``workspace`` with the
        given stdin bytes; assert the exit status."""
        env = dict(os.environ)
        env["GIT_OPTIONAL_LOCKS"] = "0"
        result = subprocess.run(
            (sys.executable, str(script), "--workspace",
             str(workspace), *args),
            cwd=str(workspace), env=env, capture_output=True, input=stdin)
        out = result.stdout.decode("utf-8", "replace")
        err = result.stderr.decode("utf-8", "replace")
        self.assertEqual(
            result.returncode, expected,
            f"{script.name} {' '.join(args)} in {workspace}: exit "
            f"{result.returncode} (expected {expected})\n"
            f"stdout:\n{out}\nstderr:\n{err}")
        return out, err

    def run_tracker(self, workspace, *args, stdin=b"", expected=0):
        """The real tracker CLI with stdin bytes (the draft/request)."""
        return self._run_script(TRACKER, workspace, *args, stdin=stdin,
                                expected=expected)

    def run_companion(self, workspace, *args, stdin=b"", expected=0):
        """The real companion CLI with stdin bytes (the draft)."""
        return self._run_script(COMPANION, workspace, *args, stdin=stdin,
                                expected=expected)

    # -- small output helpers ------------------------------------------

    def output_line(self, out, prefix):
        """The value of the first ``prefix``-headed line."""
        for line in out.splitlines():
            if line.startswith(prefix):
                return line[len(prefix):]
        self.fail(f"no {prefix!r} line in output:\n{out}")

    def token(self, out):
        """The ``Approval:`` token of a preview (the apply step is the
        authority on its shape; this only extracts it)."""
        value = self.output_line(out, "Approval: ")
        self.assertTrue(value, "empty approval token")
        return value

    def context_args(self, spec_rel=None):
        """The explicit mediated context the companion subcommands
        require (the canonical workspace-relative manifest/root)."""
        args = ["--manifest", MANIFEST_REL, "--tracker-root", DEFAULT_ROOT]
        if spec_rel is not None:
            args += ["--spec", spec_rel]
        return args

    # -- seeding --------------------------------------------------------

    def seed_docs(self, name, docs):
        """A disposable repo with the given workspace-relative record
        documents (valid records only), committed, then activated with a
        default-root ``init``; returns the repo."""
        repo = self.make_repo(name)
        target = repo / DEFAULT_ROOT / "requirements"
        target.mkdir(parents=True)
        for rel, data in docs.items():
            (repo / rel).write_bytes(data)
        self.commit_all(repo)
        out, _ = self.run_cli(repo, "init")
        self.run_cli(repo, "init", "--apply", self.token(out))
        return repo

    def workspace(self, repo):
        """An in-process :class:`Workspace` over the disposable repo."""
        return Workspace(str(repo))

    # -- failure injection ---------------------------------------------

    def publish_then_raise(self, message):
        """A ``Workspace.publish`` stand-in that performs the real
        compare-and-swap publication and then raises ``message`` on
        return — the deterministic "response lost after the first file
        published" interruption (no threads, no sleeps)."""
        real_publish = Workspace.publish

        def publish_then_raise_method(ws_self, path, expected, data):
            real_publish(ws_self, path, expected, data)
            raise TrackerError(message)

        return mock.patch.object(Workspace, "publish",
                                 publish_then_raise_method)


class AllocationSequenceTests(AuthorFixture, unittest.TestCase):
    """AC-19: the one increasing tracker-number sequence across kinds,
    exact replays, number retention on close and collision refusal."""

    def assert_replay_pure(self, repo, run, args, stdin, number_line):
        """One exact replay: the same approval reports the already-
        recorded result and the same number, and the whole working tree
        plus the repository's Git metadata stay untouched."""
        tree_before = snapshot_tree(repo)
        git_before = self.snapshot_git(repo)
        out, _ = run(repo, *args, stdin=stdin)
        self.assertIn("Already recorded: the exact approved result "
                      "exists; nothing was written (replay).", out)
        self.assertIn(number_line, out)
        self.assert_tree_equal(tree_before, snapshot_tree(repo))
        self.assertEqual(git_before, self.snapshot_git(repo))

    def test_allocation_sequence_product_epic_feature_and_replay(self):
        repo = self.make_repo("author-alloc")
        self.commit_all(repo)
        out, _ = self.run_cli(repo, "init")
        self.run_cli(repo, "init", "--apply", self.token(out))

        # -- product #1 through the companion CLI ----------------------
        product_draft = product_draft_bytes("PRODUCT-ALLOC")
        out, _ = self.run_companion(
            repo, "add-product", *self.context_args(),
            "--slug", "alloc-product", stdin=product_draft)
        self.assertIn("Tracker number: #1", out)
        self.assertIn("Record ID: PRODUCT-ALLOC", out)
        product_rel = self.output_line(out, "Destination: ")
        product_token = self.token(out)
        self.assertIn("Preview only; nothing was written.", out)
        out, _ = self.run_companion(
            repo, "add-product", *self.context_args(),
            "--apply", product_token, stdin=product_draft)
        self.assertIn("Added locally; nothing is staged or committed.", out)
        self.assertIn("Tracker number: #1", out)
        self.assertIn(b"tracker_number: 1",
                      (repo / product_rel).read_bytes())
        # Exact replay of the product approval, before any later edit
        # touches the product file (same item, same number, pure).
        self.assert_replay_pure(
            repo, self.run_companion,
            ("add-product", *self.context_args(),
             "--apply", product_token),
            product_draft, "Tracker number: #1")

        # -- epic #2 (the shared sequence spans the product number) -----
        out, _ = self.run_companion(
            repo, "add-epic", *self.context_args(product_rel),
            "--title", "Core epic", "--goal", "Ship the core")
        self.assertIn("Epic number: #2", out)
        epic_token = self.token(out)
        out, _ = self.run_companion(
            repo, "add-epic", *self.context_args(product_rel),
            "--title", "Core epic", "--goal", "Ship the core",
            "--apply", epic_token)
        self.assertIn("Added locally; nothing is staged or committed.", out)
        self.assertIn("Epic number: #2", out)
        self.assertIn(b"| 2 | Core epic | Ship the core |",
                      (repo / product_rel).read_bytes())
        self.assert_replay_pure(
            repo, self.run_companion,
            ("add-epic", *self.context_args(product_rel),
             "--title", "Core epic", "--goal", "Ship the core",
             "--apply", epic_token),
            b"", "Epic number: #2")

        # -- feature #3 through the tracker CLI ------------------------
        feature_draft = feature_draft_bytes("FEATURE-ALLOC",
                                            depends_on=())
        out, _ = self.run_tracker(repo, "add", "--slug", "alloc-feature",
                              stdin=feature_draft)
        self.assertIn("Tracker number: #3", out)
        feature_rel = self.output_line(out, "Destination: ")
        feature_token = self.token(out)
        out, _ = self.run_tracker(repo, "add", "--apply", feature_token,
                              stdin=feature_draft)
        self.assertIn("Added locally; nothing is staged or committed.", out)
        self.assertIn("Tracker number: #3", out)
        self.assertIn(b"tracker_number: 3",
                      (repo / feature_rel).read_bytes())
        self.assert_replay_pure(
            repo, self.run_tracker,
            ("add", "--apply", feature_token),
            feature_draft, "Tracker number: #3")

        # One increasing sequence across kinds: product #1 < epic #2 <
        # feature #3 (the numbers never restart per kind).

    def test_close_keeps_number_sequence_continues_and_collision_refuses(
            self):
        repo = self.make_repo("author-close")
        self.commit_all(repo)
        out, _ = self.run_cli(repo, "init")
        self.run_cli(repo, "init", "--apply", self.token(out))
        feature_draft = feature_draft_bytes("FEATURE-CLOSE",
                                            depends_on=())
        out, _ = self.run_tracker(repo, "add", "--slug", "close-feature",
                              stdin=feature_draft)
        self.assertIn("Tracker number: #1", out)
        feature_rel = self.output_line(out, "Destination: ")
        self.run_tracker(repo, "add", "--apply", self.token(out),
                     stdin=feature_draft)

        # -- close the feature through the companion lifecycle ----------
        close_args = ["lifecycle", "close", *self.context_args(feature_rel),
                      "--actor", "author-fixture",
                      "--reason", "no longer needed",
                      "--next-action", "archive"]
        out, _ = self.run_companion(repo, *close_args)
        close_token = self.token(out)
        self.run_companion(repo, *close_args, "--apply", close_token)
        closed_bytes = (repo / feature_rel).read_bytes()
        # The closed record keeps its tracker number and its dependency
        # declaration; the delivery status moves to CLOSED and exactly
        # one history row is appended (prior bytes preserved).
        self.assertIn(b"tracker_number: 1", closed_bytes)
        self.assertIn(b"depends_on: []", closed_bytes)
        self.assertIn(b"delivery_status: CLOSED", closed_bytes)
        self.assertNotIn(b"tracker_number: 2", closed_bytes)
        self.assertNotIn(b"### Status history", feature_draft)
        self.assertIn(b"### Status history", closed_bytes)
        self.assertIn(b"author-fixture", closed_bytes)

        # -- the sequence continues past the closed number -------------
        next_draft = feature_draft_bytes("FEATURE-AFTER", depends_on=())
        out, _ = self.run_tracker(repo, "add", "--slug", "after-feature",
                              stdin=next_draft)
        self.assertIn("Tracker number: #2", out)
        after_rel = self.output_line(out, "Destination: ")
        self.run_tracker(repo, "add", "--apply", self.token(out),
                     stdin=next_draft)
        # The closed record is untouched by the later allocation.
        self.assertEqual(closed_bytes, (repo / feature_rel).read_bytes())

        # -- an independent number collision refuses a new allocation ---
        # A separate record (an independent edit/branch stand-in) claims
        # the number #2 that the next feature now holds.
        collide_rel = (f"{DEFAULT_ROOT}/requirements/"
                       "20260103T000000Z-collide.md")
        (repo / collide_rel).write_bytes(
            feature_draft_bytes("FEATURE-COLLIDE", number=2))
        tree_before = snapshot_tree(repo)
        git_before = self.snapshot_git(repo)
        out, err = self.run_tracker(
            repo, "add", "--slug", "refused-feature",
            stdin=feature_draft_bytes("FEATURE-REFUSED"), expected=1)
        self.assertEqual(out, "")
        self.assertIn("cannot allocate a tracker number", err)
        self.assertIn("duplicate tracker number 2", err)
        # The refusal names the conflicting paths and writes nothing.
        self.assertIn(after_rel, err)
        self.assertIn(collide_rel, err)
        self.assert_tree_equal(tree_before, snapshot_tree(repo))
        self.assertEqual(git_before, self.snapshot_git(repo))
        # The user's bytes survive the refusal.
        self.assertIn(b"tracker_number: 2", (repo / collide_rel).read_bytes())


class BackfillInterruptionTests(AuthorFixture, unittest.TestCase):
    """AC-20: the additive v1 backfill preview, cancellation, an
    interrupted publication's exact replay and conflict refusals."""

    def seed_backfill_repo(self, name):
        return self.seed_docs(name, {
            f"{DEFAULT_ROOT}/requirements/20260101T000000Z-legacy.md":
                LEGACY_V1_BYTES,
            f"{DEFAULT_ROOT}/requirements/20260102T000000Z-second.md":
                SECOND_V2_BYTES,
        })

    def test_backfill_preview_partial_replay_and_refusals(self):
        identifiers = ["FEATURE-LEGACY", "FEATURE-SECOND"]
        legacy_rel = f"{DEFAULT_ROOT}/requirements/20260101T000000Z-legacy.md"
        second_rel = f"{DEFAULT_ROOT}/requirements/20260102T000000Z-second.md"

        # -- phase 1: preview pure, cancel pure, partial, replay --------
        repo = self.seed_backfill_repo("author-backfill")
        ws = self.workspace(repo)
        # The preview is pure and names only the selected records.
        tree_before = snapshot_tree(repo)
        git_before = self.snapshot_git(repo)
        plan = plan_backfill(ws, MANIFEST_REL, DEFAULT_ROOT, identifiers)
        self.assertEqual(["FEATURE-LEGACY", "FEATURE-SECOND"],
                         [change.record_id for change in plan.changes])
        self.assertEqual([1, 2], [change.number for change in plan.changes])
        self.assert_tree_equal(tree_before, snapshot_tree(repo))
        self.assertEqual(git_before, self.snapshot_git(repo))
        # The v1 record's proposed bytes stay schema v1 (no migration)
        # and differ from the current bytes only by the additive number.
        legacy_change = plan.changes[0]
        self.assertIn(b"requirements_schema_version: 1",
                      legacy_change.data)
        self.assertNotIn(b"tracker_number",
                         (repo / legacy_rel).read_bytes())
        self.assertIn(b"tracker_number: 1", legacy_change.data)
        # No default-root change: the plan proposes only the two selected
        # records' bytes.
        self.assertEqual({legacy_rel, second_rel},
                         {change.relative for change in plan.changes})
        # A canceled backfill (no apply) leaves every byte untouched.
        self.assert_tree_equal(tree_before, snapshot_tree(repo))

        # Inject a failure after the first published file.
        with self.publish_then_raise(
                "injected response failure after publishing"):
            with self.assertRaises(TrackerError) as ctx:
                apply_backfill(ws, MANIFEST_REL, DEFAULT_ROOT,
                               identifiers, plan.approval)
        self.assertIn("injected response failure", str(ctx.exception))
        # The first record is numbered; the second is still unnumbered.
        self.assertIn(b"tracker_number: 1", (repo / legacy_rel).read_bytes())
        self.assertNotIn(b"tracker_number",
                         (repo / second_rel).read_bytes())

        # The exact replay continues the same approved mapping.
        result_plan, replayed = apply_backfill(
            ws, MANIFEST_REL, DEFAULT_ROOT, identifiers, plan.approval)
        self.assertEqual(("FEATURE-LEGACY",), tuple(replayed))
        self.assertEqual([1, 2], [change.number for change in
                                  result_plan.changes])
        self.assertIn(b"tracker_number: 1", (repo / legacy_rel).read_bytes())
        self.assertIn(b"tracker_number: 2", (repo / second_rel).read_bytes())
        # The v1 record is still schema v1 after the replay.
        self.assertIn(b"requirements_schema_version: 1",
                      (repo / legacy_rel).read_bytes())

        # -- phase 2: a changed file refuses, keeping the user's bytes --
        repo = self.seed_backfill_repo("author-backfill-edited")
        ws = self.workspace(repo)
        plan = plan_backfill(ws, MANIFEST_REL, DEFAULT_ROOT, identifiers)
        # The user edits the second record between preview and apply.
        edited = SECOND_V2_BYTES.replace(
            b"# Feature: Second", b"# Feature: Second (edited)")
        (repo / second_rel).write_bytes(edited)
        with self.assertRaises(TrackerError) as ctx:
            apply_backfill(ws, MANIFEST_REL, DEFAULT_ROOT, identifiers,
                           plan.approval)
        self.assertIn("no longer in the exact approved before or after "
                      "state", str(ctx.exception))
        # The user's edited bytes survive; nothing is renumbered.
        self.assertEqual(edited, (repo / second_rel).read_bytes())
        self.assertNotIn(b"tracker_number",
                         (repo / legacy_rel).read_bytes())
        self.assertNotIn(b"tracker_number",
                         (repo / second_rel).read_bytes())

        # -- phase 3: a used number refuses, keeping the user's bytes ---
        repo = self.seed_backfill_repo("author-backfill-used")
        ws = self.workspace(repo)
        plan = plan_backfill(ws, MANIFEST_REL, DEFAULT_ROOT, identifiers)
        # An independent record claims the pending number #1.
        collide_rel = f"{DEFAULT_ROOT}/requirements/20260103T000000Z-used.md"
        (repo / collide_rel).write_bytes(
            feature_draft_bytes("FEATURE-USED", number=1))
        with self.assertRaises(TrackerError) as ctx:
            apply_backfill(ws, MANIFEST_REL, DEFAULT_ROOT, identifiers,
                           plan.approval)
        self.assertIn("no longer free (used or withheld)",
                      str(ctx.exception))
        # No renumbering: the selected records stay unnumbered and the
        # colliding record keeps the user's number.
        self.assertNotIn(b"tracker_number",
                         (repo / legacy_rel).read_bytes())
        self.assertNotIn(b"tracker_number",
                         (repo / second_rel).read_bytes())
        self.assertIn(b"tracker_number: 1",
                      (repo / collide_rel).read_bytes())


class EpicLinkRecoveryTests(AuthorFixture, unittest.TestCase):
    """AC-21: the recoverable feature-to-epic link — partial
    ineligibility, exact replay of the missing row and the intervening
    edit refusal."""

    def seed_link_repo(self, name):
        return self.seed_docs(name, {
            LINK_PRODUCT_REL: LINK_PRODUCT_BYTES,
            LINK_FEATURE_REL: LINK_FEATURE_BYTES,
        })

    def link_plan(self, repo):
        ws = self.workspace(repo)
        return ws, plan_link(ws, MANIFEST_REL, DEFAULT_ROOT,
                             LINK_PRODUCT_REL, "FEATURE-LINKED", 1)

    def test_epic_link_partial_recovery_and_edit_refusal(self):
        # -- phase 1: partial ineligibility and exact replay ------------
        repo = self.seed_link_repo("author-link")
        ws, plan = self.link_plan(repo)
        # The real approved preview carries both records.
        self.assertEqual("FEATURE-LINKED", plan.feature_record_id)
        self.assertEqual("PRODUCT-LINK", plan.product_record_id)
        self.assertNotEqual(plan.feature_before, plan.feature_after)
        self.assertNotEqual(plan.product_before, plan.product_after)
        # The preview is pure; capture the PRD bytes to prove the
        # interrupted apply leaves them untouched.
        product_before = (repo / LINK_PRODUCT_REL).read_bytes()

        # Inject a failure after the feature-parent publication.
        with self.publish_then_raise(
                "injected response failure after publishing"):
            with self.assertRaises(TrackerError):
                apply_link(ws, MANIFEST_REL, DEFAULT_ROOT,
                           LINK_PRODUCT_REL, "FEATURE-LINKED", 1,
                           plan.approval)
        # Partial state: the feature parent is published, the PRD is not.
        feature_partial = (repo / LINK_FEATURE_REL).read_bytes()
        self.assertIn(b"parent_product: PRODUCT-LINK", feature_partial)
        self.assertEqual(product_before,
                         (repo / LINK_PRODUCT_REL).read_bytes())

        # The partial association is dependency-ineligible.
        out, _ = self.run_cli(repo, "next", expected=1)
        self.assertIn("FEATURE-LINKED  blocked  " + LINK_FEATURE_REL, out)
        self.assertIn("no feature index row for FEATURE-LINKED in "
                      "PRODUCT-LINK", out)
        self.assertIn("Eligible candidates: 0", out)

        # The unchanged exact replay completes only the missing row.
        feature_partial_bytes = (repo / LINK_FEATURE_REL).read_bytes()
        result_plan, replayed = apply_link(
            ws, MANIFEST_REL, DEFAULT_ROOT, LINK_PRODUCT_REL,
            "FEATURE-LINKED", 1, plan.approval)
        self.assertFalse(replayed)  # only the pending PRD side published
        # The feature side was not re-published (still the partial bytes).
        self.assertEqual(feature_partial_bytes,
                         (repo / LINK_FEATURE_REL).read_bytes())
        product_after = (repo / LINK_PRODUCT_REL).read_bytes()
        self.assertIn(b"FEATURE-LINKED", product_after)
        self.assertNotEqual(product_before, product_after)

        # The completed link is eligible.
        out, _ = self.run_cli(repo, "next")
        self.assertIn("FEATURE-LINKED  eligible  " + LINK_FEATURE_REL, out)
        self.assertIn("Eligible candidates: 1", out)
        self.assertNotIn("no feature index row", out)

        # -- phase 2: an intervening PRD edit refuses and is preserved --
        repo = self.seed_link_repo("author-link-edit")
        ws, plan = self.link_plan(repo)
        # Interrupt after the feature-parent publication (partial).
        with self.publish_then_raise(
                "injected response failure after publishing"):
            with self.assertRaises(TrackerError):
                apply_link(ws, MANIFEST_REL, DEFAULT_ROOT,
                           LINK_PRODUCT_REL, "FEATURE-LINKED", 1,
                           plan.approval)
        # An intervening user edit to the PRD between the interruption
        # and the retry.
        edited = (repo / LINK_PRODUCT_REL).read_bytes().replace(
            b"Ship the core", b"Ship the core (edited)")
        (repo / LINK_PRODUCT_REL).write_bytes(edited)
        with self.assertRaises(TrackerError) as ctx:
            apply_link(ws, MANIFEST_REL, DEFAULT_ROOT, LINK_PRODUCT_REL,
                       "FEATURE-LINKED", 1, plan.approval)
        self.assertIn("no longer in the approved before or after state",
                      str(ctx.exception))
        # The edit is preserved and a fresh preview is required.
        self.assertEqual(edited, (repo / LINK_PRODUCT_REL).read_bytes())
        # The feature side keeps its published parent (the interruption
        # already landed it); only the PRD edit is the user's.
        self.assertIn(b"parent_product: PRODUCT-LINK",
                      (repo / LINK_FEATURE_REL).read_bytes())


if __name__ == "__main__":
    unittest.main()
