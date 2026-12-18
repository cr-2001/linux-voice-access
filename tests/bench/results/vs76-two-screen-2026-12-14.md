# VS-76 two-screen guest harness and two-head pilot (2026-12-14)

Owner ruling 2026-12-13: the host has no second monitor, so the live proof
for `window to next/previous screen` is a two-output test guest. This file
records how that guest is built, what it proved, and the one wall found.
The scripted acceptance is `tests/e2e/scenarios/b22_screen_move.py`.

## Booting two real heads (scripts/vm.sh VM_HEADS=2)

Working device pair on qemu 10.2.2 (`-vga none -device virtio-vga,id=main
-device virtio-gpu-pci,id=sec2`): each device brings its own connected
head 0 and its own renderD, so KWin sees two cards. Alternatives measured
dead first: a virtio device's secondary heads never connect (each device
enables only head 0 of its own bitmask, and `dpy_set_ui_info` — the call
that would enable more — is only sent by GTK/SDL display backends; the
guest VNC is single-console on 10.2.2), and a secondary bochs VGA connects
but has no renderD, which makes KWin skip the card ("Failed to open drm
node" for every attempt). `VM_HEADS` defaults to 1 and keeps the legacy
`-vga virtio` boot byte-identical; heads>1 cold-boots (a snapshot saved
with one head cannot loadvm a different device tree). In the guest the
mode selector is the count of virtio-gpu PCI devices (0x1af4:0x1050) in
sysfs — the cloud image has no lspci.

## The mirror trap (this is why the move was a no-op for a day)

Two outputs with identical EDIDs get KWin 6.7's automatic placement, which
STACKS both screens at 0,0,1280x800 — `Number of Screens: 2` while every
screen move is a silent no-op. `kscreen-doctor
output.Virtual-2.position.1280,0 output.Virtual-1.position.0,0` applies a
side-by-side layout at runtime, verified by reading the geometry back from
`org.kde.KWin /KWin org.kde.KWin.supportInformation`. Two facts that cost
time: kscreen-doctor SIGABRTs on the xcb platform plugin unless the session
environment (`WAYLAND_DISPLAY` in, i.e. the harness `env_pre`) is present —
the earlier "rc=134, unusable" note was only that — and it colorizes its
output. Hand-editing `~/.config/kwinoutputconfig.json` does not survive:
KWin rewrites positions from the applied runtime layout at boot.

## Results (b22 picks its leg from the boot's device count)

| run | stack | heads | verdict | evidence |
|---|---|---|---|---|
| b22_screen_move-20261214T002506 | wayland | 2 | PASS | move trail + per-head dumps |
| b22_screen_move-20261214T002634 | wayland | 1 | PASS | phrases fire, geometry fixed |
| b22_screen_move-20261214T002957 | x11 | 2 | FAIL at preflight | Xorg wall, below |
| b22_screen_move-20261214T003245 | x11 | 1 | PASS | phrases fire, geometry fixed |

Two-head wayland (AC#3): the fixture konsole parked at (300,200);
`window to next screen` moved it to (1580,171) inside the screen-2
rectangle, and `window to previous screen` returned it to (300,200). The
daemon logged both routes (`command '...' -> kde kwin/Window to Next|
Previous Screen`), the identity wire cached both hops, and per-console QMP
screendumps (`vm/qmp.py shot <file> <device>`, device `main`/`sec2`) show
the VS76MOVE window absent from head 0 and present on head 1 — bytes
768143 vs 262986, read back and looked at. Single-output boots (AC#4):
both phrases fire the pinned action, nothing moves, no executor error.

## The X11 wall (two-head proof is impossible on this VM)

Rootless Xorg 21.1 binds both virtio cards — `xrandr --listproviders` shows
two modesetting providers, each with its own CRTC — but refuses to merge
them into one X screen: `xrandr --setprovideroutputsource 1 0` answers
BadValue on `RRSetProviderOutputSource` (both providers are sink-only; X
has no path for two independent master GPUs in one screen). So the X11
2-head boot cannot present a two-screen layout at all, and the failure is
in the harness stack, not in linux-voice-access: on the same 2-head x11 boot the
preflight confirmed kwin_x11 registers both screen actions, and the
single-head leg proves the whole daemon route on that stack. The two-head
pixel proof exists for wayland only; the per-stack exception is recorded
on the VS-76 card for owner acceptance.

## Reuse

`b22_screen_move` runs against any boot and never changes other scenarios'
state: single-head stays the default boot for everything else, and only an
explicit `VM_HEADS=2` boot opts into the two-head leg. The x11 branch of
`extend_layout` (provider link + `--right-of`) is written and stands ready
if a future topology can actually link.
