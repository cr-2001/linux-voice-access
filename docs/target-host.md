# Target host — the platform linux-voice-access is built and verified against

Frozen snapshot, 2026-11-25. This is the minimal subset of host facts that change how
linux-voice-access is built, installed, and verified. The host-of-record for everything else
(storage, VPN, backups, other workloads) stays in `../probe/docs/host-profile.md`.
Full capture-path details from the STT bench: `bench/results/hostfacts.md` (2026-11-22).

## OS and desktop

| Fact | Value | As of |
|---|---|---|
| OS | Fedora 43 (KDE Plasma Desktop Edition) | 2026-11-03 collection |
| Session | **X11 (Xorg)** — `XDG_SESSION_TYPE=x11` verified by probe | 2026-11-22 |
| Compositor | kwin X11; Overview effect detectable via `qdbus org.kde.KWin /Effects …activeEffects` containing `overview` | 2026-11-25 |

X11 is a hard dependency of the current executor stack (xdotool / pynput / xclip /
kdotool / KGlobalAccel-over-DBus). Wayland breaks every delivery path — see VS board
card VS-3.21 (`from-HS-162`, uinput executor).

## Audio

- PipeWire + WirePlumber; capture path is `pw-record` at 16 kHz mono (2026-11-22).
- Default capture source: `USB Microphone Analog Stereo` (owner's bench mic, vol 71%);
  onboard ALC897 analog source exists but is MUTED (2026-11-22).
- Mic gating uses `wpctl` (mute outside active sessions — privacy invariant).

## Input and accessibility facts proven on this box

- Voice-detection key: `Pause` (press to start, press to stop); xdotool, xclip, kdotool present and working (2026-11-23, VS-3.1).
- Konsole ignores `Ctrl+V`; per-app paste chord `Ctrl+Shift+V` seeded (2026-11-23).
- AT-SPI registry is NOT running by default, `QT_ACCESSIBILITY` unset; system `pyatspi`
  imports fine; `qdbus` absent from a plain shell PATH (2026-11-22) — the VS-6 menu-command
  card must start the registry first.

## Toolchain verified for the daemon + bench

- Host venv built with `setup_env.sh` → SETUP OK: Python 3.14.10, all 7 wheels,
  all 6 model sets, 5-engine import report all-OK (2026-11-23).
- Engine: `parakeet-unified-en-0.6b` int8, CPU, sherpa-onnx (bench decision, 2026-11-23).

## Resource contract (co-tenancy)

- Machine (recommendation, not a hard requirement): any x86-64 Fedora KDE desktop
  fast enough to run int8 Parakeet near real time on CPU (observed well under 0.1
  real-time factor on a current 8-core desktop); weaker or older hardware may well
  work — benchmark before adopting. Dev VMs: ~32 GiB free RAM with KVM enabled.
- ASR must stay pinned to 4–8 threads away from the LLM server's cores
  (`[stt].threads` + optional `cpus`, decision-322; AGENTS.md #5).
- RAM headroom with the local LLM engine up is tens of GiB with swap active —
  keep new models small and measure before adding resident memory.

## What is deliberately NOT here

Storage layout, network/VPN, backup drives, GPU details beyond the co-tenancy rule, and
security posture: irrelevant to building linux-voice-access, owned by the probe docs.
