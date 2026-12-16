#!/usr/bin/env python3
"""Installer fixtures for the optional git-task-tracker skill (AC-01 / RG-01).

Exercises the real ``install-full.sh`` / ``install-lite.sh`` entry points
against a disposable environment; the product repository itself is read-only
here. Actual native host invocation is a separate, deferred release gate.

  HOME                 -> <tmp>/home            (also holds XDG_CONFIG_HOME)
  OPENCODE_CONFIG_DIR  -> <tmp>/home/occonfig
  LLM_URL              -> dead local port (best-effort model refreshes must
                           warn, never touch a live server)
  --skip-mcp           -> no MCP merge, no npx requirement

Ownership contract under test (bin/lib/optional_skill.py):
  * a target is installer-owned only when it is a directory whose
    ``.cline-config-optional-managed`` marker equals the exact marker bytes;
  * opt-in copies the whole ``optional/git-task-tracker`` source tree plus
    the marker into all six destination parents;
  * opt-out removes only an owned target;
  * an unmanaged namesake (file, symlink, unmarked directory, or a directory
    carrying the generic profile-skill marker) is never overwritten or
    removed under either flag setting;
  * OpenCode project mode defers to a discoverable global namesake
    (identical/mismatch reported, global bytes never modified);
  * a project ``.opencode/skills`` symlink resolving to a discoverable
    global skills directory is skipped (same report in preview and live)
    and the alias target's unmanaged assets/namesakes are never touched;
  * dry-run reports real dispositions without any write;
  * installs never create tracker data or the workspace activation block.
"""

import importlib.util
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Load the helper's identity constants so the fixtures track the
# implementation exactly instead of duplicating them.
_spec = importlib.util.spec_from_file_location(
    "optional_skill_fixture", ROOT / "bin" / "lib" / "optional_skill.py")
optional_skill = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(optional_skill)

TRACKER_NAME = optional_skill.NAME
MARKER_NAME = optional_skill.MARKER_NAME
MARKER_BYTES = optional_skill.MARKER_BYTES

# Generic profile-skill marker used by multitool.py / rule installer. A
# namesake carrying this marker is the WRONG ownership marker for the
# optional skill and must be treated as unmanaged.
GENERIC_MARKER = ".cline-config-managed"

# Workspace activation block owned by the tracker at runtime; installation
# must never publish it.
ACTIVATION_BEGIN = b"<!-- BEGIN MANAGED BLOCK: git-task-tracker -->"
ACTIVATION_END = b"<!-- END MANAGED BLOCK: git-task-tracker -->"

SOURCE_DIR = ROOT / "optional" / TRACKER_NAME
INSTALLER_TIMEOUT = 300


def source_files():
    """{relpath: bytes} for every file in the optional source tree."""
    return {
        p.relative_to(SOURCE_DIR).as_posix(): p.read_bytes()
        for p in sorted(SOURCE_DIR.rglob("*")) if p.is_file()
    }


class GitTaskTrackerInstallTests(unittest.TestCase):
    """Real installer entry points against a disposable HOME/project repo."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="tracker-install-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.home = self.root / "home"
        self.project = self.root / "project"
        self.home.mkdir()
        self.project.mkdir()
        init = subprocess.run(["git", "init", "-q", str(self.project)],
                              capture_output=True, text=True)
        self.assertEqual(0, init.returncode,
                         "fixture needs a target Git repository: " + init.stderr)
        self.occonfig = self.home / "occonfig"
        self.env = dict(os.environ)
        self.env["HOME"] = str(self.home)
        # Keep xdg-user-dir and any inherited config inside the fixture.
        self.env["XDG_CONFIG_HOME"] = str(self.home / ".config")
        self.env["LLM_URL"] = "http://127.0.0.1:1/v1"
        self.env["OPENCODE_CONFIG_DIR"] = str(self.occonfig)
        self.env["PYTHONPYCACHEPREFIX"] = str(self.root / "pycache")

    # -- runners ---------------------------------------------------------

    def run_installer(self, profile, *args):
        script = ROOT / "bin" / f"install-{profile}.sh"
        return subprocess.run(
            ["bash", str(script), *args], env=self.env,
            capture_output=True, text=True, timeout=INSTALLER_TIMEOUT)

    def run_ok(self, profile, *args):
        result = self.run_installer(profile, *args)
        self.assertEqual(0, result.returncode,
                         f"install-{profile}.sh {args} failed:\n"
                         f"{result.stdout}\n{result.stderr}")
        return result

    # -- destination maps --------------------------------------------------

    def global_destinations(self):
        return {
            "cline": self.home / ".cline" / "skills",
            "opencode": self.occonfig / "skills",
            "cursor": self.home / ".cursor" / "skills",
            "codex": self.home / ".agents" / "skills",
            "claude": self.home / ".claude" / "skills",
            "hermes": self.home / ".hermes" / "skills" / "cline-config",
        }

    def project_destinations(self):
        # Hermes project installs still use the global Hermes skills parent.
        return {
            "cline": self.project / ".cline" / "skills",
            "opencode": self.project / ".opencode" / "skills",
            "cursor": self.project / ".cursor" / "skills",
            "codex": self.project / ".agents" / "skills",
            "claude": self.project / ".claude" / "skills",
            "hermes": self.home / ".hermes" / "skills" / "cline-config",
        }

    # -- assertions --------------------------------------------------------

    def snapshot(self, root):
        snapshot = {}
        if not root.is_dir():
            return snapshot
        snapshot["."] = ("dir", b"")
        for path in sorted(root.rglob("*")):
            rel = str(path.relative_to(root))
            if path.is_symlink():
                snapshot[rel] = ("symlink", os.fsencode(os.readlink(path)))
            elif path.is_file():
                snapshot[rel] = ("file", path.read_bytes())
            else:
                snapshot[rel] = ("dir", b"")
        return snapshot

    def assert_tracker_installed(self, parent):
        target = Path(parent) / TRACKER_NAME
        with self.subTest(destination=str(parent)):
            self.assertTrue(target.is_dir(), f"tracker missing at {target}")
            installed = {
                p.relative_to(target).as_posix(): p.read_bytes()
                for p in sorted(target.rglob("*")) if p.is_file()
            }
            expected = dict(source_files())
            expected[MARKER_NAME] = MARKER_BYTES
            self.assertEqual(expected, installed,
                             f"tracker tree at {target} differs from source "
                             "assets plus the ownership marker")
            self.assertEqual(MARKER_BYTES,
                             (target / MARKER_NAME).read_bytes())

    def assert_tracker_absent(self, parent):
        with self.subTest(destination=str(parent)):
            self.assertFalse((Path(parent) / TRACKER_NAME).exists(),
                             f"tracker must be absent at {parent}")

    def assert_no_tracker_activation(self, root):
        """No tracker activation anywhere under ``root``: no tracker
        manifest or tracker data directory, and the workspace
        instruction files (AGENTS.md/CLAUDE.md) carry no tracker block.

        Installed package contents are deliberately not scanned: the
        source tree legitimately documents the block format, so
        scanning every installed file for the marker literal would
        conflate skill assets with a workspace activation leak."""
        root = Path(root)
        with self.subTest(root=str(root)):
            self.assertEqual([], list(root.rglob("tracker.json")),
                             "tracker data must not appear during install")
            self.assertEqual(
                [], [p for p in root.rglob(".git-task-tracker") if p.is_dir()],
                "tracker data directory must not appear during install")
            for name in ("AGENTS.md", "CLAUDE.md"):
                for path in root.rglob(name):
                    if path.is_file():
                        data = path.read_bytes()
                        self.assertNotIn(
                            ACTIVATION_BEGIN, data,
                            f"activation block leaked into {path}")
                        self.assertNotIn(
                            ACTIVATION_END, data,
                            f"activation block leaked into {path}")

    # -- unmanaged namesake fixtures ---------------------------------------

    def make_unmanaged_dir(self, parent, kind):
        """kind: 'wrong-marker' | 'plain' | 'wrong-marker-plus'"""
        target = Path(parent) / TRACKER_NAME
        target.mkdir(parents=True)
        if kind.startswith("wrong-marker"):
            # Generic profile-skill marker: wrong ownership for the helper.
            (target / GENERIC_MARKER).write_text(
                "Managed by cline-config.\n")
        (target / "SKILL.md").write_text(f"personal {kind} namesake\n")
        if kind == "wrong-marker-plus":
            (target / "notes.md").write_text("personal notes\n")
        return target

    def make_unmanaged_file(self, parent):
        Path(parent).mkdir(parents=True, exist_ok=True)
        (Path(parent) / TRACKER_NAME).write_text("personal file namesake\n")
        return Path(parent) / TRACKER_NAME

    def make_unmanaged_symlink(self, parent):
        Path(parent).mkdir(parents=True, exist_ok=True)
        external = self.root / "symlink-target"
        external.mkdir()
        (external / "SKILL.md").write_text("personal symlinked tracker\n")
        link = Path(parent) / TRACKER_NAME
        link.symlink_to(external, target_is_directory=True)
        return link

    def namesake_state(self, path):
        """Byte-level state of the namesake path itself (never the parent
        directory, which the installer legitimately extends with profile
        skills)."""
        path = Path(path)
        if path.is_symlink():
            link = os.fsencode(os.readlink(path))
            resolved = Path(os.readlink(path))
            if not resolved.is_absolute():
                resolved = path.parent / resolved
            if resolved.is_dir():
                return ("symlink", link, self.snapshot(resolved))
            if resolved.is_file():
                return ("symlink", link, ("file", resolved.read_bytes()))
            return ("symlink", link, None)
        if path.is_file():
            return ("file", path.read_bytes())
        if path.is_dir():
            return ("dir", self.snapshot(path))
        return None

    # -- tests -------------------------------------------------------------

    def test_default_full_and_lite_install_leave_no_tracker(self):
        """RG-01: without opt-in, existing installs are unchanged and no
        tracker appears; both profiles still install their own skills."""
        self.run_ok("full", "--skip-mcp")
        for parent in self.global_destinations().values():
            self.assert_tracker_absent(parent)
        # Existing content still installs (sanity that the run was real).
        self.assertTrue(
            (self.home / ".cline" / "skills" / "architecture-review" / "SKILL.md").is_file(),
            "full profile skills must still install without the tracker flag")
        self.assert_no_tracker_activation(self.home)

        self.run_ok("lite", "--skip-mcp")
        for parent in self.global_destinations().values():
            self.assert_tracker_absent(parent)
        self.assertTrue(
            (self.home / ".cline" / "skills" / "change-planning" / "SKILL.md").is_file(),
            "lite profile skills must still install without the tracker flag")

        self.run_ok("full", "--skip-mcp", "--project", str(self.project))
        for parent in self.project_destinations().values():
            self.assert_tracker_absent(parent)
        self.assert_no_tracker_activation(self.project)
        self.assert_no_tracker_activation(self.home)

    def test_opt_in_copies_all_source_assets_to_six_global_destinations(self):
        self.run_ok("full", "--skip-mcp", "--with-git-task-tracker")
        destinations = self.global_destinations()
        self.assertEqual(6, len(destinations))
        for parent in destinations.values():
            self.assert_tracker_installed(parent)
        self.assert_no_tracker_activation(self.home)
        # The source asset set is what got copied (guards asset additions).
        self.assertIn("SKILL.md", source_files())

    def test_reinstall_profile_switch_and_opt_out_remove_owned_copy(self):
        flag = "--with-git-task-tracker"
        self.run_ok("full", "--skip-mcp", flag)
        for parent in self.global_destinations().values():
            self.assert_tracker_installed(parent)

        # Re-run with the flag refreshes without duplication or drift.
        self.run_ok("full", "--skip-mcp", flag)
        for parent in self.global_destinations().values():
            self.assert_tracker_installed(parent)

        # Profile switch full -> lite keeps the opted-in tracker everywhere.
        self.run_ok("lite", "--skip-mcp", flag)
        for parent in self.global_destinations().values():
            self.assert_tracker_installed(parent)

        # Opt-out (no flag) removes the installer-owned copy everywhere.
        self.run_ok("lite", "--skip-mcp")
        for parent in self.global_destinations().values():
            self.assert_tracker_absent(parent)
        self.assert_no_tracker_activation(self.home)

    def test_unmanaged_namesakes_survive_both_flags_at_six_global_destinations(self):
        fixtures = {
            "cline": self.make_unmanaged_dir(self.home / ".cline" / "skills",
                                             "wrong-marker"),
            "opencode": self.make_unmanaged_dir(self.occonfig / "skills",
                                                "wrong-marker"),
            "cursor": self.make_unmanaged_file(self.home / ".cursor" / "skills"),
            "codex": self.make_unmanaged_symlink(self.home / ".agents" / "skills"),
            "claude": self.make_unmanaged_dir(self.home / ".claude" / "skills",
                                              "plain"),
            "hermes": self.make_unmanaged_dir(
                self.home / ".hermes" / "skills" / "cline-config",
                "wrong-marker-plus"),
        }
        before = {name: self.namesake_state(f) for name, f in fixtures.items()}

        # Opt-in: every unmanaged namesake is a reported conflict, untouched.
        result = self.run_ok("full", "--skip-mcp", "--with-git-task-tracker")
        for name, fixture in fixtures.items():
            with self.subTest(destination=name):
                self.assertEqual(before[name], self.namesake_state(fixture),
                                 f"unmanaged namesake at {name} was modified")
                if fixture.is_dir() and not fixture.is_symlink():
                    self.assertFalse((fixture / MARKER_NAME).exists(),
                                     "ownership marker must not be added to a "
                                     "conflicting namesake")
        for name, fixture in fixtures.items():
            with self.subTest(conflict_line=name):
                self.assertIn(
                    f"conflict: {fixture} exists but is not managed; "
                    "leaving it untouched",
                    result.stdout)
        self.assert_no_tracker_activation(self.home)

        # Opt-out: unowned targets are not removed either.
        result = self.run_ok("full", "--skip-mcp")
        for name, fixture in fixtures.items():
            with self.subTest(opt_out=name):
                self.assertEqual(before[name], self.namesake_state(fixture))
        self.assertNotIn(f"removed {self.home / '.cline' / 'skills' / TRACKER_NAME}",
                         result.stdout)

    def test_unmanaged_namesakes_survive_both_flags_at_project_destinations(self):
        fixtures = {
            "cline": self.make_unmanaged_dir(self.project / ".cline" / "skills",
                                             "plain"),
            "opencode": self.make_unmanaged_dir(
                self.project / ".opencode" / "skills", "wrong-marker"),
            "cursor": self.make_unmanaged_file(self.project / ".cursor" / "skills"),
            "codex": self.make_unmanaged_dir(self.project / ".agents" / "skills",
                                             "plain"),
            "claude": self.make_unmanaged_dir(self.project / ".claude" / "skills",
                                              "wrong-marker"),
            "hermes": self.make_unmanaged_dir(
                self.home / ".hermes" / "skills" / "cline-config",
                "wrong-marker-plus"),
        }
        before = {name: self.namesake_state(f) for name, f in fixtures.items()}

        result = self.run_ok("full", "--skip-mcp", "--with-git-task-tracker",
                             "--project", str(self.project))
        for name, fixture in fixtures.items():
            with self.subTest(destination=name):
                self.assertEqual(before[name], self.namesake_state(fixture),
                                 f"unmanaged project namesake at {name} modified")
                self.assertIn(
                    f"conflict: {fixture} exists but is not managed; "
                    "leaving it untouched",
                    result.stdout)
        self.assert_no_tracker_activation(self.project)

        self.run_ok("full", "--skip-mcp", "--project", str(self.project))
        for name, fixture in fixtures.items():
            with self.subTest(opt_out=name):
                self.assertEqual(before[name], self.namesake_state(fixture))

    def test_dry_run_reports_dispositions_without_writes(self):
        # Phase A: fresh tree, opt-in preview reports installs, writes nothing.
        home_snapshot = self.snapshot(self.home)
        project_snapshot = self.snapshot(self.project)
        result = self.run_ok("full", "--skip-mcp", "-n",
                             "--with-git-task-tracker")
        for parent in self.global_destinations().values():
            self.assertIn(
                f"[dry-run] install/refresh {TRACKER_NAME} at "
                f"{Path(parent) / TRACKER_NAME}",
                result.stdout)
            self.assert_tracker_absent(parent)
        self.assertEqual(home_snapshot, self.snapshot(self.home),
                         "dry run must not change HOME")
        self.assertEqual(project_snapshot, self.snapshot(self.project),
                         "dry run must not change the project repo")

        # Phase B: owned targets, opt-out preview reports removals only.
        self.run_ok("full", "--skip-mcp", "--with-git-task-tracker")
        home_snapshot = self.snapshot(self.home)
        result = self.run_ok("full", "--skip-mcp", "-n")
        for parent in self.global_destinations().values():
            self.assertIn(
                f"[dry-run] remove {Path(parent) / TRACKER_NAME}",
                result.stdout)
            self.assert_tracker_installed(parent)
        self.assertEqual(home_snapshot, self.snapshot(self.home),
                         "opt-out dry run must not remove anything")

        # Phase C: one unmanaged conflict destination, opt-in preview.
        cline_target = self.home / ".cline" / "skills" / TRACKER_NAME
        shutil.rmtree(cline_target)
        unmanaged = self.make_unmanaged_dir(self.home / ".cline" / "skills",
                                            "wrong-marker")
        home_snapshot = self.snapshot(self.home)
        result = self.run_ok("full", "--skip-mcp", "-n",
                             "--with-git-task-tracker")
        self.assertIn(
            f"conflict: {unmanaged} exists but is not managed; "
            "leaving it untouched",
            result.stdout)
        for name, parent in self.global_destinations().items():
            if name == "cline":
                continue
            self.assertIn(
                f"[dry-run] install/refresh {TRACKER_NAME} at "
                f"{Path(parent) / TRACKER_NAME}",
                result.stdout)
        self.assertEqual(home_snapshot, self.snapshot(self.home),
                         "conflict dry run must not modify anything")

    def test_named_hermes_profile_receives_tracker_only_in_profile(self):
        profile_root = self.home / ".hermes" / "profiles" / "qa"
        profile_root.mkdir(parents=True)
        self.run_ok("full", "--skip-mcp", "--with-git-task-tracker",
                    "--hermes-profile", "qa")
        self.assert_tracker_installed(profile_root / "skills" / "cline-config")
        # Sanity: the named profile also received ordinary profile skills.
        self.assertTrue(
            (profile_root / "skills" / "cline-config" / "change-planning"
             / "SKILL.md").is_file())
        # The default Hermes parent must not receive the tracker.
        self.assert_tracker_absent(self.home / ".hermes" / "skills" / "cline-config")

    def test_hermes_profile_with_project_is_rejected(self):
        result = self.run_installer(
            "full", "--skip-mcp", "--project", str(self.project),
            "--hermes-profile", "qa")
        self.assertNotEqual(0, result.returncode)
        self.assertIn("--hermes-profile requires a global install",
                      result.stderr)

    def test_skip_flags_limit_tracker_to_unskipped_destinations(self):
        self.run_ok("full", "--skip-mcp", "--with-git-task-tracker",
                    "--skip-codex", "--skip-claude", "--skip-hermes",
                    "--skip-opencode")
        self.assert_tracker_installed(self.home / ".cline" / "skills")
        self.assert_tracker_installed(self.home / ".cursor" / "skills")
        self.assert_tracker_absent(self.home / ".agents" / "skills")
        self.assert_tracker_absent(self.home / ".claude" / "skills")
        self.assert_tracker_absent(self.home / ".hermes" / "skills" / "cline-config")
        self.assert_tracker_absent(self.occonfig / "skills")
        self.assert_no_tracker_activation(self.home)

    def test_opencode_global_namesake_identical_mismatch_and_project_copies(self):
        project_arg = ("--project", str(self.project))

        # Phase 1: project install with opt-in creates an owned project copy
        # (no global namesake exists yet).
        self.run_ok("full", "--skip-mcp", "--with-git-task-tracker", *project_arg)
        project_target = self.project / ".opencode" / "skills" / TRACKER_NAME
        self.assertTrue(project_target.is_dir())

        # Phase 2: global install with opt-in creates the global copy.
        self.run_ok("full", "--skip-mcp", "--with-git-task-tracker")
        global_target = self.occonfig / "skills" / TRACKER_NAME
        self.assert_tracker_installed(self.occonfig / "skills")

        # Phase 3: project install now sees an IDENTICAL global namesake:
        # the redundant owned project copy is removed, global bytes untouched.
        global_before = self.snapshot(global_target)
        result = self.run_ok("full", "--skip-mcp", "--with-git-task-tracker",
                             *project_arg)
        self.assertIn(
            f"opencode: global {TRACKER_NAME} at {global_target} is "
            "identical to source; skipping project copy",
            result.stdout)
        self.assertIn(f"removed {project_target}", result.stdout)
        self.assertFalse(project_target.exists())
        self.assertEqual(global_before, self.snapshot(global_target),
                         "global copy must be untouched by project install")

        # Phase 4: a MISMATCHING global namesake is reported, the global
        # copy keeps its bytes, and no project copy is created.
        (global_target / "SKILL.md").write_bytes(
            (global_target / "SKILL.md").read_bytes() + b"tamper\n")
        tampered = self.snapshot(global_target)
        result = self.run_ok("full", "--skip-mcp", "--with-git-task-tracker",
                             *project_arg)
        self.assertIn(
            f"opencode: global {TRACKER_NAME} at {global_target} is "
            "mismatch to source; skipping project copy",
            result.stdout)
        self.assertEqual(tampered, self.snapshot(global_target),
                         "project install must never modify the global copy")
        self.assertFalse(project_target.exists())

        # Phase 5: an unmanaged project target under a namesake global is a
        # reported conflict and survives.
        unmanaged = self.make_unmanaged_dir(
            self.project / ".opencode" / "skills", "plain")
        before = self.snapshot(unmanaged)
        result = self.run_ok("full", "--skip-mcp", "--with-git-task-tracker",
                             *project_arg)
        self.assertIn(
            f"opencode: global {TRACKER_NAME} at {global_target} is "
            "mismatch to source; skipping project copy",
            result.stdout)
        self.assertIn(
            f"conflict: {unmanaged} exists but is not managed; "
            "leaving it untouched",
            result.stdout)
        self.assertEqual(before, self.snapshot(unmanaged))
        self.assertEqual(tampered, self.snapshot(global_target))
        self.assert_no_tracker_activation(self.project)
        self.assert_no_tracker_activation(self.home)

    def test_project_skills_symlink_to_global_compat_dirs_is_skipped(self):
        """A project ``.opencode/skills`` symlink resolving to a
        discoverable global skills directory (``$HOME/.claude/skills`` or
        ``$HOME/.agents/skills``) must never be bulk-pruned/copied into or
        reconciled there. Preview and live runs report the same skip and the
        alias target's unmanaged assets and namesakes stay byte-identical.
        Unrelated project-install host writes (project .cline/.cursor,
        AGENTS.md, other global dirs) are out of scope here."""
        alias_dirs = {
            "claude": self.home / ".claude" / "skills",
            "codex": self.home / ".agents" / "skills",
        }
        link = self.project / ".opencode" / "skills"
        project_arg = ("--project", str(self.project))

        for name, alias_dir in alias_dirs.items():
            with self.subTest(alias=name):
                # Unmanaged personal asset plus a profile-skill namesake in
                # the alias target; the installer must never touch either.
                alias_dir.mkdir(parents=True, exist_ok=True)
                personal = alias_dir / "personal-asset-skill"
                personal.mkdir(exist_ok=True)
                (personal / "SKILL.md").write_text(
                    f"personal {name} asset, not cline-config\n")
                namesake = alias_dir / "change-planning"
                namesake.mkdir(exist_ok=True)
                (namesake / "SKILL.md").write_text(
                    f"personal {name} namesake of a profile skill\n")
                before = self.snapshot(alias_dir)

                # Point the project skills dir at the alias target (a fresh
                # link per alias iteration).
                link.parent.mkdir(parents=True, exist_ok=True)
                if link.is_symlink() or link.exists():
                    link.unlink()
                link.symlink_to(alias_dir, target_is_directory=True)
                expected_line = (
                    f"skills: {link} resolves to the global skills directory "
                    f"{alias_dir}; leaving it untouched "
                    "(project skills install skipped)")

                def assert_skip_reported_and_target_intact(result):
                    self.assertIn(expected_line, result.stdout)
                    self.assertEqual(
                        before, self.snapshot(alias_dir),
                        f"alias target at {name} was modified")
                    self.assertTrue(link.is_symlink(),
                                    f"project link at {name} was replaced")
                    self.assertEqual(str(alias_dir), os.readlink(link))

                # Live run (default flags): the bulk prune/copy must be
                # skipped with the same report.
                result = self.run_ok("full", "--skip-mcp", *project_arg)
                assert_skip_reported_and_target_intact(result)

                # Live run with tracker opt-in: reconcile must be skipped
                # too (no tracker written into the alias target).
                result = self.run_ok("full", "--skip-mcp",
                                     "--with-git-task-tracker", *project_arg)
                assert_skip_reported_and_target_intact(result)

                # Dry-run preview: same skip report, nothing written.
                result = self.run_ok("full", "--skip-mcp", "-n", *project_arg)
                assert_skip_reported_and_target_intact(result)


if __name__ == "__main__":
    unittest.main(verbosity=2)
