---
id: decision-39
title: 'Config layers: tracked defaults file plus gitignored machine-local overlay'
date: '2026-12-19T02:22:00Z'
status: accepted
---
## Context

The owner's `linux-voice-access.toml` is tracked and is deliberately the
shipped default config — its tuning (engine, threads, paste gate, confirm
lane, denoise) is what every user should get. Exactly one key in it is not a
default: `[stt].models_dir`, which points at a volume under the owner's
username. One file cannot simultaneously be the shared default and a
machine's private settings; publishing it publicizes a personal path, and
stripping the line strips the owner's working machine.

## Decision

Two layers, owner ruling 2026-12-19:

1. `linux-voice-access.toml` (tracked) — the default config for everyone,
   machine-free. `[stt].models_dir` stays commented with an example.
2. `linux-voice-access.local.toml` (gitignored, optional) — machine-local
   overlay: this host's settings that must not ship. Naming follows the
   established `.local` idiom (git local config, `Makefile.local`).

`config.load_table` reads the resolved base file, then `<base>.local.toml`
next to it, merging the requested table key-wise and recursively (nested
tables like `atspi.aliases` merge key by key). The overlay never errors when
absent; `$LINUX_VOICE_ACCESS_CONFIG` still replaces the base wholesale, and
its overlay travels with the base's directory. The owner's volume path lives
only in his local file.

## Consequences

Cloning plus `fetch_models.sh` keeps every default intact; a machine with a
data volume adds a three-line local file. Packaging (VS-111) gets the same
shape: read-only defaults, per-user overlay. Nothing may commit machine
facts into the tracked file — the overlay is the single place they belong,
which also closes the VS-28 publish blocker.


