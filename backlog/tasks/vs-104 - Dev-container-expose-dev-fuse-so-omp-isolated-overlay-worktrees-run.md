---
id: VS-104
title: 'Dev container: expose /dev/fuse so omp isolated (overlay) worktrees run'
status: To Do
assignee: []
created_date: '2026-12-15T04:39:00Z'
labels:
  - probe
dependencies: []
priority: medium
type: enhancement
ordinal: 327000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the owner, I want the voicectl dev container to provide the FUSE device, so omp's isolated subagent worktrees (fuse-overlayfs sandboxes over the whole runnable workspace, .venv included) work instead of failing at spawn. Observed 2026-12-15: all three isolated agents died at 'fuse-overlayfs mount failed: device /dev/fuse not found'. In-container facts: /dev/fuse missing, fuse not in /proc/filesystems, CapEff 00000000800405fb (no CAP_SYS_ADMIN) - the fix is host-side runtime config (e.g. podman/docker run --device /dev/fuse, plus whatever capability the userns policy demands), not anything the container can do itself. Host kernel support is assumed standard for Fedora; verify first. This is a dev-workflow enabler: the workaround today (concurrent agents with disjoint file ownership) works but lacks per-agent sandboxes.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 1. Host fact captured before change: fuse module present in the host kernel (modinfo fuse or lsmod) and the container's current runtime flags recorded (podman inspect / docker inspect)
- [ ] #2 2. Inside the container after the change: /dev/fuse exists and a fuse-overlayfs test mount + unmount of a scratch dir succeeds
- [ ] #3 3. An omp isolated subagent spawns to completion and applies its changes back (spawn one no-op task as proof)
- [ ] #4 4. The chosen flag set is the minimum that works: if --device /dev/fuse alone passes AC2-3, no extra capabilities are added; whatever was needed is recorded in the container's runbook so the setting survives image rebuilds
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
