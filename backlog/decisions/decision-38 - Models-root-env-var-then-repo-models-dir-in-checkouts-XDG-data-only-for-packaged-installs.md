---
id: decision-38
title: >-
  Models root: env var, then repo models dir in checkouts, XDG data only for
  packaged installs
date: '2026-12-18T23:56:00Z'
status: accepted
---
## Context

Model resolution began as an owner-machine convention: the ASR weights live on a
second volume, so `resolve_offload()` probed `/run/media/$USER/offload` and fell
back to the literal `/offload/voicectl`. The same three-branch probe was
re-implemented in four places (runtime, fetch_models.sh, setup_env.sh, vm.sh),
and the fallback path carried the pre-rename package name. A new user cannot
reproduce any of it, and the concept leaked into e2e, host-facts and docs.
Owner taste (2026-12-18): a cloned program must not write outside the folder it
was cloned into; home-dir data dirs belong to package installs. Ecosystem
precedent splits the same way: whisper.cpp and ComfyUI keep `models/` inside the
checkout; Ollama, Speech Note and Hugging Face use per-user data dirs because
they arrive through a package manager.

## Decision

One resolver, `models_dir()` in `stt/engines.py`, resolution order
(amended same day — owner ruling: a path belongs in the config file, not the
environment; an env var is acceptable only where a flag must reach a headless
guest):

1. `$LINUX_VOICE_ACCESS_MODELS` when set — the automation override only (VM
   guests via systemd `--setenv`, CI). Not the user-facing knob.
2. `[stt].models_dir` in `linux-voice-access.toml` — the user-facing key for a
   data volume. Absolute path required (after `~-expansion`); relative is a
   startup error.
3. `<repo>/models/` when running from a git checkout (walk-up from the package
   dir for `pyproject.toml`, never from cwd). The directory is gitignored except
   the tracked `models/SHA256SUMS` audit file.
4. `$XDG_DATA_HOME/linux-voice-access/models` otherwise — the read-only,
   packaged install case (VS-111 territory).

Scripts get the path from `python -m linux_voice_access.stt --print-models-dir`;
the probing is deleted. No compatibility shim for the old paths.

## Consequences

A clone plus `fetch_models.sh` needs no home-dir writes and no questions; the
owner's volume becomes a one-line env var, not a code path. Machine-local freedom
stays: the dev container maps the staged weights back in through gitignored
symlinks under `models/`. The XDG tier only ever activates for installs that
cannot write to their tree, so VS-111 packaging inherits a sane default. The 9p
model share is now named `linux-voice-access-models` end to end; guests using the
old tag need the updated `vm.sh`.

