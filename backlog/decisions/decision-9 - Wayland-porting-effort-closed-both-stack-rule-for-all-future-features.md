---
id: decision-9
title: Wayland porting effort closed; both-stack rule for all future features
date: '2026-11-27T02:45:00Z'
status: accepted
---
## Context

The Wayland migration (decision-6) was implemented piecewise and is now
code-complete: bound activation (VS-33 + tray VS-38), uinput key delivery
(VS-14, live on the host's X11 config already), session-aware clipboard
(VS-32, wl-clipboard installed on the host), KWin-script app identity
(VS-36), stack-agnostic lockgate/tray/audio/kde-lanes. Owner stays on X11
indefinitely; the cutover drill (Wayland-session acceptance, bug filing)
is deferred with no planned date. wl-clipboard is installed; the
uaccess rule is installed.

## Decision

The Wayland PORTING effort is closed — no further proactive porting work.
From today, every new feature must either work identically under both
kwin_x11 and kwin_wayland, or ship explicit per-stack implementations
behind a stack gate (the clipboard_tool()/delivery-backend pattern).
"X11-only" is no longer an accepted end state for a shipped feature; any
accepted X11-only exception needs a card note saying why. The deferred
cutover drill remains the standing acceptance test whenever the host
moves to Wayland: run it, file bugs, that is the residual work.

## Consequences

+ Review filter for every future card: "which stack door does this use?"
  pynput-style passive listening is banned for new features (bound
  activation + tray + CLI + future voice phrases are the trigger doors);
  X-only tooling needs a Wayland sibling or a gate with a visible message.
+ Deferred cutover carries small drift risk: Plasma upgrades between now
  and the flip may change behavior that was verified only on X11 — the
  drill catches it, bugs land as cards.
+ Parked lanes that need Wayland-specific plumbing (VS-8 screenshot
  portal, VS-35 hotword privacy ruling) stay parked; the rule does not
  un-park them.

