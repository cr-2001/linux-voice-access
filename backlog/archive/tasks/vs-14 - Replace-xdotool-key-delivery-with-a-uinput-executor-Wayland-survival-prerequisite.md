---
id: VS-14
title: >-
  Replace xdotool key delivery with a uinput executor (Wayland survival
  prerequisite)
status: Done
assignee:
  - '@agent'
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-26T20:37:00Z'
labels:
  - from-HS-162
milestone: m-2
dependencies: []
priority: high
ordinal: 222000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want voicectl to inject keystrokes through a uinput virtual keyboard instead of xdotool so every key command keeps working when Plasma moves to Wayland. Evidence + full mechanics: docs/research/wayland-voice-control-feasibility-2026-11-25.md (xdotool = X11 XTEST, dead under Wayland; uinput is the only compositor-agnostic injector; PTT lane already runs uinput, same permission door). Scope: new executor in src/voicectl/executors.py (keys target -> uinput key events incl. chords Alt+Left etc.); keep xdotool as config-selectable fallback for X11; keep kdotool for KDE shortcut actions (unchanged - kdotool does KDE shortcuts + window ops, never keys). Verify keysym-to-keycode table incl. media keys (play/pause currently ride xdotool). Acceptance: all 15 phrases fire under X11 as today (live pass), unit tests for the keycode table, config key delivery.backend = xdotool|uinput, replay + suite unchanged, docs updated incl. uinput udev/group requirement (HS-161 lock-screen gate becomes MORE important once injection is universal - cross-ref).

---
Migrated from probe HS-162 2026-11-25 (plan HS-176). Original created 2026-11-25T02:26:00Z, last updated None.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Correction + scope ruling 2026-11-26 (owner conversation). (1) The description claim "PTT lane already runs uinput, same permission door" is FALSE for shipped code: ptt.py:6 shows the live PTT/toggle listener is a passive pynput X11 (python-xlib/XRecord) read of the Pause key - no evdev, no uinput, no swallow. That line described the planned B5 hardware lane, not the host. (2) Consequence: under Plasma Wayland the activation lane is ALSO dead (pynput is blind to native Wayland key events), not just key injection. Full-system Wayland survival needs BOTH device doors: /dev/input/event* read for activation, /dev/uinput write for injection. (3) OWNER RULING (2026-11-26): the migration must leave the entire system working on Wayland, explicitly including the PTT/voice-detection toggle keybind. Open design decision to settle before implementation: activation route = evdev read of the key (opens the machine-wide keylog door) vs binding the key in Plasma itself via kglobalaccel to a voicectl CLI/D-Bus call (needs NO device permission; matches research rec 5 "prefer D-Bus-service actions"; Handy documents the same workaround). (4) Stale count: AC says "all 15 phrases"; grammar/commands.toml currently has 25 action=keys commands.

OWNER OK 2026-11-26 (AGENTS.md #4 recorded): uinput delivery route selected. Permission mechanism = uaccess tag only: one rule file /etc/udev/rules.d/99-voicectl-uinput.rules ("KERNEL==\"uinput\", TAG+=\"uaccess\"") + /etc/modules-load.d/voicectl-uinput.conf; grant follows the active console seat, revoked on logout/seat change. REJECTED for this deployment: input-group membership (machine-wide keylog + inject grant), private-group pinning. NOT granted: /dev/input/event* read — the activation-lane decision (evdev read vs kglobalaccel-bound toggle) stays open per earlier note and does not block the keys executor. Installer: scripts/install-uinput-rule.sh (idempotent, root, prints resulting ACL; run once on the host; no user/group changes).

Activation-route decision RESOLVED 2026-11-26 (owner, decision-6 item 2): Pause becomes a KDE global shortcut (kglobalaccel) to a voicectl toggle entry point - new card created under m-0. Hold-mode push-to-talk on Plasma 6 is impossible via shortcuts, now with evidence: kglobalaccel/custom shortcuts fire on activation (press edge) only; KWin filters auto-repeat (KeyboardKeyState::Repeated) out of shortcut processing (src/keyboard_input.cpp), and the official KWin 6.0 scripting API page lists NO key-press/release signals (the KWin5-era inputDevice/readInput API did not survive into 6) - so not even a KWin script can detect release. Only clean press+release sources: evdev read (rejected - keylog door), HID pedal (B5, uaccess upstream - VS-4.2), InputCapture portal (future, watch). DoD3 decision entry exists: decision-6 (also records the uaccess grant, clipboard switch, no-screen-capture rulings).

Implemented 2026-11-26 (subagent UinputExecutor + central verify), headless-proven. src/voicectl/uinput.py: stdlib-ctypes uinput virtual keyboard — KEYCODES (91 entries, xdotool keysym-compatible, cited to linux/input-event-codes.h; contract digit/F11/F12 codes corrected by subagent against the header — digits are 2..11, F11/F12 are 87/88), key_syms() fail-loud, VirtualKeyboard (uaccess error messages name scripts/install-uinput-rule.sh, for_fd pipe seam, idempotent close). executors: BACKENDS + delivery_backend validator, keys path branches on backend (uinput = zero subprocess), kde/launch byte-identical; available() keys-probe follows backend. daemon: delivery_backend() reader, unknown value = exit 2 (live-proven), uinput startup probe fails exit 1 naming installer (live-proven in /dev/uinput-less container), keyboard closed on teardown, make_deliver trailing defaults keep every existing caller. [delivery].backend default xdotool until the host runs the installer; flip at Wayland cutover (DESIGN changelog). Tests: NEW test_uinput.py (46 checks incl. live-map coverage of all 29 chords, pipe-fd byte-exact Alt+Left stream, reverse modifier release) + test_executors t_backends; full 17-file suite green (debugwire stubs migrated to **kw). DoD: #1 plain-script suite (repo convention, no pytest); #2 N/A no perf claim; #3 decision-6 already records uinput+uaccess; #4 DESIGN updated. OWNER PENDING: host drill = sudo scripts/install-uinput-rule.sh, backend = "uinput", all key phrases fire under X11 as today, lock-guard still refuses; then diff review + commit.

Host drill round 1 found a real bug: device-description write() hit the kernel legacy path, which rejects any write whose length != its CURRENT sizeof(struct uinput_user_dev) (that struct grew with ABS_CNT on newer kernels) — the combined try/except mislabeled it as "UI_DEV_CREATE failed". Fixed (drivers/input/misc/uinput.c master: uinput_setup_device_legacy count check): setup now uses the UI_DEV_SETUP ioctl (0x405C5503, struct uinput_setup, size-stable 92 B, documented since 2.6.23), register/setup/create split with honest phase naming, EV_SYN evbit registration dropped (kernel stamps SYN itself). test_uinput size-record check now asserts the 92-byte _UinputSetup; all affected suites re-run green.

Host drill round 2 (identical EINVAL after the UI_DEV_SETUP fix): root cause = legacy ioctl numbers. include/uapi/linux/uinput.h master: UINPUT_IOCTL_BASE is "U" (0x55), UI_DEV_CREATE=_IO(0x55,1)=0x5501, DESTROY=0x5502; the 0xAE01/0xAE02 constants in userspace examples are the pre-2.6.23 base and the current uinput_ioctl_handler has NO compat for them - it falls through to a bare -EINVAL (drivers/input/misc/uinput.c end of handler). Fixed: 0x5501/0x5502 + all five numbers pinned by new t_ioctl_sequence (records the full fake ioctl sequence: EVBIT, N x KEYBIT, SETUP, CREATE, and asserts the hex values). Logging per owner prompt: per-phase failure names the exact ioctl + errno text via _fail(); daemon prints "keys backend uinput: virtual keyboard ... created on /dev/uinput" on success - the line doubles as proof the uinput-aware build really started (rules out stale-code ambiguity for good). test_uinput green (sequence pinned), executors/debugwire green.

HOST ACCEPTANCE PASSED 2026-11-26 (owner debug session-20261126T203237, synced capture inspected): deliver events show kde route (kwin/Overview), uinput bare key (Escape), uinput MODIFIER CHORD (Ctrl+Tab x3), and paste lane, zero error fields — uinput creation line confirmed by owner ("actually working now"). Lock-guard needs no re-drill: VS-13 refusal happens in deliver() BEFORE the backend branch (pinned by test_lockgate). Card ready: owner diff review + commit OK pending.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Key delivery on the `keys` executor now runs through a stdlib-ctypes uinput virtual keyboard when [delivery].backend = "uinput" (set in the live config; default remains xdotool until the Wayland cutover). Host acceptance passed 2026-11-26: debug session shows kde/paste lanes untouched and uinput firing bare keys + Ctrl+Tab chords with zero errors. Two host-drill bugs fixed en route: legacy struct-write setup (kernel sizeof trap) replaced by UI_DEV_SETUP ioctl; pre-2.6.23 0xAE01/0xAE02 ioctl numbers replaced by the current 0x5501/0x5502 (no compat in modern kernels). Logging now names the failing ioctl+errno per phase and logs device creation. 17/17 suites green incl. new test_uinput (live-map keytable coverage, byte-exact event stream, pinned ioctl sequence).
<!-- SECTION:FINAL_SUMMARY:END -->
