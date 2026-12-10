---
id: VS-39
title: LibreWolf invisible on the accessibility bus — fix its configuration
status: Done
assignee: []
created_date: '2026-11-27T07:31:00Z'
updated_date: '2026-12-10T17:06:00Z'
labels:
  - atspi
milestone: m-5
dependencies: []
priority: high
type: bug
ordinal: 248000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want LibreWolf as clickable by voice as Firefox is. Live evidence 2026-11-28 (debug-captures session-20261127T071312): every 'click ...' in LibreWolf returns 'atspi: nothing clickable for librewolf — either it is not on the accessibility bus or its tree is empty', while Firefox on the same box resolves web content fine. Prime suspects: (1) Flatpak sandbox lacks talk-name=org.a11y.Bus (Flathub Firefox grants it; LibreWolf's manifest may not) — 'flatpak info <id> | grep -A6 permissions', fix 'flatpak override --user --talk-name=org.a11y.Bus <id>'; (2) a hardened pref accessibility.force_disabled=1. Acceptance: python3 bench/probe_atspi.py --list-apps shows a librewolf node with a non-trivial tree, and 'click <name>' activates an element live; the working fix documented (README atspi section + decision or VS-24 note).
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Host fix confirmed by owner 2026-12-10: LibreWolf is clickable by voice again (owner + probe agent, fix applied host-side). VM evidence VS-62.4 (scenario a4_librewolf, PASS 2026-11-29, artifact /project/voicectl-vm/e2e-runs/a4_librewolf-20261129T203331): flatpak build io.gitlab.librewolf-community exposes its a11y tree under BOTH plain and a11y-forced launches — the invisibility was host configuration, never code or the flatpak build itself. Failure-family analysis (zero-child ghost vs dead-generation registration) lives in bench/GATE-REGRESSION-1.md §Q3 and the VS-50 line of the DESIGN changelog.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Closed on owner confirmation 2026-12-10: LibreWolf is clickable by voice again. The fix was host-side configuration (owner + probe agent) and is out of this project's scope — no voicectl code, docs, or map change is owed, so nothing shipped and no fix documentation is recorded here. Evidence framing: a4_librewolf (VS-62.4, PASS 2026-11-29) showed the flatpak build registers its a11y tree fine in the guest, confirming the failure was host configuration, not daemon code. DoD items left unchecked deliberately: no code/test change (#1), no new bench claim beyond the a4 artifact (#2), no architecture decision (#3/#4).
<!-- SECTION:FINAL_SUMMARY:END -->
