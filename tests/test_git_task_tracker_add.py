#!/usr/bin/env python3
"""Add CLI fixtures for the optional git-task-tracker skill.

Covers the approved ``add`` write slice: AC-09 (cancel writes nothing;
a same-second collision refuses the second file; a response lost after
publishing replays to the original path/number with one record; changed
bytes conflict), the AC-13 custom-root portion (writes only under the
activated custom root, no default tree) and AC-19 feature allocation
(#1 on an empty tracker, the next number after a PRD product record
plus epic rows, exact replay pure, stale allocation refuses).

Real-CLI cases drive ``tracker.py --workspace REPO add`` with the exact
v2 standalone DRAFT/BACKLOG bytes on stdin over disposable Git repos
with a hermetic HOME (:class:`InitCliFixture`); deterministic
collision/lost-response/contention cases call ``draft.plan_draft``
(fixed UTC) and ``draft.apply_draft`` in-process. Contention is modeled
by planning both drafts before applying the first (no threads/sleeps).

Run: python -m unittest discover -s tests -p 'test_git_task_tracker_add.py' -v
"""

import datetime
import importlib.util
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from test_git_task_tracker_init import (
    InitCliFixture, snapshot_tree, TRACKER)

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "optional" / "git-task-tracker" / "scripts"

# In-process loads: each sibling is registered under its plain name so
# draft.py's sibling imports resolve to these very module objects (one
# TrackerError class); the prior sys.modules state is restored and
# bytecode writes are suppressed (the package lives in the worktree).
_prev_dont_write_bytecode = sys.dont_write_bytecode
_saved_modules = {name: sys.modules.get(name) for name in
                  ("workspace", "records", "product_index", "graph",
                   "activation", "identity", "draft")}
sys.dont_write_bytecode = True
try:
    def _load(name):
        spec = importlib.util.spec_from_file_location(
            name, SCRIPTS / f"{name}.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
        return mod

    workspace_mod = _load("workspace")
    _load("records")
    _load("product_index")
    _load("graph")
    activation_mod = _load("activation")
    _load("identity")
    draft_mod = _load("draft")
finally:
    sys.dont_write_bytecode = _prev_dont_write_bytecode
    for _name, _saved in _saved_modules.items():
        if _saved is None:
            sys.modules.pop(_name, None)
        else:
            sys.modules[_name] = _saved

TrackerError = workspace_mod.TrackerError
Workspace = workspace_mod.Workspace
plan_draft = draft_mod.plan_draft
apply_draft = draft_mod.apply_draft

# A fixed UTC second for the deterministic in-process plans.
FIXED_UTC = datetime.datetime(2026, 12, 10, 12, 0, 0,
                              tzinfo=datetime.timezone.utc)


def draft_bytes(record_id):
    """The only draft shape add accepts: a v2 standalone DRAFT/BACKLOG
    feature; the tracker number is not prefilled."""
    lines = ["---",
             "requirements_schema_version: 2", "kind: feature",
             f"id: {record_id}", "requirements_status: DRAFT",
             "delivery_status: BACKLOG", "parent_product: none",
             "---", "", f"# Feature: {record_id}", "",
             "## Delivery tracking", "", "- **Current blocker:** None"]
    return ("\n".join(lines) + "\n").encode("utf-8")


def numbered(draft, number):
    """The exact approved bytes: one tracker_number line before the
    closing frontmatter (an independent restatement over this fixture's
    layout, not a call into draft.py)."""
    marker = b"parent_product: none\n---\n"
    if marker not in draft:
        raise ValueError("fixture layout changed")
    return draft.replace(
        marker, b"parent_product: none\ntracker_number: "
        + str(number).encode("ascii") + b"\n---\n", 1)


# A v2 PRD product record: tracker_number 4 plus epic-index rows 2 and
# 7. The one sequence spans record numbers and epic numbers, so the
# next allocation is 8 (AC-19: numbers increase across kinds).
PRD_FIXTURE = ("\n".join([
    "---", "requirements_schema_version: 2", "kind: product",
    "id: PRODUCT-ADD-FIX", "requirements_status: READY",
    "delivery_status: IN DEVELOPMENT", "parent_product: none",
    "tracker_number: 4", "---", "", "# Product: add fixture", "",
    "### Feature index", "",
    "| Feature ID | Requirements path | Depends on | Status |",
    "|---|---|---|---|", "",
    "### Epic index", "", "| ID | Title | Goal |", "|---|---|---|",
    "| 2 | MVP shell | Ship the core shell |",
    "| 7 | Polish | Nothing to polish yet |", "",
    "## Delivery tracking", "", "- **Current blocker:** None"])
    + "\n").encode("utf-8")


class AddFixture(InitCliFixture):
    """Shared add-slice helpers; the fixture base, not a TestCase."""

    def run_add(self, workspace, *args, stdin=b"", expected=0):
        """The real tracker CLI with the exact draft bytes on stdin."""
        env = dict(os.environ)
        env["GIT_OPTIONAL_LOCKS"] = "0"
        result = subprocess.run(
            (sys.executable, str(TRACKER), "--workspace",
             str(workspace), *args),
            cwd=str(workspace), env=env, capture_output=True,
            input=stdin)
        out = result.stdout.decode("utf-8", "replace")
        err = result.stderr.decode("utf-8", "replace")
        self.assertEqual(
            result.returncode, expected,
            f"tracker.py {' '.join(args)}: exit {result.returncode}\n"
            f"stdout:\n{out}\nstderr:\n{err}")
        return out, err

    def output_line(self, out, prefix):
        for line in out.splitlines():
            if line.startswith(prefix):
                return line[len(prefix):]
        self.fail(f"no {prefix!r} line in output:\n{out}")

    def activate(self, repo, *init_args):
        """Preview + apply one init; the tracker is active afterwards."""
        out, _ = self.run_cli(repo, "init", *init_args)
        token = self.approval_token(out)
        self.run_cli(repo, "init", *init_args, "--apply", token)

    def requirements_files(self, repo, root="product/work"):
        target = repo / root / "requirements"
        if not target.is_dir():
            return []
        return sorted(p.name for p in target.iterdir())


class AddCliTests(AddFixture, unittest.TestCase):
    """Real-CLI add fixtures; previews/refusals stay pure, nothing is
    ever staged or committed."""

    def test_apply_publishes_v2_number_one_replay_pure_conflict_refused(
            self):
        repo = self.make_repo("add-apply")
        self.commit_all(repo)
        self.activate(repo)
        draft = draft_bytes("FEATURE-APPLY")
        tree_before = snapshot_tree(repo)
        git_before = self.snapshot_git(repo)
        out, _ = self.run_add(repo, "add", "--slug", "apply-feature",
                              stdin=draft)
        # AC-09: the preview is read-only and a canceled authoring (no
        # --apply) leaves no record anywhere.
        self.assertIn("Preview only; nothing was written.", out)
        self.assertIn("Tracker number: #1", out)
        self.assertIn("Record ID: FEATURE-APPLY", out)
        self.assertRegex(self.output_line(out, "Destination: "),
                         r"^product/work/requirements/"
                         r"\d{8}T\d{6}Z-apply-feature\.md$")
        token = self.output_line(out, "Approval: ")
        self.assert_tree_equal(tree_before, snapshot_tree(repo))
        self.assertEqual(git_before, self.snapshot_git(repo))
        self.assertEqual([], self.requirements_files(repo))

        out, _ = self.run_add(repo, "add", "--apply", token, stdin=draft)
        self.assertIn("Added locally; nothing is staged or committed.",
                      out)
        rel = self.output_line(out, "Destination: ")
        target = repo / rel
        # Persisted v2 DRAFT/BACKLOG feature with the allocated #1.
        self.assertEqual(numbered(draft, 1), target.read_bytes())
        git_after = self.snapshot_git(repo)
        # Nothing is staged or committed.
        self.assertEqual(git_after["index"], git_before["index"])
        self.assertEqual(git_after["ls_files"], git_before["ls_files"])
        self.assertEqual(git_after["staged_diff"], b"")
        self.assertEqual(git_after["head"], git_before["head"])

        # Exact replay: the same approval reports the existing result;
        # nothing is written (tree including mtimes, index included).
        tree_after = snapshot_tree(repo)
        out, _ = self.run_add(repo, "add", "--apply", token, stdin=draft)
        self.assertIn("Already recorded: the exact approved result "
                      "exists; nothing was written (replay).", out)
        self.assertIn("Tracker number: #1", out)
        self.assert_tree_equal(tree_after, snapshot_tree(repo))
        self.assertEqual(git_after, self.snapshot_git(repo))

        # Changed bytes: the approval conflicts — the edit survives,
        # nothing is overwritten, no second record.
        edited = numbered(draft, 1).replace(
            b"- **Current blocker:** None",
            b"- **Current blocker:** edited")
        target.write_bytes(edited)
        out, err = self.run_add(repo, "add", "--apply", token,
                                stdin=draft, expected=1)
        self.assertEqual(out, "")
        self.assertIn("already holds different bytes; refusing to "
                      "overwrite", err)
        self.assertEqual(edited, target.read_bytes())
        self.assertEqual([Path(rel).name],
                         self.requirements_files(repo))

    def test_custom_root_writes_only_under_the_custom_root(self):
        repo = self.make_repo("add-custom")
        self.commit_all(repo)
        self.activate(repo, "--root", "custom/tracker")
        draft = draft_bytes("FEATURE-CUSTOM")
        tree_before = snapshot_tree(repo)
        out, _ = self.run_add(repo, "add", "--slug", "custom-feature",
                              stdin=draft)
        token = self.output_line(out, "Approval: ")
        rel = self.output_line(out, "Destination: ")
        self.assertRegex(rel, r"^custom/tracker/requirements/"
                              r"\d{8}T\d{6}Z-custom-feature\.md$")
        # The preview stays pure even on a custom root.
        self.assert_tree_equal(tree_before, snapshot_tree(repo))
        out, _ = self.run_add(repo, "add", "--apply", token, stdin=draft)
        self.assertIn("Added locally; nothing is staged or committed.",
                      out)
        # AC-13: the flow writes only to the custom tracker root; no
        # default product/work tree is created anywhere.
        self.assertEqual(numbered(draft, 1), (repo / rel).read_bytes())
        self.assertFalse((repo / "product").exists())
        self.assertEqual([Path(rel).name],
                         self.requirements_files(repo, "custom/tracker"))

    def test_number_is_next_after_prd_record_and_epic_rows(self):
        repo = self.make_repo("add-numbering")
        (repo / "product/work/requirements").mkdir(parents=True)
        (repo / "product/work/requirements" /
         "20261201T000000Z-add-fixture.md").write_bytes(PRD_FIXTURE)
        self.commit_all(repo)
        self.activate(repo)
        draft = draft_bytes("FEATURE-NEXT")
        out, _ = self.run_add(repo, "add", "--slug", "next-feature",
                              stdin=draft)
        # The one sequence spans the product tracker number (4) and the
        # epic-index rows (2, 7): the next allocation is 8.
        self.assertIn("Tracker number: #8", out)
        token = self.output_line(out, "Approval: ")
        out, _ = self.run_add(repo, "add", "--apply", token, stdin=draft)
        self.assertIn("Tracker number: #8", out)
        rel = self.output_line(out, "Destination: ")
        self.assertEqual(numbered(draft, 8), (repo / rel).read_bytes())


class AddInProcessTests(AddFixture, unittest.TestCase):
    """Deterministic in-process cases over draft.plan_draft (fixed UTC)
    and draft.apply_draft: collision, lost response, contention."""

    def test_same_second_collision_names_one_path_refuses_the_second(
            self):
        repo = self.make_repo("add-collide")
        self.activate(repo)
        ws = Workspace(str(repo))
        activation = activation_mod.load_activation(ws)
        draft_a = draft_bytes("FEATURE-COLL-A")
        draft_b = draft_bytes("FEATURE-COLL-B")
        # Same fixed UTC second and slug: both plans name the same
        # canonical destination — the collision AC-09 resolves.
        plan_a = plan_draft(ws, activation, draft_a, "collide",
                            now=FIXED_UTC)
        plan_b = plan_draft(ws, activation, draft_b, "collide",
                            now=FIXED_UTC)
        self.assertEqual(plan_a.path, plan_b.path)
        self.assertEqual("20261210T120000Z-collide.md",
                         plan_a.path.name)
        applied, replayed = apply_draft(ws, draft_a, plan_a.approval)
        self.assertFalse(replayed)
        self.assertEqual(plan_a.path, applied.path)
        # The stale second plan conflicts on the occupied path: never
        # a second filename, never an overwrite.
        with self.assertRaises(TrackerError) as ctx:
            apply_draft(ws, draft_b, plan_b.approval)
        self.assertIn("already holds different bytes; refusing to "
                      "overwrite", str(ctx.exception))
        self.assertEqual([plan_a.path.name],
                         self.requirements_files(repo))

    def test_publish_then_raise_replays_original_path_and_one_record(
            self):
        repo = self.make_repo("add-lost")
        self.activate(repo)
        ws = Workspace(str(repo))
        activation = activation_mod.load_activation(ws)
        draft = draft_bytes("FEATURE-LOST")
        plan = plan_draft(ws, activation, draft, "lost-response",
                          now=FIXED_UTC)
        # Injected response failure: the publish lands the exact bytes,
        # then the call raises on return (the response is lost after
        # the record exists).
        real_publish = Workspace.publish

        def publish_then_raise(self, path, expected, data):
            real_publish(self, path, expected, data)
            raise TrackerError(
                "injected response failure after publishing")

        with mock.patch.object(Workspace, "publish", publish_then_raise):
            with self.assertRaises(TrackerError) as ctx:
                apply_draft(ws, draft, plan.approval)
        self.assertIn("injected response failure", str(ctx.exception))
        # The next replay reports the original path and number and
        # leaves exactly one record with the approved bytes.
        replayed_plan, replayed = apply_draft(ws, draft, plan.approval)
        self.assertTrue(replayed)
        self.assertEqual(plan.path, replayed_plan.path)
        self.assertEqual(plan.number, replayed_plan.number)
        self.assertEqual(plan.data, replayed_plan.data)
        self.assertEqual([plan.path.name], self.requirements_files(repo))
        self.assertEqual(plan.data, plan.path.read_bytes())

    def test_contention_stale_second_allocation_refuses_without_a_file(
            self):
        repo = self.make_repo("add-contention")
        self.activate(repo)
        ws = Workspace(str(repo))
        activation = activation_mod.load_activation(ws)
        draft_a = draft_bytes("FEATURE-ALPHA")
        draft_b = draft_bytes("FEATURE-BETA")
        # Both plans are made before either is applied on the same
        # empty tracker: the deterministic stand-in for two cooperating
        # writers racing for the one next number (the plan-before-apply
        # ordering reproduces the contention window a barrier would
        # open, without threads or sleeps).
        plan_a = plan_draft(ws, activation, draft_a, "alpha-feature",
                            now=FIXED_UTC)
        plan_b = plan_draft(ws, activation, draft_b, "beta-feature",
                            now=FIXED_UTC)
        self.assertEqual(plan_a.number, plan_b.number)
        self.assertEqual(1, plan_a.number)
        self.assertNotEqual(plan_a.path, plan_b.path)
        apply_draft(ws, draft_a, plan_a.approval)
        # The stale second plan refuses: the number is no longer the
        # next allocatable one; it never publishes to another file.
        with self.assertRaises(TrackerError) as ctx:
            apply_draft(ws, draft_b, plan_b.approval)
        self.assertIn("no longer the next allocatable number",
                      str(ctx.exception))
        self.assertEqual([plan_a.path.name],
                         self.requirements_files(repo))
        self.assertFalse(plan_b.path.exists())


if __name__ == "__main__":
    unittest.main()
