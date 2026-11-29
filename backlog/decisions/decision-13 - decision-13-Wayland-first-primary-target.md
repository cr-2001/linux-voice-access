---
id: decision-13
title: 'decision-13: Wayland-first primary target'
date: '2026-11-29T05:06:00Z'
status: accepted
---
## Context

The host moved to Fedora 44 on 2026-11-29 and the owner's session came up on
Wayland. The VS-60 paste-gate fix (wl-copy floor 2.2.0) was verified live on
that Wayland session the same evening. Owner ruling, same evening: "This is
now a Wayland first software project. I'm running on Wayland now and your
primary test environment is Wayland."

## Decision

Wayland is the primary target and primary test environment: the VS-51 wayland
VM clone is the default bench, the owner's host session is the live drill, and
new work is designed on kwin_wayland first. X11 (kwin_x11) stays supported as
the secondary regression stack — decision-9's both-stacks rule is NOT
repealed; only the default stack flips. The delivery defaults follow the
stack: uinput keys backend + wl-clipboard text backend are the primary path;
xdotool/xclip become the fallback pair.

## Consequences

- VS-51 e2e matrix runs the wayland clone first; the marquee scenario is the
  Wayland cutover drill (already the plan) executed routinely, not deferred.
- Default-config work (delivery backend, activation, clipboard) must work on
  Wayland WITHOUT opt-in; X11-only behavior now needs a recorded exception
  (mirror of decision-9's rule, new direction).
- Guest facts pinned this night become load-bearing: sddm default
  DisplayServer=wayland; X11 session file is xsessions/plasmax11.desktop
  ("plasma.desktop" is the WAYLAND session on Fedora 43/44); rootless X11
  autologin needs DisplayServer=x11 in the guest.
- The decision-6 uaccess udev rule becomes the standard install step on both
  host and VM, not the cutover step.
