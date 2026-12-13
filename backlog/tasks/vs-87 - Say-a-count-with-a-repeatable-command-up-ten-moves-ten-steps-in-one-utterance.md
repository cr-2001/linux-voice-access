---
id: VS-87
title: >-
  Say a count with a repeatable command: 'up ten' moves ten steps in one
  utterance
status: To Do
assignee: []
created_date: '2026-12-13T01:04:00Z'
updated_date: '2026-12-13T08:37:00Z'
labels: []
milestone: m-2
dependencies: []
priority: medium
type: task
ordinal: 311000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want to attach a number to repeatable commands - say "up
ten" and the window/list moves ten steps - so that I stop repeating one
word ten times in a row.

Today "up" and "down" (grammar/commands.toml:76-91, action keys -> arrow
keysyms) always act exactly once; moving ten rows in a file list or
list-view takes ten utterances, which the owner calls tiresome. The
feature is a repeat count on the repeatable commands: the same action,
N times, from one utterance.

Design questions to settle in the brainstorm pass BEFORE coding:
1. Which commands accept a count. Candidates that are naturally
   repeatable: up/down/left/right, enter, page up/page down, volume
   steps. Each accepted verb must be a deliberate list decision, not a
   blanket rule over action = keys.
2. Grammar shape: trailing count word only ("up ten"), digits included
   ("up 10" - the existing spoken-number normalization already maps
   digit words). HARD requirement: commands whose phrase already ends
   in a number word ("move window to desktop two", tab picks) must
   resolve exactly as today - the map is matched first, the count rule
   only ever fires on phrases that otherwise do not match.
3. Execution: one burst through the existing keys seam (kdotool accepts
   a sequence) or N dispatches; inter-key pacing for slow lists; a
   ceiling (order of tens) with the used count named in the report line.
4. Safety: a count never turns a refused action into ten refusals or
   ten fires - the confirmation lane and the blocklist gate a repeat
   exactly like a single press, and an ARMED confirmation is never
   counted.
5. Number table: reuse hints.number_words/spoken_number (1..999) rather
   than a new table, so words and digits cannot drift.

Definition: this card is Done when the design questions above are
answered (rulings recorded on the card), the answers implemented for
the agreed verb list, and both stacks verified.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 Say 'up ten' with a file list focused: the selection moves exactly ten rows on one utterance, and one capture event records the whole gesture with the count
- [ ] #2 Say 'up': behaves exactly as today - one keypress
- [ ] #3 Every existing command ending in a number word (e.g. 'move window to desktop two') resolves to the same action as before the feature
- [ ] #4 A count outside the agreed ceiling (or a nonsense count) fires nothing and is reported as the unknown phrase it is
- [ ] #5 Unit tests over a fake key runner: 'up ten' -> exactly ten ordered keypresses; map-match suite green
- [ ] #6 The count mechanism lives at the dispatch layer: a repeatable command opts in with one map-level declaration, and a later command family (the owner's example: delete word back) can accept '... five' with no change to the count parser or the repeat executor
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
OWNER DESIGN REQUIREMENT 2026-12-13: the count is a GENERAL mechanism, not an arrow-keys feature. Design it at the dispatch layer as one axis every command system can opt into - a repeatable command declares that it takes a count, and the count parser + repeat executor are shared, so a command added months later gets counts for free. Owner's worked example (future delete work): 'delete word back' plus count -> 'delete word back five' deletes five words backwards. Explicit model to borrow: VIM, where a count is a general prefix on motions and actions (5w, 3dw) rather than per-command parameters. Consequence for the grammar design: the count is a trailing number word (or digit) stripped from the utterance, and the remaining phrase must match a registered repeatable command ('delete word back five' -> repeat('delete word back', 5)); a stripped-count match must never shadow an exact command that legitimately ends in a number word. Which commands are repeatable stays an explicit, reviewed list per command - generality is in the mechanism, not in blanket repetition.
<!-- SECTION:NOTES:END -->
