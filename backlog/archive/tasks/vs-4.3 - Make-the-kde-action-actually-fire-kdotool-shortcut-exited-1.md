---
id: VS-4.3
title: Make the kde action actually fire (kdotool shortcut exited 1)
status: Done
assignee:
  - '@agent'
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-26T16:25:00Z'
labels:
  - stt
  - from-HS-77.3
milestone: m-2
dependencies: []
parent_task_id: VS-4
priority: medium
ordinal: 195000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want 'show overview' to open the Plasma overview, so the kde executor is real rather than honest-failing. Evidence 2026-11-23: after the owner installed kdotool, the daemon logged: command 'show overview' -> kde FAILED: RuntimeError: kdotool 'overview' exited 1. Likely the argv shape: Plasma shortcuts are addressed by component + shortcut name (kdotool shortcut <component> <name>), not a bare name, and 'overview' may not be the right shortcut id. Needs a host kdotool --help + real shortcut id probe (kreadconfig or the shortcut itself in systemsettings), then fix executors.py argv, the sample map target, and tests/test_executors.py expectations.

---
Migrated from probe HS-77.3 2026-11-25 (plan HS-176). Original created 2026-11-23T22:15:00Z, last updated 2026-11-25T03:41:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 Host probe recorded (owner one-liner or agent-guided) names the exact kdotool argv that opens the overview
- [ ] #2 executors.py + sample map fixed to that argv; test_executors.py green
- [ ] #3 Owner host test: 'show overview' opens the overview
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
FIXED 2026-11-25 (voicectl, commit pending): root cause was double - kdotool has NO 'shortcut' command at all (its --shortcut option REGISTERS new shortcuts; 'kdotool shortcut overview' was unparseable -> exit 1 always). Replacement: KGlobalAccel DBus API directly - qdbus-qt6 org.kde.kglobalaccel /component/kwin org.kde.kglobalaccel.Component.invokeShortcut Overview; internal name 'Overview' verified from kwin overvieweffect.cpp setObjectName; target contract '<component>/<name>' in map. Follow-up field bug found in owner test: Fedora's binary is qdbus-qt6, not the coded qdbus6 (Arch name) - candidate chain qdbus-qt6/qdbus6/qdbus now covers Fedora/Arch/Qt5, chain + argv unit-tested. Works under Wayland (DBus, no X). Owner live acceptance: 'Overview works' 2026-11-25. Bonus per research: kdotool remains valid for window ops (HS-163 path).
<!-- SECTION:FINAL_SUMMARY:END -->
