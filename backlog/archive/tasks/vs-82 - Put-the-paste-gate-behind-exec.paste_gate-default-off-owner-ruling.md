---
id: VS-82
title: Put the paste gate behind [exec].paste_gate, default off (owner ruling)
status: Done
assignee: []
created_date: '2026-12-12T03:08:00Z'
updated_date: '2026-12-12T05:33:00Z'
labels: []
milestone: m-2
dependencies: []
priority: high
type: task
ordinal: 306000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the voice user, I want my dictation to paste without the focus gate
blocking or asking by default, so that the everyday flow is uninterrupted,
with the VS-68 gate behavior available again via a config switch.

Owner ruling 2026-12-12: turn the paste blocking OFF and put it behind a
config flag that is off by default. Semantics: [exec].paste_gate = "off"
(default) skips the focus gate entirely - dictation pastes directly (the
lock-screen guard is a separate, unaffected gate); "on" restores today's
full behavior (definite not-editable/password verdicts refuse loudly, the
UNKNOWN caret verdict arms the confirmation panel, counts only).
Startup self-reports the mode; typo'd values fail the daemon at startup
like [exec].confirm. Recorded risk: with the default off, dictation aimed
at an app that reports an unwritable or unknown focus pastes wherever the
keys land - accepted by the owner knowingly.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 Default config (no key) pastes without any gate interaction: no refusal line, no confirm event; startup logs the paste gate state (off).
- [x] #2 [exec].paste_gate = "on" reproduces today's behavior exactly: definite not-editable/password refusal lines unchanged, UNKNOWN caret arms the confirmation panel (counts only), yes pastes once, no/silence do not.
- [x] #3 A typo'd value fails startup with a clear message, matching the [exec].confirm precedent.
- [x] #4 Units pin both modes at the deliver seam; scenario legs for on-mode stay green (b13-style gate checks update to set the flag); full suite green; example config documents the key and the risk.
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
Implemented 2026-12-12: paste_gate parses on/off like confirm (block retired, raises like a typo). Off (default): daemon builds no FocusGate, deliver route never calls check, dictation pastes directly; lock-screen guard untouched. On: VS-7 lane byte-identical (refusal lines + arm_paste on UNKNOWN). Startup self-report line in both modes next to the confirm line. Units: t_deliver_default_off_pastes_without_the_gate (test_focusgate), t_paste_gate_off_skips_the_lane (test_confirm), config unit migrated on/ON + block-refused; on-mode units unchanged. b13 guest config + wiring-proof grep -> paste_gate=on; inject_main gate condition -> on. Example toml documents key, default, owner-accepted risk. Full unit loop 29/29 green. NOT verified on guest: b13 re-run owed by main session (guests reserved).

Main-session review addendum: the first draft hard-rejected the pre-rename value word 'block', which would have bricked startup for any installed host config that opted in (main ships off|block since VS-7/decision-18). Accepted 'block' as a documented synonym of 'on' (parser normalizes before validation; test pins acceptance; example documents the synonym).
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
[exec].paste_gate off|on, default off: off skips the focus gate entirely (dictation pastes directly; lock-screen guard separate and untouched); on restores the VS-7/VS-68 behavior byte-identically (definite refusals, UNKNOWN caret arms the panel, counts only). Main-session review fix: 'block' (the word main ships since VS-7) stays accepted as a synonym of on so an opted-in host config keeps starting - pinned by unit + documented in example. Typo'd values fail startup like [exec].confirm; startup self-reports the mode. Proof: default-off + lane-skip + alias units (test_focusgate/test_confirm at the deliver seam); b13 scenario opts into on and PASSes 11/11 BOTH stacks (e2e-runs/b13_paste_gate-20261212T051901 / -20261212T052349; the one failing leg there is VS-83, orthogonal, now closed); suite 29/29. Landed confirm-lane d2dc068 (+ scenario rework e61181b).
<!-- SECTION:FINAL_SUMMARY:END -->
