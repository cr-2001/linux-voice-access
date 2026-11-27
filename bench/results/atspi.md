# AT-SPI coverage results (VS-6) — run 2026-11-27

Host: Fedora 43, Plasma 6.5 (X11), at-spi2-core 2.58.9, qt6-qtbase 6.10.3,
python3.14, Firefox = Flatpak org.mozilla.firefox 159.0.1, VSCodium (Electron),
transmission-gtk (GTK control). Method: `bench/probe_atspi.py` per
`bench/ATSPI-PROBE.md`. Artifacts: `atspi-2026-11-27.json`, `atspi-2026-11-27.txt`,
`atspi-2026-11-27-part2.txt`.

## Headline numbers

| App | nodes | named% | action% | rect% | text | walk ms | note |
|---|---|---|---|---|---|---|---|
| konsole ×3 | 487–645 | 94–97 | **100** | 86–90 | 6 | 69–169 | menus named; Text live |
| kate | 2177 | 96 | 99 | **98** | 6 | 332 | full menu bar |
| dolphin (windows) | 431–734 | 97–99 | 51–97 | 95–98 | 0-1 | 73–115 | menus/toolbar rich |
| dolphin (file views) | 3000+ (cap) | 99–100 | **7–15** | 35–76 | ~0 | 396–785 | list rows = Selection, not Action |
| Firefox (heavy page) | 3000 (cap) | 99 | 100 | 89 | **593** | 517 | web content fully exposed |
| VSCodium (post-poke) | 215 | 77 | 100 | 100 | 16 | 17 | was 2 nodes pre-poke |
| plasmashell | 1248 (10 win) | 80 | 80 | 58 | 2 | 117 | task spine Press×68 |
| kcalc (worst case) | 236 | **36** | 37 | **30** | 0 | 40–60 | symbol buttons nameless |
| transmission-gtk | 60 | 75 | 42 | 100 | 0 | 29 | vocab: lowercase `click` |

## Findings

1. **Trees are real and rich on Qt/GTK/Gecko.** Earlier "ghost nodes" (all apps at
   `nodes:1`) were a probe bug — `childAtIndex` vs this pyatspi's `getChildAtIndex`
   (fixed `87ed3c8`). `GetApplicationBusAddress` refusals in Qt logs are harmless
   noise: Orca 49.7 reads every one of these UIs perfectly.
2. **Chromium/Electron wake:** VSCodium registered (launched while gate was on) but
   held 2 nodes until a client called `getAttributes()` on the frame object —
   then 215 nodes, 100% action/rect, menu bar visible, ~3 s. The wake-poke is the
   door; `--force-renderer-accessibility` was not needed. Firefox needs no poke
   (Gecko gate was already satisfied).
3. **`IsEnabled` is not required by Qt on this box:** fresh kcalc with the flag set
   `false` exposed its full 236-node tree. Observed deviation from upstream's
   enable expression. The daemon should still write `IsEnabled=true` at startup —
   Chromium's registration gate reads it **at launch** (source), untested-false
   here, and it is one harmless property write.
4. **Action vocab is toolkit-specific:** Qt `Press/Toggle/ShowMenu/SetFocus`,
   GTK `click`, Gecko `press/jump/select/clickAncestor/switch`. Verb matching
   must be case-insensitive and per-toolkit tolerant.
5. **Overlay (VS-8.2) evidence:** rects fine for menus/toolbars (86–100%) but
   kcalc shows nameless symbol buttons at 30% rects, and big trees hit the
   3000-node cap in <1 s → overlay needs generated short labels and region scoping
   (`show numbers here` semantics).
6. **Lists (VS-25 evidence):** file-view rows are named-but-not-Action
   (7–15% action) — implement `click item N` via the Selection interface.
   plasmashell task entries expose Press + names: taskbar lane viable; panel
   applets thin (58% rect).
7. **Flatpak Firefox:** no `talk-name` line in `flatpak info` yet full tree —
   sandbox is not a barrier as shipped.
8. **Ghost app nodes exist** (windowless reused kate/konsole processes):
   daemon must tolerate `windows:0` app nodes.
9. **doAction AC (VS-6 #1):** `--fire dolphin "Help"` →
   `doAction(0) ['ShowMenu']`, menu opened, zero keystrokes;
   `--fire dolphin "Delete"` → refused by destructive blocklist. Accerciser not
   installed on host; the probe is the same libatspi client path, validated
   equivalent by the Orca cross-check.
