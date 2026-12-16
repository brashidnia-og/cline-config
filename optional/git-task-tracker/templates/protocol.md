# Git task tracker protocol

This document is the durable, Git-native protocol for the task tracker in
this workspace. It stays readable in Git without the tracker skill
installed, and it never contains tasks, machine-specific paths or
absolute paths. The tracker itself is opt-in: package availability and
workspace activation are independent decisions, and no ordinary coding
request starts tracking.

## Activation

The workspace root's `AGENTS.md` owns the activation pointer: an HTML
comment managed-block pair — one BEGIN marker and one matching END
marker — naming the block `git-task-tracker`. The two marker lines wrap
exactly two pointer entries:

- a `Manifest:` entry naming the workspace-relative `tracker.json`;
- a `Protocol:` entry naming the workspace-relative path of this
  protocol document.

The marker pair stays outside other managed blocks (such as
cline-config rule blocks) and is only ever appended as one exact block
or replaced in place; bytes outside the block, including line-ending
style, are preserved. The block names the stable skill name and
repo-relative paths, never the skill's installed path.

A tracker activates only when the matching manifest and marker agree
with a valid scaffold. There is no `.ai/` locator for the activation
pointer, and no fallback: if a clone points at a missing or unsupported
target, the condition is reported instead of choosing a default.

## Manifest (`tracker.json`)

The manifest is the tracker's identity. Schema v1 carries:

- `tracker_schema_version`: the bare integer `1`;
- `tracker_id`: a stable UUID string assigned once at initialization;
- `protocol`: the tracker-relative path to this document (canonically
  `README.md` or `TRACKER-PROTOCOL.md`).

The tracker root is the manifest's parent directory. The manifest stores
no tasks and no machine-specific paths, and `requirements_schema_version`
stays independent of the tracker schema version. Readers explain
unsupported versions and leave data untouched; manifests of unknown
schema versions are never rewritten automatically.

## Workspace layout

Under the tracker root:

- `requirements/` — canonical requirement records as dated Markdown
  files `YYYYMMDDTHHMMSSZ-kebab-case-slug.md` with flat YAML frontmatter
  (`requirements_schema_version`, `kind`, `id`, `requirements_status`,
  `delivery_status`, `parent_product`, plus additive optional keys) and
  one `## Delivery tracking` section. Legacy v1 records keep their
  original spelling and bytes; tracker output normalizes legacy delivery
  spellings at the read boundary.
- `build-runs/<ID>/` — build state and evidence for one feature, using
  the defined checkpoint files: `STATE.md`, `PHASE_LOG.md`,
  `ACCEPTANCE.md`, `DECISIONS.md`, `HANDOFF.md`, and the machine-readable
  `resume_pins.json` (schema v1: stable tracker ID, feature ID,
  workspace-relative spec path, exact spec and handoff byte digests,
  branch name and full commit OID) alongside `HANDOFF.md`.

An empty Git clone may lack the data directories; readers treat an
absent data directory as empty and validate it when present. The
requirements and build-runs records are the source of truth; any
Markdown board is a read-only projection and is never maintained
behind the user's back.

## Operations

The tracker CLI exposes explicit operations, each with separate user
intent: `init` (preview by default), `list`, `add`, `next`, `status`,
`resume` and `validate`. A tracker read request authorizes no records
change. `next` is read-only eligibility; `status` writes only the
approved active-stage transitions defined by the requirements and
builder workflows; `resume` offers a verified handoff only when the
checkpoint pins verify. Requirements authoring and readiness stay with
the `define-task-requirements` workflow, and implementation, acceptance
verification and checkpoints stay with `build-from-requirements`.

## Errors and compatibility

Structural problems produce actionable diagnostics naming the offending
path and expectation, without dumping file contents: missing pointer,
missing or unsupported manifest, malformed or duplicate activation
markers, conflicting tracker roots, duplicate record IDs and invalid
statuses are reported, not silently fixed. Stable success versus a
nonzero structural/conflict result is the CLI contract; an empty
result and no eligible candidate are successful outcomes. Reverting
tracker availability is a reinstall decision; tracker data and this
protocol remain readable in Git.
