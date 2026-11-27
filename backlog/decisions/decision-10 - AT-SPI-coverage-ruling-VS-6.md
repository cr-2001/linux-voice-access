---
id: decision-10
title: AT-SPI coverage ruling (VS-6)
date: '2026-11-27T05:49:00Z'
status: accepted
---
## Context

VS-6 required proving the AT-SPI tree is readable and actionable without synthetic
input before the m-5 lane (number overlay, named clicks) unblocks. Earlier probe
rounds saw only ghost trees (`nodes: 1` everywhere). Host facts from the
2026-11-27 live probe (Fedora 43, Plasma 6.5 X11, at-spi2-core 2.58.9, Qt 6.10.3,
Firefox = Flatpak 159.0.1, VSCodium, transmission-gtk): the ghosts were a probe bug
(this pyatspi exposes `getChildAtIndex`, not `childAtIndex`); with that fixed every
toolkit's tree is rich (named 94–100% on konsole/kate/dolphin/Firefox; web content
included). Fedora's 2.58 lacks at-spi 2.61's IsEnabled auto-flip. Chromium-family
(VSCodium) registers only when the gate is on at launch and keeps an empty tree
until a client pokes the frame with `getAttributes()` (2 → 215 nodes in ~3 s).
Fresh Qt apps expose full trees on this box even with `IsEnabled=false` (observed
deviation from upstream's enable expression). Full data: `bench/results/atspi.md`.

## Decision

1. AT-SPI is the click plane. Named actions work on Qt/GTK/Gecko; VS-24 runs
   names-first, VS-8.2 stays a numbers overlay for thin-coverage apps and regions.
2. Daemon enable contract: write `org.a11y.Status IsEnabled=true` at daemon start
   (harmless one-liner; required as the registration gate for Chromium/Gecko that
   launch after the daemon) and keep a lightweight event-listening AT client alive
   — which doubles as the focus-change source for VS-7. No `QT_ACCESSIBILITY`
   process wrapper; per-process env injection only if a future app proves it needs it.
3. Chromium-family wake: on first sight of a Chromium/Electron app node with an
   empty tree, call `getAttributes()`/`GetRelationSet()` on the frame; relaunching
   with `--force-renderer-accessibility` is the fallback, not the default.
4. Action-verb matching is case-insensitive and toolkit-tolerant (Qt `Press`,
   GTK `click`, Gecko `press/jump/select`); match on name + role + Action
   interface presence, never on a hardcoded verb.
5. List-row clicks (`click item N`, VS-25) use the Selection interface — file-view
   rows are named but Action-less (7–15%). Overlay labels for unnamed nodes are
   generated short numbers scoped per region (kcalc: 36% named / 30% rects).

## Consequences

VS-6 closes with evidence; m-5 design inputs are fixed: VS-24 names-first is GO,
VS-8.2 must generate labels + region-scope, VS-25's taskbar lane is viable
(plasmashell task entries expose Press + names) with panel applets thin. The daemon
gains an AT-SPI client loop from VS-7 onward. Electron coverage = VSCodium only
(the host's only Electron app); Flatpak Firefox needs no special sandbox handling.
The contract is stack-neutral (session bus API), so the Wayland drill for m-5
acceptance is unchanged.
