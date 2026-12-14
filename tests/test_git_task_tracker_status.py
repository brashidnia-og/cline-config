#!/usr/bin/env python3
"""Durable status-CLI fixture for the git-task-tracker status slice.

Covers, over the real subprocess CLI on disposable Git repos:
- the read-only ``status`` report stays a pure read (preserved);
- ``status ID --to TARGET`` previews with a strict stdin JSON request:
  workspace-relative path, target, exact proposed bytes, approval;
  the published bytes equal the previewed bytes; exactly one history
  row per approved update; exact replay reports without a second row;
- ``--apply`` without ``--to`` refuses; stale and different-request
  applies refuse; strict malformed/duplicate/type/constant/nesting
  stdin refusals never echo the payload;
- return-to-development prerequisite recheck for every entry into
  IN DEVELOPMENT (rework returns included);
- READY FOR RELEASE evidence mechanics on v2 records and on the legacy
  v1 upgrade (missing/wrong-revision/nonverified/missing-row/stale
  ledger refuse; a verified ledger publishes with the v1→v2 upgrade);
- approval-token decoder repairs: non-string digests refuse cleanly
  (no TypeError), noncanonical JSON encoding refuses (exact-replay
  contract), deep nesting and nested duplicate keys refuse cleanly;
- the mediated schema-v2 completion gate on the real companion CLI
  (``complete``): no-release completion from verified TESTING and
  release-scoped completion from READY FOR RELEASE for the verified
  candidate (missing/mismatched release evidence and stored-candidate
  mismatches refuse; the real ledger pointer then publishes; an
  exactly repeated completion adds no row);
- tracker status closed-target refusals (COMPLETE/CLOSED) and
  disallowed DRAFT readiness, plus approved block/unblock restoring
  only the stored prior stage with named unblocking evidence. The
  completion and block/unblock cases compare the unrelated record
  bytes and the record history and assert nothing is staged or
  committed for successes and refusals.

Run: python -m unittest discover -s tests -p 'test_git_task_tracker_status.py' -v
"""

import base64
import importlib.util
import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

from test_git_task_tracker_init import (
    InitCliFixture, snapshot_tree, TRACKER)

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "optional" / "git-task-tracker" / "scripts"
COMPANION = SCRIPTS / "companion.py"

# In-process loads for the ledger spec-digest helper: one small sibling
# set (workspace, records, tracking, evidence), registered under the
# plain names so sibling imports resolve; sys.modules state restored.
_prev_dont_write_bytecode = sys.dont_write_bytecode
_saved_modules = {name: sys.modules.get(name) for name in
                  ("workspace", "records", "tracking", "evidence")}
sys.dont_write_bytecode = True
try:
    def _load(name):
        spec = importlib.util.spec_from_file_location(
            name, SCRIPTS / f"{name}.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
        return mod

    _load("workspace")
    records_mod = _load("records")
    _load("tracking")
    evidence_mod = _load("evidence")
finally:
    sys.dont_write_bytecode = _prev_dont_write_bytecode
    for _name, _saved in _saved_modules.items():
        if _saved is None:
            sys.modules.pop(_name, None)
        else:
            sys.modules[_name] = _saved

SECRET = "SUPER-SECRET-PAYLOAD-MARKER"
PROPOSED_MARKER = ("Proposed record (exact UTF-8 bytes; the approval "
                   "binds these exact bytes):\n")
PREVIEW_ONLY = "Preview only; nothing was written.\n"
TARGET_IN_DEV = "IN DEVELOPMENT"
TARGET_RELEASE = "READY FOR RELEASE"


# -- fixture document builders ------------------------------------------

def record_bytes(fields, body_sections, history_to):
    """One record: ordered frontmatter, title, body sections and the
    canonical delivery-tracking section with a seeded history row."""
    lines = ["---"]
    lines += [f"{key}: {value}" for key, value in fields]
    lines += ["---", "", "# Feature: probe", ""]
    lines += body_sections
    lines += ["", "## Delivery tracking", "",
              "- **Current blocker:** None", "",
              "### Status history", "",
              "| UTC timestamp | From | To | Actor | Evidence / reason |",
              "|---|---|---|---|---|",
              f"| 2026-12-01T00:00:00Z | — | {history_to} | probe | "
              "seeded |"]
    return "\n".join(lines) + "\n"


def evidence_sections():
    """The AC/RG sections required_evidence_ids reads from a record."""
    return ["## Acceptance criteria", "",
            "| ID | Criterion |", "|---|---|",
            "| AC-01 | Probe passes |", "",
            "## Verification strategy", "",
            "### Regression contract", "",
            "| ID | Behavior |", "|---|---|",
            "| RG-01 | Existing behavior |"]


def v2_fields(fid, delivery, depends="[]", release="false",
              requirements="READY"):
    fields = [("requirements_schema_version", "2"), ("kind", "feature"),
              ("id", fid), ("requirements_status", requirements),
              ("delivery_status", delivery),
              ("parent_product", "none")]
    if depends is not None:
        fields.append(("depends_on", depends))
    fields.append(("release_required", release))
    return fields


def v1_fields(fid, delivery):
    return [("requirements_schema_version", "1"), ("kind", "feature"),
            ("id", fid), ("requirements_status", "READY"),
            ("delivery_status", delivery),
            ("parent_product", "none"), ("depends_on", "[]")]


def ledger_bytes(digest, revision, *, ac_status="VERIFIED",
                 rg_revision=None, drop_rg=False, release=None):
    """One acceptance ledger: the spec digest, VERIFIED AC/RG rows for
    the candidate revision and a resolved review-findings reference.
    ``release`` adds the Release evidence pointer at that revision."""
    rows = [f"| AC-01 | {ac_status} | probe.sh exit 0 | {revision} |"]
    if not drop_rg:
        rows.append(f"| RG-01 | VERIFIED | probe.sh exit 0 | "
                    f"{rg_revision or revision} |")
    text = ("# Acceptance ledger\n\n"
            f"Specification SHA-256: {digest}\n\n"
            "| AC ID | Status | Evidence path/command | Revision |\n"
            "|---|---|---|---|\n"
            + "\n".join(rows) + "\n\n"
            "Review findings: RESOLVED — review notes\n")
    if release is not None:
        text += f"Release evidence: {release} — release notes ref\n"
    return text.encode("utf-8")


def req_json(**overrides):
    request = {"actor": "probe", "reason": "probe reason",
               "next_action": "probe next"}
    request.update(overrides)
    return json.dumps(request).encode("utf-8")


def history_row_count(data):
    return sum(1 for line in data.decode("utf-8").splitlines()
               if line.startswith("| 2026-"))


class StatusCliProbe(InitCliFixture):
    """Shared probe helpers; the fixture base, not a TestCase."""

    def build(self, name, docs):
        repo = self.make_repo(name)
        target = repo / "product/work/requirements"
        target.mkdir(parents=True)
        for filename, data in docs.items():
            (target / filename).write_bytes(data.encode("utf-8"))
        self.commit_all(repo)
        out, _ = self.run_cli(repo, "init")
        self.run_cli(repo, "init", "--apply", self.approval_token(out))
        return repo

    def run_status(self, workspace, *args, stdin=b"", expected=0):
        """The real tracker CLI with the request JSON on stdin."""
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

    def status_token(self, stdout):
        """The base64 approval token of a status preview (the init
        UUID fingerprint regex does not fit this token shape)."""
        for line in stdout.splitlines():
            if line.startswith("Approval: "):
                token = line[len("Approval: "):]
                self.assertRegex(token, r"^[A-Za-z0-9_-]+={0,2}$")
                return token
        self.fail(f"no 'Approval:' token in output:\n{stdout}")

    def git_meta(self, repo):
        """The Git metadata that a local publication must not move."""
        snap = self.snapshot_git(repo)
        return {key: snap[key] for key in
                ("index", "head", "config", "packed_refs", "refs",
                 "ls_files", "staged_diff")}

    def head_oid(self, repo):
        return self.git(repo, "rev-parse", "HEAD").stdout.decode().strip()

    def spec_digest(self, rel, data):
        record = records_mod.parse_record(rel, data.encode("utf-8"))
        return evidence_mod.specification_digest(record)

    def build_with_context(self, name, docs):
        """build() plus the sealed activation report: returns
        (repo, manifest, tracker root), the workspace-relative paths
        the companion CLI requires as its explicit mediated context."""
        repo = self.make_repo(name)
        target = repo / "product/work/requirements"
        target.mkdir(parents=True)
        for filename, data in docs.items():
            (target / filename).write_bytes(data.encode("utf-8"))
        self.commit_all(repo)
        out, _ = self.run_cli(repo, "init")
        out, _ = self.run_cli(
            repo, "init", "--apply", self.approval_token(out))
        manifest = re.search(
            r"^  Manifest:\s+(\S+)$", out, re.M).group(1)
        root = re.search(
            r"^  Tracker root:\s+(\S+)$", out, re.M).group(1)
        return repo, manifest, root

    def run_companion(self, workspace, *args, expected=0):
        """The real companion CLI with the exit status asserted."""
        env = dict(os.environ)
        env["GIT_OPTIONAL_LOCKS"] = "0"
        result = subprocess.run(
            (sys.executable, str(COMPANION), "--workspace",
             str(workspace), *args),
            cwd=str(workspace), env=env, capture_output=True)
        out = result.stdout.decode("utf-8", "replace")
        err = result.stderr.decode("utf-8", "replace")
        self.assertEqual(
            result.returncode, expected,
            f"companion.py {' '.join(args)}: exit {result.returncode}\n"
            f"stdout:\n{out}\nstderr:\n{err}")
        return out, err

    def complete_args(self, rel, manifest, root, candidate):
        """One companion complete invocation: the explicit mediated
        context plus the verified candidate and probe completion data."""
        return ("complete", "--manifest", manifest, "--tracker-root",
                root, "--spec", rel, "--candidate", candidate,
                "--actor", "probe", "--reason", "probe reason",
                "--next-action", "probe next")

    def preview(self, repo, identifier, target, stdin):
        """One status preview; returns (output, token, proposed_text)."""
        out, err = self.run_status(repo, "status", identifier,
                                   "--to", target, stdin=stdin)
        lines = out.splitlines(keepends=True)
        self.assertIn(PROPOSED_MARKER, lines)
        start = lines.index(PROPOSED_MARKER) + 1
        self.assertIn(PREVIEW_ONLY, lines)
        end = lines.index(PREVIEW_ONLY)
        return out, self.status_token(out), "".join(lines[start:end])


class StatusCliTests(StatusCliProbe, unittest.TestCase):

    def test_read_report_preserved_and_pure(self):
        repo = self.build(
            "status-read",
            {"20261201T000000Z-probe-b.md": record_bytes(
                v2_fields("FEATURE-PROBE-B", "READY FOR DEVELOPMENT"),
                [], "READY FOR DEVELOPMENT")})
        tree_before = snapshot_tree(repo)
        git_before = self.git_meta(repo)
        out, err = self.run_status(repo, "status", "FEATURE-PROBE-B")
        self.assertEqual("", err)
        self.assertEqual([
            "FEATURE-PROBE-B",
            "  Path: product/work/requirements/"
            "20261201T000000Z-probe-b.md",
            "  Requirements: READY",
            "  Delivery: READY FOR DEVELOPMENT",
            "  Current blocker: None",
            "  Next action: not recorded",
            "  Status history: product/work/requirements/"
            "20261201T000000Z-probe-b.md#status-history",
            "  Acceptance evidence: not recorded",
            "  Branches: not recorded",
        ], out.splitlines())
        self.assert_tree_equal(tree_before, snapshot_tree(repo))
        self.assertEqual(git_before, self.git_meta(repo))

    def test_preview_publish_replay_exact_bytes_one_row(self):
        fname = "20261201T000000Z-probe-b.md"
        rel = f"product/work/requirements/{fname}"
        repo = self.build(
            "status-flow",
            {fname: record_bytes(
                v2_fields("FEATURE-PROBE-B", "READY FOR DEVELOPMENT"),
                [], "READY FOR DEVELOPMENT")})
        record_path = repo / rel
        original = record_path.read_bytes()
        self.assertEqual(1, history_row_count(original))
        request = req_json()
        git_before = self.git_meta(repo)

        # Preview: pure read; workspace-relative path, target, exact
        # proposed bytes and the approval are shown.
        tree_before = snapshot_tree(repo)
        out, token, proposed = self.preview(
            repo, "FEATURE-PROBE-B", TARGET_IN_DEV, request)
        self.assertIn(f"Record: {rel}", out.splitlines())
        self.assertIn(f"Target: {TARGET_IN_DEV}", out.splitlines())
        self.assertIn(PREVIEW_ONLY.rstrip("\n"), out.splitlines())
        self.assert_tree_equal(tree_before, snapshot_tree(repo))
        self.assertIn("delivery_status: IN DEVELOPMENT", proposed)
        self.assertIn("- **Start reference:** main@", proposed)
        self.assertEqual(2, history_row_count(proposed.encode()))

        # Apply: the published bytes equal the previewed bytes; exactly
        # one history row is added; nothing staged or committed.
        out, err = self.run_status(
            repo, "status", "FEATURE-PROBE-B", "--to", TARGET_IN_DEV,
            "--apply", token, stdin=request)
        self.assertEqual("", err)
        self.assertIn("Applied locally; nothing is staged or committed.",
                      out.splitlines())
        published = record_path.read_bytes()
        self.assertEqual(proposed.encode("utf-8"), published)
        self.assertEqual(2, history_row_count(published))
        self.assertEqual(git_before, self.git_meta(repo))

        # Exact replay: the same approval reports the recorded result;
        # nothing is written (tree including mtimes) and no second row.
        tree_after = snapshot_tree(repo)
        out, err = self.run_status(
            repo, "status", "FEATURE-PROBE-B", "--to", TARGET_IN_DEV,
            "--apply", token, stdin=request)
        self.assertEqual("", err)
        self.assertIn("Already recorded: the exact approved result "
                      "exists; nothing was written (replay).",
                      out.splitlines())
        self.assert_tree_equal(tree_after, snapshot_tree(repo))
        self.assertEqual(2, history_row_count(record_path.read_bytes()))
        self.assertEqual(git_before, self.git_meta(repo))

        # A different request under the same token refuses (the
        # approval binds the canonical request digest).
        out, err = self.run_status(
            repo, "status", "FEATURE-PROBE-B", "--to", TARGET_IN_DEV,
            "--apply", token, stdin=req_json(reason="different"),
            expected=1)
        self.assertEqual("", out)
        self.assertIn("binds a different request", err)
        self.assertEqual(git_before, self.git_meta(repo))

    def test_stale_record_refuses(self):
        fname = "20261201T000000Z-probe-b.md"
        rel = f"product/work/requirements/{fname}"
        repo = self.build(
            "status-stale",
            {fname: record_bytes(
                v2_fields("FEATURE-PROBE-B", "READY FOR DEVELOPMENT"),
                [], "READY FOR DEVELOPMENT")})
        request = req_json()
        _out, token, _proposed = self.preview(
            repo, "FEATURE-PROBE-B", TARGET_IN_DEV, request)
        # An intervening edit makes the approval stale: the edit
        # survives and nothing is overwritten.
        (repo / rel).write_bytes(
            (repo / rel).read_bytes() + b"\nedited after preview\n")
        out, err = self.run_status(
            repo, "status", "FEATURE-PROBE-B", "--to", TARGET_IN_DEV,
            "--apply", token, stdin=request, expected=1)
        self.assertEqual("", out)
        self.assertIn("no longer in the approved before state", err)
        self.assertIn("edited after preview",
                      (repo / rel).read_bytes().decode())

    def test_strict_request_refusals_never_echo_payload(self):
        repo = self.build(
            "status-strict",
            {"20261201T000000Z-probe-b.md": record_bytes(
                v2_fields("FEATURE-PROBE-B", "READY FOR DEVELOPMENT"),
                [], "READY FOR DEVELOPMENT")})
        cases = [
            # Malformed (unterminated object) carrying the secret.
            (b'{"actor": "' + SECRET.encode() + b'"', "strict JSON"),
            # Duplicate key carrying the secret.
            (b'{"actor":"a","actor":"' + SECRET.encode() + b'"}',
             "repeat keys"),
            (b'["' + SECRET.encode() + b'"]', "JSON object"),
            (b'"' + SECRET.encode() + b'"', "JSON object"),
            (b'', "no request JSON"),
            (b'   \n ', "no request JSON"),
            (b'\xff\xfe' + SECRET.encode(), "UTF-8"),
            (b'{"x":NaN}', "non-standard constants"),
            # Depth above the decoder's recursion budget: a clean
            # refusal, never a traceback.
            (b'{"x":' + b'[' * 150000 + b']' * 150000 + b'}',
             "nested too deeply"),
        ]
        for stdin, fragment in cases:
            with self.subTest(stdin=stdin[:40]):
                out, err = self.run_status(
                    repo, "status", "FEATURE-PROBE-B",
                    "--to", TARGET_IN_DEV, stdin=stdin, expected=1)
                self.assertEqual("", out)
                self.assertTrue(err.startswith("error: "), err)
                self.assertIn(fragment, err)
                self.assertNotIn(SECRET, err)

        # Value-level type and unknown-key refusals name the key, not
        # the value.
        out, err = self.run_status(
            repo, "status", "FEATURE-PROBE-B", "--to", TARGET_IN_DEV,
            stdin=req_json(actor=123), expected=1)
        self.assertIn("'actor'", err)
        self.assertNotIn("123", err)
        out, err = self.run_status(
            repo, "status", "FEATURE-PROBE-B", "--to", TARGET_IN_DEV,
            stdin=req_json(bogus=SECRET), expected=1)
        self.assertIn("unknown transition request key", err)
        self.assertNotIn(SECRET, err)

    def test_apply_without_to_refuses(self):
        repo = self.build(
            "status-apply-without-to",
            {"20261201T000000Z-probe-b.md": record_bytes(
                v2_fields("FEATURE-PROBE-B", "READY FOR DEVELOPMENT"),
                [], "READY FOR DEVELOPMENT")})
        _out, token, _proposed = self.preview(
            repo, "FEATURE-PROBE-B", TARGET_IN_DEV, req_json())
        tree_before = snapshot_tree(repo)
        out, err = self.run_status(
            repo, "status", "FEATURE-PROBE-B", "--apply", token,
            expected=1)
        self.assertEqual("", out)
        self.assertIn("--apply requires --to", err)
        self.assert_tree_equal(tree_before, snapshot_tree(repo))

    def test_start_reference_requires_attached_branch(self):
        # The initial start reference must name the real attached
        # branch: ``git symbolic-ref --short`` abbreviates a tag-
        # attached HEAD and never enforces refs/heads/, so the shared
        # branch/OID helper refuses a tag-attached HEAD instead of
        # recording a tag name as the start reference.
        fname = "20261201T000000Z-probe-t.md"
        rel = f"product/work/requirements/{fname}"
        repo = self.build(
            "status-tag-head",
            {fname: record_bytes(
                v2_fields("FEATURE-PROBE-T", "READY FOR DEVELOPMENT"),
                [], "READY FOR DEVELOPMENT")})
        record_path = repo / rel
        oid = self.head_oid(repo)
        # A tag named like the branch leaves the branch spelling intact.
        self.git(repo, "tag", "main")
        _out, _token, proposed = self.preview(
            repo, "FEATURE-PROBE-T", TARGET_IN_DEV, req_json())
        self.assertIn(f"- **Start reference:** main@{oid}", proposed)
        # HEAD attached to the tag refuses, with no publication.
        self.git(repo, "symbolic-ref", "HEAD", "refs/tags/main")
        tree_before = snapshot_tree(repo)
        before = record_path.read_bytes()
        out, err = self.run_status(
            repo, "status", "FEATURE-PROBE-T", "--to", TARGET_IN_DEV,
            stdin=req_json(), expected=1)
        self.assertEqual("", out)
        self.assertIn("non-branch ref", err)
        self.assertEqual(before, record_path.read_bytes())
        self.assert_tree_equal(tree_before, snapshot_tree(repo))


class ReworkGateTests(StatusCliProbe, unittest.TestCase):
    """Return-to-development prerequisite recheck (all IN DEVELOPMENT
    entries): rework returns without an authoritative dependency
    declaration refuse; with an empty declaration they proceed."""

    def build_repo(self, name):
        return self.build(
            name,
            {"20261201T000000Z-rt-na.md": record_bytes(
                v2_fields("FEATURE-PROBE-RT-NA", "READY FOR REVIEW",
                          depends=None),
                [], "READY FOR REVIEW"),
             "20261202T000000Z-rt-ok.md": record_bytes(
                 v2_fields("FEATURE-PROBE-RT-OK", "READY FOR REVIEW"),
                 [], "READY FOR REVIEW"),
             "20261203T000000Z-start-na.md": record_bytes(
                 v2_fields("FEATURE-PROBE-START-NA",
                           "READY FOR DEVELOPMENT", depends=None),
                 [], "READY FOR DEVELOPMENT")})

    def test_rework_return_rechecks_prerequisites(self):
        repo = self.build_repo("status-rework")
        rework = req_json(superseded_evidence="evidence ledger v1")
        # No authoritative dependency declaration: the rework return
        # to IN DEVELOPMENT is refused (prerequisite recheck).
        out, err = self.run_status(
            repo, "status", "FEATURE-PROBE-RT-NA", "--to", TARGET_IN_DEV,
            stdin=rework, expected=1)
        self.assertEqual("", out)
        self.assertIn("dependency refusal", err)
        self.assertIn("undecidable", err)
        # The initial start is rechecked the same way.
        out, err = self.run_status(
            repo, "status", "FEATURE-PROBE-START-NA", "--to",
            TARGET_IN_DEV, stdin=req_json(), expected=1)
        self.assertIn("dependency refusal", err)
        # An explicit empty declaration passes the recheck: the
        # preview succeeds and writes nothing.
        tree_before = snapshot_tree(repo)
        self.preview(repo, "FEATURE-PROBE-RT-OK", TARGET_IN_DEV, rework)
        self.assert_tree_equal(tree_before, snapshot_tree(repo))


class ReleaseEvidenceTests(StatusCliProbe, unittest.TestCase):
    """READY FOR RELEASE evidence mechanics on v2 records and the
    legacy v1 upgrade: the same ledger/revision requirements."""

    def test_v2_release_evidence_gates(self):
        fname = "20261201T000000Z-probe-r.md"
        rel = f"product/work/requirements/{fname}"
        repo = self.build(
            "status-release",
            {fname: record_bytes(
                v2_fields("FEATURE-PROBE-R", "TESTING", release="true"),
                evidence_sections(), "TESTING")})
        ledger_rel = "product/work/build-runs/FEATURE-PROBE-R/ACCEPTANCE.md"
        ledger_path = repo / ledger_rel
        oid = self.head_oid(repo)
        digest = self.spec_digest(rel, (repo / rel).read_bytes().decode())
        request = req_json(evidence="probe evidence", revision=oid)

        # Missing ledger refuses.
        out, err = self.run_status(
            repo, "status", "FEATURE-PROBE-R", "--to", TARGET_RELEASE,
            stdin=request, expected=1)
        self.assertIn("missing acceptance ledger", err)

        # Wrong revision in the ledger row refuses.
        ledger_path.parent.mkdir(parents=True)
        ledger_path.write_bytes(ledger_bytes(digest, "b" * 40))
        out, err = self.run_status(
            repo, "status", "FEATURE-PROBE-R", "--to", TARGET_RELEASE,
            stdin=request, expected=1)
        self.assertIn("wrong revision", err)

        # Nonverified row refuses.
        ledger_path.write_bytes(ledger_bytes(digest, oid,
                                             ac_status="IN PROGRESS"))
        out, err = self.run_status(
            repo, "status", "FEATURE-PROBE-R", "--to", TARGET_RELEASE,
            stdin=request, expected=1)
        self.assertIn("nonverified ledger row", err)

        # Missing RG row refuses.
        ledger_path.write_bytes(ledger_bytes(digest, oid, drop_rg=True))
        out, err = self.run_status(
            repo, "status", "FEATURE-PROBE-R", "--to", TARGET_RELEASE,
            stdin=request, expected=1)
        self.assertIn("missing ledger rows", err)

        # Stale specification digest refuses.
        ledger_path.write_bytes(ledger_bytes("c" * 64, oid))
        out, err = self.run_status(
            repo, "status", "FEATURE-PROBE-R", "--to", TARGET_RELEASE,
            stdin=request, expected=1)
        self.assertIn("stale Specification SHA-256", err)

        # A fully verified ledger publishes: one compare-and-swap row,
        # the target stage recorded, nothing staged or committed.
        ledger_path.write_bytes(ledger_bytes(digest, oid))
        git_before = self.git_meta(repo)
        out, token, proposed = self.preview(
            repo, "FEATURE-PROBE-R", TARGET_RELEASE, request)
        self.assertIn("Candidate revision", proposed)
        self.assertIn("delivery_status: READY FOR RELEASE", proposed)
        out, err = self.run_status(
            repo, "status", "FEATURE-PROBE-R", "--to", TARGET_RELEASE,
            "--apply", token, stdin=request)
        self.assertIn("Applied locally", out)
        published = (repo / rel).read_bytes()
        self.assertEqual(proposed.encode("utf-8"), published)
        self.assertEqual(2, history_row_count(published))
        self.assertEqual(git_before, self.git_meta(repo))

    def test_legacy_v1_upgrade_release_evidence(self):
        fname = "20261201T000000Z-probe-v1.md"
        rel = f"product/work/requirements/{fname}"
        repo = self.build(
            "status-v1-upgrade",
            {fname: record_bytes(
                v1_fields("FEATURE-PROBE-V1", "TESTING"),
                evidence_sections(), "TESTING")})
        ledger_rel = (
            "product/work/build-runs/FEATURE-PROBE-V1/ACCEPTANCE.md")
        ledger_path = repo / ledger_rel
        ledger_path.parent.mkdir(parents=True)
        oid = self.head_oid(repo)
        digest = self.spec_digest(rel, (repo / rel).read_bytes().decode())
        request = req_json(evidence="probe evidence", revision=oid,
                           upgrade=True, release_required=True)

        # Without the upgrade control keys: v2-only refusal.
        out, err = self.run_status(
            repo, "status", "FEATURE-PROBE-V1", "--to", TARGET_RELEASE,
            stdin=req_json(evidence="probe evidence", revision=oid),
            expected=1)
        self.assertIn("v2-only", err)

        # With the upgrade keys but a missing ledger: the same
        # evidence requirement as v2.
        out, err = self.run_status(
            repo, "status", "FEATURE-PROBE-V1", "--to", TARGET_RELEASE,
            stdin=request, expected=1)
        self.assertIn("missing acceptance ledger", err)

        # A verified ledger publishes the upgrade: schema v2 with
        # release_required true, the target recorded, the historical
        # v1 spelling preserved in the history row, other bytes kept.
        ledger_path.write_bytes(ledger_bytes(digest, oid))
        out, token, proposed = self.preview(
            repo, "FEATURE-PROBE-V1", TARGET_RELEASE, request)
        self.assertIn("requirements_schema_version: 2", proposed)
        self.assertIn("release_required: true", proposed)
        self.assertIn("delivery_status: READY FOR RELEASE", proposed)
        self.assertIn("| TESTING | READY FOR RELEASE |", proposed)
        self.assertIn("# Feature: probe", proposed)
        out, err = self.run_status(
            repo, "status", "FEATURE-PROBE-V1", "--to", TARGET_RELEASE,
            "--apply", token, stdin=request)
        self.assertIn("Applied locally", out)
        published = (repo / rel).read_bytes()
        self.assertEqual(proposed.encode("utf-8"), published)
        self.assertEqual(2, history_row_count(published))


class ApprovalDecoderTests(StatusCliProbe, unittest.TestCase):
    """The approval-token decoder repairs: non-string digests refuse
    cleanly (no TypeError), noncanonical JSON encoding refuses, nested
    duplicate keys and oversize tokens refuse cleanly. Driven through
    the real CLI so the refusal surface is the user-visible one."""

    def build_repo(self, name):
        return self.build(
            name,
            {"20261201T000000Z-probe-d.md": record_bytes(
                v2_fields("FEATURE-PROBE-D", "READY FOR DEVELOPMENT"),
                [], "READY FOR DEVELOPMENT")})

    def preview_token(self, repo, name):
        request = req_json()
        _out, token, _proposed = self.preview(
            repo, f"FEATURE-PROBE-{name}", TARGET_IN_DEV, request)
        return request, token

    def token_text(self, token):
        return base64.urlsafe_b64decode(
            token.encode("ascii")).decode("utf-8")

    def retoken(self, text):
        return base64.urlsafe_b64encode(
            text.encode("utf-8")).decode("ascii")

    def test_nonstring_digest_refuses_cleanly(self):
        repo = self.build_repo("status-decode-types")
        request, token = self.preview_token(repo, "D")
        canonical = json.loads(self.token_text(token))
        for field in ("before", "after", "request"):
            mutated = dict(canonical)
            mutated[field] = 12345
            bad = self.retoken(json.dumps(
                mutated, sort_keys=True,
                separators=(",", ":")))
            out, err = self.run_status(
                repo, "status", "FEATURE-PROBE-D", "--to", TARGET_IN_DEV,
                "--apply", bad, stdin=request, expected=1)
            self.assertEqual("", out)
            self.assertIn("must be a lowercase SHA-256 hex digest", err)
            self.assertNotIn("Traceback", err)
        # A list-shaped digest refuses the same way.
        mutated = dict(canonical)
        mutated["before"] = ["a"] * 64
        bad = self.retoken(json.dumps(
            mutated, sort_keys=True, separators=(",", ":")))
        out, err = self.run_status(
            repo, "status", "FEATURE-PROBE-D", "--to", TARGET_IN_DEV,
            "--apply", bad, stdin=request, expected=1)
        self.assertIn("must be a lowercase SHA-256 hex digest", err)
        self.assertNotIn("Traceback", err)

    def test_noncanonical_encoding_refuses(self):
        repo = self.build_repo("status-decode-canon")
        request, token = self.preview_token(repo, "D")
        parsed = json.loads(self.token_text(token))
        # The same content with non-canonical serialization (default
        # separators): the exact-replay contract refuses it.
        loose = self.retoken(json.dumps(parsed))
        out, err = self.run_status(
            repo, "status", "FEATURE-PROBE-D", "--to", TARGET_IN_DEV,
            "--apply", loose, stdin=request, expected=1)
        self.assertEqual("", out)
        self.assertIn("not canonical", err)
        self.assertNotIn("Traceback", err)
        # A token with non-compact separators is non-canonical too.
        spaced = self.retoken(json.dumps(
            parsed, sort_keys=True, separators=(", ", ": ")))
        out, err = self.run_status(
            repo, "status", "FEATURE-PROBE-D", "--to", TARGET_IN_DEV,
            "--apply", spaced, stdin=request, expected=1)
        self.assertIn("not canonical", err)

    def test_nested_duplicates_and_oversize_refuse_cleanly(self):
        repo = self.build_repo("status-decode-nest")
        request, token = self.preview_token(repo, "D")
        canonical_text = self.token_text(token)
        needle = '"target":"IN DEVELOPMENT"'
        self.assertEqual(1, canonical_text.count(needle))
        # Duplicate keys inside a nested object refuse cleanly (the
        # hook applies at every nesting level).
        dup_text = canonical_text.replace(
            needle, '"target":{"a":{"b":1,"b":2}}')
        out, err = self.run_status(
            repo, "status", "FEATURE-PROBE-D", "--to", TARGET_IN_DEV,
            "--apply", self.retoken(dup_text), stdin=request,
            expected=1)
        self.assertEqual("", out)
        self.assertIn("repeat keys", err)
        self.assertNotIn("Traceback", err)
        # The bounded length refuses pathological tokens before any
        # decoding; a deep value also stays inside the bound, so the
        # decoder's nesting failures remain clean refusals (the
        # request-side recursion probe covers the RecursionError
        # path above the bound).
        parsed = json.loads(canonical_text)
        parsed["workspace_root"] = "z" * 9000
        out, err = self.run_status(
            repo, "status", "FEATURE-PROBE-D", "--to", TARGET_IN_DEV,
            "--apply", self.retoken(json.dumps(
                parsed, sort_keys=True,
                separators=(",", ":"))), stdin=request, expected=1)
        self.assertEqual("", out)
        self.assertIn("exceeds the bounded length", err)
        self.assertNotIn("Traceback", err)


class CompanionCompleteTests(StatusCliProbe, unittest.TestCase):
    """The mediated schema-v2 completion gate (companion.py complete)
    over real ledgers: no-release completion from verified TESTING and
    release-scoped completion from READY FOR RELEASE for the verified
    candidate. Each success publishes exactly one COMPLETE history row
    with the canonical acceptance-evidence pointer; every refusal
    leaves the record, the unrelated bytes and the Git metadata
    untouched, and nothing is staged or committed."""

    def test_complete_without_release_from_testing(self):
        fid = "FEATURE-PROBE-C"
        fname = "20261201T000000Z-probe-c.md"
        rel = f"product/work/requirements/{fname}"
        unrelated_rel = "product/work/requirements/20261202T000000Z-ua.md"
        unrelated = record_bytes(
            v2_fields("FEATURE-PROBE-UA", "READY FOR DEVELOPMENT"),
            [], "READY FOR DEVELOPMENT")
        repo, manifest, root = self.build_with_context(
            "complete-no-release",
            {fname: record_bytes(
                v2_fields(fid, "TESTING", release="false"),
                evidence_sections(), "TESTING"),
             "20261202T000000Z-ua.md": unrelated})
        record_path = repo / rel
        original = record_path.read_bytes()
        self.assertEqual(1, history_row_count(original))
        oid = self.head_oid(repo)
        digest = self.spec_digest(rel, original.decode("utf-8"))
        ledger_path = repo / f"product/work/build-runs/{fid}/ACCEPTANCE.md"
        ledger_path.parent.mkdir(parents=True)
        ledger_path.write_bytes(ledger_bytes(digest, oid))
        unrelated_path = repo / unrelated_rel
        git_before = self.git_meta(repo)

        # Success: COMPLETE from verified TESTING — one new history
        # row, the recorded next action, the canonical acceptance
        # evidence link and the candidate; the body is preserved.
        out, _err = self.run_companion(
            repo, *self.complete_args(rel, manifest, root, oid))
        self.assertIn("Completed locally", out)
        published = record_path.read_bytes()
        text = published.decode("utf-8")
        self.assertIn("delivery_status: COMPLETE", text)
        self.assertEqual(2, history_row_count(published))
        self.assertIn("| TESTING | COMPLETE |", text)
        self.assertIn("- **Next action:** probe next", text)
        self.assertIn(
            f"- **Acceptance evidence:** [ACCEPTANCE.md]"
            f"(../build-runs/{fid}/ACCEPTANCE.md)", text)
        self.assertIn(f"- **Candidate revision:** {oid}", text)
        self.assertIn("# Feature: probe", text)
        self.assertIn("## Acceptance criteria", text)
        self.assertEqual(unrelated.encode("utf-8"),
                         unrelated_path.read_bytes())
        self.assertEqual(git_before, self.git_meta(repo))

        # An exactly repeated completion refuses at the source-stage
        # gate: no second row, no writes, nothing staged.
        _out, err = self.run_companion(
            repo, *self.complete_args(rel, manifest, root, oid),
            expected=1)
        self.assertIn(
            "completion without release requires the current "
            "delivery stage TESTING", err)
        self.assertEqual(published, record_path.read_bytes())
        self.assertEqual(unrelated.encode("utf-8"),
                         unrelated_path.read_bytes())
        self.assertEqual(git_before, self.git_meta(repo))

    def test_complete_release_scoped_same_candidate(self):
        fid = "FEATURE-PROBE-R2"
        fname = "20261201T000000Z-probe-r2.md"
        rel = f"product/work/requirements/{fname}"
        unrelated_rel = "product/work/requirements/20261202T000000Z-ua.md"
        unrelated = record_bytes(
            v2_fields("FEATURE-PROBE-UA2", "READY FOR DEVELOPMENT"),
            [], "READY FOR DEVELOPMENT")
        repo, manifest, root = self.build_with_context(
            "complete-release",
            {fname: record_bytes(
                v2_fields(fid, "READY FOR RELEASE", release="true"),
                evidence_sections(), "READY FOR RELEASE"),
             "20261202T000000Z-ua.md": unrelated})
        record_path = repo / rel
        unrelated_path = repo / unrelated_rel
        oid = self.head_oid(repo)
        # The verified candidate is stored in the tracking section (the
        # spec digest excludes it) as the supplied-candidate check.
        text = record_path.read_text(encoding="utf-8").replace(
            "- **Current blocker:** None",
            "- **Current blocker:** None\n"
            f"- **Candidate revision:** {oid}")
        record_path.write_text(text, encoding="utf-8")
        digest = self.spec_digest(rel, text)
        ledger_path = repo / f"product/work/build-runs/{fid}/ACCEPTANCE.md"
        ledger_path.parent.mkdir(parents=True)
        git_before = self.git_meta(repo)
        text_bytes = text.encode("utf-8")
        unrelated_bytes = unrelated.encode("utf-8")

        def assert_refusal_untouched(expected_record):
            """A completion refusal writes nothing anywhere."""
            self.assertEqual(expected_record, record_path.read_bytes())
            self.assertEqual(unrelated_bytes,
                             unrelated_path.read_bytes())
            self.assertEqual(git_before, self.git_meta(repo))

        # A fully verified ledger without the Release evidence pointer
        # refuses.
        ledger_path.write_bytes(ledger_bytes(digest, oid))
        _out, err = self.run_companion(
            repo, *self.complete_args(rel, manifest, root, oid),
            expected=1)
        self.assertIn("missing Release evidence", err)
        assert_refusal_untouched(text_bytes)

        # A pointer at the wrong revision refuses.
        ledger_path.write_bytes(
            ledger_bytes(digest, oid, release="d" * 40))
        _out, err = self.run_companion(
            repo, *self.complete_args(rel, manifest, root, oid),
            expected=1)
        self.assertIn("wrong revision in Release evidence", err)
        assert_refusal_untouched(text_bytes)

        # A stored candidate other than the supplied one refuses.
        mismatch = text.replace(
            f"- **Candidate revision:** {oid}",
            "- **Candidate revision:** " + "c" * 40)
        record_path.write_text(mismatch, encoding="utf-8")
        _out, err = self.run_companion(
            repo, *self.complete_args(rel, manifest, root, oid),
            expected=1)
        self.assertIn("stored Candidate revision", err)
        assert_refusal_untouched(mismatch.encode("utf-8"))

        # The real fixture pointer (Release evidence at the verified
        # candidate) with the stored candidate restored publishes:
        # READY FOR RELEASE -> COMPLETE, one new row, the release flag
        # and body preserved, nothing staged or committed.
        record_path.write_text(text, encoding="utf-8")
        ledger_path.write_bytes(ledger_bytes(digest, oid, release=oid))
        out, _err = self.run_companion(
            repo, *self.complete_args(rel, manifest, root, oid))
        self.assertIn("Completed locally", out)
        published = record_path.read_bytes()
        ptext = published.decode("utf-8")
        self.assertIn("delivery_status: COMPLETE", ptext)
        self.assertEqual(2, history_row_count(published))
        self.assertIn("| READY FOR RELEASE | COMPLETE |", ptext)
        self.assertIn("release_required: true", ptext)
        self.assertIn(f"- **Candidate revision:** {oid}", ptext)
        self.assertIn(
            f"- **Acceptance evidence:** [ACCEPTANCE.md]"
            f"(../build-runs/{fid}/ACCEPTANCE.md)", ptext)
        self.assertIn("# Feature: probe", ptext)
        self.assertEqual(unrelated_bytes,
                         unrelated_path.read_bytes())
        self.assertEqual(git_before, self.git_meta(repo))


class StatusClosedBlockTests(StatusCliProbe, unittest.TestCase):
    """The tracker status surface the completion gate complements:
    closed targets (COMPLETE/CLOSED) and disallowed DRAFT readiness
    refuse as pure reads, and approved block/unblock restores only the
    stored prior stage with named unblocking evidence."""

    def test_status_closed_targets_and_draft_readiness_refuse(self):
        repo = self.build(
            "status-closed-draft",
            {"20261201T000000Z-probe-x.md": record_bytes(
                v2_fields("FEATURE-PROBE-X", "TESTING",
                          release="false"),
                [], "TESTING"),
             "20261202T000000Z-draft.md": record_bytes(
                 v2_fields("FEATURE-PROBE-DRAFT", "BACKLOG",
                           requirements="DRAFT"),
                 [], "BACKLOG")})
        tree_before = snapshot_tree(repo)
        git_before = self.git_meta(repo)
        request = req_json()
        # Closed targets refuse: status records active-stage moves
        # only; the mediated completion gate owns COMPLETE.
        for target in ("COMPLETE", "CLOSED"):
            out, err = self.run_status(
                repo, "status", "FEATURE-PROBE-X", "--to", target,
                stdin=request, expected=1)
            self.assertEqual("", out)
            self.assertIn("closed/complete stage", err)
        # Disallowed DRAFT readiness refuses every transition.
        out, err = self.run_status(
            repo, "status", "FEATURE-PROBE-DRAFT", "--to",
            "READY FOR DEVELOPMENT", stdin=request, expected=1)
        self.assertEqual("", out)
        self.assertIn("require a READY feature record", err)
        # Every refusal is a pure read: nothing written or staged.
        self.assert_tree_equal(tree_before, snapshot_tree(repo))
        self.assertEqual(git_before, self.git_meta(repo))

    def test_approved_block_unblock_restores_prior_stage_only(self):
        fname = "20261201T000000Z-probe-bl.md"
        rel = f"product/work/requirements/{fname}"
        unrelated_rel = "product/work/requirements/20261202T000000Z-ua.md"
        unrelated = record_bytes(
            v2_fields("FEATURE-PROBE-UA3", "READY FOR DEVELOPMENT"),
            [], "READY FOR DEVELOPMENT")
        repo = self.build(
            "status-block-unblock",
            {fname: record_bytes(
                v2_fields("FEATURE-PROBE-BL", "IN DEVELOPMENT"),
                [], "IN DEVELOPMENT"),
             "20261202T000000Z-ua.md": unrelated})
        record_path = repo / rel
        unrelated_path = repo / unrelated_rel
        unrelated_bytes = unrelated.encode("utf-8")
        git_before = self.git_meta(repo)
        block = req_json(blocker="probe blocker", owner="probe owner",
                         unblocking_criterion="probe criterion")

        # Approved block: the preview is pure; the apply publishes one
        # row and records the prior stage from the record itself.
        tree_before = snapshot_tree(repo)
        _out, token, proposed = self.preview(
            repo, "FEATURE-PROBE-BL", "BLOCKED", block)
        self.assertIn("delivery_status: BLOCKED", proposed)
        self.assertIn(
            "- **Blocked prior stage:** IN DEVELOPMENT", proposed)
        self.assert_tree_equal(tree_before, snapshot_tree(repo))
        out, _err = self.run_status(
            repo, "status", "FEATURE-PROBE-BL", "--to", "BLOCKED",
            "--apply", token, stdin=block)
        self.assertIn("Applied locally", out)
        blocked = record_path.read_bytes()
        self.assertEqual(proposed.encode("utf-8"), blocked)
        self.assertEqual(2, history_row_count(blocked))
        self.assertIn("| IN DEVELOPMENT | BLOCKED |",
                      blocked.decode("utf-8"))
        self.assertEqual(unrelated_bytes,
                         unrelated_path.read_bytes())
        self.assertEqual(git_before, self.git_meta(repo))

        # Unblocking restores only the exact stored prior stage and
        # requires named evidence; both refusals are pure reads.
        tree_blocked = snapshot_tree(repo)
        _out, err = self.run_status(
            repo, "status", "FEATURE-PROBE-BL", "--to",
            "READY FOR REVIEW",
            stdin=req_json(evidence="unblock probe evidence"),
            expected=1)
        self.assertIn("can only restore its exact prior stage", err)
        _out, err = self.run_status(
            repo, "status", "FEATURE-PROBE-BL", "--to",
            "IN DEVELOPMENT", stdin=req_json(), expected=1)
        self.assertIn("unblocking requires 'evidence'", err)
        self.assert_tree_equal(tree_blocked, snapshot_tree(repo))
        self.assertEqual(unrelated_bytes,
                         unrelated_path.read_bytes())
        self.assertEqual(git_before, self.git_meta(repo))

        # The approved unblock to the prior stage with named evidence:
        # one new row, the evidence recorded, blocker metadata cleared.
        unblock = req_json(evidence="unblock probe evidence")
        _out, token, proposed = self.preview(
            repo, "FEATURE-PROBE-BL", "IN DEVELOPMENT", unblock)
        out, _err = self.run_status(
            repo, "status", "FEATURE-PROBE-BL", "--to",
            "IN DEVELOPMENT", "--apply", token, stdin=unblock)
        self.assertIn("Applied locally", out)
        unblocked = record_path.read_bytes()
        self.assertEqual(proposed.encode("utf-8"), unblocked)
        utext = unblocked.decode("utf-8")
        self.assertEqual(3, history_row_count(unblocked))
        self.assertIn("| BLOCKED | IN DEVELOPMENT |", utext)
        self.assertIn(
            "- **Unblocking evidence:** unblock probe evidence", utext)
        self.assertIn("- **Current blocker:** None", utext)
        self.assertNotIn("probe blocker", utext)
        self.assertNotIn("probe owner", utext)
        self.assertNotIn("probe criterion", utext)
        self.assertNotIn("- **Blocked prior stage:** IN DEVELOPMENT",
                         utext)
        self.assertEqual(unrelated_bytes,
                         unrelated_path.read_bytes())
        self.assertEqual(git_before, self.git_meta(repo))


if __name__ == "__main__":
    unittest.main()
