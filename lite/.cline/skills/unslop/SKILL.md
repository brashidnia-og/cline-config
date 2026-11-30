---
name: unslop
description: Edit prose to remove generic AI writing patterns, filler, jargon and repetition while preserving facts, tone and uncertainty. Use when asked to unslop, polish, humanize or tighten writing; not for code cleanup or changing technical conclusions.
---

# Unslop

Edit the requested text (or your last response if no text is supplied). Preserve facts, source links, caveats, intended audience, technical terms, format and voice. Return the revised text, not a commentary on the rewrite unless requested.

- Remove praise openers, empty conclusions, repeated headings, filler and generic benefit claims. Replace vague attribution with a known source or remove the attribution without inventing a source.
- Prefer ordinary verbs, active voice, concrete actors and mechanisms. Name the real symbol or command where useful. Split overloaded sentences; vary sentence length naturally.
- Remove redundant bolding, decorative formatting, forced lists of three, needless synonyms and rhetorical contrasts. Prefer sentence case and ordinary punctuation; do not mechanically ban useful words or punctuation.
- Preserve precise quantities, qualifications, negative results and blockers; never strengthen evidence or add measurements. Do not change quoted source text.
- For an explanation requiring new reasoning or parallel examples, use explain-clearly instead. For code, use the existing design/review workflow; prose cleanup never authorizes code edits.

When no edit is needed, return the text unchanged. Do not read unrelated files or launch workers for a simple rewrite.
