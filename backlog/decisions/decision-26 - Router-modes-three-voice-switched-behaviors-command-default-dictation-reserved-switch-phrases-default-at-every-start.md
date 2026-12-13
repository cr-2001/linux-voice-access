---
id: decision-26
title: >-
  Router modes: three voice-switched behaviors (command/default/dictation),
  reserved switch phrases, default at every start
date: '2026-12-13T09:49:00Z'
status: accepted
---
## Context

The router has one behavior: a map hit fires, a miss pastes as dictation.
The owner wants to browse hands-free knowing a mis-heard phrase can never
type anywhere, and to dictate freely knowing no map phrase can hijack the
text. Windows Voice Access reaches this with spoken mode names
(`commands mode` / `dictation mode`); the owner ruled (2026-12-13, VS-4.4)
for parity with three modes, each reachable by saying its name. The old
Super+V chord cycle idea (original VS-4.4) is dropped: voice is the switch.

## Decision

Three router modes, switched ONLY by the reserved map phrases
`command mode`, `default mode`, `dictation mode` (aliases
`switch to <name>`), recognized from every mode and never passed through
as text:

- `command mode`: a map miss is LOGGED ONLY - never typed, never pasted,
  no overview keystroke. The hands-free-browsing safety mode.
- `default mode`: the shipped route (hit fires, miss pastes) gets a name.
  It is also the mode at EVERY daemon start: a restart can never come up
  silent.
- `dictation mode`: the router is off; every utterance becomes literal
  text, map phrases and verb arguments included.

The switches are ordinary reviewed map rows (new action `mode`) so the
diff + SHA256SUMS bless keeps its teeth. `deliver()` intercepts the action
before every other route (daemon-owned state - `executors.run` raises on
it, so no router can fall through to `launch`); a switch takes a live
confirmation arm down; the live vosk gate routes only the switch phrases
while dictation mode holds, keeping the words as heard. The tray tooltip
names the current mode.

## Consequences

- A mis-heard phrase in command mode can reach no app; the refused miss is
  one event + one stderr line naming the mode, never the words (AGENTS #3).
- In dictation mode the map is text too: `page down` types its letters.
  Only the three names (six phrases) stay reserved, in every mode.
- The mode never survives a restart by design - startup default is the
  fail-safe the owner asked for.
- The vosk gate grammar must carry all six phrases' words; the live pilot
  (bench/results/vs44-pilot-2026-12-13.md) measured all switches decoding
  first pass on the wayland guest.

