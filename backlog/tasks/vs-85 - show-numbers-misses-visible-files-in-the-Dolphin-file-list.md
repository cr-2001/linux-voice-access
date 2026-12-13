---
id: VS-85
title: show numbers misses visible files in the Dolphin file list
status: Blocked
assignee: []
created_date: '2026-12-12T22:22:00Z'
updated_date: '2026-12-13T22:02:00Z'
labels:
  - bug
  - cannot-repro
milestone: m-5
dependencies: []
priority: medium
type: bug
ordinal: 309000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Owner-reported on the host (Fedora 44 KDE, Wayland).

Reproduce:
1. Open a Dolphin folder containing more files than fit on screen.
2. Say 'show numbers'.

Expected: every file row you can see gets a number, and 'click <number>' picks that file.

Actual: some visible file rows get no number - 'it seems to be running into some limits', the owner says.

Suspects to measure in the guest: the tree-walk node cap (3000) and time budget; the VS-66 off-screen fold gate deciding rows are outside the window when they are not; the VS-78 list-role surface gate misjudging Dolphin's tree view (the same zero-area-shape family as VS-84); the VS-58 numbered-list limits.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 On a Dolphin folder with 50+ visible file rows, 'show numbers' puts a number chip on every visible row
- [ ] #2 'click <number>' selects the file whose row showed that number
- [ ] #3 After scrolling, a new 'show numbers' numbers the newly visible rows (no stale numbers left over)
- [ ] #4 The card records WHY rows were missed: which limit or gate dropped them, measured in the guest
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
OWNER FINDING 2026-12-13 (supersedes 'running into limits' as the trigger): a fresh single-tab Dolphin works fine. The failure needs a MULTI-TAB window with different file layouts and many files per tab: 'the numbers are being assigned to random spaces on the window as if they're looking at a different tab... or some kind of cache data'. Second symptom, same folder: 'click adventure' (multiple 'Jojo's Bizarre Adventure*' files present) detected NOTHING - 'as if it was not looking in the folder'. Owner evidence on the board: debug-captures/session-20261213T003127 (host, 3072x1728): show_numbers tagged 88 of 178 in org.kde.dolphin, overlay showed 88 chips, then 'dismissed (focus change)' and a 'live rescue: no command match'; screenshot Screenshot_20261212_193133.png in that folder. Doctrine: reproduce BEFORE any fix attempt (owner, 2026-12-13).

OWNER CONSTRAINT 2026-12-13 (from the screenshot): sidebar and toolbar chips are CORRECT; only the file-list area gets wrong positions. Window pick and chip drawing are therefore sound - the defect is confined to the file-view rows (hidden-tab rows pooled with in-view rects, and/or the shown tab's rows skipped by the VS-67 page-tab gate - the latter would also explain the 'click adventure' no-match).

CAUSE (host session, ArtifactScout, numbers on every claim): the shown window 'BigDownloads - Dolphin' was ABSENT from the AT-SPI bus enumeration; two background windows ('!Russian', 'Home') enumerated, neither carried active/focused states, so the documented no-states-fallback walked BOTH and pooled 178 rows from them. rects.visible_box was null (no picked frame), so the VS-66 box cull went inert - every wrong-window row got a chip. Chrome chips land pixel-perfect because all three dolphin windows are same-size/same-layout and the chip delta uses the SHOWN window's origin: sidebar/toolbar overlap is coincidence, file views are the only content that differs - exactly the owner's screenshot (chips 1-16 = Russian folder, 51-81 = Home dot-folders, 82-87 = Home's tabs; chip 74 'misc' on a terminal line below the window; 0 rows from BigDownloads -> 'click adventure' finds nothing). VS-67 tab gate: answered correctly wherever it ran; owner's wrong-tab theory eliminated - the shown window's tabs were never queried. REPRO STATUS (DolphinRepro, wayland guest, dolphin-26.04.3/kwin-6.7.6/qt-6.10.3, VS-58 build): symptom A MECHANISM reproduced via a second silencing path - with >_MAX_TAB_PAGES(64) pages the VS-67 axis goes silent (pages:[] off_tabs:0, no audit), hidden-tab file rows pool with rects INSIDE the visible view and stale showing,visible,focused,active states (164 of 203 rows). The host's small-tab-count silencing trigger was NOT reproduced on the guest; wrong-window pooling (the host's actual mechanism) NOT reproducible there - frame rows always matched/picked. Symptom B partially reproduced: shown tab in dolphin's 'Loading canceled' state (repro: Ctrl+W + Ctrl+Shift+T) -> 0 pool file rows while hidden-tab stale rows persist. Healthy shown tabs: gate correct at 3/7/9 tabs, resolve('adventure') = 4 hits, re-walk identical. Host exact trigger (shown window missing from the bus) remains pinned by host artifacts only - next investigation is WHY a shown dolphin window can be absent from AT-SPI enumeration (multi-process windows; late/absent registration).

FIX #1 IMPLEMENTED 2026-12-13 (owner-approved 'I'd rather have nothing'): multi-window app with no active/focused state and a caption naming none of the windows is now REFUSED (reason 'no-window-match', nothing walked, dedicated sentence on click/list/focus/show numbers, trace NONE + detail 'no window match'; VS-58 dialogue falls back to the ambiguity refusal if windows vanish between walks; single-window no-state apps and state/title picking unchanged). Units: 4 contract checks updated, new t_no_window_match; suite 29/29. DESIGN.md changelog entry added. Host census probe committed to bench/probe_bus_census.py (from the guest-tested vs85_busdump.py): the owner runs it while the bug is live - PYTHONPATH=<repo>/src python3 bench/probe_bus_census.py | tee /tmp/vs85-bus-$(date +%H%M%S).txt, once filtered 'dolphin', and once right after closing/reopening the window; hunt = duplicate dolphin app nodes / name-less frames / missing focused window. Still OPEN on this card: root cause of the bus absence; >64-page tab-gate audit silence; 'Loading canceled' zero-row state.

HOST DATA POINT 2026-12-13 (owner): after a Dolphin restart the VS-58 numbers feature worked correctly again on the host ('now that the numbers are working really well...'). Consistent with the open root-cause suspect — the app node/window being absent from the AT-SPI bus — since restarting re-registers it. The bus census (bench/probe_bus_census.py) is still the ask next time it goes wrong WITHOUT restarting first: the missing-window row would be the smoking gun.

OWNER 2026-12-13: cannot repro anymore ('remember we're having repro issues'). Blocked pending owner repro. Standing ask unchanged: if a live failure returns, run bench/probe_bus_census.py BEFORE restarting Dolphin (missing shown-window row in the census is the smoking gun). Fix #1 (no-window-match refusal) already merged, so the wrong-chip symptom can no longer recur - a future repro is the ROOT CAUSE hunt only. Priority kept Medium.
<!-- SECTION:NOTES:END -->
