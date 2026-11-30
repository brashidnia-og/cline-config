---
name: create-verification-skill
description: Generate a project-local reusable verification skill that launches, drives and checks a real app or service with observable evidence. Use when asked to create or update such a skill; not as a substitute for actually testing the current task.
---

# Create a verification skill

Inspect the repository and documented commands first. Identify the user-facing surface, launch/build prerequisites, actual test harness, safe test accounts/fixtures, readiness signal, isolation (ports, data, devices), cleanup, evidence and meaningful assertions. Prefer existing scripts and test conventions. Never invent commands, credentials, device access or tool capabilities.

Choose the project's established skill location and naming convention, or propose a portable source location (such as .agents/skills/verify-<app>) and explain how the active harness discovers it. Do not assume all tools discover the same folder. Preserve existing personal/managed skills; do not overwrite global or cached content. Use a name matching its directory and portable name/description frontmatter. Keep domain commands in the generated project skill rather than this generator.

Draft the skill for an agent starting cold: prerequisites, safe environment, exact inspected launch/stop commands, readiness checks, representative user journeys, expected observable results, evidence collection and failure triage, cleanup and known limits. Add a supporting script only when needed and authorized; keep secrets outside the skill. For mobile, target explicit device serials and test app/data; never reset user devices. For services, avoid production mutations.

Exercise the recipe end to end in a safe environment if available, including an assertion that fails when the expected outcome is absent. Record commands, revision, results, artifacts and cleanup. If launch or hardware/auth is blocked, label the generated recipe unvalidated and list missing prerequisites. Do not invent a PASS or fix unrelated startup problems without permission. A project-local skill may be written when requested; otherwise return a proposal. Never install globally or push without authorization.
