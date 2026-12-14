---
id: VS-49
title: >-
  Capture the bus app inventory when a name matches nothing
  (indistinguishable-failure class, owner ruling 2026-11-28)
status: Done
assignee: []
created_date: '2026-11-27T22:30:00Z'
updated_date: '2026-11-27T23:21:00Z'
labels:
  - bug
milestone: m-5
dependencies: []
priority: high
ordinal: 259000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
## Owner ruling
'If you can't diagnose it just from those logs, you have another logging gap.' Correct: in the Dolphin/Transmission regression the sidecar showed candidates:[] - but 'app absent from the bus' and 'our matcher rejects a present app' look IDENTICAL. bench/GATE-REGRESSION-1.md settled it manually this time (probe --list-apps); never again.

## Fix bundle (same family: bus-state observability, all small)
1. Empty candidates -> trace 'bus_apps': [{name, children}] capped ~40 (+ '...N more'), trace-only; sidecar header carries it (daemon whitelist). Test: unmatched apps listed; match -> key absent.
2. Startup: hub/helper logs the RESOLVED a11y bus address (one line) - when apps sit on a dead generation, the log says which bus we read.
3. executors.py:308 error text: after 'nothing clickable for <app>' add ' - if it was running before the accessibility bus restarted, relaunch it' (the actual 2026-11-28 remedy: apps orphaned by a launcher generation change never re-register).
4. docs/README atspi section: one sentence - after an at-spi2-core upgrade or launcher restart, running Qt/GTK apps are orphaned; relaunch or re-login fixes it.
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

Implemented (this commit): trace bus_apps inventory on empty candidates (cap 40 + bus_apps_total, ghosts included); sidecar header carries both conditionally; startup logs 'accessibility bus address (org.a11y.Bus): <addr>' (busctl GetAddress, same seam as the IsEnabled write); nothing-clickable error adds the relaunch hint; README documents orphaning. Suites green. Owner to verify against the OLD orphaned Dolphin window: capture must show candidates:[] + bus_apps WITHOUT dolphin.

---

created: 2026-11-27T23:21:00Z

---

HOST-VERIFIED 2026-11-28 (owner session-20261127T231850): old-Dolphin and old-Konsole 'what can I click' -> verdict NONE, relaunch hint spoken, and the sidecars settle it outright: candidates:[] + bus_apps = [xdg-desktop-portal-gtk(0), seapplet(0), Firefox(2), Chromium(3), kate(1), kate(0), daemon.py(0)] — neither app on the bus, no manual probe needed. Fresh-Dolphin walk header: candidates matched (dolphin, active/showing/visible, reason 'only', frame title 'matched' via active-state), 314 clickables, NO bus_apps key as specced. Overview + transcription healthy in the same session.

---
<!-- COMMENTS:END -->
