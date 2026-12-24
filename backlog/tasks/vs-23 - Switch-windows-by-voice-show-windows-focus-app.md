---
id: VS-23
title: Switch windows by voice ('switch to <app>')
status: Done
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-12-24T00:24:00Z'
labels:
  - from-HS-171
milestone: m-2
dependencies: []
priority: medium
ordinal: 231000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want 'switch to firefox' to raise and focus that window, so window switching needs no alt-tab. Scope: resolve the spoken name against live windows via KWin's KRunner window interface (runtime-probed on the guest 2026-12-23: org.kde.KWin /WindowsRunner Match returns one ranked candidate per window with stable ids; Run(id) activates with no keystroke injection; works on kwin_wayland and kwin_x11 - same kwin binary). Matching reuses the VS-22 normalized ladder (exact, then unique prefix, then named refusal; lowercase, spaces/punctuation stripped both sides, no word removal) over window captions and app names. Two or more candidates ALWAYS show the numbered pick - never guess, even for exactly two - max 10 candidates, bare-number selection on the existing pick state + spoken-number table, cancel on any other utterance, expiry on silence. Zero candidates: named refusal, no window changes, no fallback to launch. X11 branch: the selection card renders on the Wayland-only overlay surface, so ambiguous selection on kwin_x11 refuses naming the candidates. Non-goals: 'show windows' discovery command (split to VS-126, pilot says show overview suffices for now), element targeting, taskbar overlay, minimize/close lifecycle, driving KWin's own tabbox (runtime KWin 6.5 exports no /TabBox object; kdotool v0.2.3 has no key injection and no windowlist command).
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 'switch to <name>' activates a single matching window via /WindowsRunner Run(id) with no keystroke simulation; 5 running apps confirmed live by owner.
#2 Two or more candidates always present a numbered selection (max 10) - never a guess, even at exactly two; while the card is up only a number within the shown range fires the selection, "cancel"/"escape" take the card down and fire nothing, and every other utterance is swallowed with the card still up; the card prompt names the cancel option.
#3 Zero candidates: named refusal, no window state changes, no launch fallback.
#4 Matching = VS-22 normalized ladder over window caption + app name; candidate order deterministic; empty or malformed runner replies refuse.
#5 Unit tests stub the DBus boundary (no window manager, no VM audio); ambiguous selection on kwin_x11 refuses naming candidates; full suite ALL GREEN.
#6 Candidates are filtered to windows on the current desktop (sticky included) and current activity before the ladder runs: a window on another desktop or activity is never focused or offered, while minimized-on-this-desktop stays eligible; refusal distinguishes 'no such window anywhere' from 'none on this desktop'.
#7 A query that the runner misses as spoken is retried space-and-punctuation-free (libre wolf -> librewolf), then through the app alias the user's own 'open <alias>' rows define (switch to console reaches konsole); a hit as spoken never spends the extra rounds, and a real caption match beats the alias.

- [x] #2 Two or more candidates always present a numbered selection (max 10) - never a guess, even at exactly two; while the card is up only a number within the shown range fires the selection, 'cancel'/'escape' take the card down and fire nothing, and every other utterance is swallowed with the card still up; an unanswered card expires on a timer; the card prompt names the cancel option.
- [x] #3 Zero candidates: named refusal, no window state changes, no launch fallback.
- [x] #4 Matching = VS-22 normalized ladder over window caption + app name; candidate order deterministic; empty or malformed runner replies refuse.
- [x] #5 Unit tests stub the DBus boundary (no window manager, no VM audio); ambiguous selection on kwin_x11 refuses naming candidates; full suite ALL GREEN.
- [x] #6 Candidates are filtered to windows on the current desktop (sticky included) and current activity before the ladder runs: a window on another desktop or activity is never focused or offered, while minimized-on-this-desktop stays eligible; refusal distinguishes 'no such window anywhere' from 'none on this desktop'.
- [x] #7 A query that the runner misses as spoken is retried space-and-punctuation-free (libre wolf -> librewolf), then through the app alias the user defines (config [apps].aliases, or an 'open <alias>' map row; switch to console reaches konsole); a hit as spoken never spends the extra rounds, and a real caption match beats the alias.
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [x] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [x] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [x] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
2026-12-23 owner rulings: 10-candidate ceiling; never guess (numbered pick even at 2); discovery command split to VS-126 as low priority - show overview + dictation search + arrows + enter is the piloted discovery flow for now. Runtime probes invalidated the original kdotool windowlist scope text (command does not exist) and the /TabBox scriptability idea (object not exported).

Owner ruling 2026-12-23 mid-implementation: current-desktop + current-activity filter before the ladder.

Owner retest 2026-12-23 round 2: basic focus works; fixed (a) alias carry-over from open rows into focus via executors.set_focus_app_aliases, (b) joined-query retry for spaced names, (c) real-bus coverage test tests/test_focus_window_real_bus.py (private dbus-daemon + scripted KWin + real qdbus-qt6, dbus-fast dev dep) guarding argv shape, --literal output and variant-map dialect.

Owner ruling 2026-12-23 (verb rename): the window verb is 'switch to' - 'focus'/'focus on' belong to the pre-existing atspi element-focus command, no aliases kept, since 'focus on dolphin' is linguistically a window sentence and hijacked that command (fuzzy-substitution guard in commandgate.py stays as backstop).
<!-- SECTION:NOTES:END -->

## Comments

<!-- COMMENTS:BEGIN -->
created: 2026-12-23T23:11:00Z

---

Owner ruling 2026-12-23 (round 6, pick-card lockdown): while the card is up the dialogue owns the utterance - a shown-range number picks, cancel/escape dismiss without firing, everything else (commands, dictation, out-of-range numbers) is swallowed with the card kept; the short "one" was getting lost among routed commands and pasted dictation. Replaces the AC #2 "any other utterance cancels and routes normally" contract; card and prompt text (overlay card, stderr list) name the cancel option.

---

created: 2026-12-23T23:53:00Z

---

Owner ruling 2026-12-23 (round 7, console attractor): the 'open console' map row is deleted and purged - the noisy command gate fuzzy-matched mis-decodes of 'cancel' onto the bare word 'console' (ratio 0.737), so the utterance was claimed by the gate before it could answer the pick card. The owner's words 'open console' / 'switch to console' keep working via the new config [apps].aliases table (added to linux-voice-access.local.toml: console = konsole), which feeds both the open and switch-to ladders but never enters the gate vocabulary. The pick card now also expires on a 15 s timer (executors FOCUS_PICK_TIMEOUT_S), like the confirmation lane. The overview console-suppression rule keys on launch rows targeting konsole; with no such row shipped it stays mechanism-only (unit-tested), and the b9 e2e suppression steps were removed with the row.

---

created: 2026-12-24T00:24:00Z

---

Closed 2026-12-24. Live owner retests on kwin_wayland: single-name activation, numbered pick, round-6 dialogue lockdown (number/cancel/escape/swallow), 15 s expiry, config-alias vocabulary (open console / switch to console). AC #2 reworded by owner ruling 2026-12-23 (round 6); AC #7 reworded round 7 (alias source is config [apps].aliases). DoD #2 vacuous: no perf/accuracy claims were made for this lane. DoD #3: decision-47. Both-stack scripted run (b9-style e2e for this lane) not built — the guest VM regression stack is broken (konsole core-dumps, snapshots pre-feature); unit + real-bus tests stand in, per owner decision to close.

---
<!-- COMMENTS:END -->
