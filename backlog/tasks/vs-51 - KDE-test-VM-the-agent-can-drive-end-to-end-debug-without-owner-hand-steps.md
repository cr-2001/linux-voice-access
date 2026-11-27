---
id: VS-51
title: KDE test VM the agent can drive end-to-end (debug without owner hand-steps)
status: To Do
assignee: []
created_date: '2026-11-27T22:56:00Z'
updated_date: '2026-11-27T22:56:00Z'
labels:
  - needs-research
  - infra
milestone: m-7
dependencies: []
priority: high
ordinal: 261000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
## Owner story (2026-11-28)
Every host-side question (is Dolphin on the a11y bus? why did the gate prune X? repro VS-50 orphaning) currently costs the owner terminal trips. Goal: a KDE Plasma VM the agent boots, snapshots, breaks, and reboots alone - the whole voice-control loop testable with zero owner steps. Owner addendum (same day): the VM doubles as the Wayland testbed and the home of end-to-end integration tests.

## Shape (research first, build second - all FOSS, no new privileges on the host without a recorded owner OK)
1. Guest: Fedora KDE Plasma, TWO session profiles: X11 (current supported stack) AND kwin_wayland (the decision-7 parity requirement: every feature works under both or sits behind a stack gate). Same fixtures either way: at-spi2-core + Firefox/Dolphin/Konsole/Transmission.
2. Host run: QEMU/KVM + virt-install or pure qemu-system with qcow2 snapshots (agent: snapshot -> break -> revert). Resource caps matter: the host runs a local LLM server on GPU - VM gets modest pinned vCPU/RAM, no GPU passthrough.
3. Reachability (the hard part, decide explicitly): dev containers cannot reach the host, so choose ONE: (a) bridge/tap network so the container SSHes to the VM sshd directly; (b) run qemu inside the dev container if /dev/kvm is exposed there; (c) VM-on-host + a thin agent-side driver script the owner starts once per boot. Record the choice as a DESIGN decision.
4. Voice-loop coverage: the AT-SPI/click/hints layer (where all current bugs live) needs NO microphone - test fully with xdotool/ydotool-driven apps. Audio path: pipewire in guest with a null-sink + wav injection (paplay) so the mic pipeline is testable too; whisper engine inside the guest (CPU, small model) or a stubbed STT boundary - decide in research.
5. End-to-end integration tests (owner addendum): scripted desktop scenarios as the acceptance harness for whole features, both stacks: speak-utterance (injected wav or direct STT-boundary injection) -> router -> executor -> observable desktop state (window focus via wmctrl/kdotool, clipboard, a11y tree diff via probe). Nightly-style suite = tests/e2e driven against the running VM via SSH; per-stack matrix (kwin_x11 | kwin_wayland) with the deferred Wayland cutover drill as its marquee test.
6. Agent playbook in repo docs: boot, snapshot, switch stack, run daemon, drive apps, capture debug sidecars, revert - and how to file findings against VS-50/VS-39 repros.

## Acceptance
1. scripts/vm.sh (or make vm-up) boots the snapshot; agent SSHes in from the dev container and runs the probe + daemon end-to-end unattended.
2. Agent reproduces the VS-50 orphaning (restart at-spi launcher while Dolphin runs) purely inside the VM and captures the before/after bus inventory via VS-49 logging.
3. Revert-to-snapshot returns a pristine desktop in <60s; no host privileges beyond what the owner already granted.
4. Wayland profile: the stack gate + delivery-backend pattern exercised on real kwin_wayland (kdotool/kglobalaccel paths), and the first e2e integration scenario (e.g. "click <name>" on Firefox links) green on BOTH stacks from the SSH harness.
5. Playbook doc + DESIGN decision recorded.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
