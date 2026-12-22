# Git task tracker acceptance

Implementation baseline: `9f645b99c10a112b99e9ff8569ab0db14ea53a85`. Evidence below identifies the working-tree fingerprint or commit tested. Installation placement and real host invocation are separate checks.

Installer slice fingerprint: `00ee895ccdbef46dc594ab2c85d00b7c1b766f027956f663935a8e46827cbd8f`, derived from `sha256sum` of `README.md`, `bin/lib/{install-common.sh,opencode-common.sh,multitool.py,optional_skill.py}`, `optional/git-task-tracker/SKILL.md`, and `tests/test_git_task_tracker_install.py` in that order. Qwen4 ran `python -m unittest discover -s tests -p <test-file> -v` for the three installer suites below (all exit 0); the lead reviewed the actual diff, assertions, and results.

Init slice fingerprint: `69ceb7d70ff20fbc87fdf4aacb7ac1bc786ffc3d7f093ca92a3bbae3e3346792`, derived from `sha256sum` of `optional/git-task-tracker/scripts/{workspace.py,records.py,activation.py,initialization.py,tracker.py}`, `optional/git-task-tracker/templates/protocol.md`, and `tests/test_git_task_tracker_init.py` in that order. Qwen4 reported `python -m unittest discover -s tests -p 'test_git_task_tracker_init.py' -v` (22 passed, exit 0), and the updated installer suite (10 passed, exit 0).

Independent automation review: exact-model Qwen4 tested working-tree fingerprint `a557648953edb486421bdff73798e58caa484fe52367aadcd7712dce34aaa3c9` (HEAD, tracked diff including concurrent user edits, and new candidate source/test hashes). Repository CI command passed 279 tests; the tracker subset passed 177 tests; dry-runs and diff whitespace checks passed (all exit 0). Native host results are separate. This fingerprint does not represent a commit.

Recheck after installer and start-reference repairs: fingerprint `e0e358d192c29c285ce46ab4a2dd6b5740d6a90f6258120c1debfb5a5ec3b84b`. Tracker suite: 179 passed (exit 0). Full hermetic run initially hit an existing OpenCode test's service-port collision. With the real OpenCode CLI's supported `--standalone` flag applied to that test's `debug agents` invocation in disposable `PATH`/HOME, the targeted test and all 281 repository tests passed (both exit 0). No source or expectations changed during isolation, and the user's service remained running.

| AC/RG ID | Feature | Status | Evidence path/command | Revision | Notes |
|---|---|---|---|---|---|
| AC-01 | Opt-in installation | VERIFIED | Installation fixtures and six native invocation probes | Recheck fingerprint and `29c1b2fbd66543578ec8e1bf74c8bdd9556abc40` | The disposable installer and native probes proved the last two hosts used their own project-installed copies. |
| AC-02 | Explicit intent | VERIFIED | Native ordinary/mention and explicit read probes on all six hosts | Recheck fingerprint and `29c1b2fbd66543578ec8e1bf74c8bdd9556abc40` | Codex and Claude Code also answered ordinary coding requests and requests with a passing tracker mention without loading the skill, running tracker commands, or changing the fixture. |
| AC-03 | Preview/apply/idempotence | VERIFIED | Init CLI fixture compares bytes, modes, Git metadata and index | Init slice fingerprint | Exact advertised apply and byte/time-stable no-op. |
| AC-04 | In-place adoption | VERIFIED | Init and reinstall fixtures | Init slice fingerprint | CRLF, existing README/board, legacy records, checkpoints and user edits. |
| AC-05 | Worktree boundary | VERIFIED | Worktree and init CLI fixtures | Init slice fingerprint | Activation conflicts, unsafe targets, linked worktree isolation. |
| AC-06 | Stale plans and interruption | VERIFIED | Init CLI stale token and injected publication failure | Init slice fingerprint | Fresh approval recovers with original tracker ID. |
| AC-07 | Concurrent writes | VERIFIED | Init/write barriers, workspace atomic publication, add and status fixtures | Recheck fingerprint | Cooperating writers serialize; stale bytes and competing allocation refuse; replay does not duplicate history. |
| AC-08 | List and validate | VERIFIED | Record parser and `test_git_task_tracker_queries.py` | Query slice | Mixed-version/malformed records, ordered read-only results, Markdown and validation diagnostics. |
| AC-09 | Approved draft creation | VERIFIED | Add CLI fixtures and native OpenCode separate approval prompts | Recheck fingerprint | Preview created no record; separate exact-token approval published one byte-exact v2 draft. Replay, collision/refusal and lost-response handling also passed fixtures. |
| AC-10 | Eligibility and dependencies | VERIFIED | Eligibility matrix, query CLI and installed companion preflight fixtures | Recheck fingerprint | `next` gates, ordering and independent preflight on the installed copy exercised. |
| AC-11 | Active-stage transitions | VERIFIED | `test_git_task_tracker_status.py`: 16 passed | Recheck fingerprint | Exact preview/apply/replay, stale/rejected requests, block/unblock to the recorded prior stage and real branch checks exercised. |
| AC-12 | Pinned resume | VERIFIED | Installed companion fixtures, pin/drift probes and native OpenCode `resume` trace | Recheck fingerprint | Native skill tool loaded the project package and returned a verified read-only handoff. Same-branch clone, checkpoint-only changes, missing/stale pins and drift were covered in fixtures/probes. |
| AC-13 | Installed custom-root workflow | VERIFIED | Isolated installed-copy fixture and native OpenCode custom-root smoke | Recheck fingerprint | Native approval, preflight and resume exercised with disposable readiness/checkpoint setup; the automated end-to-end flow verified the scoped writes and mismatch refusal without a default tree. |
| AC-14 | Separate repositories | VERIFIED | Init CLI nested and external repository fixtures | Init slice fingerprint | Both repositories compared on refusal. |
| AC-15 | Schema compatibility | VERIFIED | Query, status and installed-companion fixtures | Recheck fingerprint | v1 PRD dependencies over v2 records, v1 byte preservation and explicit selected upgrade tested. |
| AC-16 | Release, cancellation and reopening | VERIFIED | Durable status/author fixtures; 45 completion and 49 lifecycle CLI probes | Recheck and independent review fingerprints | The fixture workflow proved both completion paths, missing/wrong candidate release evidence refusal, approved closure and reopening with fresh readiness. No external release was performed. |
| AC-17 | Grouped Markdown board | VERIFIED | Query/author CLI fixtures and disposable move checks | Recheck and author slice fingerprints | Board projection, empty/ungrouped epics and legacy PRDs passed; approved same-parent move preserved feature bytes, identity and dependencies. |
| AC-18 | Invalid grouping and identity | VERIFIED | Query CLI fixture | Query slice | Duplicate epic, unknown membership, bad links and epic prerequisites diagnosed; unrelated ready work stays eligible. |
| AC-19 | Monotonic numbering | VERIFIED | `test_git_task_tracker_author.py` plus add fixtures | Independent review fingerprint | Product/epic/feature sequence, close, replay and collision refusal passed. |
| AC-20 | Legacy backfill | VERIFIED | Durable author fixture and 47 API/25 CLI probes | Independent review fingerprint | v1 preservation, cancel, injected interruption, exact replay and conflicts passed. |
| AC-21 | Recoverable epic link | VERIFIED | Durable author fixture and 25 plan/apply/54 CLI probes | Independent review fingerprint | Feature-first interruption stayed ineligible. Exact retry wrote only the PRD; an intervening edit was preserved and refused. |
| RG-01 | Existing install contents and scoping | VERIFIED | `test_multitool.py`: 5 passed; `test_design_guidance.py`: 25 passed; `test_git_task_tracker_install.py`: 11 passed | Recheck fingerprint | Final installed package, preserved namesakes and global compatibility-directory alias regression verified. |
| RG-02 | Existing rule preservation | VERIFIED | Init CLI coexistence, malformed markers, interrupted apply; existing rule suites | Init slice fingerprint | Both install orders and byte-level preservation. |
| RG-03 | Standalone workflows | VERIFIED | Installed companion fixtures and native OpenCode standalone v1 builder probe | Recheck fingerprint | Builder accepted a legacy READY spec without the tracker installed and wrote only the approved default-path handoff. The spec bytes were unchanged and no tracker or second tree appeared. |
| RG-04 | Existing task history | VERIFIED | Init adoption/read/retry and status publication fixtures | Recheck fingerprint | Byte preservation on adoption and authorized status writes/replay tested. |

## Native host smoke pass

| Host | Version | Observed result |
|---|---|---|
| Cline | 3.0.60 | Native skill list and invocation trace named the installed tracker; `list` was read-only and ordinary/mention probes produced no tracker writes. |
| Cursor | 2026.11.13-eacade1 | CLI trace found the installed skill and invoked the `.agents/skills` copy with an available model; no tracker writes in any probe. |
| Hermes | 0.23.5 | Explicit `list` returned the expected installed-skill output; no tracker writes in ordinary/mention probes. Headless output did not expose the loading trace. |
| OpenCode | 2.4.3 | Final hermetic trace showed native `@git-task-tracker` load from the installed project `.opencode/skills` package and execution of its `list` CLI. Ordinary/mention probes did not load the skill or change the fixture. |
| Codex | 0.177.4 | Registered the `.agents/skills` copy in the native prompt catalog. `codex exec` read the registered skill and ran its `list` command, returning the fixture record without writes. |
| Claude Code | 2.1.329 | `/git-task-tracker` resolved and loaded the `.claude/skills` copy. The tool trace shows `list` returning the fixture record without writes. The host rejected model-initiated loading because `disable-model-invocation` was set. |

The 2026-12-15 Codex and Claude Code retries used the actual installer from commit `29c1b2fbd66543578ec8e1bf74c8bdd9556abc40` in a disposable HOME and Git repository. Authentication worked on both hosts. The installer used `--project <fixture> --with-git-task-tracker --skip-mcp --skip-opencode --skip-hermes`; both destination copies carried the ownership marker. The reviewer confirmed the installed `tracker.py list` tool call, unique fixture record, and unchanged Git and filesystem snapshot for each accepted explicit run.

For nonactivation, each host explained a Python fixture's closure behavior and, in a separate session with a passing tracker mention, a fixture's floating-point behavior. All four sessions exited 0 with correct answers and unchanged tree and index snapshots. Neither host loaded the tracker skill or ran its CLI. Claude Code did a read-only text search after the mention. An earlier Claude Code probe with an unset configuration directory wrote runtime files only inside the disposable fixture; it was discarded and rerun with isolation. The real settings and credential files were unchanged.

The final hermetic OpenCode custom-root smoke verified native skill loading, a no-write draft preview, separate approval of the exact token, a native builder preflight and a native read-only resume. Readiness, start, and checkpoint publication were set up by the reviewer using the installed companion and tracker CLIs in the fixture. Unsupported/corrupted tokens failed without creating a record.

The first native pass had real configuration side effects: the installer refreshed OpenCode config, Codex wrote back to its config, and the installer synced an existing Hermes profile skill. These were outside the intended disposable fixture. Later isolated reruns verified before/after real configuration hashes matched.

**Release verification: PASSED.** All six hosts have installed-package invocation and nonactivation evidence. All AC and RG rows are verified; release publication is separate.
