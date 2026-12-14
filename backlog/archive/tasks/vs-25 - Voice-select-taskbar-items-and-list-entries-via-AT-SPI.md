---
id: VS-25
title: Voice-select taskbar items and list entries via AT-SPI
status: Done
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-30T22:11:00Z'
labels:
  - from-HS-173
milestone: m-5
dependencies: []
priority: medium
ordinal: 233000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want taskbar/panel entries always reachable by voice and 'click item 3' in real lists/comboboxes. DESIGN AS RULED 2026-11-28 (owner): every click resolution runs against the focused app PLUS the plasmashell app node — no 'show taskbar' ceremony; a candidate's breadcrumb shows 'panel:' for taskbar/desktop entries so ambiguity listings say which is which; panel entries never outrank focused-app content on a tie. Taskbar entries fire their exposed Press action (probe: Press x68, 80% named). Lists/comboboxes: 'click item N' via the Selection interface (file-view rows are named-but-Actionless — decision-10 evidence). Non-goals: system tray icons (security-sensitive, own ruling), grid coordinate fallback, panel applets (58% rect — keystroke-bound). Acceptance: 'click <app>' raises a window from inside another app; panel-vs-app tie lists both with breadcrumbs; live pick from a combobox and a listbox in two toolkits; suite green; bench artifact.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [x] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [x] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [x] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
macOS research scope correction: menu/list numbering is the SAME overlay walk as element numbering on macOS (menus always numbered) - fold list/menu numbering into HS-154.2/HS-172; this card keeps ONLY Plasma panel/tray enumeration.

decision-10 evidence: plasmashell exposes task entries (Press x68, 80% named, 10 windows); file-view rows named-but-actionless -> click item N via Selection interface; panel applets thin (58% rect) - applets stay keystroke-bound.

Owner ruling 2026-11-28: plasmashell-always-in-scope design approved; this card carries it (was: 'show taskbar' + numbers). Complements the VS-24 exclusivity work (background windows never clickable; active window = focused app only).

Increment 1 scoped in by owner 2026-11-30: make 'click <file>' work in list views (Selection-interface selectChild on named-but-Actionless rows) — shipped together with the VS-67 tab gate (owner: 'no point fixing the tab bug if I still cannot click files'). VM-proven prerequisites (live probe 2026-11-30, wayland guest, Dolphin): list.querySelection().selectChild(INDEX) works on the 500-row file list (nSelectedChildren 0->1); tab-strip page tab list exposes Selection getSelectedChild(0) = the active tab; hidden-tab lists lie (active,showing,visible) so the VS-67 gate must run BEFORE selection can be trusted. Remaining VS-25 scope after increment 1: plasmashell always-resolved taskbar entries, 'click item N' ordinal lane, breadcrumb 'panel:' disambiguation.

Increment 1 SHIPPED 2026-11-30 (decision-17): actionless named rows in roles list item/table cell/page tab activate via the parent list's Selection interface (selectChild at the row's own index; identity then role+name match); fired lane reported as pseudo-action 'Selection' (trace action_index null); Press beats Selection; blocklist refuses BEFORE any selection attempt; failed selection raises loudly (message + 'cannot be selected via its list'); wire: {"ok":true,"action":"Selection","index":N}. Live proof a8 both stacks: click file-b-001 FIRED + selected.png shows the row selected; click <tab dir> SWITCHES the tab (page tab lane), then the formerly-hidden file FIRES there (switched.png); Vision-reviewed. Doctrine note: selectChild SUCCEEDS on a hidden tab's list — off-tab refusal comes from the decision-16 pool gate, not the toolkit. Unit: t_selection_click, t_selection_over_the_wire, fakepkg _Selection real members. Remaining scope unchanged (taskbar lane, item-N ordinals, breadcrumb disambiguation).
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Increments shipped: Selection-lane activation of named-but-actionless rows (decision-17, pseudo-action Selection), page-tab switching, and VS-25.1 clear-then-select + Return gated on verified single selection. VM-proven both stacks, a8 43/43, Vision-reviewed. Remaining scope (always-resolved plasmashell taskbar entries, click item N ordinals, panel: breadcrumb disambiguation) split out to VS-25.2 by owner ruling 2026-11-30; card closed same day.
<!-- SECTION:FINAL_SUMMARY:END -->
