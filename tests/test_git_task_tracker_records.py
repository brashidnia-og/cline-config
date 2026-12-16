#!/usr/bin/env python3
"""Structural record parser fixtures for the optional git-task-tracker skill.

Covers the structural slice that init adoption and later list/validate
consume: AC-04 (adopt existing record bytes in place), AC-08 (mixed
valid/malformed records, literal and quoted delivery values, stable
read-only inventory) and AC-15 (mixed v1/v2 fixtures, legacy fields and
spellings survive parsing). The product repository is read-only here;
all load fixtures use real, disposable Git repositories under a
temporary directory with a hermetic HOME. No CLI, graph, board or
write behaviour is exercised — that is a later slice.

Contract under test (optional/git-task-tracker/scripts/records.py):
  * parse_record() validates the canonical UTC dated filename (ASCII
    digits only, whole-component match with no trailing newline), flat
    v1/v2 frontmatter with inert blank/comment lines (literal or quoted
    delivery, additive tracker_number on v1, depends_on as an inline
    list or YAML block list with [] vs absent, release_required
    required for READY v2 features), the schema delivery vocabularies
    with v1 alias normalization, kind/ID/parent consistency, the
    tightened status combinations (no DRAFT/COMPLETE, no READY/BACKLOG
    including the v1 DEFINING spelling; READY FOR RELEASE requires
    release_required true on v2 features), and exactly one real
    '## Delivery tracking' section tracked by fence delimiter and
    length;
  * malformed documents, duplicate frontmatter keys, missing IDs and
    unsupported schemas are diagnosed with the path, line number and
    expectation only — never the raw malformed line text or opaque
    invalid field contents; unknown ordinary metadata is preserved via
    raw bytes without semantic gating;
  * load_records() returns valid records in stable ascending filename
    order with diagnostics, flags duplicate canonical IDs and assigned
    tracker numbers with the colliding paths, and omits ambiguous
    matches from the actionable records; a missing or empty
    requirements directory is empty; dotfiles and non-Markdown support
    files are out of scope for the inventory, while record-shaped
    (.md) entries are validated and symlink/nested boundary problems
    are diagnosed; nothing is written.
"""

import dataclasses
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "optional" / "git-task-tracker" / "scripts"

# Load the modules under test directly from the optional package. The
# workspace module is registered in sys.modules under its plain sibling
# name so records.py's 'from workspace import TrackerError' resolves to
# the very module the fixtures assert against (one error class).
# Bytecode caching is suppressed for the loads so the source tree stays
# clean (DECISIONS.md item 2: the installed package lives inside the
# worktree).
_prev_dont_write_bytecode = sys.dont_write_bytecode
_saved_workspace = sys.modules.get("workspace")
sys.dont_write_bytecode = True
try:
    _ws_spec = importlib.util.spec_from_file_location(
        "workspace", SCRIPTS / "workspace.py")
    workspace_mod = importlib.util.module_from_spec(_ws_spec)
    sys.modules["workspace"] = workspace_mod
    _ws_spec.loader.exec_module(workspace_mod)

    _rec_spec = importlib.util.spec_from_file_location(
        "git_task_tracker_records_fixture", SCRIPTS / "records.py")
    records_mod = importlib.util.module_from_spec(_rec_spec)
    _rec_spec.loader.exec_module(records_mod)
finally:
    sys.dont_write_bytecode = _prev_dont_write_bytecode
    if _saved_workspace is None:
        sys.modules.pop("workspace", None)
    else:
        sys.modules["workspace"] = _saved_workspace

TrackerError = workspace_mod.TrackerError
Workspace = workspace_mod.Workspace
Record = records_mod.Record
Diagnostic = records_mod.Diagnostic
Inventory = records_mod.Inventory
parse_record = records_mod.parse_record
load_records = records_mod.load_records

# -- fixture documents ---------------------------------------------------

# Compact in-repo copy of the real FEATURE-001 record
# (product/work/requirements/20261128T030037Z-add-65536-thinking-budget-
# variant.md): the real frontmatter (including the quoted delivery
# value), real ID, real filename and real delivery-tracking shape.
# Prose is abbreviated so the fixture does not depend on mutable user
# files (verification strategy: copy current records into fixtures).
FEATURE_001_NAME = "20261128T030037Z-add-65536-thinking-budget-variant.md"
FEATURE_001_DOC = """---
requirements_schema_version: 1
kind: feature
id: FEATURE-001
requirements_status: READY
delivery_status: "COMPLETE"
parent_product: none
---

# Feature: Add a 65536 thinking-budget variant as the fifth tier of the cline-config OpenCode installer

## Objective and users

**User:** the operator of this repo. Compact fixture copy of the real
FEATURE-001 record; frontmatter, heading and delivery tracking shape are
the real ones, prose is abbreviated.

## Delivery tracking

The canonical current statuses are in frontmatter.

- **Primary owner:** requirements author; builder: OpenCode session
- **Current blocker:** None
- **Next action:** None — delivered.
- **Acceptance evidence:** [ACCEPTANCE.md](../build-runs/FEATURE-001/ACCEPTANCE.md)

### Status history

| UTC timestamp | From | To | Actor | Evidence / reason |
|---|---|---|---|---|
| 2026-11-28T03:00:37Z | DEFINING | READY TO BUILD | requirements author | v1 READY gate pass |
| 2026-11-28T07:36:29Z | IN PROGRESS | COMPLETE | builder | all ACs/RGs VERIFIED |
"""

BODY = """# Feature: Fixture record

## Objective

Fixture body used by the structural parser fixtures.

## Delivery tracking

The canonical current statuses are in frontmatter.

- **Primary owner:** fixture
- **Current blocker:** None
- **Next action:** None

### Status history

| UTC timestamp | From | To | Actor | Evidence / reason |
|---|---|---|---|---|
| 2026-12-01T00:00:00Z | DEFINING | BACKLOG | fixture | structural fixture |
"""


def make_doc(schema="1", kind="feature", rid="FEATURE-FIXTURE-001",
             req="DRAFT", delivery="DEFINING", parent="none", extra=None,
             body=BODY):
    """A valid-shaped record document (text) with overridable parts."""
    lines = [
        f"requirements_schema_version: {schema}",
        f"kind: {kind}",
        f"id: {rid}",
        f"requirements_status: {req}",
        f"delivery_status: {delivery}",
        f"parent_product: {parent}",
    ]
    if extra:
        lines.extend(extra)
    return "---\n" + "\n".join(lines) + "\n---\n\n" + body


def hermetic_env():
    """Environment for fixture git construction, free of repo pointers."""
    env = dict(os.environ)
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(name, None)
    return env


def git_setup(cwd, *args):
    result = subprocess.run(("git", "-c", "core.fsmonitor=false") + args,
                            cwd=cwd, env=hermetic_env(),
                            capture_output=True)
    if result.returncode != 0:
        raise AssertionError(
            f"git {args} in {cwd} failed: "
            f"{result.stderr.decode('utf-8', 'replace').strip()}")
    return result


class RepoFixtureMixin:
    """Disposable temp workspace with a hermetic HOME for git config."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="tracker-rec-test-")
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


class ParseFilenameTests(unittest.TestCase):
    """Canonical UTC dated filename validation."""

    def test_valid_dated_filenames(self):
        record = parse_record(FEATURE_001_NAME,
                              FEATURE_001_DOC.encode("utf-8"))
        self.assertEqual(record.path, FEATURE_001_NAME)
        for name in ("20261128T030037Z-add-65536-thinking-budget-variant.md",
                     "20261203T073442Z-derive-3d-map-layouts-skill.md",
                     "20260101T000000Z-a.md"):
            with self.subTest(name=name):
                parse_record(name, make_doc().encode("utf-8"))

    def test_impossible_timestamps_rejected(self):
        for name in ("20261301T000000Z-x.md",      # month 13
                     "20260230T000000Z-x.md",      # February 30
                     "20261128T250000Z-x.md",      # hour 25
                     "20261128T030061Z-x.md"):     # second 61
            with self.subTest(name=name):
                with self.assertRaises(TrackerError) as ctx:
                    parse_record(name, make_doc().encode("utf-8"))
                self.assertIn(name, str(ctx.exception))

    def test_slug_rules(self):
        for name in ("20261128T030037Z-Add-Record.md",   # uppercase
                     "20261128T030037Z-add_record.md",   # underscore
                     "20261128T030037Z-add--record.md",  # double dash
                     "20261128T030037Z--add.md",         # leading dash
                     "20261128T030037Z-add-.md",         # trailing dash
                     "20261128T030037Z-add.md.txt"):     # wrong extension
            with self.subTest(name=name):
                with self.assertRaises(TrackerError):
                    parse_record(name, make_doc().encode("utf-8"))
        parse_record("20261128T030037Z-add-record.md",
                     make_doc().encode("utf-8"))

    def test_missing_timestamp_or_slug(self):
        for name in ("README.md", "20261128030037Z-x.md",
                     "20261128T030037Z.md", "notes.txt"):
            with self.subTest(name=name):
                with self.assertRaises(TrackerError) as ctx:
                    parse_record(name, make_doc().encode("utf-8"))
                self.assertIn(name, str(ctx.exception))

    def test_ascii_digits_and_whole_string_match(self):
        # The digit classes are ASCII-only and the whole final path
        # component must match: non-ASCII decimal digits and any
        # trailing character (including a newline) are refused.
        for name in ("２0261128T030037Z-x.md",      # fullwidth digit
                     "2026１１２8T030037Z-x.md",    # fullwidth digits
                     "٢٠٢٦1128T030037Z-x.md",     # Arabic-Indic digits
                     "20261128T030037Z-р.md",      # non-ASCII slug
                     "20261128T030037Z-x.md\n",    # trailing newline
                     "20261128T030037Z-x.md\ny",   # embedded newline
                     "20261128T030037Z-x.md ",     # trailing space
                     ):
            with self.subTest(name=name):
                with self.assertRaises(TrackerError):
                    parse_record(name, make_doc().encode("utf-8"))
        # A clean component still parses.
        parse_record("20261128T030037Z-x.md",
                     make_doc().encode("utf-8"))

    def test_path_argument_validation(self):
        for bad in (None, 5, True, "", "a\0b"):
            with self.subTest(bad=bad):
                with self.assertRaises(TrackerError):
                    parse_record(bad, make_doc())
        with self.assertRaises(TrackerError):
            parse_record(FEATURE_001_NAME, "text not bytes")
        with self.assertRaises(TrackerError):
            parse_record(FEATURE_001_NAME, b"\xff\xfe not utf-8")


class ParseFrontmatterTests(unittest.TestCase):
    """Flat frontmatter structure, duplicates, missing keys, versions."""

    def test_missing_or_unterminated_frontmatter(self):
        with self.assertRaises(TrackerError) as ctx:
            parse_record(FEATURE_001_NAME, b"# no frontmatter\nbody\n")
        self.assertIn("missing YAML frontmatter", str(ctx.exception))
        with self.assertRaises(TrackerError) as ctx:
            parse_record(FEATURE_001_NAME,
                         b"---\nid: FEATURE-X\nbody without close\n")
        self.assertIn("unterminated", str(ctx.exception))

    def test_malformed_frontmatter_lines(self):
        for line in ("not a key line", "id:FEATURE-X", "- id: FEATURE-X",
                     "9key: value"):
            with self.subTest(line=line):
                doc = make_doc(extra=[line]).encode("utf-8")
                with self.assertRaises(TrackerError) as ctx:
                    parse_record(FEATURE_001_NAME, doc)
                self.assertIn("malformed frontmatter", str(ctx.exception))
        # 'key: value' with extra spacing is still a valid entry.
        spaced = make_doc(extra=["tracker_number:    7"]).encode("utf-8")
        record = parse_record(FEATURE_001_NAME, spaced)
        self.assertEqual(record.tracker_number, 7)

    def test_blank_and_comment_lines_are_inert(self):
        # Ordinary blank and comment lines inside frontmatter neither
        # become fields nor break parsing, wherever they appear.
        doc = ("---\n"
               "# leading comment\n"
               "requirements_schema_version: 1\n"
               "\n"
               "   \n"
               "kind: feature\n"
               "id: FEATURE-FIXTURE-001\n"
               "\t# indented comment\n"
               "requirements_status: DRAFT\n"
               "delivery_status: DEFINING\n"
               "parent_product: none\n"
               "# trailing comment\n"
               "---\n\n" + BODY)
        record = parse_record(FEATURE_001_NAME, doc.encode("utf-8"))
        self.assertEqual(record.record_id, "FEATURE-FIXTURE-001")
        self.assertEqual(record.delivery_normalized, "BACKLOG")
        # A comment that looks like a key is still inert.
        doc2 = make_doc().replace("id: FEATURE-FIXTURE-001",
                                  "id: FEATURE-FIXTURE-001\n"
                                  "# owner: alice")
        record2 = parse_record(FEATURE_001_NAME, doc2.encode("utf-8"))
        self.assertEqual(record2.record_id, "FEATURE-FIXTURE-001")
        # Blank/comment lines never mask a malformed key line.
        doc3 = make_doc(extra=["", "bad line", ""])
        with self.assertRaises(TrackerError) as ctx:
            parse_record(FEATURE_001_NAME, doc3.encode("utf-8"))
        self.assertIn("malformed frontmatter", str(ctx.exception))

    def test_duplicate_keys_rejected(self):
        doc = make_doc(extra=["id: FEATURE-OTHER-002"]).encode("utf-8")
        with self.assertRaises(TrackerError) as ctx:
            parse_record(FEATURE_001_NAME, doc)
        self.assertIn("duplicate frontmatter key 'id'", str(ctx.exception))
        # Duplicate unknown keys are still duplicate headers.
        doc = make_doc(extra=["owner: alice", "owner: bob"]).encode("utf-8")
        with self.assertRaises(TrackerError) as ctx:
            parse_record(FEATURE_001_NAME, doc)
        self.assertIn("duplicate frontmatter key 'owner'", str(ctx.exception))

    def test_missing_required_keys_rejected(self):
        base = make_doc().split("\n")
        for key in ("requirements_schema_version", "kind", "id",
                    "requirements_status", "delivery_status",
                    "parent_product"):
            with self.subTest(key=key):
                kept = [ln for ln in base
                        if not ln.startswith(key + ":")]
                doc = "\n".join(kept).encode("utf-8")
                with self.assertRaises(TrackerError) as ctx:
                    parse_record(FEATURE_001_NAME, doc)
                message = str(ctx.exception)
                self.assertIn("missing frontmatter key", message)
                self.assertIn(key, message)

    def test_empty_required_value_rejected(self):
        doc = make_doc().replace(
            "id: FEATURE-FIXTURE-001", "id:")
        with self.assertRaises(TrackerError) as ctx:
            parse_record(FEATURE_001_NAME, doc.encode("utf-8"))
        self.assertIn("is empty", str(ctx.exception))

    def test_unsupported_schema_versions(self):
        for schema in ("3", "0", "1x", "v2", '"1"', "1.0", ""):
            with self.subTest(schema=schema):
                doc = make_doc(schema=schema).encode("utf-8")
                with self.assertRaises(TrackerError) as ctx:
                    parse_record(FEATURE_001_NAME, doc)
                message = str(ctx.exception)
                # Missing (empty) value or unsupported version.
                self.assertTrue("unsupported requirements_schema_version"
                                in message or "is empty" in message,
                                message)
        # Positive control: a valid v2 document parses.
        parse_record(FEATURE_001_NAME,
                     make_doc(schema="2", delivery="BACKLOG")
                     .encode("utf-8"))

    def test_unknown_metadata_preserved_without_gating(self):
        doc = make_doc(extra=["owner: alice",
                               "reviewed_by: bob",
                               "custom_flag: 42"]).encode("utf-8")
        record = parse_record(FEATURE_001_NAME, doc)
        # Exact bytes preserved; unknown keys do not block parsing.
        self.assertEqual(record.raw, doc)
        self.assertEqual(record.record_id, "FEATURE-FIXTURE-001")

    def test_record_is_frozen(self):
        record = parse_record(FEATURE_001_NAME,
                              FEATURE_001_DOC.encode("utf-8"))
        with self.assertRaises(dataclasses.FrozenInstanceError):
            record.record_id = "FEATURE-CHANGED"


class ParseStatusTests(unittest.TestCase):
    """Vocabularies, v1 alias normalization, status combinations."""

    def test_v1_aliases_normalize_and_raw_is_preserved(self):
        # (raw spelling, normalized, requirements status that keeps the
        # combination valid: DEFINING normalizes to BACKLOG, which is
        # not valid on a READY requirement.)
        cases = [
            ("DEFINING", "BACKLOG", "DRAFT"),
            ("READY TO BUILD", "READY FOR DEVELOPMENT", "READY"),
            ("IN PROGRESS", "IN DEVELOPMENT", "READY"),
            ("READY FOR REVIEW", "READY FOR REVIEW", "READY"),
            ("TESTING", "TESTING", "READY"),
            ("COMPLETE", "COMPLETE", "READY"),
            ("BLOCKED", "BLOCKED", "READY"),
        ]
        for raw, normalized, req in cases:
            with self.subTest(raw=raw):
                record = parse_record(
                    FEATURE_001_NAME,
                    make_doc(schema="1", req=req, delivery=raw)
                    .encode("utf-8"))
                self.assertEqual(record.schema_version, 1)
                self.assertEqual(record.delivery_raw, raw)
                self.assertEqual(record.delivery_normalized, normalized)

    def test_v2_canonical_statuses(self):
        # (requirements status, release_required flag) that keeps each
        # combination valid: BACKLOG is not valid on READY; READY FOR
        # RELEASE requires release_required true on a v2 feature.
        cases = {
            "BACKLOG": ("DRAFT", None),
            "READY FOR DEVELOPMENT": ("READY", "false"),
            "IN DEVELOPMENT": ("READY", "false"),
            "READY FOR REVIEW": ("READY", "false"),
            "TESTING": ("READY", "false"),
            "READY FOR RELEASE": ("READY", "true"),
            "CLOSED": ("DRAFT", None),
            "BLOCKED": ("READY", "false"),
            "COMPLETE": ("READY", "false"),
        }
        for status in ("BACKLOG", "READY FOR DEVELOPMENT", "IN DEVELOPMENT",
                       "READY FOR REVIEW", "TESTING", "READY FOR RELEASE",
                       "CLOSED", "BLOCKED", "COMPLETE"):
            with self.subTest(status=status):
                req, flag = cases[status]
                extra = [] if flag is None else [f"release_required: {flag}"]
                record = parse_record(
                    FEATURE_001_NAME,
                    make_doc(schema="2", req=req, delivery=status,
                             extra=extra)
                    .encode("utf-8"))
                self.assertEqual(record.delivery_raw, status)
                self.assertEqual(record.delivery_normalized, status)

    def test_wrong_vocabulary_for_schema_rejected(self):
        # v1 aliases are not valid v2 spellings (upgrade gate).
        for alias in ("DEFINING", "READY TO BUILD", "IN PROGRESS"):
            with self.subTest(alias=alias):
                with self.assertRaises(TrackerError) as ctx:
                    parse_record(FEATURE_001_NAME,
                                 make_doc(schema="2", req="READY",
                                          delivery=alias).encode("utf-8"))
                self.assertIn("invalid delivery_status", str(ctx.exception))
        # v2-only statuses are not valid v1 spellings.
        for only_v2 in ("BACKLOG", "READY FOR RELEASE", "CLOSED"):
            with self.subTest(only_v2=only_v2):
                with self.assertRaises(TrackerError):
                    parse_record(FEATURE_001_NAME,
                                 make_doc(schema="1", req="READY",
                                          delivery=only_v2).encode("utf-8"))
        with self.assertRaises(TrackerError):
            parse_record(FEATURE_001_NAME,
                         make_doc(req="READY", delivery="SHIPPED")
                         .encode("utf-8"))
        with self.assertRaises(TrackerError) as ctx:
            parse_record(FEATURE_001_NAME,
                         make_doc(req="WIP", delivery="DEFINING")
                         .encode("utf-8"))
        self.assertIn("invalid requirements_status", str(ctx.exception))

    def test_invalid_status_combinations(self):
        # Development-stage delivery requires requirements READY.
        for delivery in ("IN PROGRESS", "READY FOR REVIEW", "TESTING"):
            with self.subTest(delivery=delivery):
                with self.assertRaises(TrackerError) as ctx:
                    parse_record(FEATURE_001_NAME,
                                 make_doc(req="DRAFT", delivery=delivery)
                                 .encode("utf-8"))
                self.assertIn("invalid status combination",
                              str(ctx.exception))
        with self.assertRaises(TrackerError):
            parse_record(FEATURE_001_NAME,
                         make_doc(schema="2", req="SUPERSEDED",
                                  delivery="READY FOR DEVELOPMENT")
                         .encode("utf-8"))
        # COMPLETE is not valid on a DRAFT requirement (v1 and v2).
        for schema, delivery in (("1", "COMPLETE"),
                                 ("2", "COMPLETE")):
            with self.subTest(schema=schema):
                with self.assertRaises(TrackerError) as ctx:
                    parse_record(FEATURE_001_NAME,
                                 make_doc(schema=schema, req="DRAFT",
                                          delivery=delivery)
                                 .encode("utf-8"))
                message = str(ctx.exception)
                self.assertIn("invalid status combination", message)
                self.assertIn("COMPLETE", message)
        # BACKLOG is not valid on a READY requirement; the v1 DEFINING
        # spelling normalizes to BACKLOG and is covered too.
        with self.assertRaises(TrackerError) as ctx:
            parse_record(FEATURE_001_NAME,
                         make_doc(schema="2", req="READY",
                                  delivery="BACKLOG",
                                  extra=["release_required: false"])
                         .encode("utf-8"))
        self.assertIn("BACKLOG is not valid on a READY requirement",
                      str(ctx.exception))
        with self.assertRaises(TrackerError) as ctx:
            parse_record(FEATURE_001_NAME,
                         make_doc(req="READY", delivery="DEFINING")
                         .encode("utf-8"))
        self.assertIn("BACKLOG is not valid on a READY requirement",
                      str(ctx.exception))
        # Valid combinations.
        parse_record(FEATURE_001_NAME,
                     make_doc(req="READY", delivery="IN PROGRESS")
                     .encode("utf-8"))
        parse_record(FEATURE_001_NAME,
                     make_doc(req="DRAFT", delivery="DEFINING")
                     .encode("utf-8"))
        parse_record(FEATURE_001_NAME,
                     make_doc(req="DRAFT", delivery="BLOCKED")
                     .encode("utf-8"))
        parse_record(FEATURE_001_NAME,
                     make_doc(req="READY", delivery="COMPLETE")
                     .encode("utf-8"))
        # v2 DRAFT/BLOCKED and DRAFT/CLOSED stay valid.
        parse_record(FEATURE_001_NAME,
                     make_doc(schema="2", req="DRAFT",
                              delivery="BLOCKED")
                     .encode("utf-8"))
        parse_record(FEATURE_001_NAME,
                     make_doc(schema="2", req="DRAFT",
                              delivery="CLOSED")
                     .encode("utf-8"))

    def test_kind_and_id_consistency(self):
        # Kind must be feature/product and the ID prefix must match it.
        with self.assertRaises(TrackerError) as ctx:
            parse_record(FEATURE_001_NAME,
                         make_doc(kind="story").encode("utf-8"))
        self.assertIn("invalid kind", str(ctx.exception))
        with self.assertRaises(TrackerError) as ctx:
            parse_record(FEATURE_001_NAME,
                         make_doc(kind="product").encode("utf-8"))
        self.assertIn("invalid product record ID", str(ctx.exception))
        with self.assertRaises(TrackerError) as ctx:
            parse_record(FEATURE_001_NAME,
                         make_doc(rid="PROJECT-001").encode("utf-8"))
        self.assertIn("invalid feature record ID", str(ctx.exception))
        with self.assertRaises(TrackerError):
            parse_record(FEATURE_001_NAME,
                         make_doc(rid="FEATURE-").encode("utf-8"))
        with self.assertRaises(TrackerError):
            parse_record(FEATURE_001_NAME,
                         make_doc(rid="feature-001").encode("utf-8"))
        record = parse_record(FEATURE_001_NAME,
                              make_doc(kind="product", rid="PRODUCT-001")
                              .encode("utf-8"))
        self.assertEqual(record.kind, "product")
        self.assertEqual(record.record_id, "PRODUCT-001")

    def test_parent_rules(self):
        # Standalone parent 'none' is valid; products must be standalone.
        record = parse_record(FEATURE_001_NAME, make_doc().encode("utf-8"))
        self.assertEqual(record.parent, "none")
        linked = parse_record(FEATURE_001_NAME,
                              make_doc(parent="PRODUCT-001").encode("utf-8"))
        self.assertEqual(linked.parent, "PRODUCT-001")
        with self.assertRaises(TrackerError) as ctx:
            parse_record(FEATURE_001_NAME,
                         make_doc(parent="FEATURE-001").encode("utf-8"))
        self.assertIn("parent_product", str(ctx.exception))
        with self.assertRaises(TrackerError):
            parse_record(FEATURE_001_NAME,
                         make_doc(kind="product", rid="PRODUCT-001",
                                  parent="PRODUCT-002").encode("utf-8"))


class ParseQuotingTests(unittest.TestCase):
    """Literal and quoted delivery values (AC-08)."""

    def test_literal_and_quoted_equivalence(self):
        literal = parse_record(FEATURE_001_NAME,
                               make_doc(req="READY",
                                        delivery="COMPLETE")
                               .encode("utf-8"))
        double = parse_record(FEATURE_001_NAME,
                              make_doc(req="READY",
                                       delivery='"COMPLETE"')
                              .encode("utf-8"))
        single = parse_record(FEATURE_001_NAME,
                              make_doc(req="READY",
                                       delivery="'COMPLETE'")
                              .encode("utf-8"))
        for record in (literal, double, single):
            self.assertEqual(record.delivery_raw, "COMPLETE")
            self.assertEqual(record.delivery_normalized, "COMPLETE")

    def test_quoted_multiword_v1_alias(self):
        record = parse_record(
            FEATURE_001_NAME,
            make_doc(req="READY", delivery='"READY TO BUILD"')
            .encode("utf-8"))
        self.assertEqual(record.delivery_raw, "READY TO BUILD")
        self.assertEqual(record.delivery_normalized,
                         "READY FOR DEVELOPMENT")

    def test_mismatched_quote_diagnosed(self):
        with self.assertRaises(TrackerError) as ctx:
            parse_record(FEATURE_001_NAME,
                         make_doc(req="READY",
                                  delivery='"COMPLETE')
                         .encode("utf-8"))
        self.assertIn("invalid delivery_status", str(ctx.exception))
        # A quoted ID is accepted (string field), quotes removed.
        record = parse_record(FEATURE_001_NAME,
                              make_doc(rid='"FEATURE-QUOTED-001"')
                              .encode("utf-8"))
        self.assertEqual(record.record_id, "FEATURE-QUOTED-001")


class ParseErrorHygieneTests(unittest.TestCase):
    """Errors carry path plus key/line/expectation, never raw content."""

    def test_malformed_line_text_is_not_echoed(self):
        secret = "SUPER-SECRET-LINE-CONTENT"
        # A '<secret>: x' line is a well-formed unknown-key entry (no
        # semantic gating), so only genuinely malformed shapes are used.
        for line in (secret, f"id:{secret}", f"- {secret}",
                     f"{secret} no colon value"):
            with self.subTest(line=line):
                doc = make_doc(extra=[line]).encode("utf-8")
                with self.assertRaises(TrackerError) as ctx:
                    parse_record(FEATURE_001_NAME, doc)
                message = str(ctx.exception)
                self.assertIn("malformed frontmatter line", message)
                self.assertNotIn(secret, message)

    def test_invalid_field_contents_are_not_echoed(self):
        secret = "OPAQUE-SECRET-VALUE"
        cases = [
            dict(schema=secret),
            dict(kind=secret),
            dict(rid=secret),
            dict(req=secret),
            dict(delivery=secret),
            dict(delivery=f'"{secret}"'),
            dict(parent=secret),
        ]
        for kwargs in cases:
            with self.subTest(kwargs=kwargs):
                doc = make_doc(**kwargs).encode("utf-8")
                with self.assertRaises(TrackerError) as ctx:
                    parse_record(FEATURE_001_NAME, doc)
                self.assertNotIn(secret, str(ctx.exception))
        for extra in ([f"tracker_number: {secret}"],
                      [f"depends_on: [{secret}]"],
                      ["depends_on:", f"  - {secret}"],
                      [f"release_required: {secret}"]):
            with self.subTest(extra=extra):
                doc = make_doc(extra=extra).encode("utf-8")
                with self.assertRaises(TrackerError) as ctx:
                    parse_record(FEATURE_001_NAME, doc)
                self.assertNotIn(secret, str(ctx.exception))


class ParseOptionalFieldTests(unittest.TestCase):
    """tracker_number, depends_on ([] vs absent), release_required."""

    def test_tracker_number_additive_on_v1_and_v2(self):
        # tracker_number is additive on both schemas; use a delivery
        # valid for each (DEFINING is v1-only, BACKLOG v2-only).
        for schema, delivery in (("1", "DEFINING"), ("2", "BACKLOG")):
            with self.subTest(schema=schema):
                record = parse_record(FEATURE_001_NAME,
                                      make_doc(schema=schema, req="DRAFT",
                                               delivery=delivery,
                                               extra=["tracker_number: 7"])
                                      .encode("utf-8"))
                self.assertEqual(record.tracker_number, 7)
        for bad in ("0", "-1", "abc", '"7"', "3.5", "7.0"):
            with self.subTest(bad=bad):
                with self.assertRaises(TrackerError) as ctx:
                    parse_record(FEATURE_001_NAME,
                                 make_doc(extra=[f"tracker_number: {bad}"])
                                 .encode("utf-8"))
                self.assertIn("tracker_number", str(ctx.exception))
        # Absent stays None; no default is invented.
        record = parse_record(FEATURE_001_NAME, make_doc().encode("utf-8"))
        self.assertIsNone(record.tracker_number)

    def test_depends_on_absent_empty_and_list(self):
        absent = parse_record(FEATURE_001_NAME, make_doc().encode("utf-8"))
        self.assertIsNone(absent.depends_on)
        empty = parse_record(FEATURE_001_NAME,
                             make_doc(extra=["depends_on: []"])
                             .encode("utf-8"))
        self.assertEqual(empty.depends_on, ())
        listed = parse_record(FEATURE_001_NAME,
                              make_doc(extra=[
                                  "depends_on: [FEATURE-002, "
                                  "FEATURE-003]"])
                              .encode("utf-8"))
        self.assertEqual(listed.depends_on, ("FEATURE-002", "FEATURE-003"))
        quoted = parse_record(FEATURE_001_NAME,
                              make_doc(extra=['depends_on: ["FEATURE-002"]'])
                              .encode("utf-8"))
        self.assertEqual(quoted.depends_on, ("FEATURE-002",))

    def test_depends_on_malformed(self):
        for value in ("FEATURE-002",          # not a list
                      "",                      # 'depends_on:' empty
                      "[garbage]",
                      "[FEATURE-002, PRODUCT-001]",  # not a feature ID
                      "[[FEATURE-002]]",
                      "[FEATURE-002"):
            with self.subTest(value=value):
                line = "depends_on:" if value == "" else f"depends_on: {value}"
                with self.assertRaises(TrackerError) as ctx:
                    parse_record(FEATURE_001_NAME,
                                 make_doc(extra=[line]).encode("utf-8"))
                self.assertIn("depends_on", str(ctx.exception))

    def test_depends_on_block_list(self):
        # YAML block lists (indented or top-level dashes) parse like
        # inline lists; quoted entries are accepted.
        indented = parse_record(
            FEATURE_001_NAME,
            make_doc(extra=["depends_on:",
                            "  - FEATURE-002",
                            "  - FEATURE-003"])
            .encode("utf-8"))
        self.assertEqual(indented.depends_on,
                         ("FEATURE-002", "FEATURE-003"))
        toplevel = parse_record(
            FEATURE_001_NAME,
            make_doc(extra=["depends_on:",
                            "- FEATURE-002",
                            "- FEATURE-003"])
            .encode("utf-8"))
        self.assertEqual(toplevel.depends_on,
                         ("FEATURE-002", "FEATURE-003"))
        quoted = parse_record(
            FEATURE_001_NAME,
            make_doc(extra=["depends_on:",
                            '  - "FEATURE-002"',
                            "  - 'FEATURE-003'"])
            .encode("utf-8"))
        self.assertEqual(quoted.depends_on, ("FEATURE-002", "FEATURE-003"))
        # Blank/comment lines inside the block are inert.
        mixed = parse_record(
            FEATURE_001_NAME,
            make_doc(extra=["depends_on:",
                            "  - FEATURE-002",
                            "",
                            "  # a note",
                            "  - FEATURE-003"])
            .encode("utf-8"))
        self.assertEqual(mixed.depends_on, ("FEATURE-002", "FEATURE-003"))
        # The block ends at the next key line.
        follows = parse_record(
            FEATURE_001_NAME,
            make_doc(extra=["depends_on:",
                            "  - FEATURE-002",
                            "tracker_number: 4"])
            .encode("utf-8"))
        self.assertEqual(follows.depends_on, ("FEATURE-002",))
        self.assertEqual(follows.tracker_number, 4)
        # Inline lists still parse (regression guard).
        inline = parse_record(
            FEATURE_001_NAME,
            make_doc(extra=["depends_on: [FEATURE-002]"])
            .encode("utf-8"))
        self.assertEqual(inline.depends_on, ("FEATURE-002",))

    def test_depends_on_block_list_malformed(self):
        # An empty block (no items) behaves like the empty scalar;
        # entries must be bare or quoted FEATURE- IDs.
        for extra in (["depends_on:"],
                      ["depends_on:", ""],
                      ["depends_on:", "  # only a comment"],
                      ["depends_on:", "  -"],
                      ["depends_on:", "  - garbage"],
                      ["depends_on:", "  - PRODUCT-001"],
                      ["depends_on:", "  - FEATURE-002 extra"]):
            with self.subTest(extra=extra):
                with self.assertRaises(TrackerError) as ctx:
                    parse_record(FEATURE_001_NAME,
                                 make_doc(extra=extra).encode("utf-8"))
                self.assertIn("depends_on", str(ctx.exception))
        # A duplicate depends_on (block then inline) is refused.
        with self.assertRaises(TrackerError) as ctx:
            parse_record(FEATURE_001_NAME,
                         make_doc(extra=["depends_on:",
                                         "  - FEATURE-002",
                                         "depends_on: []"])
                         .encode("utf-8"))
        self.assertIn("duplicate frontmatter key 'depends_on'",
                      str(ctx.exception))
        # Block lists are only valid for depends_on (required keys are
        # already present in the base document, so the additive and
        # unknown keys exercise the strict check here).
        for extra in (["owner:", "  - alice"],
                      ["tracker_number:", "  - 7"],
                      ["release_required:", "  - true"]):
            with self.subTest(extra=extra):
                with self.assertRaises(TrackerError) as ctx:
                    parse_record(FEATURE_001_NAME,
                                 make_doc(extra=extra).encode("utf-8"))
                self.assertIn("must be a scalar",
                              str(ctx.exception))

    def test_release_required_v2_rules(self):
        # Required for a READY v2 feature; no default is inferred.
        with self.assertRaises(TrackerError) as ctx:
            parse_record(FEATURE_001_NAME,
                         make_doc(schema="2", req="READY",
                                  delivery="READY FOR DEVELOPMENT")
                         .encode("utf-8"))
        self.assertIn("release_required", str(ctx.exception))
        for flag, expected in (("true", True), ("false", False)):
            with self.subTest(flag=flag):
                record = parse_record(
                    FEATURE_001_NAME,
                    make_doc(schema="2", req="DRAFT",
                             delivery="BACKLOG",
                             extra=[f"release_required: {flag}"])
                    .encode("utf-8"))
                self.assertIs(record.release_required, expected)
        # Not required for a READY v2 product, and optional on DRAFT
        # v2 features.
        parse_record(FEATURE_001_NAME,
                     make_doc(schema="2", kind="product", rid="PRODUCT-001",
                              req="READY", delivery="COMPLETE")
                     .encode("utf-8"))
        draft = parse_record(FEATURE_001_NAME,
                             make_doc(schema="2", req="DRAFT",
                                      delivery="BACKLOG",
                                      extra=["release_required: false"])
                             .encode("utf-8"))
        self.assertIs(draft.release_required, False)
        absent_draft = parse_record(FEATURE_001_NAME,
                                    make_doc(schema="2", req="DRAFT",
                                             delivery="BACKLOG")
                                    .encode("utf-8"))
        self.assertIsNone(absent_draft.release_required)
        # v1 records cannot carry the v2-only field.
        with self.assertRaises(TrackerError) as ctx:
            parse_record(FEATURE_001_NAME,
                         make_doc(schema="1",
                                  extra=["release_required: true"])
                         .encode("utf-8"))
        self.assertIn("schema v2 field", str(ctx.exception))
        # Bare booleans only.
        for bad in ("True", "TRUE", '"true"', "1", "yes"):
            with self.subTest(bad=bad):
                with self.assertRaises(TrackerError) as ctx:
                    parse_record(FEATURE_001_NAME,
                                 make_doc(schema="2", req="DRAFT",
                                          delivery="BACKLOG",
                                          extra=[f"release_required: "
                                                 f"{bad}"])
                                 .encode("utf-8"))
                self.assertIn("release_required", str(ctx.exception))

    def test_ready_for_release_requires_release_required_true(self):
        # A v2 feature may only sit in READY FOR RELEASE when
        # release_required is explicitly true; false rules it out.
        with self.assertRaises(TrackerError) as ctx:
            parse_record(FEATURE_001_NAME,
                         make_doc(schema="2", req="READY",
                                  delivery="READY FOR RELEASE",
                                  extra=["release_required: false"])
                         .encode("utf-8"))
        message = str(ctx.exception)
        self.assertIn("READY FOR RELEASE", message)
        self.assertIn("release_required", message)
        # True is a valid explicit choice.
        record = parse_record(
            FEATURE_001_NAME,
            make_doc(schema="2", req="READY",
                     delivery="READY FOR RELEASE",
                     extra=["release_required: true"])
            .encode("utf-8"))
        self.assertIs(record.release_required, True)
        # An absent flag is refused by the explicit-boolean rule first.
        with self.assertRaises(TrackerError) as ctx:
            parse_record(FEATURE_001_NAME,
                         make_doc(schema="2", req="READY",
                                  delivery="READY FOR RELEASE")
                         .encode("utf-8"))
        self.assertIn("release_required", str(ctx.exception))
        # The rule is feature-scoped: a v2 product is not gated by it.
        parse_record(FEATURE_001_NAME,
                     make_doc(schema="2", kind="product", rid="PRODUCT-001",
                              req="READY", delivery="READY FOR RELEASE",
                              extra=["release_required: false"])
                     .encode("utf-8"))
        # Other delivery statuses are unaffected by the flag value.
        parse_record(FEATURE_001_NAME,
                     make_doc(schema="2", req="READY",
                              delivery="COMPLETE",
                              extra=["release_required: false"])
                     .encode("utf-8"))
        # v1 has no READY FOR RELEASE spelling (vocabulary gate).
        with self.assertRaises(TrackerError):
            parse_record(FEATURE_001_NAME,
                         make_doc(schema="1", req="READY",
                                  delivery="READY FOR RELEASE")
                         .encode("utf-8"))


class ParseBodyTests(unittest.TestCase):
    """Exactly one real '## Delivery tracking' section; title."""

    def test_missing_section(self):
        doc = make_doc(body="# Feature: No tracking here\n\nbody only\n")
        with self.assertRaises(TrackerError) as ctx:
            parse_record(FEATURE_001_NAME, doc.encode("utf-8"))
        self.assertIn("missing the '## Delivery tracking' section",
                      str(ctx.exception))

    def test_duplicate_section(self):
        doc = make_doc(body=BODY + "\n## Delivery tracking\n\nagain\n")
        with self.assertRaises(TrackerError) as ctx:
            parse_record(FEATURE_001_NAME, doc.encode("utf-8"))
        self.assertIn("multiple '## Delivery tracking' sections",
                      str(ctx.exception))

    def test_fenced_mention_is_not_a_real_section(self):
        # A mention inside a code fence is not a real section.
        fenced_only = "# T\n\n```\n## Delivery tracking\n```\n"
        with self.assertRaises(TrackerError) as ctx:
            parse_record(FEATURE_001_NAME,
                         make_doc(body=fenced_only).encode("utf-8"))
        self.assertIn("missing the '## Delivery tracking' section",
                      str(ctx.exception))
        # A real section plus a fenced mention is still exactly one.
        parse_record(FEATURE_001_NAME,
                     make_doc(body=BODY + "\n~~~\n"
                                "## Delivery tracking\n"
                                "~~~\n").encode("utf-8"))
        # An unclosed fence hides the only heading: not real.
        with self.assertRaises(TrackerError):
            parse_record(FEATURE_001_NAME,
                         make_doc(body="# T\n\n```\n## Delivery tracking\n")
                         .encode("utf-8"))

    def test_fence_delimiters_and_lengths(self):
        # Fences are tracked by delimiter character and run length: a
        # fence closes only on the same character with an equal or
        # longer run and trailing whitespace only, so a literal
        # heading inside Markdown code cannot count.
        nested = "# T\n\n````\n```\n## Delivery tracking\n```\n````\n"
        with self.assertRaises(TrackerError) as ctx:
            parse_record(FEATURE_001_NAME,
                         make_doc(body=nested).encode("utf-8"))
        self.assertIn("missing the '## Delivery tracking' section",
                      str(ctx.exception))
        # A tilde line inside a backtick fence is content, not a close.
        mixed = "# T\n\n```\n~~~\n## Delivery tracking\n~~~\n```\n"
        with self.assertRaises(TrackerError) as ctx:
            parse_record(FEATURE_001_NAME,
                         make_doc(body=mixed).encode("utf-8"))
        self.assertIn("missing the '## Delivery tracking' section",
                      str(ctx.exception))
        # A closing delimiter with trailing content is fence content.
        with self.assertRaises(TrackerError) as ctx:
            parse_record(FEATURE_001_NAME,
                         make_doc(body="# T\n\n```\n"
                                    "## Delivery tracking\n``` x\n")
                         .encode("utf-8"))
        self.assertIn("missing the '## Delivery tracking' section",
                      str(ctx.exception))
        # A real section plus a nested-fence mention is still one.
        parse_record(FEATURE_001_NAME,
                     make_doc(body=BODY + "\n````markdown\n```\n"
                                "## Delivery tracking\n```\n````\n")
                     .encode("utf-8"))
        # A longer run of the same character closes a shorter fence.
        parse_record(FEATURE_001_NAME,
                     make_doc(body=BODY + "\n```\n## Delivery tracking\n"
                                "````\n").encode("utf-8"))

    def test_heading_shape(self):
        # Trailing whitespace on the canonical heading is tolerated.
        parse_record(FEATURE_001_NAME,
                     make_doc(body=BODY.replace("## Delivery tracking",
                                                "## Delivery tracking   ")
                     ).encode("utf-8"))
        # '###' subsections do not count as the section.
        with self.assertRaises(TrackerError):
            parse_record(FEATURE_001_NAME,
                         make_doc(body=BODY.replace(
                             "## Delivery tracking",
                             "### Delivery tracking")).encode("utf-8"))

    def test_title_extraction(self):
        record = parse_record(FEATURE_001_NAME,
                              make_doc().encode("utf-8"))
        self.assertEqual(record.title, "Feature: Fixture record")
        no_title = make_doc(body="## Delivery tracking\n\n- owner: none\n")
        record = parse_record(FEATURE_001_NAME, no_title.encode("utf-8"))
        self.assertIsNone(record.title)
        two_titles = make_doc(body="# First: A\n\n# Second: B\n\n"
                           "## Delivery tracking\n")
        record = parse_record(FEATURE_001_NAME, two_titles.encode("utf-8"))
        self.assertEqual(record.title, "First: A")

    def test_crlf_record_parses_and_raw_preserved(self):
        doc = make_doc(extra=["tracker_number: 4"]).encode("utf-8")
        crlf = doc.replace(b"\n", b"\r\n")
        record = parse_record(FEATURE_001_NAME, crlf)
        # Exact bytes preserved; fields parse across CRLF lines.
        self.assertEqual(record.raw, crlf)
        self.assertEqual(record.tracker_number, 4)
        self.assertEqual(record.delivery_normalized, "BACKLOG")


class ParseRealFixtureTests(unittest.TestCase):
    """The compact real FEATURE-001 fixture (AC-04/AC-15 shape)."""

    def setUp(self):
        self.record = parse_record(FEATURE_001_NAME,
                                   FEATURE_001_DOC.encode("utf-8"))

    def test_fields_from_real_fixture(self):
        record = self.record
        self.assertIsInstance(record, Record)
        self.assertEqual(record.path, FEATURE_001_NAME)
        self.assertEqual(record.raw, FEATURE_001_DOC.encode("utf-8"))
        self.assertEqual(record.schema_version, 1)
        self.assertEqual(record.kind, "feature")
        self.assertEqual(record.record_id, "FEATURE-001")
        # Quoted delivery value: raw spelling kept, normalization is
        # the identity for COMPLETE.
        self.assertEqual(record.delivery_raw, "COMPLETE")
        self.assertEqual(record.delivery_normalized, "COMPLETE")
        self.assertEqual(record.requirements_status, "READY")
        self.assertEqual(record.parent, "none")
        # v1 record without tracker additions stays valid; no defaults.
        self.assertIsNone(record.depends_on)
        self.assertIsNone(record.tracker_number)
        self.assertIsNone(record.release_required)
        self.assertTrue(record.title.startswith("Feature: Add a 65536"))

    def test_v1_record_survives_with_history_bytes(self):
        # The status history rows keep their original legacy spellings
        # in the raw bytes (AC-15: legacy fields and history survive).
        raw = self.record.raw.decode("utf-8")
        self.assertIn("| 2026-11-28T03:00:37Z | DEFINING | READY TO BUILD |",
                      raw)
        self.assertIn("### Status history", raw)


class LoadRecordsTests(RepoFixtureMixin, unittest.TestCase):
    """Inventory ordering, diagnostics, duplicates, no writes."""

    def setUp(self):
        super().setUp()
        self.root = self.make_repo("records")
        self.ws = Workspace(self.root)
        self.req_dir = self.root / "product" / "work" / "requirements"
        self.req_dir.mkdir(parents=True)

    def write(self, name, data):
        (self.req_dir / name).write_bytes(data)
        return name

    def load(self):
        return load_records(self.ws, "product/work")

    def test_missing_requirements_directory_is_empty(self):
        shutil.rmtree(self.req_dir)
        result = load_records(self.ws, "product/work")
        self.assertEqual(result.records, ())
        self.assertEqual(result.diagnostics, ())

    def test_empty_requirements_directory_is_empty(self):
        result = self.load()
        self.assertEqual(result.records, ())
        self.assertEqual(result.diagnostics, ())

    def test_wrong_type_requirements_path_diagnosed(self):
        shutil.rmtree(self.req_dir)
        (self.root / "product" / "work" / "requirements").write_bytes(b"x")
        result = self.load()
        self.assertEqual(result.records, ())
        self.assertEqual(len(result.diagnostics), 1)
        self.assertIn("not a directory", result.diagnostics[0].message)
        self.assertEqual(result.diagnostics[0].path, "product/work")

    def test_mixed_valid_malformed_and_quoting(self):
        good_a = self.write("20261128T030037Z-add-65536-thinking-budget-"
                            "variant.md",
                            FEATURE_001_DOC.encode("utf-8"))
        good_b = self.write("20261203T073442Z-derive-3d-map-layouts-skill.md",
                            make_doc(rid="FEATURE-OTHER-001",
                                     delivery='"IN PROGRESS"',
                                     req="READY").encode("utf-8"))
        broken = self.write("20261204T000000Z-broken-record.md",
                            b"---\nid: FEATURE-BROKEN\nmore: stuff\n")
        support = self.write("notes.txt", b"scratch")
        result = self.load()
        self.assertIsInstance(result, Inventory)
        # Valid records only, stable ascending filename order.
        self.assertEqual([r.path for r in result.records],
                         [f"product/work/requirements/{good_a}",
                          f"product/work/requirements/{good_b}"])
        by_id = {r.record_id: r for r in result.records}
        self.assertEqual(by_id["FEATURE-001"].delivery_normalized,
                         "COMPLETE")
        self.assertEqual(by_id["FEATURE-OTHER-001"].delivery_raw,
                         "IN PROGRESS")
        # The malformed .md record is diagnosed by path; non-Markdown
        # support files are out of scope and never diagnosed.
        self.assertTrue(all(isinstance(d, Diagnostic)
                            for d in result.diagnostics))
        messages = {d.path: d.message for d in result.diagnostics}
        self.assertIn("product/work/requirements/" + broken, messages)
        self.assertIn("unterminated", messages["product/work/requirements/"
                                                     + broken])
        self.assertNotIn("product/work/requirements/" + support, messages)
        self.assertEqual(len(result.diagnostics), 1)

    def test_stable_dated_filename_order(self):
        # Written out of order; inventory must sort by filename
        # (dated ascending, filename as tie-breaker).
        self.write("20261203T073442Z-zulu.md",
                   make_doc(rid="FEATURE-ZULU").encode("utf-8"))
        self.write("20261128T030037Z-alpha.md",
                   make_doc(rid="FEATURE-ALPHA").encode("utf-8"))
        self.write("20261201T000000Z-mike.md",
                   make_doc(rid="FEATURE-MIKE").encode("utf-8"))
        result = self.load()
        names = [Path(r.path).name for r in result.records]
        self.assertEqual(names, ["20261128T030037Z-alpha.md",
                                 "20261201T000000Z-mike.md",
                                 "20261203T073442Z-zulu.md"])

    def test_duplicate_canonical_ids_flagged_and_withheld(self):
        self.write("20261128T030037Z-first.md",
                   make_doc(rid="FEATURE-DUP-001").encode("utf-8"))
        self.write("20261203T073442Z-second.md",
                   make_doc(rid="FEATURE-DUP-001").encode("utf-8"))
        self.write("20261204T000000Z-unique.md",
                   make_doc(rid="FEATURE-UNIQUE-001").encode("utf-8"))
        result = self.load()
        # Both ambiguous matches omitted; unrelated record kept.
        self.assertEqual([r.record_id for r in result.records],
                         ["FEATURE-UNIQUE-001"])
        flags = [d for d in result.diagnostics
                 if "duplicate record ID" in d.message]
        self.assertEqual(len(flags), 1)
        message = flags[0].message
        # Both colliding paths named.
        self.assertIn("20261128T030037Z-first.md", message)
        self.assertIn("20261203T073442Z-second.md", message)
        self.assertIn("FEATURE-DUP-001", message)

    def test_duplicate_tracker_numbers_flagged_and_withheld(self):
        self.write("20261128T030037Z-a.md",
                   make_doc(rid="FEATURE-NUM-A",
                            extra=["tracker_number: 5"]).encode("utf-8"))
        self.write("20261203T073442Z-b.md",
                   make_doc(rid="FEATURE-NUM-B",
                            extra=["tracker_number: 5"]).encode("utf-8"))
        self.write("20261204T000000Z-c.md",
                   make_doc(rid="FEATURE-NUM-C",
                            extra=["tracker_number: 6"]).encode("utf-8"))
        result = self.load()
        self.assertEqual([r.record_id for r in result.records],
                         ["FEATURE-NUM-C"])
        flags = [d for d in result.diagnostics
                 if "duplicate tracker number" in d.message]
        self.assertEqual(len(flags), 1)
        message = flags[0].message
        self.assertIn("20261128T030037Z-a.md", message)
        self.assertIn("20261203T073442Z-b.md", message)

    def test_unsafe_and_wrong_type_entries_diagnosed(self):
        valid = self.write("20261128T030037Z-valid.md",
                           make_doc().encode("utf-8"))
        subdir = self.req_dir / "20261201T000000Z-subdir.md"
        subdir.mkdir()
        link = self.req_dir / "20261202T000000Z-link.md"
        link.symlink_to(self.req_dir / valid)
        result = self.load()
        # The valid sibling still loads.
        self.assertEqual([r.path for r in result.records],
                         [f"product/work/requirements/{valid}"])
        paths = {d.path for d in result.diagnostics}
        # Record-shaped (.md) entries that are nested directories or
        # symlinks are still diagnosed at the workspace boundary.
        self.assertIn("product/work/requirements/" + subdir.name, paths)
        self.assertIn("product/work/requirements/" + link.name, paths)

    def test_support_files_and_dotfiles_out_of_scope(self):
        # Dotfiles and non-Markdown regular support files are out of
        # scope for the inventory: they never produce diagnostics, and
        # they never mask a real record beside them.
        valid = self.write("20261128T030037Z-valid.md",
                           make_doc().encode("utf-8"))
        self.write(".gitkeep", b"")
        self.write(".DS_Store", b"\x00\x01\x02 junk")
        self.write("notes.txt", b"scratch notes")
        self.write("README", b"# not a record\n")
        self.write("20261203T000000Z-scratch.json", b"{}")
        (self.req_dir / "plain-subdir").mkdir()
        (self.req_dir / "notes").symlink_to(self.req_dir / valid)
        result = self.load()
        self.assertEqual([r.path for r in result.records],
                         [f"product/work/requirements/{valid}"])
        self.assertEqual(result.diagnostics, ())

    def test_malformed_md_record_paths_validated(self):
        # Suspicious .md record paths are still validated and diagnosed
        # even when only the name (not the bytes) is non-canonical.
        valid = self.write("20261128T030037Z-valid.md",
                           make_doc().encode("utf-8"))
        non_canonical = self.write("record-notes.md", b"# notes\n")
        result = self.load()
        self.assertEqual([r.path for r in result.records],
                         [f"product/work/requirements/{valid}"])
        paths = {d.path for d in result.diagnostics}
        self.assertIn("product/work/requirements/" + non_canonical, paths)
        self.assertEqual(len(result.diagnostics), 1)

    def test_unknown_metadata_and_v1_no_additions_survive_loading(self):
        self.write(FEATURE_001_NAME, FEATURE_001_DOC.encode("utf-8"))
        self.write("20261203T073442Z-extra.md",
                   make_doc(extra=["owner: alice"]).encode("utf-8"))
        result = self.load()
        self.assertEqual(len(result.records), 2)
        self.assertEqual(result.records[0].record_id, "FEATURE-001")
        self.assertIsNone(result.records[0].tracker_number)
        self.assertEqual(result.diagnostics, ())

    def test_absolute_tracker_root_within_workspace(self):
        self.write("20261128T030037Z-abs.md", make_doc().encode("utf-8"))
        # Use the canonical workspace root: temp paths may traverse
        # symlinks, and Workspace resolves them away.
        result = load_records(self.ws,
                              str(self.ws.root / "product" / "work"))
        self.assertEqual(len(result.records), 1)
        self.assertEqual(result.records[0].record_id,
                         "FEATURE-FIXTURE-001")

    def test_invalid_tracker_root_argument(self):
        for bad in (None, 5, True, "", "   "):
            with self.subTest(bad=bad):
                with self.assertRaises(TrackerError):
                    load_records(self.ws, bad)
        with self.assertRaises(TrackerError):
            load_records(object(), "product/work")

    def test_loading_writes_nothing(self):
        self.write(FEATURE_001_NAME, FEATURE_001_DOC.encode("utf-8"))
        self.write("20261203T073442Z-extra.md",
                   make_doc(extra=["owner: alice"]).encode("utf-8"))

        def snapshot_state():
            state = {}
            for path in sorted(self.root.rglob("*")):
                rel = path.relative_to(self.root).as_posix()
                if rel.startswith(".git/") or rel == ".git":
                    continue
                if path.is_file():
                    state[rel] = path.read_bytes()
                else:
                    state[rel] = None
            return state

        before = snapshot_state()
        index = self.root / ".git" / "index"
        index_before = index.stat().st_mtime_ns if index.exists() else None
        status_before = self.ws.git("status", "--porcelain").stdout
        result = self.load()
        self.assertEqual(len(result.records), 2)
        self.assertEqual(snapshot_state(), before)
        index_after = index.stat().st_mtime_ns if index.exists() else None
        self.assertEqual(index_before, index_after,
                         "loads must not refresh/write the Git index")
        self.assertEqual(self.ws.git("status", "--porcelain").stdout,
                         status_before)


if __name__ == "__main__":
    unittest.main()
