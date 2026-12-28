# Feature parity: Linux Voice Access vs Windows Voice Access vs macOS Voice Control

This document compares capabilities across the three desktop voice-control
systems. It answers one question: **what can each system do that the others
cannot?** It does not repeat how any command is phrased — the
[command reference](manual/commands.md) generated from
[`grammar/commands.toml`](../grammar/commands.toml) is the single source of
truth for Linux Voice Access commands.

Legend: ✅ works today on KDE Plasma (Wayland and X11) ·
❌ deliberate non-goal, explained below · ⏳ open, tracked by the card id ·
— the vendor does not offer it.

## Core voice control

| Capability | Linux Voice Access | Windows Voice Access | macOS Voice Control |
|---|---|---|---|
| Command + dictation in one mic stream | ✅ | ✅ | ✅ |
| Explicit command / dictation modes | ✅ | ✅ | ✅ |
| Wake phrase sleep state | ✅ | ✅ | ✅ |
| Named element targeting | ✅ | ✅ | ✅ |
| Numbered overlay on all clickables | ✅ | ✅ | ✅ |
| Multi-match disambiguation card | ✅ | ✅ | ✅ |
| App launch by name | ✅ | ✅ | ✅ |
| Per-app command scoping + audited plain-text command map | ✅ | — | — |
| Destructive-action confirmation before firing | ✅ | — | — |

## Mouse and pointer

| Capability | Linux Voice Access | Windows Voice Access | macOS Voice Control |
|---|---|---|---|
| Grid overlay to click any screen point | ✅ drill by number, pointer hovers each level, intentional left/right/middle click at any level, pointer restored | ✅ moves the pointer | ✅ acts on the named cell |
| Right click | ✅ on names, numbers, and grid zones | ✅ | ✅ |
| Middle click | ✅ real button event: background tab in Firefox, new tab in Dolphin | ✅ | ✅ |
| Double / triple click | ❌ | ✅ | ✅ |
| Wheel scroll commands | ❌ (`page up`/`page down` and `go up`-style arrow aliases cover reading flow) | ✅ | ✅ |
| Free pointer motion ("move mouse left ten") | ❌ (the grid reaches any point in two numbers) | ✅ | — |
| Voice drag & drop | ❌ | ✅ | ✅ |

Some types of mouse inputs aren't currently implemented for simplicity.
Single click is the norm on a Linux desktop, and other features such as
the grid, select and enter suffice for most of the scenarios these inputs
would cover. However, if the community wants these features Issues and PRs
are welcome, and implementation shouldn't be difficult.

## Text editing and dictation

| Capability | Linux Voice Access | Windows Voice Access | macOS Voice Control |
|---|---|---|---|
| Select / delete / copy / paste / undo grammar | ✅ macro-safe keyboard grammar, word/line/paragraph | ✅ | ✅ |
| Punctuation as spoken words | ✅ | ✅ | ✅ |
| Repeat counts ("up ten") | ✅ `repeatable` map rows take a trailing count, to 50 | ✅ | ✅ |
| Numbered text selection overlays | — (macro grammar covers the same work) | — | ✅ |

## Windows, desktops, system

| Capability | Linux Voice Access | Windows Voice Access | macOS Voice Control |
|---|---|---|---|
| Minimize / maximize / close / switch | ✅ with per-app key variants (terminals get their own scroll keys) | ✅ | ✅ |
| Snap to halves / corners | ✅ | ✅ | ✅ |
| Virtual desktops / overview | ✅ | ⏳ task view only | ✅ |
| Taskbar / panel targeting by voice | ❌ (always-resolved taskbar targets would pollute the numbers/names overlay; "open <app>", "switch to <name>", and the pick card already cover the reach — macOS proves per-surface commands are unnecessary) | ✅ | — |
| Numbered window thumbnails for switching | ❌ (retired not-planned 2026-12-27: "switch to <name>" + pick card + cycle + grid already cover window interaction) | ✅ | — |

## Trust and privacy

| Capability | Linux Voice Access | Windows Voice Access | macOS Voice Control |
|---|---|---|---|
| Fully local processing, no accounts, no telemetry path | ✅ | — cloud option | — cloud services |
| Runs CPU-only, no root, one user daemon | ✅ | OS service | OS service |

## Where each system still leads

**Windows Voice Access:** double/triple click, wheel scroll, drag, taskbar
commands, and numbered window thumbnails (all accepted as non-goals above).

**macOS Voice Control:** numbered overlays over editable text — not tracked;
a feature request would be weighed against the macro grammar that already
covers word, line, and paragraph selection.

Last verified against vendor documentation 2026-12-26. This page records
verdicts only; when behavior changes, update the command map and the command
reference first, then the row here.
