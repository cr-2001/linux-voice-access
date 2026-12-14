---
id: VS-31
title: Move the focused window to a virtual desktop by voice
status: Done
assignee: []
created_date: '2026-11-26T16:51:00Z'
updated_date: '2026-11-28T01:41:00Z'
labels:
  - split-from-VS-17
milestone: m-3
dependencies: []
priority: low
ordinal: 240000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Spoken verb `move window to desktop N` — split out of VS-17 by owner ruling 2026-11-26 (desktop SWITCHING is shipped and closed there; the MOVE half carries open decisions, so it lives here as its own story).

Scope: ten exact-phrase map entries `move window to desktop one` .. `ten` (number words, vosk convention) -> new executor action -> focused window moved to desktop N.

Open decisions to settle first:
- Follow behavior: after moving, does the desktop switch to N with the window (follow it), or does the user stay put? Usability ruling needed before mapping.
- Mechanism: kdotool set_desktop_for_window (host-verified binary per VS-3.1; it is deliberately excluded only from the shortcut-firing chain, not window ops) vs KWin scripting over qdbus directly. argv-only builders either way (executors contract).
- Active window id: resolve via Xlib _NET_ACTIVE_WINDOW; the daemon already reads focus live with python-xlib for the paste chord.
- Out-of-range desktop N: fail loud, utterance consumed, no paste fallback (router contract). A get_num_desktops pre-check is optional given that contract.

Close-out duties like any map batch: bless grammar/SHA256SUMS, run bench/check_map_vocab.py (new gate words `move`, `to`; `window`/`desktop` proven), re-run bench/rescue_guard_matrix.py, unit tests in tests/test_executors.py, DESIGN.md v1 verb list gains the move verb.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 Follow-behavior ruling recorded (owner decision, backlog decision or task notes) and the map matches it
- [ ] #2 Map entries blessed; check_map_vocab passes for the new phrases; rescue guard matrix re-run clean
- [ ] #3 Executor moves the focused window via argv-only builder; unit tests pass (tests/test_executors.py)
- [ ] #4 Owner live drill on the host: window moved across 3 desktops as ruled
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
Mechanism facts (VS-31, verified against kdotool v0.3.0 + KWin 6 sources): kdotool window actions match KWin's internalId verbatim (README: 'the window id this program uses is KWin's internal window id … not an X11 window id') — any foreign id (e.g. an X11 hex id from _NET_ACTIVE_WINDOW) is a SILENT no-op, so the id must come from 'kdotool getactivewindow' itself; the executor does exactly that through the runner seam (no X connection, no new dependency; run() gains a focus= injection seam). No 0-based shift: kdotool set_desktop_for_window looks up KWin's x11DesktopNumber, which KWin assigns position + 1 (src/virtualdesktops.cpp createDesktop), so the spoken 1..10 is the correct argv value — unlike xdotool's documented 0-based desktop numbers. MOVE ONLY shipped: the view stays put (Meta+Shift+Num muscle memory); a follow-to-desktop switch is one extra argv through the same runner tail (executors.py comment block), pending the owner's stay-put/follow ruling.
<!-- SECTION:NOTES:END -->

## Comments

<!-- COMMENTS:BEGIN -->
created: 2026-11-28T00:20:00Z

---

Implemented (this commit): executors.py move_window + active_window_id via kdotool getactivewindow runner seam; grammar 10 entries blessed (sha 4a4443ba, 66 phrases); t_move_window (argv shape, live-resolver order, 11/0/banana fail loud zero execs, no-window RuntimeError, prechecks); DESIGN verb list + changelog. Gates: 23/23 suites green, check_map_vocab 66/66, rescue matrix noisy 14/14 quiet 10/10 guards 0/2. AC #1 (follow ruling) and AC #4 (host drill across 3 desktops) remain open for the owner.

---

created: 2026-11-28T01:41:00Z

---

AC #1 CLOSED by owner ruling 2026-11-28: stay-put is CORRECT (move only, no follow) — shipped behavior stands. AC #4 CLOSED: owner live drill passed, 'tested the desktop moving feature and it works' (2026-11-28).

---
<!-- COMMENTS:END -->
