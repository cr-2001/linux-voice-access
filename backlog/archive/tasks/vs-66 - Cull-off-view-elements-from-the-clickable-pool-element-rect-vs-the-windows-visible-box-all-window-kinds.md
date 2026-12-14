---
id: VS-66
title: >-
  Cull off-view elements from the clickable pool: element rect vs the window's
  visible box, all window kinds
status: Done
assignee:
  - '@agent'
created_date: '2026-11-29T21:41:00Z'
updated_date: '2026-11-30T16:08:00Z'
labels:
  - atspi
  - visibility
milestone: m-5
dependencies: []
priority: high
ordinal: 287000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Owner direction 2026-11-29 (follow-up to the VS-62 A2 finding).

The VS-47 rule says: what the speaker cannot see is never interactable. Today the pool enforces it with two signals only: the toolkit's showing+visible states and a w>0,h>0 rect fallback (atspi.py _on_screen). Neither signal means INSIDE THE WINDOW BOX. A page scrolled below the fold keeps showing|visible and a positive rect, so every below-the-fold link is in the clickable pool. Consequences: (1) invisible links eat the walk budget - the A2 article page (~3000 nodes) truncated at 1500 partly on links nobody could see; culling to the box shrinks real pools and pages fit more often; (2) a voice name can fire a click on an element the user has never seen, which contradicts the ruling.

Scope: ALL window kinds, not just browsers - clipped dialogs, panels, off-screen-anchored subwindows, Qt/GTK scrolled areas behave like the browser case; the rule belongs in the shared walk, not a per-toolkit hack.

Known facts to build on: the backend already exposes an absolute rect reader (PyAtspiBackend.rect / GiBackend.rect, documented as the visibility gate's fallback signal); the corpus dump (bench/results/firefox-full.jsonl, 4293 rows) recorded NO rects, so step 1 is making the bench probe persist rects and measuring the off-view fraction per app before deciding anything. Do not double-cull: hidden-tab documents and closed menus are already pruned by states - box-culling is the missing third axis, its trace key must stay separate (e.g. pruned_out_of_view).

Open design questions the implementation must answer with measurements, not taste: which box (KWin client geometry via the existing kdotool/scripting probes vs the frame node's own component rect - the two differ by CSD shadows; Wayland and X11 respectively); whether nested scroll containers get clipped per-container (Gecko already clips its viewport via states? measure) or window-box only; what happens when the rect signal is unavailable (unjudged: keep the element and COUNT it, mirroring docs_unjudged today); cost (one rect read per candidate node - price it on the host before adopting, the bench's role-read pricing precedent at atspi.py _DOCUMENT-scan comments shows the style expected).
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 Bench probe persists per-node rects; a re-dump quantifies the off-view fraction for Firefox, Konsole, and one GTK app (numbers in the task notes)
- [x] #2 Walk culls nodes whose rect lies fully outside the window's visible box; trace reports the count under its own key; hidden-tab/closed-menu pruning unchanged and still counted separately
- [x] #3 Rect unreadable => element stays in the pool and the miss is counted (never silently dropped)
- [x] #4 Contract tests in tests/test_atspi.py pin: fully-outside culled, partially-inside kept, unjudged kept+counted, per-stack geometry source proven on kwin_x11 AND kwin_wayland (e2e scenario or unit over recorded fixture)
- [x] #5 A long scrolled page's pool loses its below-the-fold links and the A2-style walk no longer truncates on them
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [x] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [x] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [x] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Plan

<!-- SECTION:PLAN:BEGIN -->
1. Probe persists per-node rects (bench/probe_atspi.py --dump-nodes; subagent ProbeRects). 2. Golden fixture set gains chromium/mpv/clementine/kate, golden rebuild + re-clone both stacks (VS-66 needs the GTK app clementine + scrolled-page Firefox case anyway). 3. Rect re-dumps from canonical guest state (Firefox long scrolled fixture page, Konsole, Transmission): off-view fraction per app onto this card (AC#1). 4. Design answers from measurements: which box (KWin client geometry vs frame component rect), nested-scroll clipping or window-box only, unjudged keep+count, per-node rect-read cost priced on host. 5. Implement cull in the shared walk with its own trace key pruned_out_of_view; contract tests incl. both stacks (AC#2-#5).
<!-- SECTION:PLAN:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
AC#1 numbers 2026-11-29 (kwin_wayland guest, golden w/ new fixture set): off-view fraction vs frame component rect — Firefox long-article pool 470 nodes: 444 outside (94.5%; composition link 157 / list item 124 / table cell 98 / menu 29 / menu item 25 / col header 9 / entry 1 / combo 1), inside 26, partial 0, rect-null 0. Konsole 179: 4 outside (2.2%), 14 rect-null (7.8% unjudged class is real on Qt). Transmission-gtk 12: 0 outside. Cost: live frame-box rect reads median 0.32 ms max 0.57 ms (n=15) -> projected +1.9 s at the 6000-node document allowance, implementation must price per-node reads in-walk. Artifact: bench/results/offview-2026-11-29.md (+ raw jsonl in /project/voicectl-vm/offview-20261129/). Also measured: fresh guest boots IsEnabled=false and konsole stays off the a11y bus until written true - ATSPI-PROBE.md finding 3 does not replicate on the VM's newer qt6; daemon already writes it, probe should too (probe gap).

AC#1 REPRODUCED from the clean snapshot same evening: fresh Firefox (new profile), pool 470 / outside 444 / 94.5%, identical frame box - the fixture is deterministic. Vision confirmation: spectacle screenshot of the measured state (article at page top). Session caveat logged in the artifact: one-off guest display freeze (compositor output died, AT-SPI+geometry kept answering) starved a mid-session re-dump to 44 nodes; revert fixed it - watch for a pattern.

Verification 2026-11-30: box cull implemented in _collect on the AT-SPI frame component extents (decision-15; frames row carries box, prune.out_of_view/rects_unjudged/boxes_unjudged reported). Units: pytest 12 passed (t_box_gate* + t_offview_fixtures replaying recorded dumps: 26 kept / 444 culled both stacks). VM evidence (host /project/voicectl-vm/e2e-runs/): a7_offview_cull PASS wayland 20261130T022848 (walked 105-111, pool 5-8, out_of_view 32, 48-119 ms/walk, truncation only on the known >cap page) and x11 20261130T023152 (walked 102-107, pool 7-9, oov 33); a2_resolver_corpus PASS wl 20261130T023348 (refuse->End->fire arc + counted cull); a1_vs24_evidence PASS wl 20261130T023436; a3_visibility_gate PASS wl 20261130T024128 (gained step 0 injected End: the off-view refusal is now the contract, so a3's DRL click starts scrolled-in). Guest hygiene landed: screensaver+DPMS+dim+suspend disabled in guest config before session boot + triple D-Bus inhibit (powerdevil needs PolicyAgent AddInhibition) — a blanked kwin_wayland session strips document SHOWING and silently fakes a thin tree (docs/VM-PLAYBOOK.md). Provenance: scenario floors re-derived on the repo page 2026-11-30 (111/8/32 wl, 105/8/33 x11); the 470-row dumps measured a richer bench page that never lived in git — fixtures stay unit evidence, not floor source; rich-page recreation is a candidate follow-up card (owner).

---

## 2026-11-30 fix: the box gate trusted lying container rects (→ VS-66.1)

Live Wikipedia repro, both guest stacks: scrolled, Gecko reports the article wrapper
section as [0,-5113,1280,669] showing=false while every link inside reads correct;
the all-nodes gate cut the whole subtree there — pool 71→5, walked 269→66,
out_of_view 26→4 (x11 69→5/266→63/4). Zero AT-SPI events fire on scroll; wait and
jiggle do not help; screenshots prove the links visible (see VS-66.1 body).

Fix (owner OK 2026-11-30, tracked by VS-66.1): the box verdict now runs ONLY on
INTERACTIVE_ROLES candidates about to be pooled (atspi.py, candidate branch; the
VS-47 pruned-skip stands); containers are always descended, geometry never cuts a
subtree. Floors re-measured clickables-only: fixture top 3 (was 32-33), scrolled
wiki 51; OUT_OF_VIEW_FLOOR 25→2 in a7+a2. a7 gained step E (local scroll: below-fold
fixture names pooled after End) + E2 (live Wikipedia bottom links; loud SKIP offline).
Evidence: un-fixed red run a7_offview_cull-20261130T083057 (wiki-bottom-links-pooled
FAIL, walked=67), fixed green a7_offview_cull-20261130T083822 (pool 101, walked 425,
oov 51). t_box_gate_subtree rewritten to the candidates-only contract.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
The shared walk now culls pool nodes whose component rect lies fully outside the walked window's frame box, read from AT-SPI itself (frame component extents; decision-15) — no KWin geometry, single coordinate space. A failed box read culls nothing and counts boxes_unjudged; rect misses count as rects_unjudged (AC#3). Trace: prune.out_of_view per walk, box on the frames row; hidden-tab/closed-menu state pruning untouched and separately counted (a3/a2 show docs_hidden/menus_closed alongside out_of_view). Culled names stay commands: below-the-fold 'click Deep Reference Lane' is verdict NONE with a loud executor error (a7 step D, both stacks); scrolled in it FIRES (a2 step C, a3 step 0+1). Verification: pytest 12 passed (t_box_gate* + t_offview_fixtures replay of 470-row dumps: 26 kept/444 culled, both stacks); a7 PASS on kwin_wayland (20261130T022848) and kwin_x11 (20261130T023152); a1/a2/a3 PASS on wayland; per-node cost ~0.5-1.5 ms, no budget change. Artifact: bench/results/offview-2026-11-29.md (AC#1 94.5% + in-walk table + provenance note). Decision-15 recorded; DESIGN.md changelog line appended. FOLLOW-UPS for the owner: (1) the AC#1 bench page that produced the 470-row dumps is not reproducible from git — recreate a rich fixture page as a stress case only as a new card; (2) latent pkill -f self-kill traps remain in b11_lockguard (:178,:362), b12_media (:416) and kit stop_guest_watcher, same class as the close_all bug fixed here; (3) all changes are uncommitted pending owner commit.

Closed 2026-11-30: the same-day follow-up VS-66.1 (commit 647e89d2ed) refined the contract — the box verdict judges CLICKABLES only, since Gecko reports scrolled wrapper containers with lying extents and the all-nodes gate blacked out articles at one such node. Scenario floors are clickables-only now (measured 3 top / 51 scrolled-wiki). All five ACs verified on the final contract; both-stack scenario runs green (a7 T083822/T083959, a2 T084110).
<!-- SECTION:FINAL_SUMMARY:END -->
