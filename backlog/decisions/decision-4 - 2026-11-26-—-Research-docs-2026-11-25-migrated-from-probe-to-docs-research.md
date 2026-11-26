---
id: decision-4
title: >-
  2026-11-26 — Research docs 2026-11-25 migrated from probe to
  docs/research/
date: '2026-11-26T15:41:00Z'
status: accepted
---
## Context

The Nov 25 research push (Talon / Windows Voice Access / macOS Voice Control gap
analyses + Wayland feasibility + index) was written into probe/docs/research/
before the voice board moved to this repo, stranding the files. VS board cards
(VS-14/15/16/17/18/24) cite them as `docs/research/...` — paths relative to this
repo that only resolved after the move. Owner ruled 2026-11-26 that the macOS and
Windows analyses are voice-control project material.

## Decision

Plain cross-repo move (git mv cannot span repos; history-transplant tooling judged
worthless for one-commit-old files): content added byte-identical here
(voicectl bb182cf), originals deleted there (probe dc520b9); provenance
lives in both commit messages and in this record. Creation history remains in
probe's git log.

## Consequences

- `docs/research/` is now this repo's research home; new research docs go here, not
  to the host repo.
- The host repo keeps a dangling reference only in its own historical commit
  messages — normal for a move; the deletion commit names the destination.

