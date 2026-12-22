# Phase log

## Setup

- Base: `main` at `9f645b99c10a112b99e9ff8569ab0db14ea53a85`; no tracked edits at start.
- Resolved the exact Qwen4 agent binding in OpenCode and checked effective permissions. The native worker ran `git status --short --branch` and confirmed its edit tools. No product tests ran during setup.
- Assigned optional installation and installer fixtures first (AC-01 and RG-01); native host evidence remains pending.

## Installer retry

- The first installer worker ended after inspection without changing implementation or test files. The sanitized OpenCode session export confirmed the exact `local-llm/qwen4-35b-a3b-intel` binding.
- A fresh Qwen4 worker added `bin/lib/optional_skill.py` and `optional/git-task-tracker/SKILL.md`. It reported successful helper-only disposable smoke checks and Python compile/help checks; full installer fixtures are still pending.
- Lead review found that the helper created destination directories on some no-op paths, accepted an empty directory as an OpenCode duplicate, and could follow an aliased project destination into a global location. Sent those cases and ownership rechecks back to Qwen4 before installer wiring.
- Qwen4 repaired the helper and reported 13 passing disposable CLI checks, compile/help success, and direct checks of the ownership recheck. Lead inspected the helper and skill consent text.

## Bash installer wiring

- Qwen4 wired the flag, protected the optional name from bulk cleanup, and added optional reconciliation for Cline, Cursor, and OpenCode in `bin/lib/install-common.sh` and `bin/lib/opencode-common.sh`.
- Qwen4 reported `bash -n` exit 0 on both helpers and installers, plus successful disposable installation/removal, namesake preservation, dry-run, and OpenCode duplicate/alias checks. Lead reviewed the diff. No native host discovery proved yet.
- Assigned Codex, Claude Code, and Hermes wiring, plus flag help and README, to the next Qwen4 worker. Full installer fixtures remain pending.

## Python installer wiring

- `bin/lib/multitool.py` now reconciles the tracker in the selected Codex, Claude Code, and Hermes skill locations. The shell installer forwards the opt-in; `README.md` documents it.
- Qwen4 reported Python compile, Bash syntax/help, dry-run destination and named Hermes checks passing. The lead reviewed the diff and `git diff --check` was clean. A fresh serial Qwen4 slice was assigned the six-destination installer fixtures and existing regression suites.

## Installer coverage

- Qwen4 added `tests/test_git_task_tracker_install.py`. Disposable installer tests passed (10), as did `test_multitool.py` (5) and `test_design_guidance.py` (25); each exited 0. The lead read the assertions and logs. See [ACCEPTANCE.md](ACCEPTANCE.md) for the tested fingerprint.
- RG-01 verified for this slice. AC-01 partial pending native host execution. Assigned the next slice: worktree boundary and safe file publication for initialization.

## Worktree boundary

- Qwen4 added `optional/git-task-tracker/scripts/workspace.py` and `tests/test_git_task_tracker_workspace.py`; reported 34 passing targeted tests, syntax checks, and one adjacent installer check.
- Lead review found an absolute path containing `..` could escape the root and an edit made while writing staged bytes could be missed. Also requested fixes for directory-only ignore rules, nested bare repositories, exact gitlink matching, and disabled Git fsmonitor on read calls. Boundary acceptance remains in progress pending the Qwen4 repairs and re-verification.
- The repair worker reported 44 passing workspace tests, plus a disposable pre-fix run where the new regressions failed. The lead reviewed both escape forms, exact path matching, and post-staging revalidation with deterministic edit injection. This verifies the foundations; the init entry point still has to enforce them. Assigned the mixed-version record parser used by adoption.

## Structural records

- Qwen4 added `scripts/records.py` in the optional package and `tests/test_git_task_tracker_records.py`. It reported 46 targeted tests and 202 full-suite tests passing. This is structural coverage only; no command or dependency graph exists yet.
- Lead review requested tighter impossible-status checks, support for ordinary YAML comments and dependency list syntax, correct fenced-heading detection, and scoped diagnostics that avoid printing malformed file contents. Repair and targeted re-verification are assigned to Qwen4 before init uses the parser.
- Repair worker reported 56 targeted parser tests and 212 full-suite tests passing. The lead reviewed the affected parser paths and named test cases. Assigned the activation marker/manifest scaffold next.

## Activation scaffold

- Qwen4 added `optional/git-task-tracker/scripts/activation.py` and `optional/git-task-tracker/templates/protocol.md`; it reported successful disposable smoke cases and 212 full-suite tests passing.
- Lead review found protocol bytes were not validated and overlap checks covered only cline-config markers. A combined scaffold repair and initialization-planning assignment ended without edits or a text report; the sanitized session showed extensive inspection and reasoning. Reassigned only the scaffold repairs before planning and publication.
- The scaffold repair passed Qwen4's disposable smoke checks for byte-exact protocol validation, strict markers, and foreign-block overlap. The next planner attempt again ended without an edit. OpenCode recorded the same exact Qwen4 model with its `4096` variant, but the response still spent over 23,000 reasoning tokens without a text or tool result. Narrowed the next assignment to initialization root selection only.

## Initialization CLI

- Focused Qwen4 slices added root selection, adoption snapshots, approval fingerprinting, locked apply, and `init`/`validate` entry points. The lead reviewed ordering, stale-plan refusal, preserved paths, and the explicit-approval workflow. Qwen4 reported 40 direct apply smoke assertions and 212 existing tests passing; these supplement the automated CLI fixtures now assigned.
- Test follow-up: add interrupted apply and both rule-install orders; scope the installer activation test to actual instructions/data paths rather than searching package implementation text. Update the skill's custom-root example to repeat `--root` when applying the token.
- Qwen4 reported 22 initialization CLI/recovery tests and 10 installer tests passing, exit 0 in both runs. The lead reviewed the evidence for worktree isolation, stale-plan refusal, failed final marker publication, contention, and both rule-install orders. See [ACCEPTANCE.md](ACCEPTANCE.md). Assigned the PRD index parser for tracker queries.

## Tracker queries

- Qwen4 implemented PRD/epic indexes, dependency graph and eligibility, Markdown board, and CLI `list`, `next`, and graph-aware `validate`. Lead review found and sent back PRD-relative path matching, the READY-and-COMPLETE gate, validate cycle diagnostics, and global dated ordering.
- Qwen4 reported 8 eligibility tests, 3 end-to-end query scenarios, and the 143-test combined tracker suite passing. AC-08 and AC-18 read-side proof accepted; AC-10 and AC-17 still need companion workflow evidence. Assigned shared identity helpers before approved draft creation.

## Approved drafts

- Qwen4 implemented the shared number lookup plus exact-byte `add` preview, locked publication, replay, and explicit skill workflow. It reported 6 durable `add` fixtures and 149 combined tracker tests passing. The lead inspected the public CLI and the collision/replay assertions. Companion-authoring evidence remains open.
- Assigned status inspection and stable legacy/numeric record resolution before transition writes.

## Status publication

- Qwen4 implemented the active-stage rules, exact delivery/history renderer, and candidate evidence validator. It then added read-only status previews and locked publication with exact-result replay, reporting 150 tracker tests and 252 full-suite tests passing, plus disposable publication probes.
- Review identified malformed digest types that could raise an uncaught exception and noncanonical JSON accepted on replay. Qwen4 is handling these with the status CLI integration. Durable status/release fixtures and the builder's completion gate are still needed for AC-11, AC-15, AC-16 and RG-04.
- The CLI now previews and applies approved status changes and preserves the read-only report. Qwen4's 11 disposable probes and the 252-test repository suite passed. Lead review confirmed the replay parser fixes and the dependency recheck on re-entry to development. Durable fixtures are assigned.
- Follow-up for the numbering slice: draft apply compares the canonical token before replay, so differently encoded tokens are already refused. Its replay check must also consult the shared number index; when an epic and the existing feature share a number, the feature's canonical record can still be present while its numeric reference is ambiguous.
- A broader fixture assignment stopped after adding clean refusals for JSON integers over Python's decoder limit. The smaller follow-up persisted `tests/test_git_task_tracker_status.py`; all 11 status fixtures passed via unittest discovery (exit 0). The lead inspected the accepted publication and replay assertions. Blocker, contention and companion completion still need their remaining checks. Assigned the portable resume pin reader/encoder.

## Pinned handoff

- Qwen4 implemented the portable pin reader/encoder and reported 28 passing disposable probes plus 263 passing repository tests (all exit 0). Lead review checked that the reader compares the pinned spec path but never follows it, verifies exact digests from scoped files, and rejects missing or mismatched pins. Assigned the pinned-revision and Git drift verifier; the read command and builder publication remain pending.
- Qwen4 implemented the pinned-revision and Git drift checks and reported 26 passing disposable probes and 263 passing repository tests (exit 0). Lead review found that a linked Git object removed from the checkout could evade the artifact checks and that index flags could hide edits from `git status`. The first repair assignment was canceled without edits; the changes are now assigned to a fresh exact-model worker.
- The repair worker added checks for linked objects in the pinned tree and index. A follow-up expanded the masked-index check to all indexed paths and exposed `resume ID`. Qwen4 reported 32 passing CLI probes and 263 passing repository tests; lead review confirmed the verified offer is gated on pins, drift and prerequisites. Scoped builder context, pin publication and durable end-to-end fixtures are assigned or pending.

## Builder companion

- The scoped context/preflight and pin writer passed 28 disposable checks and the 263-test repository suite. The installed companion entry point passed disposable checks for explicit paths, mismatch refusal, evidence inspection and pin publication.
- Qwen4 added builder-only v2 completion with candidate and ledger validation. It reported 39 passing disposable probes, 161 passing tracker tests and 263 passing repository tests. The lead checked both release branches and the rejection of tracker `status COMPLETE`. Builder profile wiring and durable acceptance checks remain.
- Both profiles now document scoped builder commands and ledger form. The completion update records the relative ledger link and candidate together with the history row. Qwen4 reported 25 design-guidance tests, 45 completion probes and 263 full-suite tests passing; the builder docs still need to distinguish the fresh mediated entry from verified resume.

## Requirements companion

- Qwen4 implemented byte-preserving author lifecycle rendering and exact approved publication for readiness, cancellation and reopening. The renderer and CLI respectively passed 68 and 49 disposable checks; the tracker suite passed 161 tests. The lead reviewed the token bindings and locked publication. Shared product creation and numbering operations remain.
- Qwen4 added product draft creation through the shared allocator and fixed replay when an epic collision makes a number ambiguous; 12 disposable checks and the 161-test tracker suite passed. It implemented backfill preview/publication and reported 32 disposable checks and 263 full-suite tests passing. Lead review found a pending number could still be free but fall below a newer allocation; the CLI slice will reject that stale proposal before writing.
- Backfill monotonicity and CLI passed 47 API and 25 CLI probes. Epic create/link and their CLI passed disposable allocation, replay, interruption, and stale-edit checks. Both profiles now document tracked task/product authoring and distinguish fresh builder entry from pinned resume.
- `tests/test_git_task_tracker_companion.py` ran eight installed-copy fixtures, all passing (exit 0); the tracker suite ran 169 tests, all passing. The lead checked that the tests execute the copy outside the checkout and exercise separate checkpoint-only and ordinary code drift. Native workflow evaluation remains.

## Independent acceptance

- A fresh exact-model Qwen4 reviewer inspected the tracked diff and untracked implementation/test files, ran 279 repository and 177 tracker tests (all passed), and mapped results to the AC/RG ledger.
- Lead review found a project skills alias could expose global compatibility directories to bulk pruning, and initial status start accepted a non-branch symbolic ref. Both defects were reproduced and corrected; regression tests cover the refusal and preservation cases. Standalone draft guidance now explains explicit `depends_on: []`, and generated package caches were removed.
- The final candidate passed 179 tracker tests and all 281 repository tests. Isolating the real OpenCode `debug agents` command with `--standalone` resolved the running-service port conflict without changing test expectations or stopping the user's service.
- Native installed-skill execution and intent probes succeeded on Cline, Cursor, Hermes and OpenCode. Codex and Claude Code authentication prevented those two host proofs. On the final hermetic OpenCode setup, the reviewer also proved native preview/approval, scoped builder preflight and read-only resume from the installed custom-root flow. See [ACCEPTANCE.md](ACCEPTANCE.md) for the proof limits and real configuration side effects from the first pass.
- Native OpenCode also accepted a standalone v1 READY spec with the tracker absent and wrote only the approved default-path handoff, preserving the source spec bytes. RG-03 is verified.
- On 2026-12-15, the exact-model reviewer retried Codex and Claude Code using the installer from `29c1b2fbd66543578ec8e1bf74c8bdd9556abc40` and isolated settings. Both discovered and ran `list` from their installed copies. Neither activated the skill or changed the fixture on an ordinary coding request or a passing mention. The lead checked the traces and closed the six-host verification gate (AC-01 and AC-02).
