---
id: decision-28
title: >-
  Two-screen proof is the VM_HEADS=2 guest; un-mirror same-EDID layouts via
  kscreen-doctor; x11 two-head exception recorded
date: '2026-12-14T00:38:00Z'
status: accepted
---
## Context

VS-76 moves the active window between screens through KWin's own global actions. The owner ruled
2026-12-13 that the host has no second monitor, so the live acceptance proof must come from the
test guest. First attempts on a VM_HEADS=2 boot showed both phrases routing and firing while the
window never moved: KWin 6.7 reports Number of Screens: 2 yet stacks both identical-EDID outputs
at 0,0 (automatic mirror placement), and every screen move is a silent no-op there. On the x11
stack a two-screen X layout is not reachable at all: rootless Xorg 21.1 binds both virtio GPUs as
sink-only providers and RRSetProviderOutputSource answers BadValue, so one X screen cannot span
two independent cards.

## Decision

The two-screen proof is the VM_HEADS=2 guest boot (scripts/vm.sh): one virtio GPU device per head
(virtio-vga id=main, virtio-gpu-pci id=secN) — the only topology on qemu 10.2 where every head is
connected and has a render node. Scenario b22_screen_move reads the device count from sysfs and
runs the move leg on a two-head boot, the idempotency leg on every single-head boot. Before moving
anything it forces a side-by-side layout with kscreen-doctor (session environment required) and
verifies the geometry through KWin's own supportInformation. The executor keeps the
_KDE_NEEDS_ACTIVE pre-check so a screen move without an active window is a loud refusal, not the
silent exit-0 drop the raw KWin actions would be. The x11 stack gets an exception (recorded, per
AGENTS #7): its acceptance is the single-output idempotency leg plus action-registration preflight
on a two-head boot; the pixel-move witness exists for kwin_wayland only until the owner's hardware
or a different VM topology allows more.

## Consequences

VM_HEADS stays default 1, so every other scenario boots exactly as before. The two-head boot is
cold-boot only (device tree differs from saved snapshots). Guest hand-edits of
kwinoutputconfig.json are worthless — KWin rewrites positions from the applied layout — the only
supported knob is kscreen-doctor at runtime. Future two-screen scenarios reuse b22's preflight
pattern (device count from sysfs, layout truth from supportInformation, ANSI-stripped tool output).
The x11 two-screen gap is test coverage, not a product gap: the daemon route is proven identical on
both stacks, and the KWin action itself is the same invokeShortcut call b16/b10 already prove
cross-stack. Full record: bench/results/vs76-two-screen-2026-12-14.md.

