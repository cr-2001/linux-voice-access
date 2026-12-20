---
id: decision-41
title: >-
  Caption surfaces: Plasma widget plus layer-shell toasts on one daemon status
  API
date: '2026-12-20T10:48:00Z'
status: accepted
---
## Context

VS-74 (Windows Voice Access parity, owner request 2026-12-10): capture state,
the outcome of each utterance, and failed pastes must be visible on the desktop.
Today the daemon signals state only through the tray icon, spd-say, and
notifications, and never shows a transcript; a mishear or a skipped paste stays
invisible. Candidate placements (the card's AC-4 comparison): a Plasma plasmoid
(native theming and placement, KDE-only, install step, plasmoid-API churn risk)
against a standalone layer-shell strip (works under kwin_wayland, wlroots
compositors, and — as a plain Qt window — kwin_x11, reuses the decision-21
overlay helper, fixed position, self-painted theme). Incumbents: Windows docks a
permanent top bar with mic state, live transcription, command status, and mode
labels; macOS owns state in the menu bar and shows only a transient
"last command" banner. Neither live partial transcription (our shipped engine is
non-streaming) nor screen capture is available here.

## Decision

Ship both surfaces at once, fed by ONE new daemon-side session-bus status API
(events: capture state, router mode, per-segment outcome). Surfaces stay thin
consumers; the daemon carries no per-surface code.

Overlay surface (macOS model), inside VS-74: a transient toast, top-center of
the primary screen, ~3 s, showing only commands (the matched canonical phrase)
— never dictation, never pasted text, no mode indicator. Gated by a config flag
that defaults OFF. The existing VS-88 mode/mic/failure toasts keep their current
behavior; the flag gates only the new command toasts.

Plasma widget (Windows model), child card VS-74.1: a plasmoid in the user's
panel (position entirely the user's), showing the mic/capture state icon, the
current router mode, and the last delineated segment's canonical text — command
or paste attempt, whatever the outcome — persisting until replaced, one line,
ellipsized, fixed width set in the widget's own settings dialog. It has no
daemon-side config concerns: it subscribes to the bus. A user-level
`scripts/install-plasmoid.sh` (no root) is the documented install path in the
KDE install section.

Paste attempts: the shipped config runs `paste_gate = "off"` (weak app support
made gate-based refusals impractical — owner ruling 2026-12-20), so there is no
refusal lane and no refusal naming. The display rule replaces AC-3's refusal
wording: every paste attempt shows its segment on the widget regardless of
outcome, as the last-segment text.

No live partial transcripts on either surface until a streaming engine lands
(B4). Privacy ruling (satisfies AC-5): the owner accepts transcripts being
visible on screen, in screenshots, and to shoulder-surfing — "anyone who can see
my screen can hear me talking"; captions therefore need no separate opt-in, and
the widget default shows them.

## Consequences

The daemon gains one D-Bus interface whose contract is the single investment;
the two surfaces cannot drift from each other because neither computes anything.
The overlay stays the desktop-agnostic path (KWin, wlroots via layer-shell,
X11 and GNOME via the plain-window fallback) and satisfies the both-stacks rule
with the toast machinery already shipped. The plasmoid takes on the risks the
comparison named — Plasma API churn, an install step at odds with the
"load-from-repo, install nothing" KWin-script doctrine, and a QML-to-D-Bus
mechanism that needs a guest spike — accepted deliberately, isolated in VS-74.1.
Command toasts default off, so the default Wayland desktop sees no new visual;
KDE users who want the Windows-style bar get it from the widget plus a top
panel. AC-3 of VS-74 is judged by the paste-attempt rule, not a refusal lane.
Transcripts appear on the bus (session bus, same user, machine-local) and in
panel text: accepted per the ruling above; nothing is logged or persisted
anywhere.

