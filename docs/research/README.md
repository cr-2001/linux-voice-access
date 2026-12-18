# Voice control research 2026-11-25 — consolidated index

Four deep-research reports (sub-agents; primary sources cited throughout; doc figures inspected with vision):

| Doc | Question it answers |
|---|---|
| [talon-gap-analysis-2026-11-25.md](talon-gap-analysis-2026-11-25.md) | Talon Voice full capability catalog (36 rows), how it's wired on Linux, gap table vs linux-voice-access with KDE-close mechanics + costs |
| [windows-voice-access-gap-analysis-2026-11-25.md](windows-voice-access-gap-analysis-2026-11-25.md) | Windows Voice Access command taxonomy, element-targeting mechanics, gap table vs linux-voice-access, 29-phrase vocabulary harvest |
| [macos-voice-control-gap-analysis-2026-11-25.md](macos-voice-control-gap-analysis-2026-11-25.md) | Apple Voice Control + Dictation catalog (31 rows) with verbatim grammar, AX API wiring and AX↔AT-SPI parity table, 19-row gap table vs linux-voice-access, 22 unique-point verdicts, 21-phrase vocabulary harvest |
| [wayland-voice-control-feasibility-2026-11-25.md](wayland-voice-control-feasibility-2026-11-25.md) | 21-claim Wayland breakage audit; per-component survival matrix for our stack; parity verdict per desktop |

Baseline all four measured against: `linux-voice-access main @ 57d9d1a`, 11 commands / 15 phrases, X11 session.

## Cross-cutting conclusions

1. **Wayland is a scheduling problem, not a feasibility problem.** Voice capture/VAD/ASR/gate/map are compositor-agnostic and survive. Key delivery (`xdotool key`) is X11-only and must move to uinput — machinery PTT already runs. Claimed deadline: Plasma 6.7 is the last X11 session; Fedora 44 reportedly obsoletes `kwin-x11` (verify on host before acting). On Plasma Wayland, Windows-VA-class parity is achievable (KWin scripting/DBus, layer-shell, ext-data-control). Generic wlroots: partial ceiling. GNOME: worst case. Talon itself: "Wayland support is not planned" (their docs).
2. **Neither competitor has our command-lane safety architecture.** Talon Linux (v1.0, last Linux release announced) does keystroke-macro window ops like us but has NO element targeting on Linux and no equivalent of our strict-word/offer-gate sentence defense; Voice Access has OS-baked UIA targeting we can approach via AT-SPI2 but its custom-commands editor is weaker than our audited TOML map.
3. **The unlocker is AT-SPI2** (HS-79): it powers name-based `press <name>`, numbered overlays (HS-154.2), and structured text-editing commands — with known exposure caveats (Qt lazy bridge; Chromium/Electron need `--force-renderer-accessibility`), which is why the grid/hint overlay is its mandatory companion, not optional garnish.
4. **Cheap lanes exist now (X11-safe):** window ops via kdotool window subcommands + one KWin-script call (maximize); virtual-desktop ops via kdotool; mouse lane via one uinput device; macro-safe text grammar (select/copy/delete word-line, undo/redo) via existing xdotool path.

## Suggested build order (for owner decision — no cards filed without ruling)

| # | Item | Cost | Why this slot |
|---|---|---|---|
| 1 | uinput key-delivery executor (replace `xdotool key`, keep xdotool fallback) | S–M | Wayland survival ticket + prerequisite of the mouse lane; forced by Plasma 6.7 |
| 2 | Window commands: close/minimize/restore/maximize/switch + virtual desks | S | Highest new-capability-per-line in the whole corpus; rides existing map |
| 3 | Mode state machine (dictation/command/default + on-screen cue) = HS-77.4 | S | Replaces a chunk of heuristic complexity with explicit state |
| 4 | Mouse lane: click/right-click/wheel/drag via uinput mouse device | M | Unblocks grid + future overlay work |
| 5 | Vocabulary harvest: adopt Voice Access phrase set + directional snap grammar into the map | S | Pure map work; the 29-phrase table is in the VA doc |
| 6 | AT-SPI probe (existing HS-79) then name-targeting + numbered overlay (HS-154.2) | L | The flagship unlocker; gated on bridge verification |
| — | Eye tracking | XL | Recommend explicit won't-do (hardware, SDK, EULA, no compositor-independent path) |

## Corrections made during research

- Baseline and any doc rows implying kdotool injects keystrokes are wrong — `kdotool` README: keyboard/mouse won't support; KWin scripting has no key API. Key commands use `xdotool key` (see `src/linux_voice_access/executors.py`). kdotool remains valid for KDE global shortcuts and WINDOW operations (close/minimize/activate/state/kwinscript).
