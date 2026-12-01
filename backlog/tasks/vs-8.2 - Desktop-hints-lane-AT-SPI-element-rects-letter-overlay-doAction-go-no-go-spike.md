---
id: VS-8.2
title: >-
  Desktop hints lane: AT-SPI element rects -> NUMBER overlay -> doAction
  (go/no-go spike)
status: To Do
assignee: []
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-12-01T02:26:00Z'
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
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
decision-10 evidence: rects fine for menus/toolbars (86-100%) but kcalc 30% rect/36% named and 3000-node trees walk <1s -> overlay must generate short labels for unnamed nodes and scope per region (show numbers here semantics). Selection interface (not Action) for list rows per VS-25 note.

SPIKE BRIEF UPDATED 2026-12-01: target mechanism = declarative QML effect loaded via DBus (see VS-57 notes correction). Deliverables: (1) ~30 sample number chips (rounded rect + crisp text + opacity, arbitrary color/font) drawn at AT-SPI rect positions under BOTH kwin_wayland and kwin_x11; (2) global-attach vs per-window scene-view answer; (3) dismissal via compositor input events; (4) owner eyeball = the visual acceptance test (owner asked whether it looks integrated, not basic). Reference looks: Windows Voice Access number chips, macOS Voice Control labels - both are just rounded chips + system font, which Qt Quick renders natively.

SPIKE BRIEF v2 2026-12-01 (supersedes v1, per local://kde-overlay-mechanisms.md): build the minimal KWin/Effect package: metadata.json (KPackageStructure KWin/Effect, X-Plasma-API declarativescript) + SceneEffect root, visible-property toggle, per-screen delegate drawing ~30 sample chips (rounded Rectangle+Text at chosen coords), fed from a hardcoded list first, then from a daemon-owned org.voicectl DBus interface (org.kde.kwin DBusCall). Install kpackagetool6 --type KWin/Effect; toggle org.kde.kwin /Effects loadEffect/toggleEffect. CHECKS (hardware, both stacks): (1) chips render over fullscreen apps, both monitors; (2) mouse pass-through where delegates have NO handlers (click-through to apps); (3) Keys/focus behavior (can the effect see key events at all while visible - ShortcutHandler as fallback trigger); (4) perf ~300 chips; (5) reload story (no hot-reload - unload/reinstall cycle documented); (6) OWNER EYEBALL acceptance on visual quality. GO = 1+2 green on kwin_wayland and kwin_x11. NO-GO -> fallback [B] layer-shell helper (VS-57 notes).

SPIKE v3 NOTE 2026-12-01: mechanism choice (A SceneEffect / B layer-shell helper) PENDING OWNER after deliberation; spike target follows the ruling. v2 brief = A checks. If B: same hardware list minus effect specifics - helper = gtk4-layer-shell (GI/Python) full-output overlay-layer surface, keyboard_interactivity=none, input region = chip rects; kwin_x11 leg = same helper via keep-above/DOCK window; checks: chips over fullscreen apps both stacks, click-through via input region, ~300-chip perf, daemon->helper JSON-lines seam, owner eyeball. GO on either = build VS-8/57/68 UI on the chosen mechanism.
<!-- SECTION:NOTES:END -->
