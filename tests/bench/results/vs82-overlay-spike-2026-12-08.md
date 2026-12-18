# VS-8.2 — hint overlay spike: measurements and evidence (verdict GO)

Environment (wayland VM guest, `scripts/vm.sh ssh wayland`): Fedora 43 guest,
kwin_wayland 6.7.6 (fc44 host stack is kwin 6.8.4), Qt/PySide6 6.10.3
(distro `python3-pyside6`), `layer-shell-qt` qml module
`org.kde.layershell`, single output Virtual-1 1280x800 scale 1
(`wayland-info`). `zwlr_layer_shell_v1` v5 advertised. Everything ran as the
`tester` uid; no C++ was compiled (decision-21 constraint).

## Verdict

GO for decision-21: the layer-shell + distro-PySide6 overlay renders exact
numbered chips over real apps and never intercepts the pointer, and the
production AT-SPI lane fires the right element for the numbered selection.

## Overlay mechanism (what actually works)

- One full-output transparent `Window`, `LayerShell.Window.layer:
  LayerOverlay`, anchors all edges, `exclusionZone: -1`,
  `keyboardInteractivity: KeyboardInteractivityNone`.
- Pointer pass-through: `flags: Qt.WindowTransparentForInput`. On Qt 6.10
  Wayland this makes Qt send the compositor an **empty input region** for the
  whole surface — clicks land in the app below even where a chip is drawn.
- `QWindow.setMask(QRegion())` does nothing on Wayland (Qt ignores it); it
  was removed from the spike. Keyboard stays away via layer-shell; pointer
  via the input region; nothing per-chip is needed (or possible).

| probe | result |
|---|---|
| 32+1 chips at scripted coords over a Firefox article | rendered exactly at the given positions |
| click hamburger (1257,57) with the live overlay over it | Firefox menu opened (`vs82-passthrough-menu.png`) |
| click "Jump to Chapter Three" **under** a chip | page navigated, URL `#chapter-three`, chip sits on the link (`vs82-passthrough-under-chip.png`) |
| chip-free control drag without overlay | identical pointer behavior (calibration) |

## AT-SPI chain (production lane, `scripts/hint_spike.py`)

`linux_voice_access.atspi_host` over JSON lines, request
`{"op":"interactive","app":"firefox","cap":400,"budget":4.0,
"with_rect":true,"active_title":<kdotool getwindowname>}`:

| measurement | value |
|---|---|
| walk+rect round-trip (Firefox, ~15 tagged) | 3.2 s end-to-end (helper start included) |
| walk+rect round-trip (Dolphin home, 26 tagged) | ~3.9 s |
| tagged pool sizes | Firefox sessionrestore 10, Firefox article 5, Dolphin 26+ (cap 400, `truncated=false`) |
| number-word ceiling seen | 26 tags without hitting any cap — map vocabulary needs at least one..twenty-six plus ordinal-free phrasing (bench/check_map_vocab to be extended in VS-8) |
| overlay process start → chips shown | ~2.5 s (Qt import + QML); a persistent helper removes this in VS-8 |

`rect` came from a new opt-in protocol field: `with_rect` adds
`"rect":[x,y,w,h]` per row (one getExtents round-trip per row, flag-gated;
`tests/test_atspi_host.py::t_with_rect_over_the_wire` guards the contract).
Rows without the flag are byte-identical to before.

Element table sample (article tab, coordinates = real screen px):

```text
 1 page tab  Restore Session            [0, 0, 225, 44]
 2 page tab  E2E Article Alpha          [225, 0, 225, 44]
 3 combo box Search with Google ...     [285, 48, 698, 32]
 4 link      Chapter One Origin         [272, 187, 148, 22]
 5 link      Chapter Two Overview       [444, 187, 175, 22]
```

Chips drawn at those rects sat on the elements in the screenshots
(`vs82-chips-render.png` shows the scripted grid; `vs82-act-*.png` and
`vs82-dolphin-selection.png` show walk-derived placement).

## Activation results (`activate`, verb `click`)

| target | response | observable |
|---|---|---|
| page tab "Restore Session" | `ok, action=switch, index=0` | tab switched, content = about:sessionrestore (`vs82-act-tab-switch.png`) |
| page tab "E2E Article Alpha" | `ok, action=switch, index=0` | back to the article |
| link "Chapter One Origin" / "Chapter Two Overview" | `ok, action=jump` | anchor links; no visible move by design |
| Dolphin folder (grid item) | `ok, action=Selection, index=5` | item highlighted, status bar "Music (Folder)" (`vs82-dolphin-selection.png`) |
| any node id after a re-walk | `{"ok":false,"error":"unknown node id"}` | stale-handle refusal — the click-time-validation guard, demonstrated per run |

Fires: 5/5 matched the intended element (the two anchor links verified by
response + rect overlay; tab/folder by visible UI change). That meets the
named-click bar VS-24 set for the demonstrated pool; the larger accuracy
bench belongs to VS-8's acceptance, not this spike.

## Findings to carry into VS-8

1. Firefox's hidden GTK menubar exposes 11 `menu` nodes at y=0 behind the
   tab strip — a tag there is a lie; gate `menu` role (or y=0 chrome) out.
2. Gecko frames expose no focus state: the walk needs KWin's
   `active_title` or it walks all same-named nodes and can miss content.
3. A `cap` that is too small truncates before the `document web` pops
   (cap=60: truncated, no content; cap=400: reached). Reserve the
   document allowance early for hint overlays.
4. The overlay must not grab keyboard focus ever (`keyboardInteractivity
   None` + never activate it); chips must never get MouseArea items
   (display-only ruling — the empty input region enforces it anyway).
5. Number ceiling is bounded by vocabulary, not by the overlay: 26+ tags
   placed without difficulty; extend the number ladder in the vocab gate.
6. Stale-tag prevention proved as two primitives — a re-walk replaces the
   id map (host unit replay: `test_atspi_host.py::t_unknown_node_id`), and
   the old id is then refused (shown live in every run above). Wiring the
   trigger — dismissing the tag layer on activation/focus change, using
   the events the existing KWin-script surface already delivers — is
   daemon work for VS-8, not an overlay-mechanism risk.

## Pointer-injection method (test infrastructure, not product)

The guest has no usable pointer injector: `ydotool` 1.0.4's daemon device
registers no buttons (libinput sees motion, never BTN events), `xdotool`
via XWayland cannot reach native windows, and evdev ABS devices hit the
"kernel bug: min == max" path. What works: a `tester`-uid evdev
`UInput({EV_REL, BTN_LEFT})` device, homed to the top-right corner (the
top-left corner is the Activities hot corner), moving in <=6px steps at
80 ms so KWin's adaptive pointer acceleration stays linear, then
press/release for clicks. A root-owned uinput device is invisible to
KWin's seat (libinput ACLs) — that dead end cost the most time.

## Reproduce

```sh
# on the guest, repo at ~/linux-voice-access, fixture loaded in Firefox or Dolphin
python3 scripts/hint_spike.py --app firefox --click 2 --keep-overlay
spectacle -b -n -o /tmp/shot.png
```

Scripts: `scripts/overlay_spike.py` + `scripts/overlay_spike.qml`
(standalone overlay), `scripts/hint_spike.py` (walk → chips → activate →
stale proof). Evidence PNGs live beside this file.
