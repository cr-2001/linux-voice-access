---
id: decision-21
title: >-
  Overlay mechanism: Python layer-shell helper (PySide6 + org.kde.layershell),
  display-only chips, Wayland-only behind a stack gate
date: '2026-12-08T19:52:00Z'
status: accepted
---
## Context

VS-8/8.2 (numbers/names overlay), VS-57 (answer surface) and VS-68 (confirmation lane) need
an on-screen surface that draws chips over other apps on the owner's primary stack
(kwin_wayland, decision-13). The 2026-12-01 deliberation left the mechanism open (VS-8.2
SPIKE v3 note: A SceneEffect vs B layer-shell helper, PENDING OWNER). Owner ruled on
2026-12-08: layer-shell (B), no GTK (desktop-stack consistency), no direct interaction with
the chips (they are display-only guidance; all activation stays on the voice route through
AT-SPI/uinput), X11 deferred behind a stack gate.

Mechanism facts verified 2026-12-08: the Wayland guest (kwin 6.7.6) advertises
`zwlr_layer_shell_v1` version 5 via wayland-info; Fedora 44 stable ships kwin 6.8.4.
`layer-shell-qt` 6.8.4 (fc44) / 6.7.6 (fc43) is KDE-maintained, Fedora-packaged, and its
file list carries the QML module `org.kde.layershell`. Production prior art: KOverlay
(C++/LayerShellQt, empty input region = click-through, tested on Fedora KDE Wayland) and
Dynamic Island for KDE Plasma (Python + distro PySide6 + `org.kde.layershell` QML module,
input region narrowed via `QWindow.setMask(QRegion)`, MIT). KWin's own pure-JS scripting
API cannot draw this surface, and the SceneEffect route (A) needs an on-disk KWin package
install against the 2026-11-27 no-disk-install ruling. The `qmlsurface` runner mentioned in
earlier notes is NOT confirmable (no Fedora package, no public repo found) - retired.
PySide6 docs (Package Details) state the PyPI wheels bundle their own Qt binaries, and the
Qt plugin docs (QPluginLoader) state plugins must be linked against the same Qt version as
the application: a distro-Qt-built QML plugin cannot load under wheel Qt, hence the
distro-PySide6 requirement (Dynamic Island states the same operational rule).

## Decision

The overlay is a **layer-shell helper process in Python**:

- Wayland path: `zwlr_layer_shell_v1` through the distro `layer-shell-qt` package's
  `org.kde.layershell` QML module, driven by **distro `python3-pyside6`** running on the
  system interpreter. PyPI `PySide6` is banned inside the repo venv (bundled Qt collides
  with the system-Qt-built plugin).
- The helper owns one full-output transparent `Window`: layer = overlay,
  `keyboardInteractivity: None`, empty input region via `QWindow.setMask(QRegion(0,0,0,0))`
  — every click and hover falls through to the app underneath; the chips are painted, never
  hit-tested. Activation remains exclusively the daemon's voice route.
- Data seam: the daemon feeds chips (label + rect) to the helper over JSON-lines, the
  `atspi_host` pattern; a dead helper takes nothing down with it and is restarted per
  request.
- Stack gate: the feature is Wayland-only. On X11 the phrases answer with a visible
  "overlay not available on X11 yet" line (per-stack gate per non-negotiable 7); the X11
  leg (same QML on Qt's xcb platform, keep-above window) is a later card the owner will
  schedule.
- VS-57 (answer surface) and VS-68 (confirmation) build on this same helper once the
  VS-8.2 spike verifies chips-over-fullscreen, dismissal and the empty-input-region check
  on both guest stacks (X11 leg of the spike = deferred).

## Consequences

- New runtime dependencies, both Fedora-packaged, on host and guest golden:
  `layer-shell-qt` (+ its QML module), `python3-pyside6`, and the Qt6 declarative/wayland
  runtime they pull in. No GTK, no compiled voicectl code, no KWin install or reconfigure.
- The overlay surface stays invisible to AT-SPI (KWin !6492), so it can never pollute the
  clickable pool — the decision-15/16/47 gates are untouched.
- "KDE theming for free" is scoped honestly: Breeze palette/fonts come from the Qt platform
  theme; custom chips must bind colors explicitly (Kirigami/palette one-liners).
- The both-stacks rule carries its first recorded per-stack gate: `show numbers` and the
  answer surface answer honestly on X11 until the deferred X11 card lands.
- If the distro-PySide6 rule is ever violated by the venv tooling, the helper fails loudly
  at QML import (plugin version mismatch), not silently.

