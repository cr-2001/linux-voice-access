---
id: VS-65
title: >-
  Chore: report run.sh commit-skip bug to probe; bake VM bench packages
  into Dockerfile.fedora
status: To Do
assignee:
  - '@agent'
created_date: '2026-11-29T17:20:00Z'
labels:
  - infra
  - from-owner
milestone: m-7
dependencies: []
priority: medium
ordinal: 286000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Root cause of the 2026-11-29 container regression (owner): editing agent-docker-container/run.sh to add the KVM flags broke the script mid-run, so the exit-time 'podman commit' (run.sh:41) never fired - the live-installed VM toolchain (qemu-system-x86, qemu-img, genisoimage) was not baked into the image and vanished on the rebuild. Two deliverables: (1) report the run.sh bug to the probe project (a failing script edit silently loses the persistence layer - needs a syntax guard like 'bash -n run.sh' before applying, and/or commit-on-exit regardless of the edit); (2) add a Dockerfile.fedora RUN layer with the bench packages (qemu-system-x86 qemu-img genisoimage dbus-daemon - dbus-daemon provides dbus-run-session, also lost and reinstalled 2026-11-29) so the VM bench survives any future commit-skip. Packages verified installed live in the container 2026-11-29.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
