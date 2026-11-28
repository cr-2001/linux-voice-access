---
id: decision-12
title: >-
  Discoverability model: speech-first answering, numbered snapshot overlay,
  opt-in persistence
date: '2026-11-28T02:44:00Z'
status: accepted
---
## Context
The owner story (VS-48): asking "what can I click" returns a truncated list in a
terminal window, which is unusable for discovery. docs/DISCOVERABILITY-UX.md
studied how shipping systems answer the same problem — macOS Voice Control
(item numbers + grid), Windows Voice Access ("Show numbers" + mouse grid),
Talon (mousegrid, labeled controls), Orca (Flat Review), Vimium hints — down to
how each keeps its answer in sync with screen changes. The incumbents converge
on three points: names/lists come first, overlays are snapshots that dismiss on
change rather than live views, and only visible content is ever labeled.
voicectl's constraints: voice-only input, no continuous screen analysis against
the 1.5 s walk budget, both-stack rule (decision-9), and an owner bar against
idle screen furniture (mic-indicator ruling 2026-11-28).

## Decision
Adopt the two-tier model (research doc option d): (1) default is speech-first
answering — counts and role groups spoken, on-screen candidates ranked first
(VS-24.1), with spoken-number disambiguation when a name matches many elements
(VS-58, modeled on Windows Voice Access "Show numbers"/"Click n"); (2) an
opt-in on-screen tier — say "show numbers", numbered tags appear on visible
clickables, and they are a snapshot that dismisses on activation/focus change
with click-time validation (VS-8.2, retargeted from letters to NUMBERS by
owner ruling: letters are acoustically ambiguous under a small-vocabulary
model — B/D/P/T/V/E/Z — while number words are already proven through this
repo's vocab gate). A persistence toggle (VS-59) may opt into auto-refreshing
tags, with number stability and renumber announcements required; validation
and the destructive blocklist apply in every mode. The answer SURFACE is its
own decision pending owner choice (VS-57): no more terminal-only answers.
Coordinate-only grids (Talon/Windows mouse grid) are rejected as the primary
model — coordinate clicks bypass element semantics, the reliability failure
VS-24/VS-41 moved away from — and remain only as the parked fallback VS-56.

## Consequences
The VS-8 letter-overlay lane resolves through VS-8.2's retarget; VS-8's letter
framing is superseded (owner keeps the card's status). VS-45 (Firefox walk
budget) gained an acceptance line: the fix must make chrome and article links
reachable, because the overlay numbers only what the walk finds. New work
lands as VS-57 (surface), VS-58 (speech answering), VS-59 (persistence), all
m-5; VS-56 stays parked in PARKED-voice-ux-fallbacks. Bench expectation:
persistent mode must publish its refresh cost in bench/results/ before it is
considered shipped. VS-48 closes on this record.
