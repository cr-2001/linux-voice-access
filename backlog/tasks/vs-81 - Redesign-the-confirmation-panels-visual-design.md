---
id: VS-81
title: Redesign the confirmation panel's visual design
status: To Do
assignee: []
created_date: '2026-12-12T03:08:00Z'
labels: []
milestone: m-2
dependencies: []
priority: medium
type: task
ordinal: 305000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the voice user, I want the confirmation panel to look like a considered
part of the desktop, so that a security-relevant prompt reads as one and I
can trust what it shows at a glance.

The VS-68 panel is functionally complete and both-stack proven (headline,
action, target, gestures, countdown bar) but visually plain — owner
verdict 2026-12-12: "works, but it's ugly". Redesign the QML presentation
only: ConfirmPanel.qml + the overlay surface that hosts it, no semantics
change (counts-only privacy, shown-phrase text, timeout bar behavior stay
pinned by today's units). Deliver mockups to the owner BEFORE implementing.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 A visual design proposal (rendered mockup screenshots of the panel, armed state, at least one danger-tier variant) is shown to and approved by the owner BEFORE implementation starts.
- [ ] #2 Implemented panel renders identically composed on kwin_wayland and kwin_x11 (screenshot evidence in the scenario artifacts).
- [ ] #3 All existing lane semantics unchanged: b15/b16/b17/b18 PASS unmodified except screenshot-band assertions, units pin the same fields, counts-only privacy intact.
- [ ] #4 Suite green; DESIGN.md visual spec section updated.
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
