---
id: VS-7
title: 'Paste gate: only paste when a focused editable text field exists'
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-12-08T00:51:00Z'
labels:
  - stt
  - from-HS-153
milestone: m-0
dependencies:
  - VS-6
references:
  - decision-18
priority: medium
ordinal: 196000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want dictation misses to never paste into an app that cannot receive text, so stray 'down' pastes cannot happen while browsing - owner clarification 2026-11-23: the condition is a CARET in a focused text field (not mouse position). Mechanism per decision-18 (owner rulings 2026-12-08): a raw AT-SPI D-Bus focus listener in the daemon's existing dbus-fast bus block (the one serving org.voicectl.Identity / org.voicectl.Activation - no new DBus client, no libatspi event lane: pyatspi events ARE libatspi event dispatch, GLib-main-loop bound, and atspi_host answers one request at a time, so a gate read there would queue behind tree walks). The listener registers RegisterEvent('object:state-changed:focused') on org.a11y.atspi.Registry, keeps a keep-last (bus, path) focus cache, and answers the editable verdict from three single-property reads of the event's source object: GetRoleName, GetState (EDITABLE/FOCUSED/READ_ONLY/DEFUNCT/STALE), GetInterfaces (org.a11y.atspi.EditableText presence). Config [exec] paste_gate = off|block: while on, paste is allowed ONLY on a positive editable verdict - UNKNOWN (no focus event, cache older than the last activation push, app absent from the a11y bus, query raise/timeout) refuses with a visible reason. Owner ruling: this is a security feature (no caret, no paste: background conversations and misheard commands drop instead of landing where unaimed), so the strict side wins; turning the flag off is the escape hatch. Role 'password text' refuses before the editable check (no credential entry via voice). The ask tier splits out of this card and merges into VS-68 (its confirmation popup is that surface). Facts the probe (AC #1) measures, never assumes: per-toolkit emission of focused events when only voicectl registers; Konsole 'terminal' role editable truth (dictation into the shell must not die at the gate); single-object query latency. X11 alone cannot answer (no widget-level focus query); the a11y bus is display-server-orthogonal, same mechanism both stacks.

---
Migrated from probe HS-153 2026-11-25 (plan HS-176). Original created 2026-11-23T22:15:00Z, last updated None.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 HS-79 probe extended: focused-editable detection verified in Kate, Konsole, Firefox, one Electron app; per-app results recorded; additionally measures per toolkit whether object:state-changed:focused events are emitted when only voicectl registers (Registry RegisterEvent), whether Konsole's 'terminal' role reports editable, and the single-object query latency (GetRoleName/GetState/GetInterfaces)
- [ ] #2 Gate implemented in the daemon's existing dbus-fast bus block: RegisterEvent focus listener + keep-last focus cache (atspi_host unchanged); [exec] paste_gate = off|block (default off; ask tier moved to VS-68); paste allowed only on a positive editable verdict, unknown and non-editable refuse with a visible reason; role 'password text' always refuses; tests with an injected fake focus cache
- [ ] #3 Owner host test: browsing, a miss does not paste; caret in Kate, dictation pastes
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
