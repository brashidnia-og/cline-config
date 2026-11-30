---
name: adversarial-review
description: Independently challenge a code change or design and reproduce material defects with executable evidence. Use for explicit adversarial or proof-based review, or a targeted verification phase of a substantial review; not for routine edits.
---

# Adversarial review

This is a challenge/proof workflow, not a replacement for systematic diff coverage, security auditing or severity policy. Use bugbot-review where installed for those responsibilities; in lite or standalone use the existing review mode and report scope, reachable path, consequence and evidence. Never apply fixes unless separately authorized.

Pin the scope/base/working-tree state, intended behavior and invariant. Preserve uncommitted user work. For a design, identify the current contract or safe prototype that can test it. Choose independent challenge briefs (same scope or distinct risk hypotheses) without feeding workers the proposed verdict. Follow subagent-model-routing when available; respect solo, actual model bindings, permissions, budgets and isolation. Use isolated scratch or approved worktrees for repros; no worker edits canonical code, shared fixtures or live services. If only read-only tools are available, workers trace paths and the primary executes permitted checks; if no independent worker exists, perform a second-pass challenge and label it non-independent.

Each worker returns candidate defect, trigger and prerequisites, expected vs observed behavior, file/line, exact command, exit status/output, source revision and limitations. Require a negative control or meaningful assertion where possible. The primary independently reruns material safe repros against the intended revision, rejects unrelated failures, merges common causes and tracks missing coverage. Do not run destructive exploits or production tests.

Classify separately: reproduced defects; conclusively established static defects (explicit causal proof, not a claimed run); credible unverified risks (what would resolve them); rejected candidates. No reproduction does not mean safe. Keep security findings that cannot safely be exercised. Report scope, independent coverage, evidence, severity/confidence where supported and blockers. No verified findings is valid; do not equate it with complete assurance.
