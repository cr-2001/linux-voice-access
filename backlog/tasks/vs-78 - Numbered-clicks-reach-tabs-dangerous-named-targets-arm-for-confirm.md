---
id: VS-78
title: Numbered clicks reach tabs; dangerous-named targets arm for confirm
status: Done
assignee: []
created_date: '2026-12-11T17:54:00Z'
updated_date: '2026-12-11T21:54:00Z'
labels: []
milestone: NORMAL-m2
dependencies: []
priority: high
type: task
ordinal: 302000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the voice user, I want the "show numbers" chips to number browser and
Konsole tabs too, and any numbered target whose name looks dangerous — a tab,
a link, or a button — to arm the confirmation panel instead of firing blind,
so that I can reach tabs with "click seven" and confirm the false positives of
the dangerous-name check from what the panel actually shows me.

Today "click <number>" hits the enumerated chip targets, tabs are clickable by
name ("click tab three") but not reliably numbered with the chips, and the
dangerous-name arm path covers named clicks; whether the numbered path arms
for a dangerous-named target must be pinned per element class (tab/link/button)
by the implementer, not assumed.

Plan:
- Measure the chip enumeration set (scripts/overlay_qt.py + atspi target
  enumeration) on Konsole and Firefox both stacks: which roles get chips
  today, whether page tabs are in it, what "click N" resolves to.
- Include page tabs in the numbered set (and keep names/aliases working).
- Route every click path (named AND numbered) that resolves to a
  dangerous-named element through the VS-68 lane: panel names the real target,
  yes / shown phrase fires once, no cancels, timeout expires. The panel showing
  the true target is the false-positive escape the owner asked for.
- Never-permit catalog stays refused on every path, numbered included.
- Pins: unit matrix (role x path x tier), both-stack VM legs on real Firefox +
  Konsole windows (active-tab check as the oracle, screenshot pair for the
  armed panel), suite + bench green.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 show numbers puts numbered chips on Konsole AND Firefox tabs on kwin_wayland (numbered chips are wayland-only per decision-21; the X11 refusal path stays exactly as shipped): unit pins the enumeration includes the page-tab role; VM scenario shows the chip overlay desktop shot and fires "click seven" (or the fixture tab count) selecting that tab — the active tab is the oracle, checked by AT-SPI structure, before and after.
- [x] #2 A numbered click resolving to a dangerous-NAMED element (a tab, a link, or a button whose name matches the dangerous set) does not fire: the confirmation panel appears naming the real target (screenshot pair baseline-vs-armed); yes fires it once; no cancels; silence expires it — driven on the wayland chip surface, with the tier decision itself pinned stack-agnostic by units.
- [x] #3 The same dangerous target named directly (click close) and by number arms identically — no click path bypasses the lane (unit matrix: element role x click path x tier); map confirm = true rows and safe targets are unaffected by the change.
- [x] #4 A never-permit catalog name stays REFUSED on the numbered path too — no arm, no fire, counts-only log line.
- [x] #5 Full unit suite green; bench pair green; the new VM scenario PASSes the wayland stack (and x11 legs where the numbered path exists) with artifacts; no new privileges; map re-blessed via SHA256SUMS if it changes.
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
Owner ruling 2026-12-11: numbered clicks keep the element's own click action (tab = select). Do NOT add close semantics to numbered clicks unless the chip actually sits on a close button element. The 'close tab seven' phrase is NOT in scope. Deferred later candidate the owner called possibly good: enumerate each tab's own close (x) button so a numbered chip lands on top of it, making 'click N' close that tab through the confirmation lane naturally.

Implementation notes (2026-12-11):
- Tier decision shared: executors._activate_hint now runs the hub.name_tier decision for the numbered path, so named and numbered clicks arm / refuse identically. NEVER tier: DestructiveActionError (never-permit), session stays up, chip not consumed. ARM + confirm=on: the chip session is dismissed ("armed") and ConfirmRequired raised - the panel replaces the chips, so fired-once is structural. ARM + confirm=off: direct activate (bypass_name_guard). SAFE: unchanged.
- show numbers trace now carries tagged=[{num,role,name}] in chip order; daemon.py writes it into the atspi sidecar header (atspi-<sid>-<g>.jsonl first line) for machine-readable chip proof.
- inject_main step 3c wires set_overlay_allowed(stack) so X11 measures the production refusal line, not a guest-side skip.
- X11 parity gap noted for the owner (kept, decision-21, per Main ruling 2026-12-11): chips stay Wayland-only, so the numbered arm/fire legs are provable on wayland only; the tier decision itself is stack-agnostic (unit matrix tests/test_hint_session.py, 12 rows role x path x tier, pins both paths incl. X11 reachability when chips ever land).
- Measured enumeration boundaries (both guests, Firefox 161 / konsole 26.04.3): konsole page tabs expose action Press; Firefox page tabs expose switch; web links expose jump. Konsole menu items appear in the pool only while a menu is realized (role "menu item", Press); Firefox menubar rows are role "menu" (click). A Gecko web <button> exposes AT-SPI role "button", which is not in INTERACTIVE_ROLES, so web buttons never reach chips or the click pool (candidate follow-up card). The first content link of a freshly activated Gecko page can be absent from the first walk (lazy a11y tree; a second walk sees it) - b18 runs its link census only after the page is active.
- Scenario b18_numbered_confirm: wayland proves tagged rows, chips on konsole + Firefox tabs, numbered select/fire/no/expire, catalog refusal (konsole tab + Firefox link), ARMED panel pixels, navigation-by-confirmed-click; x11 pins the unchanged refusal plus the named-path tier decision (arm+no, catalog refused, safe click fires). No map change (80 commands, SHA unchanged).

Owner review round (2026-12-11/12): the chip wall was konsole phantom surfaces — Qt reports [0,0,0,0]+SHOWING|VISIBLE for hidden menu bars, unrealized popups, a decoy tab strip and collapsed combos (raw probe); walk now gates those surface roles on their own zero-area extents before states (t_zero_area_surfaces), and chips anchor INSIDE the rect with the de-overlap descent bounded by the visible box (no-slot rows drop before numbering). Grabs are event-driven on the injector stderr proof lines; new step-4 shot shows chips ON the danger-named tabs pre-click. Final runs 20261211T214222 (wayland) / 20261211T214225 (x11) PASS; unit suite 29/29.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Chips on Konsole AND Firefox page tabs (wayland); named AND numbered clicks to dangerous-NAMED elements (tab/link/button) arm the VS-68 lane naming the real element; catalog refused on both paths; safe numbered click fires the element's own action (tab = SELECT per owner ruling; no close-semantics on numbers, chip-on-x parked). Numbered path fired blind before - gap proven by guest run first. Fixes: Qt hidden-surface lie (menu bar/popup/tab-list/combo answering SHOWING with zero-area -> 75 phantom chips as a wall, real tab chips pushed off-screen) gated on own extents (red-first t_zero_area_surfaces); chips anchor top-left INSIDE the rect, bounded descent, no-slot rows drop pre-numbering; arm dismisses chip session. X11 decision-21 gate STANDS (owner veto); refusal path re-proven unchanged. Proof: role x path x tier unit matrix + enumeration pins; b18_numbered_confirm PASS both stacks, wayland shots owner-verified (e2e-runs/b18_numbered_confirm-20261211T214222 / -214225); suite 29/29; map unchanged; guards 0/2. Boundaries reported not built: Gecko web button role outside INTERACTIVE_ROLES; lazy-tree first-walk misses first content link - follow-up cards await owner. Branch confirm-lane 4bfc368dd8.
<!-- SECTION:FINAL_SUMMARY:END -->
