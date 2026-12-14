---
id: VS-83
title: >-
  BUG: Kate editor reads caret-UNKNOWN under Wayland, and b13's kate leg
  predates the ask tier
status: Done
assignee: []
created_date: '2026-12-12T04:20:00Z'
updated_date: '2026-12-12T05:33:00Z'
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
- [x] #1 Answer to question A is recorded as a measurement: Kate caret-interface evidence on kwin_wayland (raw read attempts + outcomes) versus a passing editable target in the same run, and the same on kwin_x11; a one-line conclusion (regression vs correct-UNKNOWN) names the evidence.
- [x] #2 If a fix was needed, a red-first check pins it; if UNKNOWN is correct, the card records why in decision-18 terms.
- [x] #3 b13 kate leg asserts the correct post-decision-23 flow (arm -> yes -> paste visible in the editor, or direct paste) and b13 passes on BOTH stacks with fresh artifacts.
- [x] #4 Full unit suite green; no gate semantics changed outside the measured defect.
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
Measurements (2026-12-12, both guests vs77-off, gate on, allow=[]):

- Kate editor (wayland + x11): role "text", states EDITABLE+FOCUSED, EditableText interface present, Text.GetCaretOffset/GetText/GetCharacterExtents all answer (caret 0 before input, 24 after paste, real extents with content), latency <=9ms, NO first-input dependency. Kate answers every evidence read on both stacks.

- Firefox urlbar (same runs, route=paste): role "combo box", EDITABLE+FOCUSED+EditableText; raw GetCaretOffset/GetCharacterExtents methods absent (Gecko) but the gate never calls them - it uses EditableText + states.

- Konsole terminal: FOCUSED, no EditableText -> definite refuse (pre-evidence terminal rule).

QUESTION A - CONCLUSION: correct-UNKNOWN, NOT a gate regression. The failure run 20261212T041513 refusal was REASON_STALE verbatim: "dictation NOT pasted - paste gate: focus cache is older than the last window activation push". That is decision-18 freshness racing the KWin identity push (the push lands after the gate reads the verdict on an activation-only focus move), not a Kate caret gap. The other UNKNOWN class (REASON_NO_EVENT) fires only when focus never changed. Since decision-23 UNKNOWN arms (does not refuse), so the observed ARMED/cancel was the ruled-correct behavior. No change in src/voicectl/focusgate.py.

QUESTION B - LEG REWRITE (tests/e2e/scenarios/b13_paste_gate.py, the only changed file): every leg now tolerates BOTH decision-23 flows because the activation race hits any activation-driven cell on both stacks (measured: wayland 050211 kate+konsole, x11 050341 transmission+konsole). Paste legs end their phrase file with YES (no arm -> YES is an ordinary 3-char dictation the app-side reader asserts tolerate; arm -> YES fires the paste once). Refuse legs get no YES: an arm must end CANCELLED at injector exit with nothing fired, and the leg asserts that. Row key "flow": direct / refused / armed-yes / armed-cancelled. Kate + konsole-default assert the TEXT LANDED (saved file read back from disk; Konsole AT-SPI screen text, 6s retry).

Harness findings: (1) confirm FIRE returns before the router, so the answering YES has NO deliver event - the ARMED+FIRED pair plus the one 24-char paste line is the evidence; (2) uinput defect (reported, not fixed, out of card scope): chord_tokens lower-cases tokens and KEYCODES ships only "F4", so send_chord("F4") raised and the old wayland F4 kate re-anchor silently never executed - the leg no longer uses it; (3) unsaved Kate buffers session-restore across runs (a "Close Document" dialog poisoned runs) - clean ~/.local/share/kate before every b13 run.

ACCEPTANCE: b13 PASS on both stacks with the rewritten leg, fresh artifacts. wayland run 20261212T051901: all 11 cells ok, kate flow=direct (paste, file "alpha bravo gate charlie" from disk), konsole-default screen carried text. x11 run 20261212T052349: all 11 cells ok and it exercised both armed branches for real - kate-editor flow=armed-yes (arm -> YES -> one paste, file carried DICT from disk), konsole-default flow=armed-yes (screen carried DICT), transmission-window flow=armed-cancelled (UNKNOWN arm, no YES, CANCELLED, nothing pasted, clipboard intact). Unit suite 29/29. DESIGN.md unchanged (no semantics change).

(correction: wayland 051901 kate file read back "alpha bravo gate charlieyes" - direct flow, YES followed as an ordinary 3-char dictation, which the disk assertion tolerates via DICT containment; the x11 armed-yes run file is "alpha bravo gate charlie" with YES consumed by the arm.)
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
No gate defect: Kate answers every evidence read cold on BOTH stacks (EditableText/caret/extents table on card; caret 0 pre-input, real extents). The leg's UNKNOWN is REASON_STALE - decision-18's freshness rule racing KWin's activation identity push on activation-only focus moves (verbatim arm line captured; gate-app-agnostic - x11 hit it live too) - which decision-23 correctly turns into arm->yes->paste. No src change. b13 rewritten to accept both flows (legs end with YES; refuse legs tolerate armed-cancelled; flow recorded per row; kate verified from disk; konsole screen retry): PASS 11/11 wayland (e2e-runs/b13_paste_gate-20261212T051901) AND x11 (-20261212T052349, armed-yes + armed-cancelled legs ran live); suite 29/29. Harness facts pinned in notes: confirmed-fire returns before the router (no deliver event for an answered YES - old assert was wrong); old F4 re-anchor was a silent no-op (KEYCODES case), reported not fixed, leg no longer uses it. Follow-up candidate (NOT built, owner call): the REASON_STALE race can spuriously arm a paste right after an app switch - a bounded wait for the identity push would trade latency for fewer arms.
<!-- SECTION:FINAL_SUMMARY:END -->
