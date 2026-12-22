#!/usr/bin/env bash
# Guest side of the demo mic relay (VS-118), out-of-band tooling: run INSIDE
# the guest or pipe it in:
#
#     scripts/vm.sh ssh wayland 'bash -s' < scripts/shoot_guest_mic.sh
#
# Builds a virtual microphone from TCP bytes: a null sink fed by
# nc -> paplay (raw s16le 16 kHz mono), remapped to a clean source named
# `hostmic` and made the default, so the daemon's plain `pw-record` capture
# picks it up untouched. Runtime PipeWire modules only — nothing on disk, no
# snapshot content, nothing the e2e lane ever sees.
#
# Requires scripts/shoot_mic_relay.py (or the desktop's own listener) on
# 10.0.2.2:44100 as seen from the guest.
#
#   bash scripts/shoot_guest_mic.sh            # set up the virtual mic
#   bash scripts/shoot_guest_mic.sh teardown   # remove it again

set -euo pipefail

RELAY_HOST="${RELAY_HOST:-10.0.2.2}"
RELAY_PORT="${RELAY_PORT:-44100}"
SINK="vmic_sink"
SOURCE="hostmic"

teardown() {
  pkill -f "paplay .*device=$SINK" 2>/dev/null || true
  pactl unload-module "$(pactl list short modules |
    awk -v src="name=$SOURCE" '$0 ~ src {print $1}' || true)" 2>/dev/null || true
  pactl unload-module "$(pactl list short modules |
    awk -v sink="name=$SINK" '$0 ~ sink {print $1}' || true)" 2>/dev/null || true
  pactl list short sources
  echo "teardown done: default source $(pactl get-default-source)"
}
if [ "${1:-}" = teardown ]; then teardown; exit 0; fi

pactl unload-module "$(pactl list short modules |
  awk -v sink="name=$SINK" '$0 ~ sink {print $1}' || true)" 2>/dev/null || true
pactl unload-module "$(pactl list short modules |
  awk -v src="name=$SOURCE" '$0 ~ src {print $1}' || true)" 2>/dev/null || true
pkill -f "paplay .*device=$SINK" 2>/dev/null || true

pactl load-module module-null-sink "sink_name=$SINK" \
  "sink_properties=node.description=\"Demo mic relay sink\"" >/dev/null
pactl load-module module-remap-source "master=$SINK.monitor" \
  "source_name=$SOURCE" \
  "source_properties=node.description=\"Host microphone (relay)\"" >/dev/null

setsid nohup sh -c "nc '$RELAY_HOST' '$RELAY_PORT' |
  exec paplay --raw --rate=16000 --channels=1 --device=$SINK" \
  >/dev/null 2>&1 &

sleep 1
pactl set-default-source "$SOURCE"
pactl list short sources
echo "default source: $(pactl get-default-source)"
