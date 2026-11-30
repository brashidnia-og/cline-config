---
name: blast-radius
description: Investigate downstream regression risk beyond a diff and test the assumptions that make a change safe. Use for explicit impact analysis or material cross-boundary changes; skip trivial edits.
---

# Blast radius

Pin the intended change, base/head and affected contracts. Use architecture-review or bugbot-review when installed for broader design or systematic review; this skill owns downstream impact and proof of safety assumptions. Stay read-only unless isolated verification or edits are authorized.

Trace beyond direct callers: serialized data, API consumers, schemas/migrations, stored state, flags, dependency version semantics, event order, concurrency/lifecycle, cross-repo or mixed-version callers, rollback and operational behavior. Use actual source and pinned dependency evidence; do not assume every consumer is visible. Identify the few assumptions on which safety depends and prioritize by reachable impact.

For each material assumption, record affected consumer, realistic failure scenario, evidence and cheapest discriminating check. Prefer running a focused test/script using the real implementation, with a meaningful assertion or negative control; use runtime verification when safe. If a run is unavailable, trace the causal path and label the evidence level (source, reasoning, executable probe, real runtime). Never treat a search with no hits as proof that external consumers do not exist.

Use subagent-model-routing for bounded independent read-only investigation if available; primary owns the impact ledger. Report change, safety assumptions and evidence, confirmed breakage, cleared paths with scope, unresolved risks, and next verification/mitigation. No fixes, deployments or destructive migration without authorization.
