---
id: decision-42
title: Demo shoot audio via host-booted QEMU PipeWire (VM_AUDIO=1)
date: '2026-12-22T03:37:00Z'
status: accepted
---
## Context

The VS-118 demo video needed the real loop on camera: spoken words must enter
the Wayland guest's microphone and guest audio must be recordable, while the
e2e lane keeps its audio-free, byte-identical default boot and untouched
snapshots. The container cannot reach host audio devices, and the guest's
Cloud Base kernel ships without the sound driver packages, so an
audio-flagged boot alone initially produced no sound card.

## Decision

Shoots run from a host-booted guest with the audio flag:
`VM_AUDIO=1 ./scripts/vm.sh up wayland`, which adds a QEMU PipeWire audio
backend (`-audiodev pipewire` + ICH9 HDA duplex): the guest microphone is the
host microphone, and guest playback lands on the host speakers straight into
the recorder's desktop-audio track. Default boots stay audio-free with an
identical command line for the e2e lane. The boot now verifies its own
promise by checking `/sys/class/sound` inside the guest and fails loudly.
The missing `kernel-modules` packages are installed on the shoot clone's disk
at runtime only — inert for audio-free boots and rolled back by an e2e
snapshot revert — and `scripts/shoot_prepare_guest.py` re-establishes all
runtime state (driver, mic default, overlay, widget, fixtures, daemon) after
every fresh boot.

## Consequences

+ Shoot sessions must carry the `VM_AUDIO=1` prefix on both `down` and `up`;
  forgetting it now fails loudly instead of producing a mute desktop.
+ After every fresh boot the prep pass must run before recording (~30 s,
  idempotent); the panel widget step must precede daemon start because the
  plasmashell restart orphans the tray.
+ Recording is host-side (OBS): mic + desktop audio, optionally on separate
  tracks; the container's TCP mic relay (scripts/shoot_mic_relay.py) stays as
  a container-mode fallback and must never be used while real speech is
  recorded.
+ e2e purity holds: the audio device exists only in flagged boots, snapshots
  are untouched, and the default boot was regression-verified byte-identical.


