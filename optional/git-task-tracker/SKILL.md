---
name: git-task-tracker
description: Track Git-related tasks. Invoke only on an explicit user request; never auto-invoked.
disable-model-invocation: true
---

# Git Task Tracker

## Explicit intent

This skill activates only when the user explicitly names the Git task tracking
operation and asks for it. A passing mention of the topic, or context that
merely suggests it, is not authorisation. Do not infer intent from surrounding
context alone.

The `disable-model-invocation: true` frontmatter asks hosts not to auto-invoke
the skill, but hosts may ignore frontmatter. Do not treat it as a guarantee of
loader-level blocking; the named-request rule above is the contract.

## Scope of this release

The installed package currently provides seven CLI operations:

- `init` — preview tracker initialization, then apply the approved plan.
- `add` — preview one new standalone feature record (draft bytes from
  stdin), then apply the approved one.
- `list` — read-only inventory listing (text lines or Markdown board).
- `next` — read-only feature-only development candidate listing.
- `status` — read-only status report for one record; approved
  delivery-stage transitions (`--to` preview, `--apply` publication).
- `resume` — read-only resume report for one feature with the verified
  builder-handoff offer (dependency, pin and Git drift checks).
- `validate` — read-only activation and dependency-graph diagnostics.

Do not claim, plan around, or invent tracker operations beyond these.

> **Author companions:** the requirements-author lifecycle (`lifecycle`, `add-product`, `add-epic`, `link-epic`, `backfill`) and the mediated builder companion are a separate `scripts/companion.py` entry point, documented in the shared `define-task-requirements` requirements contract — they are not `tracker.py` operations.

## Commands

Run the bundled CLI with Python 3.11+ (standard library only). `<skill-dir>`
is the directory that contains this SKILL.md as installed on the host; the
CLI is `<skill-dir>/scripts/tracker.py`. Run it from the root of the Git
worktree you want to operate on, or pass `--workspace <path>`: the workspace
argument defaults to the current directory and must be the working-tree root
itself (subdirectories, bare repositories and nested repositories are
refused). The selected worktree may be the main one or a linked worktree
(`git worktree add`); treat worktrees as independent and change only the
selected one. Candidate and record paths never traverse nested repository
or submodule boundaries; those are out of scope and refused.

### init — preview, then apply with approval

1. Preview. This writes nothing:

   ```bash
   python3 "<skill-dir>/scripts/tracker.py" init
   ```

   For a user-named tracker root, add `--root <path>` (for example
   `--root product/work`). The preview reports the resolved workspace and
   tracker locations, every planned directory and file creation or update,
   every preserved file, whether the plan is a no-op, and an
   `Approval: <token>` line.

2. Show the user the preview. Applying requires the user's explicit approval
   of this exact plan — a passing mention, earlier context, or a general
   "set it up" is not approval. Never apply a token the user has not seen.

3. Apply only the approved token:

   ```bash
   python3 "<skill-dir>/scripts/tracker.py" init --apply <token>
   ```

   If the preview used a custom `--root <path>`, repeat the same `--root`
   with the token: the approval is bound to the previewed root, and a
   differing plan is refused as stale.

   ```bash
   python3 "<skill-dir>/scripts/tracker.py" init --root <path> --apply <token>
   ```

   Apply rechecks the plan under the cooperating write lock and refuses a
   stale token with fresh-preview advice. Reported writes are local
   working-tree changes only; nothing is staged or committed. After a
   successful apply, a fresh preview reports no changes and applying that
   fresh token is a no-op.

### add — preview a new record, then apply with approval

`add` creates exactly one standalone requirements schema v2 feature record
starting in `DRAFT`/`BACKLOG`. It never edits a PRD, never links a product
or epic, never marks requirements READY, and never starts a build — those
are separate explicit operations through the requirements workflow.

1. Elicit the requirement with the `define-task-requirements` skill. A
   canceled or incomplete authoring conversation leaves no record unless
   the user explicitly asks to save the draft; an explicit draft save is
   then a separate, deliberate step that pipes the agreed draft bytes to
   `add` like any other preview.

2. Preview. The exact draft record bytes are piped on stdin and `--slug`
   names the destination (kebab-case, never rewritten). This writes
   nothing:

   ```bash
   cat draft.md | python3 "<skill-dir>/scripts/tracker.py" add --slug my-feature
   ```

   The draft must be a standalone v2 feature record: frontmatter with
   `requirements_schema_version: 2`, `kind: feature`, a unique
   `FEATURE-…` `id`, `requirements_status: DRAFT`,
   `delivery_status: BACKLOG`, `parent_product: none`, and a
   `## Delivery tracking` body section. Example:

   ```markdown
   ---
   requirements_schema_version: 2
   kind: feature
   id: FEATURE-042
   requirements_status: DRAFT
   delivery_status: BACKLOG
   parent_product: none
   depends_on: []
   ---

   # Add CSV export

   One-line description of the requested feature.

   ## Delivery tracking

   - (none yet)
   ```

   The example's `depends_on: []` is the explicit "no prerequisites"
   declaration for a feature whose elicited decisions confirmed none.
   A record without `depends_on` is structurally allowed while the
   requirements are unresolved — it is not corruption — but development
   eligibility is then undecidable: `next` and the board report it as
   `undecidable`, never as a silent "no dependencies" default. A
   standalone feature's own declaration is authoritative for its
   dependencies; once the feature is linked to a parent product PRD,
   the PRD's Feature index `Depends on` cell is the authority and any
   redundant record declaration must match it.

   The preview prints the workspace-relative destination (canonical UTC
   dated filename; a taken name gets the canonical `-2`/`-3` suffix, and
   the destination is never overwritten), both identities (the `#N`
   tracker number and the canonical record ID), the exact proposed UTF-8
   draft bytes — the allocated `tracker_number` is inserted into the
   frontmatter and every other byte is preserved — and an
   `Approval: <token>` line binding this plan.

3. Show the user the exact preview. Applying requires the user's explicit
   approval of this exact previewed plan — a passing mention, earlier
   context, or a general "add it" is not approval. Never apply a token the
   user has not seen. Any change to the draft or the slug requires a
   fresh preview; a canceled request leaves no record.

4. Apply only the approved token, piping the same draft bytes on stdin:

   ```bash
   cat draft.md | python3 "<skill-dir>/scripts/tracker.py" add --apply <token>
   ```

   Apply rechecks the approval under the cooperating write lock and
   refuses a stale, conflicting or differently-bound token with
   fresh-preview advice. A successful apply adds one local working-tree
   file; nothing is staged or committed. Replaying the same approval for
   the same path, identity and bytes reports the already-recorded result
   even if the first apply returned no response; if the identity or bytes
   differ, it reports a conflict and never overwrites or allocates a
   second record.

### list — read-only inventory listing

```bash
python3 "<skill-dir>/scripts/tracker.py" list
```

Prints one line per requirement record in stable dated inventory order: the
text ID (`#N` plus the canonical record ID when a tracker number is uniquely
assigned), kind, requirements status, canonical delivery status and the
workspace-relative path, then the diagnostics. Nonzero exit when any
diagnostic exists. It never writes.

For a Markdown task board instead of text lines:

```bash
python3 "<skill-dir>/scripts/tracker.py" list --format markdown
```

The board groups features by product and epic with `ID | Title |
Requirements | Delivery | Depends on | Record` tables (absent dependency
declarations render as `undecidable`) and appends a Diagnostics section.
Same read path and exit behavior; it never writes.

### next — read-only development candidates

```bash
python3 "<skill-dir>/scripts/tracker.py" next
```

Lists feature-only candidates over the same read path: one line per feature
in stable global inventory order with an inline status — `eligible`,
`blocked` or `undecidable` (no authoritative dependency declaration) —
followed by indented reasons, then summary counts and the graph
diagnostics. An empty candidate list is successful; nonzero exit only when
diagnostics exist. It never writes.

### status — read-only report; preview and apply transitions with approval

Report one record (read-only; never writes):

```bash
python3 "<skill-dir>/scripts/tracker.py" status ID
```

`ID` is a canonical `FEATURE-`/`PRODUCT-` record ID or a uniquely
assigned bare/`#` tracker number; missing, ambiguous and epic
references are refused. The report prints the record ID (plus `#N` when
the number is uniquely assigned), the workspace-relative path, the
requirements status, the normalized delivery status, the current
blocker, the next action, the recorded blocked prior stage, the
`<record path>#status-history` history location, acceptance evidence
and branches (absent fields are labeled `not recorded`). Product
records are readable but are not transition candidates.

Delivery-stage transitions are feature-only writes on a `READY`
requirement record. Readiness is owned by the requirements workflow
(so `status` cannot move a record out of `BACKLOG`); `COMPLETE` is
owned by the existing builder/workflow with verified evidence; and
`CLOSED` and reopening are owned by the requirements workflow —
`status` refuses all of those. Allowed moves from the current stage:

- `READY FOR DEVELOPMENT` → `IN DEVELOPMENT` (initial start; the CLI
  records the current `branch@full-OID` start reference from Git).
- `IN DEVELOPMENT` → `READY FOR REVIEW`.
- `READY FOR REVIEW` → `TESTING` or `IN DEVELOPMENT` (rework).
- `TESTING` → `READY FOR REVIEW`, `READY FOR RELEASE` or `IN
  DEVELOPMENT` (rework).
- `READY FOR RELEASE` → `TESTING` or `IN DEVELOPMENT` (rework).
- Any active stage → `BLOCKED`; `BLOCKED` → its exact prior stage
  (unblocking, with unblocking evidence; stale blocker metadata is
  cleared).

Prerequisites are rechecked before every entry into `IN DEVELOPMENT`
and `READY FOR RELEASE` and when unblocking; a dependency refusal
blocks the transition.

1. Preview. The transition request JSON object is piped on stdin and
   is strictly parsed: malformed JSON, repeated keys, non-standard
   constants, excessive nesting, non-object payloads and invalid
   UTF-8 are refused without echoing their content. This writes
   nothing:

   ```bash
   printf '%s' '{"actor":"name","reason":"why","next_action":"what next"}' \
     | python3 "<skill-dir>/scripts/tracker.py" status ID --to TARGET
   ```

   Exact request fields (string values must be non-empty single-line
   strings — no newlines or control characters; boolean values are
   bare JSON booleans; unknown and non-applicable keys are refused,
   never silently dropped):

   | Key | Applies to |
   |---|---|
   | `actor` | always (history row) |
   | `reason` | always (history row) |
   | `next_action` | always (persisted as `Next action`) |
   | `blocker`, `owner`, `unblocking_criterion` | entering `BLOCKED` (all three required) |
   | `evidence` | `READY FOR REVIEW` and `READY FOR RELEASE` (`Acceptance evidence`); unblocking from `BLOCKED` (`Unblocking evidence`) |
   | `check` | `TESTING` (`Acceptance check`) |
   | `revision` | `READY FOR RELEASE` (`Candidate revision`): a full lowercase 40/64-hex Git commit SHA that must exist as a commit, and the `build-runs/<FEATURE-ID>/ACCEPTANCE.md` ledger must verify it — one `VERIFIED` row per current AC/RG ID with an evidence pointer and that same revision, bound to the current specification digest, with review findings resolved |
   | `superseded_evidence` | rework returns: `IN DEVELOPMENT` from `READY FOR REVIEW`/`TESTING`/`READY FOR RELEASE`, and `TESTING` from `READY FOR RELEASE` |
   | `upgrade`, `release_required` | v1 → v2 upgrade to `READY FOR RELEASE` only: both must be `true` (the record gains `requirements_schema_version: 2` and `release_required: true`) |
   | `requirements_change_pending` | unblocking gate only; `true` refuses the unblock (the requirements workflow owns unresolved requirements changes) |

   The preview prints the workspace-relative record path, the target,
   the exact proposed record UTF-8 bytes — the frontmatter
   `delivery_status`, the relevant tracking fields and exactly one
   status-history row are updated, every other byte is preserved — and
   an `Approval: <token>` line.
   The token binds the workspace/tracker root and tracker ID, record
   identity and path, target, timestamp, the exact before/after record
   bytes, the file mode and the request digest; it embeds no raw
   request content.

2. Show the user the exact preview. Applying requires the user's
   explicit approval of this exact previewed plan — a passing mention,
   earlier context, or a general "move it on" is not approval. Never
   apply a token the user has not seen. Any change to the target, the
   request, or the record requires a fresh preview.

3. Apply only the approved token, piping the same request JSON on
   stdin:

   ```bash
   printf '%s' '<same request JSON>' \
     | python3 "<skill-dir>/scripts/tracker.py" status ID --to TARGET \
         --apply <token>
   ```

   Apply rechecks the approval under the cooperating write lock and
   refuses a stale, conflicting or differently-bound token with
   fresh-preview advice. A successful apply is one compare-and-swap
   publication of the record; nothing is staged or committed.
   Replaying the same approval reports the already-recorded result and
   adds no second history row. `--apply` without `--to` is refused.

### resume — read-only resume report and verified handoff offer

```bash
python3 "<skill-dir>/scripts/tracker.py" resume ID
```

`ID` is a canonical `FEATURE-` record ID or a uniquely assigned bare/`#`
tracker number; feature records only (product records and epic numbers
are refused). The report prints the canonical identities, the
requirements and normalized delivery statuses, the recorded
delivery-tracking progress (current blocker, next action, recorded
blocked prior stage, acceptance evidence, branches and the
`<record path>#status-history` history location) and the
workspace-relative canonical checkpoint paths
`build-runs/<ID>/HANDOFF.md` and `build-runs/<ID>/ACCEPTANCE.md`. It
links those exact paths instead of dumping handoff or log content. It
never writes, takes no lock, stages, commits, executes anything from a
handoff or starts a builder.

A verified builder handoff is offered only for a `READY` feature at
`IN DEVELOPMENT` (legacy `IN PROGRESS`), `READY FOR REVIEW` or
`TESTING` where all three gates pass: dependency eligibility
(`dependency_reasons`, not the candidate stage gate), the published
`resume_pins.json` verification, and the Git drift check against the
pinned branch and commit. The offer names the workspace-relative
manifest, tracker root and spec paths plus the pinned branch and full
commit OID; running a builder from it is a separate explicit request.

- A missing, legacy, mismatched or stale handoff or pins, or any drift,
  produces a scoped diagnosis and a nonzero exit with the
  recommendation withheld. Unestablished dependency eligibility does
  the same (indented reasons).
- `BLOCKED` shows the blocker and prior stage; no recommendation.
- `READY FOR RELEASE` is informational: the recorded next action is
  the release action; running a builder or a release requires a
  separate explicit request.
- Every other state carries no builder offer (exit 0 when the report
  itself is valid).

### validate — read-only diagnostics

```bash
python3 "<skill-dir>/scripts/tracker.py" validate
```

Reports the activation state (pointer, manifest, protocol, tracker id) and
the dependency-graph diagnostics (inventory diagnostics plus PRD resolution,
missing/ambiguous prerequisites, dependency cycles and record-level block
reasons); nonzero exit when activation is invalid or diagnostics exist. It
never writes. `--root <path>` adds a scoped
inventory diagnosis when activation is missing or incomplete:

```bash
python3 "<skill-dir>/scripts/tracker.py" validate --root product/work
```

There is no fallback to an assumed active tracker root: without a valid
activation the CLI reports the condition and, without `--root`, scans nothing.

## Privilege rules

- Read-only work (`init` preview, `add` preview, `list` including
  `--format markdown`, `next`, the `status` report, `status --to`
  previews, `resume`, `validate`) may run when the user explicitly
  asks for tracker state or diagnostics.
- Writing work (`init --apply`, `add --apply`, `status --apply`)
  requires the user's explicit approval of the exact previewed plan;
  the `Approval:` token is the approval artifact. After a stale
  refusal, run a fresh preview and ask again — never silently re-plan
  or retry.
- The tracker acts only inside the selected worktree root. Never stage,
  commit, push, change ignore rules, or touch another repository or
  worktree.
- Report exit statuses and diagnostics honestly; a refusal or nonzero exit
  is a reportable outcome, not a reason to retry blindly.
