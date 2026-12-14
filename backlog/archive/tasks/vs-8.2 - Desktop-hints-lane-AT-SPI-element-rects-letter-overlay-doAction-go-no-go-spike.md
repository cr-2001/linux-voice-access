---
id: VS-8.2
title: >-
  Desktop hints lane: AT-SPI element rects -> NUMBER overlay -> doAction
  (go/no-go spike)
status: Done
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-12-08T21:06:00Z'
labels:
  - stt
  - from-HS-154.2
milestone: m-5
dependencies:
  - VS-6
parent_task_id: VS-8
priority: low
ordinal: 203000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
## Amended 2026-11-28 by owner ruling (was: letter overlay)
Owner asked "so numbers are better than letters?" - answered yes for voice (letter confusion B/D/P/T/V/E/Z under a small-vocabulary STT; number words are proven through this repo's vocab gate by the shipped desktop-number verbs; Windows Voice Access and macOS Voice Control both chose numbers; letters persist in Vimium only because TYPING disambiguates them). Story retargeted to NUMBERS.

## Spike question (unchanged): can we draw numbered tags over clickable elements and click them?
Take the walk's element rects (VS-45 chrome acceptance now guarantees Firefox toolbar/links are reachable), draw number tags next to each interactive element via the KWin-script surface (src/voicectl/kwin_script/), and fire doAction on "click <number>".

## Semantics to validate (research findings baked in, docs/DISCOVERABILITY-UX.md §2.3/§4)
- SNAPSHOT, not live: the tags are one walk's answer; they are DISMISSED on activation change / focus change (KWin script already receives these events) - never left pointing at stale geometry.
- Click-time validation: before doAction, re-check the numbered element is still the one walked (tree re-read of just that path); mismatch = refuse + "say show numbers again".
- Number words must clear bench/check_map_vocab.py (extend the one..ten ladder; document the ceiling the spike finds, e.g. how high numbering goes before phrases get unreliable).
- Destructive blocklist applies before any numbered click.

## Acceptance (spike verdict, go/no-go with evidence)
- Tagged Firefox page (chrome + content) and Dolphin; "click <n>" fires the right element >= the bar VS-24 set for named clicks;
- dismissal + click-time validation demonstrably prevent stale clicks (unit-replay of a changed tree);
- verdict note recorded; persistence mode is explicitly OUT of scope (separate story, VS-59).
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [x] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [x] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [x] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Plan

<!-- SECTION:PLAN:BEGIN -->
1. Spike = decision-21 mechanism: distro python3-pyside6 + layer-shell-qt org.kde.layershell helper (scripts/overlay_spike.{py,qml}), ~30 sample chips from a JSON list, layer overlay, keyboardInteractivity none, empty input region via QWindow.setMask. 2. Guest wayland leg: dnf install deps, run over Firefox fixture (normal + fullscreen F11), spectacle screenshots read back - chips render over the live scene and above a fullscreen app. 3. Click-through proof: uinput pointer moves/hover+click under a chip; app receives it (hover style + navigation). 4. Verdict note + deps for golden/ensure_runtime recorded; X11 leg deferred per owner ruling 2026-12-08 (decision-21 stack gate).
<!-- SECTION:PLAN:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
decision-10 evidence: rects fine for menus/toolbars (86-100%) but kcalc 30% rect/36% named and 3000-node trees walk <1s -> overlay must generate short labels for unnamed nodes and scope per region (show numbers here semantics). Selection interface (not Action) for list rows per VS-25 note.

SPIKE BRIEF UPDATED 2026-12-01: target mechanism = declarative QML effect loaded via DBus (see VS-57 notes correction). Deliverables: (1) ~30 sample number chips (rounded rect + crisp text + opacity, arbitrary color/font) drawn at AT-SPI rect positions under BOTH kwin_wayland and kwin_x11; (2) global-attach vs per-window scene-view answer; (3) dismissal via compositor input events; (4) owner eyeball = the visual acceptance test (owner asked whether it looks integrated, not basic). Reference looks: Windows Voice Access number chips, macOS Voice Control labels - both are just rounded chips + system font, which Qt Quick renders natively.

SPIKE BRIEF v2 2026-12-01 (supersedes v1, per local://kde-overlay-mechanisms.md): build the minimal KWin/Effect package: metadata.json (KPackageStructure KWin/Effect, X-Plasma-API declarativescript) + SceneEffect root, visible-property toggle, per-screen delegate drawing ~30 sample chips (rounded Rectangle+Text at chosen coords), fed from a hardcoded list first, then from a daemon-owned org.voicectl DBus interface (org.kde.kwin DBusCall). Install kpackagetool6 --type KWin/Effect; toggle org.kde.kwin /Effects loadEffect/toggleEffect. CHECKS (hardware, both stacks): (1) chips render over fullscreen apps, both monitors; (2) mouse pass-through where delegates have NO handlers (click-through to apps); (3) Keys/focus behavior (can the effect see key events at all while visible - ShortcutHandler as fallback trigger); (4) perf ~300 chips; (5) reload story (no hot-reload - unload/reinstall cycle documented); (6) OWNER EYEBALL acceptance on visual quality. GO = 1+2 green on kwin_wayland and kwin_x11. NO-GO -> fallback [B] layer-shell helper (VS-57 notes).

SPIKE v3 NOTE 2026-12-01: mechanism choice (A SceneEffect / B layer-shell helper) PENDING OWNER after deliberation; spike target follows the ruling. v2 brief = A checks. If B: same hardware list minus effect specifics - helper = gtk4-layer-shell (GI/Python) full-output overlay-layer surface, keyboard_interactivity=none, input region = chip rects; kwin_x11 leg = same helper via keep-above/DOCK window; checks: chips over fullscreen apps both stacks, click-through via input region, ~300-chip perf, daemon->helper JSON-lines seam, owner eyeball. GO on either = build VS-8/57/68 UI on the chosen mechanism.

Ruling 2026-12-08: mechanism = B (layer-shell) in Python, chips display-only (never clickable), X11 deferred behind stack gate. Recorded as decision-21. qmlsurface retired (unconfirmable).

Verdict GO (decision-21) — full measurements, evidence table and repro in bench/results/vs82-overlay-spike-2026-12-08.md (six screenshots alongside). Mechanism: layer-shell overlay via distro python3-pyside6 + org.kde.layershell QML, transparent full-output Overlay-layer window; pointer pass-through via Qt.WindowTransparentForInput (Qt 6.10 Wayland -> empty compositor input region); keyboardInteractivity None; chips display-only. End-to-end on wayland guest: atspi_host walk with new with_rect rows -> numbered chips at element rects (Firefox tabs/content links, Dolphin grid, rects exact) -> activate click fired switch/jump/Selection on the intended elements (5/5); stale node ids refused after re-walk (unit replay + live every run). QWindow.setMask is ignored on Wayland - removed from spike. Protocol: interactive gains opt-in rect per row (guarded by tests/test_atspi_host.py::t_with_rect_over_the_wire). Carry to VS-8: gate Firefox y=0 hidden-menubar menu nodes; pass active_title for Gecko; cap 60 truncates before document pops, 400 reaches content; dismissal-on-focus-change wiring is daemon work. X11 leg stays behind the stack gate per owner ruling.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Spike verdict: GO (decision-21). The hint overlay works on Wayland without compiling anything: a distro-python3 PySide6 helper draws one transparent layer-shell Overlay window (org.kde.layershell) with display-only number chips, and Qt.WindowTransparentForInput gives full click-through (proven: menu opens through the surface; a click under a chip navigates the page). The production AT-SPI lane supplies the tags: voicectl.atspi_host interactive rows now carry element rects (opt-in with_rect, contract-tested), and activate-click fired the intended element 5/5 (tab switch, link jump, Dolphin folder selection); re-walks refuse stale ids, the guard click-time validation rides on. Measurements, six evidence screenshots, repro and the VS-8 carry-list (y=0 menubar ghosts, active_title for Gecko, walk caps, dismissal wiring) are in bench/results/vs82-overlay-spike-2026-12-08.md; decision + changelog recorded. X11 remains behind the stack gate per ruling.
<!-- SECTION:FINAL_SUMMARY:END -->
