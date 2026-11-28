---
id: decision-11
title: Mine voxtype for dictation design (VS-12)
date: '2026-11-28T00:03:00Z'
status: accepted
---
## Context

VS-12 asked what voicectl can learn from peteonrails/voxtype, an MIT-licensed
local-first Linux dictation daemon (Rust, ten engines, AMD MIGraphX support).
Source was shallow-cloned to /tmp/voxtype and read area by area; every mechanism
claim in docs/VOXTYPE-MINING.md cites a file in that clone and a voicectl path.
voxtype is the closest published neighbor to voicectl's problem (PTT/toggle,
clipboard paste, spoken text processing), so its shipped defaults are a useful
cross-check on voicectl's rulings. The screen for every candidate was the
voicectl invariant set in docs/DESIGN.md §Safety invariants: transcripts never
persisted, logged, or networked; no LLM in the execution path; exact-phrase
command routing; boring stdlib-first design.

## Decision

Six candidates are adopted-for-consideration for future dictation work, listed
with paths and effort in docs/VOXTYPE-MINING.md §Top 5: (1) a spoken-punctuation
replacement table on the dictation route ("new line" → newline), with the exact-
phrase command map keeping priority; (2) a `[dictation] replacements` phrase map
as the deterministic successor to the glossary prompt lane retired by decision-5;
(3) a `models/SHA256SUMS` verification step in bench/fetch_models.sh before the
atomic rename, mirroring grammar/SHA256SUMS; (4) a dead-input guard that warns
when a capture opens but hears nothing; (5) MPRIS media pause/resume around
dictation sessions (direct D-Bus, resume only what we paused); plus (6) a
`voicectl status --follow` JSON line for external status bars, reusing the
activation D-Bus state. Rejected with reasons, each in its area table: history
persistence, meeting mode, undeliverable-text fallback files (direct conflict
with the no-transcript-persistence invariant — voxtype ships history enabled on
new installs, docs/VOXTYPE-MINING.md §Privacy & license screen); cloud engines
(Soniox, remote servers) and the LLM post-process pipe (non-networked invariant,
FOSS rule, no-LLM-in-execution); the xlm-roberta punctuation classifier and
eager chunking (redundant for voicectl's engine and live segmentation); the
evdev hotkey listener (voicectl's D-Bus shortcut door is the safer half of that
trade). Deferred pending owner rulings: RAM-only paste-last re-paste, a
discard-this-utterance key (a real live-mode gap), opt-in failed-audio retention
(audio persistence is an invariant boundary), deb/rpm packaging, phonetic
vocabulary correction, and ITN/filler-collapse as later candidates rather than
now. No code changes were made; this decision records dispositions only.

## Consequences

docs/VOXTYPE-MINING.md becomes the citable research record: future dictation
tasks reference its area tables and recommendation verdicts instead of re-
reading voxtype, and any re-consideration of a rejected candidate must name the
invariant it conflicts with. The MIT license means design ideas and snippets are
reusable with attribution, so harvested work should cite its voxtype source in
the commit or code comment that lands it. The top-5 list feeds the backlog as
owner-selectable work; none of it is scheduled by this decision. Two follow-ups
are owner calls, not agent work: whether the discard/drop key and paste-last
features cross a retention line, and whether opt-in failed-audio retention ever
does. Nothing outside docs/VOXTYPE-MINING.md and this decision was touched.
