---
id: VS-65
title: >-
  Chore: report run.sh commit-skip bug to probe; bake VM bench packages
  into Dockerfile.fedora
status: To Do
assignee:
  - '@agent'
created_date: '2026-11-29T17:20:00Z'
updated_date: '2026-11-29T22:15:00Z'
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
MOVED 2026-11-29 to the probe board as HS-178 (High, container lane m-6): guard agent-docker-container/run.sh against silently skipping its exit-time podman commit (the 2026-11-29 regression root cause), and add a Dockerfile.fedora RUN layer with the VM bench packages (qemu-system-x86 qemu-img genisoimage dbus-daemon) so they survive image rebuilds. Full requirements live on HS-178; no work remains on this board. Original card text: report the run.sh commit-skip bug to probe; bake VM bench packages into the image.
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
