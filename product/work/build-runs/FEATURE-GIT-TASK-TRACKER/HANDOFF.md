# Continue the Git task tracker build

Read [STATE.md](STATE.md), [DECISIONS.md](DECISIONS.md), and the [approved specification](../../requirements/20261210T024946Z-git-task-tracker-skill.md). Compare the current checkout and requirements to the recorded base before editing. Preserve work already present at task start.

The tracker and both companion profiles are wired. Independent verification passed 281 repository tests, 179 tracker tests, and native probes on all six supported hosts. The Codex and Claude Code retries verified installed-skill invocation and nonactivation against the implementation commit in [PR #6](https://github.com/brashidnia-og/cline-config/pull/6). See [ACCEPTANCE.md](ACCEPTANCE.md) for the evidence and the configuration side effects from the first smoke pass. Use disposable HOME and worktrees for installer smokes. Run implementation and tests only through the exact Qwen4 binding in [STATE.md](STATE.md), one active worker at a time. GPT-6.2 Sol owns acceptance.

Validation uses the repository CI entry point, `python -m unittest discover -s tests -v`, with targeted `-p` runs as needed. Native host evidence is a separate release gate and must include the host version, explicit installed-skill invocation, ordinary-request nonactivation, and observed write sets in disposable worktrees.
