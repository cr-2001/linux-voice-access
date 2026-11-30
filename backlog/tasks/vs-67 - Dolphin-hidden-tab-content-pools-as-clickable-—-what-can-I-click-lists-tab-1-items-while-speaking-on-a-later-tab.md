---
id: VS-67
title: >-
  Dolphin: hidden-tab content pools as clickable — 'what can I click' lists
  tab-1 items while speaking on a later tab
status: Done
assignee: []
created_date: '2026-11-30T16:30:00Z'
updated_date: '2026-11-30T22:11:00Z'
labels:
  - atspi
milestone: m-5
dependencies: []
priority: high
type: bug
ordinal: 289000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Owner report 2026-11-30: with multiple Dolphin tabs and the LAST tab focused, 'what can I click' starts listing items from the first tab, the offered list looks over-culled for the current tab, and clicks named on current-tab content land wrong or not at all.

Same disease as VS-44 (closed for the Gecko background-tab case), Qt flavor: Qt tab pages are plain containers, so the VS-47 subtree gate (document*/menu roles only) never prunes them; QStackedLayout keeps hidden pages laid out, so VS-66's box gate (window-box geometry) passes their items too. The walk visits children in index order, so the first tab's content enters the pool first, and describe() (cap 15, name+role dedup, first path kept) fills the list with hidden-tab rows.

Hypothesis to MEASURE FIRST (VS-66 doctrine — measure before gating): what do hidden Qt tab-page widgets report for states, and what rect do they answer? The fix shape (extend _on_screen to plain clickables vs a hidden-container subtree gate vs per-tab structure) depends on the answer.

Owner note on scale: real tabs hold hundreds to thousands of files. The repro corpus must match that scale; the interaction with pool truncation (WALK_CAP 1500 / document allowance not present in Qt) is part of what gets measured.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 A VM repro scenario (multi-tab Dolphin, hundreds of files per tab) shows the pool / 'what can I click' list containing hidden-tab items while a later tab is active; the node dump + gate counters are attached to this card
- [x] #2 For hidden-tab elements the states + rect reads are recorded, and the gate fix is chosen from that measurement (recorded on the card)
- [x] #3 After the fix: pool and list contain only the active tab's elements; a name present in two tabs is never fired in a hidden tab (ambiguity or active-tab resolution, per the recorded ruling)
- [x] #4 The repro scenario flipped to regression legs passes, and the existing a-suite floors do not move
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
VM REPRO CONFIRMED 2026-11-30 (new scenario tests/e2e/scenarios/a8_dolphin_tabs.py, wayland guest, 2 tabs x 500 files, active tab = tabB). Artifact /project/voicectl-vm/e2e-runs/a8_dolphin_tabs-20261130T170201 (sidecar atspi-s1-i1.jsonl: pool 162 rows = 11 file-a-* + 39 file-b-*; events: list walk nodes=62 walked=1103 truncated=true 'listed 15 of 42').

AC#2 MEASURED — Qt lies on BOTH axes for hidden-tab cells: file-a-001.txt states=['active','focused','showing','visible'] and rect [150,91,106,87] INSIDE the window box [0,0,760,533]. No state/rect signal separates a hidden-tab cell from an on-screen one, so 'extend _on_screen to clickables' is DEAD like VS-66's box axis. Remaining truth sources: the tab strip (page tab nodes ARE in the tree — 2 rows; selected-state/switch action) and container-vs-active-tab identity. The fix must key on tab structure, not cell metadata.

SECOND finding from the same corpus: EVERY file cell in BOTH tabs exposes actions:[] — 'click file-a-001.txt' and 'click file-b-001.txt' both verdict ERROR ('exposes no action to fire'). File clicks in Qt views are unreachable by doAction entirely; activation needs the Selection interface = VS-25's lane. VS-67's fix therefore restores HONEST refusals (hidden-tab names must vanish from the pool so the refusal is truthful) while actual file-row clicking stays gated on VS-25.

THIRD finding (the owner's 'culled too much'): at 500+500 the walk truncates (1.5s budget) with tab A's realized cells visited FIRST (child index order), starving the active tab; box gate additionally culls 951 off-fold cells (by design, decision-15). Walk order/cap interaction at Qt-realized-list scale is part of this card's problem.

Repro scenario landed GREEN as the repro leg: tests/e2e/scenarios/a8_dolphin_tabs.py PASS on the wayland guest (run /project/voicectl-vm/e2e-runs/a8_dolphin_tabs-20261130T173100). AC#2 tally from result.json metrics.ac2_hidden_cells_lie: file_a_hidden_tab rows=9, states_superset{showing,visible}=9, rect_in_window_box=9 — EVERY hidden-tab cell reads on-screen on both axes; file_b_active_tab 35/35/35. click file-a-001.txt / click file-b-001.txt both verdict ERROR 'exposes no action to fire' (actions:[] lane, VS-25). NEW finding — run-to-run instability at this corpus scale: run 1 walk answered nodes=62 'listed 15 of 42'; run 2 pool=233 'listed 15 of 156'. The 1.5 s walk budget cuts 1000 realized Qt cells at different depths each utterance, so the offered list is nondeterministic; walk-order starvation of the active tab (tab A visited first) compounds it. Scenario FIX-FLIPS block defines the post-fix green state: file-a pool rows=0, click-a clean NONE, click-b ERROR until VS-25 (never gated on FIRED).

REPRO CONFIRMED (a8, 2026-11-30, wayland): hidden-tab file cells report states (active,focused,showing,visible) AND an in-window rect — both VS-47 (states) and VS-66 (box) axes are structurally blind to Qt tab pages; 500-row hidden list entered the walk (out_of_view 1002, file-a rows pooled with tabB active). Fix chosen by measurement (AC#2): structure gate — page tab list Selection (nSelectedChildren==1; no selected state anywhere on Qt tabs) + positional page<->tab pairing on the strip-parent child whose child_count==tab count; skip applied at the container's own pop (order-blind: Qt orders [container, strip], Gecko [strip, container] — a strip-pop trigger registered too late, caught by the pool assertion at 19:00). Axis-off (no interface / 0-or-2 selected / no count-matching child) counts tabs_unjudged and walks unchanged. AC#3: pool+list carry only the active tab (a8: 0 file-a rows); hidden names refuse (AMBIG via rung-5 fuzzy, never fire); tab switch by name then click lands (FIRED). AC#4: a8 regression legs PASS both stacks (wayland 19:26, x11 19:28, Vision screenshots in artifacts); a2/a6/a7 floors unchanged post-fix. Counters: prune.off_tabs/tabs_unjudged; trace pages rows named by tab i. Walk cheaper: Dolphin out_of_view 1002->536.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Measurement first: hidden-tab Qt cells lie on BOTH gate axes (states showing/visible + in-window rect), so the fix keys on tab STRUCTURE (page-tab Selection + positional page-strip pairing), skipping hidden tab containers at the pool pop. Repro + evidence artifacts recorded on card (a8 2 tabs x 500 files). After fix: pool active-tab only; formerly-hidden names fire after switching tabs. Regression: a-suite a1-a3,a5-a8 PASS on final code (runs 2026-11-30T22:05-22:08, wayland). decision-16; commits 11921a4 + d96910948d. Owner accepted 2026-11-30.
<!-- SECTION:FINAL_SUMMARY:END -->
