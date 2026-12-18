---
id: VS-43
title: >-
  Walk only the ACTIVE window: KWin title wire as Gecko exclusivity (owner
  ruling 2026-11-28)
status: Done
assignee: []
created_date: '2026-11-27T18:40:00Z'
updated_date: '2026-11-27T23:07:00Z'
labels:
  - needs-host
milestone: m-5
dependencies: []
priority: high
ordinal: 253000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
## Owner ruling (2026-11-28)
Things the user cannot see must never be interactable by voice. Today a click could fire in a DIFFERENT Firefox WINDOW: the pool merged the active tabs of both open Firefox windows because Gecko frames expose no states and the no-states fallback walks every same-named window.

## Evidence (debug-captures/session-20261127T182722)
g14 frames row: [cpu-load (window A), Probe Item (window B)] both walked:true, states [], reason no-states-fallback; candidates Firefox windows:2. A link fired from window B while the speaker looked at window A.

## Design
identity.py already learns the ACTIVE window title from KWin (windowActivated). Feed the active window title into the hub request; frames matching it (compare normalized, remember frame names truncate at 48 chars, atspi.py:1074) are the ONLY ones walked. No title, or zero matches, or KWin silent: keep today's walk-all fallback + a trace reason (title-fallback) so captures stay honest. windowActivated push lags Gecko title renames - on mismatch re-read once, then fall back. Do NOT fold the title into SetTitle's one-string contract (tests/test_identity.py:165-373 pins it); parallel cache in identity.py, cleared on kwin restart; mirror kwinscript.py:149-180 literals.

## Acceptance
Capture shows exactly one window walked for a two-window Firefox; click cannot fire in the background window; fallback path exercised + traced when KWin info absent.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Comments

<!-- COMMENTS:BEGIN -->
created: 2026-11-27T23:07:00Z

---

Host proof closed by owner ruling 2026-11-28: fresh instances of Dolphin, Konsole and Transmission answer the interface click commands correctly on the desktop. The earlier empty results were VS-50 app orphaning, not this feature. Firefox-side evidence already captured (session-20261127T221004: ladder upgrades to active-state, 11 hidden docs + 36 closed menus pruned, real states).

---
<!-- COMMENTS:END -->
