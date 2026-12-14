#!/usr/bin/env python3
"""Query CLI fixtures for the optional git-task-tracker skill.

Covers the automated query slice of AC-08 (stable, read-only ``list``
and Markdown over mixed valid/malformed records with literal and quoted
delivery values, ``validate`` diagnostics), AC-10 (``next`` eligibility
over COMPLETE, incomplete, CLOSED, missing, absent and cyclic standalone
dependencies, a DRAFT candidate, and PRD-governed parents including the
empty-declaration contradiction), AC-17 (the grouped v2 board: numeric
product/epic/task IDs, an escaped pipe in a title, nested epic grouping,
an empty epic, ungrouped work and canonical links), AC-18 (negative
PRD rows: unknown epic membership, mismatched parent/path, a duplicate
epic ID and a dependency naming an epic, plus duplicate/malformed
records that stay diagnosed while valid records still list) and the
read-only ``status`` slice (canonical and numeric identifier
resolution, normalized v1 delivery, delivery-tracking fields, product
reads, epic-number refusal and pure-read snapshots).

Every case drives the real subprocess CLI (``list``, ``list --format
markdown``, ``next``, ``status``, ``validate``) against a disposable
Git repository
with a hermetic HOME, reusing :class:`InitCliFixture` from
``test_git_task_tracker_init.py`` (never its concrete TestCase classes).
Each read command asserts its exit status (1 whenever diagnostics
exist) and must leave the whole working-tree and Git snapshot
untouched. Note: ``init`` refuses a tree with record-level inventory
diagnostics, so malformed/duplicate records are dropped after
activation, the way a post-adoption edit would land them.

Run with:
    python -m unittest discover -s tests -p 'test_git_task_tracker_queries.py' -v
"""

import unittest

from test_git_task_tracker_init import InitCliFixture, snapshot_tree


# -- fixture document helpers ------------------------------------------

def record_bytes(fields, title,
                 tracking=("- **Current blocker:** None",)):
    """One record document: ordered frontmatter pairs, a title heading
    and the canonical delivery-tracking section."""
    lines = ["---"]
    lines += [f"{key}: {value}" for key, value in fields]
    lines += ["---", "", f"# {title}", "", "## Delivery tracking", ""]
    lines += list(tracking)
    return "\n".join(lines) + "\n"


def prd_bytes(fields, feature_rows, epic_rows=None, epic_column=False):
    """One PRD document: Feature index (+ optional Epic index on v2) and
    the delivery section. ``feature_rows`` are full table cell tuples."""
    header = "| Feature ID | Requirements path | Depends on | Status |"
    rule = "|---|---|---|---|"
    if epic_column:
        header += " Epic |"
        rule += "---|"
    lines = ["---"]
    lines += [f"{key}: {value}" for key, value in fields]
    lines += ["---", "", "# Product: fixture PRD", "",
              "### Feature index", "", header, rule]
    lines += ["| " + " | ".join(row) + " |" for row in feature_rows]
    if epic_rows:
        lines += ["", "### Epic index", "", "| ID | Title | Goal |",
                  "|---|---|---|"]
        lines += [f"| {number} | {title} | {goal} |"
                  for number, title, goal in epic_rows]
    lines += ["", "## Delivery tracking", "",
              "- **Current blocker:** None"]
    return "\n".join(lines) + "\n"


def product_fields(schema, pid, delivery, number=None):
    fields = [("requirements_schema_version", str(schema)),
              ("kind", "product"), ("id", pid),
              ("requirements_status", "READY"),
              ("delivery_status", delivery),
              ("parent_product", "none")]
    if number is not None:
        fields.append(("tracker_number", str(number)))
    return fields


def feature_fields(fid, requirements="READY",
                   delivery="READY FOR DEVELOPMENT", parent="none",
                   depends=None, number=None):
    """``depends`` None keeps the declaration absent; ``()`` is the
    explicit empty list. READY v2 features carry release_required."""
    fields = [("requirements_schema_version", "2"),
              ("kind", "feature"), ("id", fid),
              ("requirements_status", requirements),
              ("delivery_status", delivery),
              ("parent_product", parent)]
    if depends is not None:
        fields.append(("depends_on",
                       "[]" if not depends
                       else "[" + ", ".join(depends) + "]"))
    if number is not None:
        fields.append(("tracker_number", str(number)))
    if requirements == "READY":
        fields.append(("release_required", "false"))
    return fields


# -- scenario 1: v1 PRD over v2 features, standalone dependency matrix --

S1_DOCS = {
    "20261201T000000Z-product-alpha.md": prd_bytes(
        product_fields(1, "PRODUCT-ALPHA", '"IN PROGRESS"'),
        [("FEATURE-CONFLICT", "20261213T000000Z-conflict.md",
          "FEATURE-CORE", "READY"),
         ("FEATURE-PRD-GOVERN", "20261214T000000Z-prd-governed.md",
          "FEATURE-CORE", "READY")]),
    "20261202T000000Z-core-prereq.md": record_bytes(
        feature_fields("FEATURE-CORE", delivery='"COMPLETE"', depends=()),
        "Feature: core prereq"),
    "20261203T000000Z-inflight-prereq.md": record_bytes(
        feature_fields("FEATURE-INFLIGHT", delivery="IN DEVELOPMENT",
                       depends=()),
        "Feature: inflight prereq"),
    "20261204T000000Z-closed-prereq.md": record_bytes(
        feature_fields("FEATURE-CLOSED", delivery="CLOSED", depends=()),
        "Feature: closed prereq"),
    "20261205T000000Z-dep-inflight.md": record_bytes(
        feature_fields("FEATURE-DEP-INFLIGHT",
                       depends=("FEATURE-INFLIGHT",)),
        "Feature: depends on inflight"),
    "20261206T000000Z-dep-closed.md": record_bytes(
        feature_fields("FEATURE-DEP-CLOSED",
                       depends=("FEATURE-CLOSED",)),
        "Feature: depends on closed"),
    "20261207T000000Z-dep-missing.md": record_bytes(
        feature_fields("FEATURE-DEP-MISSING",
                       depends=("FEATURE-404",)),
        "Feature: depends on missing"),
    "20261208T000000Z-undecidable.md": record_bytes(
        feature_fields("FEATURE-UNDEC"),
        "Feature: no dependency declaration"),
    "20261209T000000Z-cycle-a.md": record_bytes(
        feature_fields("FEATURE-CYCA", depends=("FEATURE-CYCB",)),
        "Feature: cycle a"),
    "20261210T000000Z-cycle-b.md": record_bytes(
        feature_fields("FEATURE-CYCB", depends=("FEATURE-CYCA",)),
        "Feature: cycle b"),
    "20261211T000000Z-eligible-standalone.md": record_bytes(
        feature_fields("FEATURE-OK", depends=("FEATURE-CORE",)),
        "Feature: eligible standalone"),
    "20261212T000000Z-draft-candidate.md": record_bytes(
        feature_fields("FEATURE-DRAFT", requirements="DRAFT",
                       delivery="BACKLOG", depends=()),
        "Feature: draft candidate"),
    "20261213T000000Z-conflict.md": record_bytes(
        feature_fields("FEATURE-CONFLICT", parent="PRODUCT-ALPHA",
                       depends=()),
        "Feature: empty declaration vs PRD row"),
    "20261214T000000Z-prd-governed.md": record_bytes(
        feature_fields("FEATURE-PRD-GOVERN", parent="PRODUCT-ALPHA"),
        "Feature: PRD-governed dependency"),
}

# -- scenario 2: valid grouped v2 PRD ------------------------------------

S2_DOCS = {
    "20261201T000000Z-product-demo.md": prd_bytes(
        product_fields(2, "PRODUCT-DEMO", "IN DEVELOPMENT", number=1),
        [("FEATURE-INIT", "20261202T000000Z-init-tracker.md", "none",
          "READY", "2"),
         ("FEATURE-LIST", "20261203T000000Z-list-tasks.md",
          "FEATURE-INIT", "READY", "2"),
         ("FEATURE-UNGROUPED", "20261204T000000Z-ungrouped-work.md",
          "none", "READY", "none")],
        epic_rows=[(2, "MVP shell", "Ship the core shell"),
                   (5, "Polish", "Nothing to polish yet")],
        epic_column=True),
    "20261202T000000Z-init-tracker.md": record_bytes(
        feature_fields("FEATURE-INIT", number=3, parent="PRODUCT-DEMO"),
        "Task: Initialize | wire tracker"),
    "20261203T000000Z-list-tasks.md": record_bytes(
        feature_fields("FEATURE-LIST", number=4, parent="PRODUCT-DEMO"),
        "Story: List tasks"),
    "20261204T000000Z-ungrouped-work.md": record_bytes(
        feature_fields("FEATURE-UNGROUPED", number=6,
                       parent="PRODUCT-DEMO"),
        "Task: Ungrouped chores"),
}

# -- scenario 3: negative PRD rows, duplicate and malformed records ------
# init refuses record-level inventory diagnostics, so the malformed and
# duplicate records are dropped after activation (S3_LATE); the PRD-level
# defects (duplicate epic ID, defective rows) do not block activation.

S3_ADOPTED = {
    "20261201T000000Z-product-dup.md": prd_bytes(
        product_fields(2, "PRODUCT-DUP", "IN DEVELOPMENT"),
        [("FEATURE-UNKNOWN-EPIC", "20261203T000000Z-unknown-epic.md",
          "none", "READY", "2")],
        epic_rows=[(2, "Alpha", "goal"), (2, "Beta", "goal")],
        epic_column=True),
    "20261202T000000Z-product-rows.md": prd_bytes(
        product_fields(2, "PRODUCT-ROWS", "IN DEVELOPMENT"),
        [("FEATURE-UNKNOWN-EPIC", "20261203T000000Z-unknown-epic.md",
          "none", "READY", "9"),
         ("FEATURE-PARENT", "20261204T000000Z-parent-mismatch.md",
          "none", "READY", "none"),
         ("FEATURE-PATH", "20261299T000000Z-wrong-path.md",
          "none", "READY", "none")],
        epic_rows=[(2, "Alpha", "goal")],
        epic_column=True),
    "20261203T000000Z-unknown-epic.md": record_bytes(
        feature_fields("FEATURE-UNKNOWN-EPIC", parent="PRODUCT-ROWS"),
        "Task: unknown epic"),
    "20261204T000000Z-parent-mismatch.md": record_bytes(
        feature_fields("FEATURE-PARENT"),
        "Task: parent mismatch"),
    "20261205T000000Z-path-mismatch.md": record_bytes(
        feature_fields("FEATURE-PATH", parent="PRODUCT-ROWS"),
        "Task: path mismatch"),
    "20261209T000000Z-valid-work.md": record_bytes(
        feature_fields("FEATURE-VALID", depends=()),
        "Task: valid work"),
}

S3_LATE = {
    # A dependency naming an epic: the record itself is malformed.
    "20261206T000000Z-epic-dep.md": record_bytes(
        feature_fields("FEATURE-EPICNUM", depends=("2",)),
        "Task: dependency naming an epic"),
    # Duplicate canonical ID: both records are withheld.
    "20261207T000000Z-dup-a.md": record_bytes(
        feature_fields("FEATURE-SAME", requirements="DRAFT",
                       delivery="BACKLOG"),
        "Task: duplicate a"),
    "20261208T000000Z-dup-b.md": record_bytes(
        feature_fields("FEATURE-SAME", requirements="DRAFT",
                       delivery="BACKLOG"),
        "Task: duplicate b"),
    # Malformed status combination: READY + BACKLOG.
    "20261210T000000Z-malformed.md": record_bytes(
        feature_fields("FEATURE-MALFORMED", delivery="BACKLOG"),
        "Task: malformed"),
}

# -- scenario 4: status report, identifier resolution and pure reads ----

S4_DOCS = {
    "20261201T000000Z-product-status.md": prd_bytes(
        product_fields(2, "PRODUCT-STATUS", "IN DEVELOPMENT", number=1),
        [("FEATURE-STATUS", "20261202T000000Z-status-feature.md",
          "none", "READY", "2")],
        epic_rows=[(2, "Status epic", "Track the status report")],
        epic_column=True),
    "20261202T000000Z-status-feature.md": record_bytes(
        [("requirements_schema_version", "1"),
         ("kind", "feature"),
         ("id", "FEATURE-STATUS"),
         ("requirements_status", "READY"),
         ("delivery_status", "READY TO BUILD"),
         ("parent_product", "PRODUCT-STATUS"),
         ("tracker_number", "7"),
         ("depends_on", "[]")],
        "Feature: status report",
        tracking=[
            "- **Current blocker:** Waiting for review",
            "- **Next action:** Run targeted tests",
            "- **Blocked prior stage:** Implementation",
            "- **Acceptance evidence:** unittest exit 0",
            "- **Branches:** feature/status",
        ]),
}


class QueryCliTests(InitCliFixture, unittest.TestCase):
    """Real-CLI query fixtures; every read leaves the snapshot pure."""

    def build_repo(self, name, docs, late_docs=None):
        repo = self.make_repo(name)
        target = repo / "product/work/requirements"
        target.mkdir(parents=True)
        for filename, data in docs.items():
            (target / filename).write_bytes(data.encode("utf-8"))
        self.commit_all(repo)
        out, _ = self.run_cli(repo, "init")
        self.run_cli(repo, "init", "--apply", self.approval_token(out))
        for filename, data in (late_docs or {}).items():
            (target / filename).write_bytes(data.encode("utf-8"))
        return repo

    def read(self, repo, *args, expected=0):
        """One read-only CLI command; the whole snapshot must not move."""
        tree_before = snapshot_tree(repo)
        git_before = self.snapshot_git(repo)
        out, err = self.run_cli(repo, *args, expected=expected)
        self.assertEqual("", err)
        self.assert_tree_equal(tree_before, snapshot_tree(repo))
        self.assertEqual(git_before, self.snapshot_git(repo))
        return out

    def test_mixed_authority_list_next_validate(self):
        repo = self.build_repo("queries-mixed", S1_DOCS)

        # list: all 14 valid records in stable dated order (the quoted
        # v1/v2 delivery spellings normalize), plus exactly four
        # diagnostics; exit 1.
        out = self.read(repo, "list", expected=1)
        lines = out.splitlines()
        records = [line for line in lines
                   if not line.startswith("diagnostic ")]
        self.assertEqual(
            ["PRODUCT-ALPHA", "FEATURE-CORE", "FEATURE-INFLIGHT",
             "FEATURE-CLOSED", "FEATURE-DEP-INFLIGHT", "FEATURE-DEP-CLOSED",
             "FEATURE-DEP-MISSING", "FEATURE-UNDEC", "FEATURE-CYCA",
             "FEATURE-CYCB", "FEATURE-OK", "FEATURE-DRAFT",
             "FEATURE-CONFLICT", "FEATURE-PRD-GOVERN"],
            [line.split("  ")[0] for line in records])
        self.assertEqual(
            [f"product/work/requirements/{name}" for name in sorted(S1_DOCS)],
            [line.rsplit("  ", 1)[-1] for line in records])
        self.assertIn(
            "PRODUCT-ALPHA  product  READY  IN DEVELOPMENT  "
            "product/work/requirements/20261201T000000Z-product-alpha.md",
            records)
        self.assertIn(
            "FEATURE-CORE  feature  READY  COMPLETE  "
            "product/work/requirements/20261202T000000Z-core-prereq.md",
            records)
        diags = [line for line in lines if line.startswith("diagnostic ")]
        self.assertEqual(4, len(diags))
        for expected in (
            "diagnostic product/work/requirements/20261213T000000Z-conflict"
            ".md: declared depends_on does not match the PRD dependency set",
            "diagnostic product/work/requirements/20261209T000000Z-cycle-a"
            ".md: feature FEATURE-CYCA is in a dependency cycle or "
            "transitively depends on one",
            "diagnostic product/work/requirements/20261210T000000Z-cycle-b"
            ".md: feature FEATURE-CYCB is in a dependency cycle or "
            "transitively depends on one",
            "diagnostic product/work/requirements/20261207T000000Z-dep-missing"
            ".md: prerequisite FEATURE-404 is missing from the graph",
        ):
            self.assertIn(expected, diags)

        # next: dated candidate order, precise exclusion reasons, and the
        # unrelated eligible results stay visible.
        out = self.read(repo, "next", expected=1)
        lines = out.splitlines()
        candidates = [line for line in lines
                      if not line.startswith(("    - ", "Eligible ",
                                              "Blocked ", "Undecidable ",
                                              "diagnostic "))]
        self.assertEqual(
            ["FEATURE-CORE  blocked", "FEATURE-INFLIGHT  blocked",
             "FEATURE-CLOSED  blocked", "FEATURE-DEP-INFLIGHT  blocked",
             "FEATURE-DEP-CLOSED  blocked", "FEATURE-DEP-MISSING  blocked",
             "FEATURE-UNDEC  undecidable", "FEATURE-CYCA  blocked",
             "FEATURE-CYCB  blocked", "FEATURE-OK  eligible",
             "FEATURE-DRAFT  blocked", "FEATURE-CONFLICT  blocked",
             "FEATURE-PRD-GOVERN  eligible"],
            ["  ".join(line.split("  ")[:2]) for line in candidates])
        for reason in (
            "    - record delivery status is COMPLETE (READY FOR "
            "DEVELOPMENT required)",
            "    - prerequisite FEATURE-INFLIGHT requires requirements "
            "READY and delivery COMPLETE (requirements READY, delivery "
            "IN DEVELOPMENT)",
            "    - prerequisite FEATURE-CLOSED delivery status is CLOSED",
            "    - prerequisite FEATURE-404 is missing from the graph",
            "    - no authoritative dependency declaration for "
            "FEATURE-UNDEC; eligibility is undecidable",
            "    - feature FEATURE-CYCA is in a dependency cycle or "
            "transitively depends on one",
            "    - feature FEATURE-CYCB is in a dependency cycle or "
            "transitively depends on one",
            "    - record requirements_status is DRAFT (READY required)",
            "    - record delivery status is BACKLOG (READY FOR "
            "DEVELOPMENT required)",
            "    - no authoritative dependency declaration for "
            "FEATURE-CONFLICT; eligibility is undecidable",
        ):
            self.assertIn(reason, lines)
        self.assertIn("Eligible candidates: 2", lines)
        self.assertIn("Blocked candidates: 10", lines)
        self.assertIn("Undecidable candidates: 1", lines)

        # Markdown renders the product/ungrouped/standalone sections and
        # labels the diagnostics; validate reports the same inventory.
        out = self.read(repo, "list", "--format", "markdown", expected=1)
        lines = out.splitlines()
        self.assertIn(
            "## [PRODUCT-ALPHA](product/work/requirements/"
            "20261201T000000Z-product-alpha.md)", lines)
        self.assertIn("### Ungrouped", lines)
        self.assertIn("## Standalone features", lines)
        self.assertIn("## Diagnostics", lines)
        self.assertIn(
            "- product/work/requirements/20261213T000000Z-conflict.md: "
            "declared depends_on does not match the PRD dependency set",
            lines)
        out = self.read(repo, "validate", expected=1)
        lines = out.splitlines()
        self.assertIn("Activation: valid", lines)
        self.assertIn("Requirement records under product/work: 14", lines)
        self.assertEqual(4, sum(1 for line in lines
                                if line.startswith("diagnostic ")))

    def test_grouped_board_and_queries(self):
        repo = self.build_repo("queries-grouped", S2_DOCS)

        out = self.read(repo, "list")
        self.assertEqual([
            "#1 PRODUCT-DEMO  product  READY  IN DEVELOPMENT  "
            "product/work/requirements/20261201T000000Z-product-demo.md",
            "#3 FEATURE-INIT  feature  READY  READY FOR DEVELOPMENT  "
            "product/work/requirements/20261202T000000Z-init-tracker.md",
            "#4 FEATURE-LIST  feature  READY  READY FOR DEVELOPMENT  "
            "product/work/requirements/20261203T000000Z-list-tasks.md",
            "#6 FEATURE-UNGROUPED  feature  READY  READY FOR DEVELOPMENT  "
            "product/work/requirements/20261204T000000Z-ungrouped-work.md",
            "diagnostics: none",
        ], out.splitlines())

        # Grouping does not block eligibility: the grouped task with no
        # prerequisites is eligible; the one with an incomplete PRD-governed
        # prerequisite is blocked with the precise reason.
        out = self.read(repo, "next")
        self.assertEqual([
            "#3 FEATURE-INIT  eligible  "
            "product/work/requirements/20261202T000000Z-init-tracker.md",
            "#4 FEATURE-LIST  blocked  "
            "product/work/requirements/20261203T000000Z-list-tasks.md",
            "    - prerequisite FEATURE-INIT requires requirements READY "
            "and delivery COMPLETE (requirements READY, delivery "
            "READY FOR DEVELOPMENT)",
            "#6 FEATURE-UNGROUPED  eligible  "
            "product/work/requirements/20261204T000000Z-ungrouped-work.md",
            "Eligible candidates: 2",
            "Blocked candidates: 1",
            "Undecidable candidates: 0",
            "diagnostics: none",
        ], out.splitlines())

        out = self.read(repo, "validate")
        self.assertIn("Activation: valid", out.splitlines())
        self.assertIn(
            "Requirement records under product/work: 4", out.splitlines())
        self.assertIn("diagnostics: none", out.splitlines())

        # The board: numeric IDs with canonical links, the pipe in the
        # title escaped inside one row, nested epic sections, the empty
        # epic shown explicitly and the ungrouped section.
        out = self.read(repo, "list", "--format", "markdown")
        lines = out.splitlines()
        epic2 = ("### [Epic #2: MVP shell](product/work/requirements/"
                 "20261201T000000Z-product-demo.md#epic-index)")
        epic5 = ("### [Epic #5: Polish](product/work/requirements/"
                 "20261201T000000Z-product-demo.md#epic-index)")
        init_row = (
            "| [#3](product/work/requirements/20261202T000000Z-init-tracker"
            ".md) | Task: Initialize \\| wire tracker | READY | READY FOR "
            "DEVELOPMENT | none | [product/work/requirements/"
            "20261202T000000Z-init-tracker.md]"
            "(product/work/requirements/20261202T000000Z-init-tracker.md) |")
        list_row = (
            "| [#4](product/work/requirements/20261203T000000Z-list-tasks"
            ".md) | Story: List tasks | READY | READY FOR DEVELOPMENT | "
            "FEATURE-INIT | [product/work/requirements/"
            "20261203T000000Z-list-tasks.md]"
            "(product/work/requirements/20261203T000000Z-list-tasks.md) |")
        ungrouped_row = (
            "| [#6](product/work/requirements/20261204T000000Z-ungrouped-"
            "work.md) | Task: Ungrouped chores | READY | READY FOR "
            "DEVELOPMENT | none | [product/work/requirements/"
            "20261204T000000Z-ungrouped-work.md]"
            "(product/work/requirements/20261204T000000Z-ungrouped-work.md) |")
        self.assertIn(
            "## [PRODUCT-DEMO](product/work/requirements/"
            "20261201T000000Z-product-demo.md)", lines)
        self.assertIn(epic2, lines)
        self.assertIn(init_row, lines)
        self.assertIn(list_row, lines)
        self.assertIn(epic5, lines)
        self.assertEqual("_(no tasks)_", lines[lines.index(epic5) + 2])
        self.assertIn("### Ungrouped", lines)
        self.assertIn(ungrouped_row, lines)
        self.assertLess(lines.index(epic2), lines.index(init_row))
        self.assertLess(lines.index(init_row), lines.index(epic5))
        self.assertNotIn("## Diagnostics", lines)

    def test_negative_rows_and_mixed_records(self):
        repo = self.build_repo("queries-negative", S3_ADOPTED, S3_LATE)

        # list: the six unambiguous records still list in dated order
        # while every malformed/duplicate/negative row is diagnosed.
        out = self.read(repo, "list", expected=1)
        lines = out.splitlines()
        records = [line for line in lines
                   if not line.startswith("diagnostic ")]
        self.assertEqual([
            "PRODUCT-DUP  product  READY  IN DEVELOPMENT  "
            "product/work/requirements/20261201T000000Z-product-dup.md",
            "PRODUCT-ROWS  product  READY  IN DEVELOPMENT  "
            "product/work/requirements/20261202T000000Z-product-rows.md",
            "FEATURE-UNKNOWN-EPIC  feature  READY  READY FOR DEVELOPMENT  "
            "product/work/requirements/20261203T000000Z-unknown-epic.md",
            "FEATURE-PARENT  feature  READY  READY FOR DEVELOPMENT  "
            "product/work/requirements/20261204T000000Z-parent-mismatch.md",
            "FEATURE-PATH  feature  READY  READY FOR DEVELOPMENT  "
            "product/work/requirements/20261205T000000Z-path-mismatch.md",
            "FEATURE-VALID  feature  READY  READY FOR DEVELOPMENT  "
            "product/work/requirements/20261209T000000Z-valid-work.md",
        ], records)
        diags = [line for line in lines if line.startswith("diagnostic ")]
        self.assertEqual(7, len(diags))
        # Parse-failure diagnostics carry the record path twice: once as
        # the diagnostic path, once inside the parser message.
        for expected in (
            "diagnostic product/work/requirements/20261206T000000Z-epic-dep"
            ".md: product/work/requirements/20261206T000000Z-epic-dep.md: "
            "depends_on entry is not a FEATURE- ID (expected an uppercase "
            "alphanumeric FEATURE- key, dash-joined segments)",
            "diagnostic product/work/requirements/20261210T000000Z-malformed"
            ".md: product/work/requirements/20261210T000000Z-malformed.md: "
            "invalid status combination: BACKLOG is not valid on a READY "
            "requirement",
            "diagnostic product/work/requirements/20261207T000000Z-dup-a.md: "
            "duplicate record ID FEATURE-SAME: "
            "product/work/requirements/20261207T000000Z-dup-a.md; "
            "product/work/requirements/20261208T000000Z-dup-b.md",
        ):
            self.assertIn(expected, diags)
        joined = "\n".join(diags)
        for fragment in ("duplicate epic ID 2",
                         "epic 9 is not listed in the epic index",
                         "does not belong to product PRODUCT-ROWS",
                         "does not resolve to feature FEATURE-PATH"):
            self.assertIn(fragment, joined)

        # next: the defective rows withhold their features (blocked,
        # never eligible) while unrelated valid work stays visible.
        out = self.read(repo, "next", expected=1)
        lines = out.splitlines()
        self.assertEqual([
            "FEATURE-UNKNOWN-EPIC  blocked  "
            "product/work/requirements/20261203T000000Z-unknown-epic.md",
            "    - no authoritative dependency declaration for "
            "FEATURE-UNKNOWN-EPIC; eligibility is undecidable",
            "FEATURE-PARENT  blocked  "
            "product/work/requirements/20261204T000000Z-parent-mismatch.md",
            "    - no authoritative dependency declaration for "
            "FEATURE-PARENT; eligibility is undecidable",
            "FEATURE-PATH  blocked  "
            "product/work/requirements/20261205T000000Z-path-mismatch.md",
            "    - no authoritative dependency declaration for "
            "FEATURE-PATH; eligibility is undecidable",
            "FEATURE-VALID  eligible  "
            "product/work/requirements/20261209T000000Z-valid-work.md",
        ], lines[:7])
        self.assertEqual(["Eligible candidates: 1",
                          "Blocked candidates: 3",
                          "Undecidable candidates: 0"], lines[7:10])

        out = self.read(repo, "validate", expected=1)
        self.assertIn("Activation: valid", out.splitlines())
        self.assertIn(
            "Requirement records under product/work: 6", out.splitlines())

        out = self.read(repo, "list", "--format", "markdown", expected=1)
        self.assertIn("## Diagnostics", out.splitlines())
        self.assertIn("duplicate epic ID 2", out)
        self.assertNotIn("## [PRODUCT-DUP]", out)

    def test_status_report_and_identifier_resolution(self):
        repo = self.build_repo("queries-status", S4_DOCS)

        # The canonical feature ID and its uniquely assigned #7 number
        # resolve to the same record; the v1 READY TO BUILD delivery is
        # reported in canonical v2 vocabulary, and every recorded
        # delivery-tracking field is rendered (history is the canonical
        # record-path#status-history anchor).
        canonical = self.read(repo, "status", "FEATURE-STATUS")
        numeric = self.read(repo, "status", "#7")
        self.assertEqual(canonical, numeric)
        self.assertEqual([
            "#7 FEATURE-STATUS",
            "  Path: product/work/requirements/"
            "20261202T000000Z-status-feature.md",
            "  Requirements: READY",
            "  Delivery: READY FOR DEVELOPMENT",
            "  Current blocker: Waiting for review",
            "  Next action: Run targeted tests",
            "  Blocked prior stage: Implementation",
            "  Status history: product/work/requirements/"
            "20261202T000000Z-status-feature.md#status-history",
            "  Acceptance evidence: unittest exit 0",
            "  Branches: feature/status",
        ], canonical.splitlines())

        # Products are readable through the same report; absent tracking
        # fields are labeled, not invented.
        product = self.read(repo, "status", "PRODUCT-STATUS")
        self.assertEqual([
            "#1 PRODUCT-STATUS",
            "  Path: product/work/requirements/"
            "20261201T000000Z-product-status.md",
            "  Requirements: READY",
            "  Delivery: IN DEVELOPMENT",
            "  Current blocker: None",
            "  Next action: not recorded",
            "  Status history: product/work/requirements/"
            "20261201T000000Z-product-status.md#status-history",
            "  Acceptance evidence: not recorded",
            "  Branches: not recorded",
        ], product.splitlines())

        # A numeric reference owned by the parsed epic index is refused,
        # and the refusal is still a pure read: the whole working tree
        # and the Git index/metadata snapshot must not move.
        tree_before = snapshot_tree(repo)
        git_before = self.snapshot_git(repo)
        out, err = self.run_cli(repo, "status", "#2", expected=1)
        self.assertEqual("", out)
        self.assertEqual(
            "error: #2: epic number in product/work/requirements/"
            "20261201T000000Z-product-status.md; epics are not records\n",
            err)
        self.assertEqual(tree_before, snapshot_tree(repo))
        self.assertEqual(git_before, self.snapshot_git(repo))


if __name__ == "__main__":
    unittest.main()
