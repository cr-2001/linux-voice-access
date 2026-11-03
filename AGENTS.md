# Agent Instructions — voicectl

Project: local voice control plane for KDE Plasma on X11 (Fedora). Read
`docs/DESIGN.md` and the research record
(`../probe/docs/voice-control-plan.md`) before proposing architecture changes.

## Non-negotiables

1. **FOSS:** open code AND open model weights (CC-BY acceptable; proprietary/cloud STT
   is out). Copyleft (GPL/AGPL) is welcomed by the owner, never an obstacle.
2. **No LLM in the execution path.** Voice → deterministic router (exact-phrase TOML)
   → executor. An LLM may assist offline authoring of the map, never runtime actions.
3. **Privacy invariants:** transcripts are never persisted, logged, or networked.
   Mic is muted outside active sessions (`wpctl`); tray shows live capture state.
4. **Least privilege:** X11 path stays root-free (xdotool/xclip/kdotool/kglobalaccel).
   Any new privilege (uinput, udev, input group) needs an explicit, recorded owner OK.
5. **Host safety:** this box runs a local LLM server (Strata) on GPU; pin ASR to 4–8
   threads (`taskset`/`OMP_NUM_THREADS`) away from its cores. Never touch `/project/strata*`.
6. **No commits without the owner's explicit permission.** Stage; ask.
7. **Hardware truth:** the host is not reachable from dev containers; host facts come
   from owner-run one-liners or `../probe/inbox/` collections. Verify, never assume
   (session type, devices, package presence).

## Working style

- Bench-first: engine/routing decisions require on-box numbers (`bench/`), not leaderboards.
- Boring design: stdlib-first Python 3.14, single daemon process, TOML config, no frameworks.
- Every command-map change is reviewable like an outbox script (diff + rationale).
- Keep `docs/DESIGN.md` current when decisions change; log decisions in its changelog.

## Scope discipline

Dictation tools (vocalinux, voxd, Dictee) and grid engines (neru) are reference/donor
code — read freely, respect licenses (AGPL: read OK, linking requires the same license),
do not fork them into the daemon.
