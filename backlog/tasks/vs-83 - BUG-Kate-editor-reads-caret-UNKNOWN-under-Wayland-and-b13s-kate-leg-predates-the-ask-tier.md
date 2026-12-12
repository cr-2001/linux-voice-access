---
id: VS-83
title: >-
  BUG: Kate editor reads caret-UNKNOWN under Wayland, and b13's kate leg
  predates the ask tier
status: To Do
assignee: []
created_date: '2026-12-12T04:20:00Z'
labels: []
milestone: m-2
dependencies: []
priority: high
type: bug
ordinal: 307000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Reproduce (VM guest :2202 kwin_wayland, 2026-12-12, artifacts
/project/voicectl-vm/e2e-runs/b13_paste_gate-20261212T041513):
1. Boot guest, run `python tests/e2e/run_scenario.py --scenario
   b13_paste_gate --stack wayland`.
2. kate leg (inject-6): dictation phrase delivered with Kate's editor
   focused (daemon saw the focus event: role 'text').
3. Daemon logs: `ARMED paste 24 chars into org.kde.kate (caret unknown)`
   - the focus gate's caret evidence read returns UNKNOWN for a real text
   editor, so the VS-68 ask tier arms instead of pasting. The scenario
   then says nothing and the arm CANCELs; the step expects route=paste.

Two questions, both to be MEASURED, not assumed:
A. Should Kate answer the caret/editable evidence on kwin_wayland (decision-18
   rule, VS-7 era)? Compare Kate's Text/caret AT-SPI interface against the
   Firefox urlbar (which passes on the same guest run: same gate, route=paste)
   and the x11 stack. If Kate must answer editable, find why the read fails
   and fix it (repro-first). If UNKNOWN is genuinely correct (caret unreadable
   until first input, D-Bus timeout, or Kate-specific gap), record the reason.
B. Either way the scenario leg is stale: since decision-23 the correct
   behavior for UNKNOWN is arm -> yes -> paste once. Update the kate leg to
   the world that exists after A (arm+yes+paste, or direct paste), asserting
   the text visibly lands in the editor.

Environment: golden guest vs77-off, Firefox/kate from Fedora 44 repos, gate on
with paste_gate_allow = [] for this leg. x11 stack leg not yet re-run — the
agent must run b13 on BOTH stacks green as acceptance.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 Answer to question A is recorded as a measurement: Kate caret-interface evidence on kwin_wayland (raw read attempts + outcomes) versus a passing editable target in the same run, and the same on kwin_x11; a one-line conclusion (regression vs correct-UNKNOWN) names the evidence.
- [ ] #2 If a fix was needed, a red-first check pins it; if UNKNOWN is correct, the card records why in decision-18 terms.
- [ ] #3 b13 kate leg asserts the correct post-decision-23 flow (arm -> yes -> paste visible in the editor, or direct paste) and b13 passes on BOTH stacks with fresh artifacts.
- [ ] #4 Full unit suite green; no gate semantics changed outside the measured defect.
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
