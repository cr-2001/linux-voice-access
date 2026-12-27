---
id: VS-87
title: >-
  Say a count with a repeatable command: 'up ten' moves ten steps in one
  utterance
status: Done
assignee: []
created_date: '2026-12-13T01:04:00Z'
updated_date: '2026-12-26T22:41:00Z'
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

DESIGN RULINGS (owner, 2026-12-26 - these answer the five brainstorm
questions; implement exactly this):
1. Verb list (whitelist, per-command, never a blanket over action=keys):
   up/down/left/right + go aliases, page up/page down, word left/word
   right, back/forward, tab left/tab right, next desktop/previous
   desktop, window to next/previous screen, volume up/volume down,
   delete, delete forward, delete word, delete forward word, select
   next word/select word, select previous word, undo, redo, enter/new
   line. NOT repeatable: everything else - idempotent commands
   (home/end/snap/save/select all/center), toggles (play/pause/mute/
   reload/escape/find), all overlay/grid/mode/wake phrases, all
   dynamic-argument commands (click/switch to/open/grid numbers),
   punctuation, lock, and the whole confirmation-lane family (close
   window, quit, close tab).
2. Grammar shape: trailing count only - "<phrase> <number>" or
   "<phrase> <number> times". Digits fold via the existing
   spoken-number normalization. The full map is matched FIRST; the
   count rule fires only on utterances that otherwise do not match, so
   "move window to desktop two" and friends resolve exactly as today.
   Mark repeatable entries with an optional 'repeatable = true' key in
   the map (reviewable, owner-auditable); additive optional key keeps
   grammar_version at 1.
3. Execution: N paced dispatches through the existing keys seam (a
   constant pacing delay so real lists and animations keep up), ONE
   capture event recording the whole gesture with the count, and the
   count named on the report line ("up 10").
4. Safety: count ceiling 50 - a higher number is refused with the
   report line, never silently clamped. Confirmation-lane commands are
   never in the repeatable set, so the lane and the blocklist gate a
   repeat exactly like a single press. No modifier-latching: switch
   window/cycle and next tab/previous tab are EXCLUDED (owner ruling -
   MRU ping-pong; a counted reach would need holding Alt across the
   burst; the numbered pick card already covers window jumping, and
   latching felt wrong for voice). tab left/tab right stay - positional
   reorder, presses accumulate, no latching needed.
5. Numbers: reuse hints.number_words/spoken_number (1..999) as the
   single source table.

Done = implemented for the list above, unit tests + both-stack e2e
(Dolphin list moves exactly 10 rows on one utterance on kwin_x11 and
kwin_wayland), docs/manual + feature-parity row updated, map counts
blessed.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 Say 'up ten' with a file list focused: the selection moves exactly ten rows on one utterance, and one capture event records the whole gesture with the count
- [x] #2 Say 'up': behaves exactly as today - one keypress
- [x] #3 Every existing command ending in a number word (e.g. 'move window to desktop two') resolves to the same action as before the feature
- [x] #4 A count outside the agreed ceiling (or a nonsense count) fires nothing and is reported as the unknown phrase it is
- [x] #5 Unit tests over a fake key runner: 'up ten' -> exactly ten ordered keypresses; map-match suite green
- [x] #6 The count mechanism lives at the dispatch layer: a repeatable command opts in with one map-level declaration, and a later command family (the owner's example: delete word back) can accept '... five' with no change to the count parser or the repeat executor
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

Implemented 2026-12-26 (agent build, parent review). Grammar: 28 map entries
flagged repeatable = true (the owner whitelist); grammar_version stays 1
(additive optional key); 138/183 counts unchanged. Routing: decide.py
match_repeated_command - longest-head-first, consulted only after exact and
args routes miss; count via the hints spoken-number table; ceiling 50
refused BY NAME on the report lane (a stronger answer than AC4's "unknown
phrase": it says why nothing fired). Execution: daemon run_command count
loop, REPEAT_PACE_S 0.08 constant (no config key), one segment line
(`up 10`) + one Deliver(count=10) per gesture. Loader validates the flag
against confirm/args. DESIGN.md gained the count-route paragraph.
e2e b24 both guests PASS: Dolphin icon-view step measured (D=3), counted
legs assert exact index +/-10*D - up ten 46->16, down ten 16->46, up 10
identical, up sixty refused 16->16, Kate edit lane removes 3 words with
`delete word three`. Konsole readback rejected: readline makes
Ctrl+BackSpace a char delete there - Kate is the honest edit lane.
Details-view forcing abandoned on both stacks (uinput ctrl+1 resolves to
KEY_1, no view toggle) - proportional math instead, no clamps.
Full gate: run_tests.sh ALL GREEN (819 passed, 12 skipped; manifest 0
fail). Health: radon avg A 4.03, 44 C-or-worse (baseline); vulture 2
known FPs; indent avg 1.84.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Spoken counts now work on the 28 whitelisted commands: say 'up ten', 'page down five times', 'delete word three' and the action fires N times as one gesture - one report line, one outcome event, 0.08s pacing, ceiling 50 refused by name. Everything else, including every confirmation-lane command, behaves exactly as before. Verified by 15 unit tests and b24 e2e on kwin_x11 and kwin_wayland (Dolphin selection moves exactly 10 rows; Kate loses exactly 3 words). Rejected deliberately: modifier-latched counted Alt+Tab (MRU ping-pong; the numbered pick card covers window jumping) and counts on paste/new-tab/space.
<!-- SECTION:FINAL_SUMMARY:END -->
