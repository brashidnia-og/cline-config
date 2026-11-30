# Pstack integration audit

Baseline: cline-config main 165dd7a75d181354df2dcc3be63fdbf67976a960. Upstream: [canonical Cursor pstack](https://github.com/cursor/plugins/tree/main/pstack), MIT, Lauren Tan; see [license notice](../third-party/pstack-LICENSE). Pinned comparison reference verified during PR review: [`4d5593ed7f5d978ab643800443aad3d8c131d289`](https://github.com/cursor/plugins/tree/4d5593ed7f5d978ab643800443aad3d8c131d289/pstack) (2026-11-29). The detailed skill definitions used for the integration were retrieved from `cursor/plugins` under `pstack/skills/` on `main`. The standalone `backnotprop/pstack` port was mentioned during discovery, but the integration's source reads were against the canonical repository. Those reads were not pinned to a commit, so the exact original snapshot is unrecorded. The reference above is a verified comparison baseline established during review, not a claim about the original snapshot. Adapted concepts, not a dependency or installation of the upstream plugin.

## Ownership and decisions

| Upstream concept | Existing owner | Integration |
|---|---|---|
| bro | explain-clearly | Short rewrite mode, no alias directory |
| unslop | explain-clearly / documentation rules | Separate style-only rewrite, preserve caveats |
| architect | architecture-review / design-for-change | Add proposed interfaces and caller sketch, reuse design handoff |
| interrogate | bugbot-review / reviewer roles | Adversarial-review, independent reruns; retain conclusive static and unverified findings distinctly |
| blast-radius | architecture-review / bugbot-review | Focused downstream safety assumptions; no second coverage ledger for ordinary reviews |
| swarm | subagent-model-routing | Completion predicate, missing worker gaps and budget; no duplicate swarm skill |
| arena | engineering-decision-analysis / routing | Explicit opt-in, same rubric, isolated candidates, lead synthesis |
| tdd | test-engineering / deep-debugging | Explicit failing-before and passing-after when practical |
| recall | checkpointed-analysis / persistent-analysis-store | Scoped recovery, reconcile Git and handoff, no fixed transcript location |
| correct | design/testing rules | Prevent a demonstrated mistake class at highest practical enforcement level |
| reflect | agent-skill-evaluation | Session lesson proposals; evaluation remains measurement owner |
| create-verification-skill | test-engineering / domain skills | Generate project-local recipe, verify real behavior, no global edits |
| maintain-verification-skill | create-verification-skill | No separate maintenance skill in selected scope; use the generator to update and revalidate an existing recipe when requested |
| why | research / decision-analysis | Historical evidence distinct from current recommendation |
| poteto-mode | 00-core-global | Selective routing only; no always-on full catalog |

## Profiles and portability

All eight new skills are byte-identical in full and lite; they are loaded on demand. Full retains system architecture, Bugbot and test engineering; lite uses existing change-planning/design-for-change and inline review/verification when full-only skills or roles are absent. Cursor receives the eight new skills plus checkpointed-analysis and persistent-analysis-store; full additionally receives the three existing review/test skills. Other installers retain selected-profile behavior. Managed-only cleanup covers these additions. No vendor-specific tool call syntax, model slugs, forced cloud workers, automatic merge, external transcript paths, or automatic edits to installed skills. Native capabilities and explicit model choices control delegation; solo and read-only fallbacks remain valid.

Use names through the active harness (e.g. Hermes /unslop, /reflect, /arena); verify discovery after reinstall. Cursor does not install generated core rules, so invoke skills directly; do not assume a global routing rule in Cursor. The full Cursor agent catalog includes test-runner and debugger, but any role or delegation capability can be unavailable. The newly exposed review/test and checkpointing skills include a standalone Solo fallback and local final checks. No unconditional new workflow for every correction or trivial edit.

## Evaluation

Two candidate cases per new skill (positive and negative/constraint), plus short rewrite case. Source/profile membership, shared parity, installer destinations and managed cleanup are checked by the existing tests. Run the repository's CI and paired baseline/candidate model evaluations via agent-skill-evaluation, including Qwen and hosted lead, before claiming improvements in quality, latency or tokens. Real device, tool permissions, model routing and independent runtime reproduction remain environment-dependent. No model evaluation has been run for this integration.
