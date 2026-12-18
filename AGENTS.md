# Agent Instructions — linux-voice-access

Project: local voice control plane for KDE Plasma on X11 (Fedora). Read
`docs/DESIGN.md`, the research record (`docs/voice-control-plan.md`), and the
build target (`docs/target-host.md`) before proposing architecture changes.

Tasks live on this repo's Backlog.md board (`backlog/`, ids `VS-N`, prefix from
the `voice-system` project name); use the `backlog` CLI, never hand-edit files
under `backlog/`. Work arrived from probe 2026-11-25 — every card
carries its origin id as a `from-HS-<id>` label.

## Non-negotiables

1. **FOSS:** open code AND open model weights (CC-BY acceptable; proprietary/cloud STT
   is out). The owner welcomes copyleft (GPL/AGPL); it is never an obstacle.
2. **No LLM in the execution path.** Voice → deterministic router (exact-phrase TOML)
   → executor. An LLM may assist offline authoring of the map, never runtime actions.
3. **Privacy invariants:** transcripts are never persisted, logged, or networked.
   Mic is muted outside active sessions (`wpctl`); tray shows live capture state.
4. **Least privilege:** X11 path stays root-free (xdotool/xclip/kdotool/kglobalaccel).
   Any new privilege (uinput, udev, input group) needs an explicit, recorded owner OK.
5. **Host safety:** this box runs a local LLM server on GPU; pin ASR to 4–8
   threads (`taskset`/`OMP_NUM_THREADS`) away from its cores.
6. **Hardware truth:** dev containers cannot reach the host; host facts come
   from owner-run one-liners, info collector scripts, or OS/DE docs. Verify, never assume
   (session type, devices, package presence).
7. **Wayland-first, both stacks:** Wayland is the primary target and primary
   test environment (decision-13, 2026-11-29 — the owner runs Fedora 44
   kwin_wayland). X11 (kwin_x11) stays the secondary regression stack; the
   Wayland porting effort remains closed (decision-9, 2026-11-27). Every new
   feature works under both kwin_wayland and kwin_x11, or ships per-stack
   implementations behind a stack gate (clipboard_tool()/delivery-backend
   pattern); X11-only needs a recorded exception; new features must not use
   pynput-style passive key listening. The Wayland cutover drill is the
   standing acceptance test and runs on the primary stack routinely.

## Working style

- **Default input mode is voice detection** (`[ptt].mode = "toggle"`: one press arms
  the mic, VAD segments each utterance, a second press disarms). Push-to-talk (`hold`)
  is DEPRECATED: decision-7 retires it entirely at the end of the Wayland migration
  (toggle-only end state; Windows VA and macOS Voice Control set that parity model).
  Tests, docs and bug triage assume voice detection only; do not add new
  push-to-talk behavior, because the retirement card tracks removal of what remains.
- Bench-first: engine/routing decisions require on-box numbers (`bench/`), not leaderboards.
- Boring design: stdlib-first Python 3.14, single daemon process, TOML config, no frameworks.
- Every command-map change is reviewable like an outbox script (diff + rationale).
- Keep `docs/DESIGN.md` current when decisions change. No document or source file
  carries a changelog: history lives in git, decision records in the backlog.
- **Pilot real before scripting:** a VM-verified feature gets a real-daemon pilot in
  the guest (real clicks, screenshots read back) before it gets a `tests/e2e/`
  scenario; the scripted both-stack run stays the acceptance bar. Doctrine:
  `docs/VM-PLAYBOOK.md` §Feature-test doctrine.
- **Listener lanes self-report:** any lane whose failure mode is silence (D-Bus
  signal subscription, event pump) logs registration accepted, first event seen,
  and a no-event timeout. The VS-49 logging rule covers absence too: a lane that
  receives no event must log that (decision-18 lesson, 2026-12-08).
- **Step with a debugger when state beats prints:** if the question is "what state
  does this run have that the working one does not", put identical breakpoints in
  the working and the failing path and step (`breakpoint()` over a guest ssh pty,
  debugpy attach, gdb for native crashes) instead of adding another round of
  logging. "Did the message arrive at all?" is bus/socket observation
  (`dbus-monitor`), not stepping: the loop blocks while frames do or don't land.
  Debugger scaffolding stays out of the committed tree.

## Scope discipline

Dictation tools (vocalinux, voxd, Dictee) and grid engines (neru) are reference/donor
code — read freely, respect licenses (AGPL: read OK, linking requires the same license),
do not fork them into the daemon.

<!-- BACKLOG.MD GUIDELINES START -->
<!-- backlog.md-instructions-version: 1.55.3 -->
<CRITICAL_INSTRUCTION>

## Backlog.md Workflow

This project uses Backlog.md for task and project management.

**At the beginning of each conversation in this project, run `backlog instructions overview` before answering or taking action. Re-read it only if you have not read it yet in the current conversation.**

Use the overview to decide whether to search, read, create, or update Backlog tasks.

Before task lifecycle actions, read the matching detailed guide:
- `backlog instructions task-creation` before creating or splitting tasks
- `backlog instructions task-execution` before planning, changing status or assignee, adding a plan or implementation notes, or implementing task work
- `backlog instructions task-finalization` before checking acceptance criteria, writing final summaries, or moving tasks to terminal statuses

Use `backlog <command> --help` before running unfamiliar commands. Help shows options, fields, and examples.

Do not edit Backlog task, draft, document, decision, or milestone markdown files directly. Use the `backlog` CLI so metadata, relationships, and history stay consistent.

</CRITICAL_INSTRUCTION>
<!-- BACKLOG.MD GUIDELINES END -->
