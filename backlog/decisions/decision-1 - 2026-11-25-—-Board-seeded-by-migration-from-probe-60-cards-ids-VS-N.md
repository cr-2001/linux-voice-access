---
id: decision-1
title: 2026-11-25 — Board seeded by migration from probe (60 cards, ids VS-N)
date: '2026-11-25T22:26:00Z'
status: accepted
---
## Context

The voicectl project had outgrown its tracking location: all 60 of its work items lived on the
probe Backlog.md board (milestone HIGH-stt + the publish and fuzzy-model cards), and
its research record in probe/docs. Owner ruling 2026-11-25: the daemon is a standalone
FOSS utility, give it its own board and docs (plan: host card HS-176).

## Decision

This repo now owns an initialized Backlog.md board (`backlog.config.yml`, project name
`voice-system` → ids VS-N; milestones m-0 HIGH-stt, m-1 PARKED-fuzzy-commands; a
Definition-of-Done shaped for this codebase: pytest, bench artifacts, decision records,
DESIGN.md currency). All 60 cards were recreated here by CLI with parents first, dependencies
remapped, ACs/checked state/plans/notes/final summaries/comments carried, and a
`from-HS-<id>` label + footer per card. `docs/voice-control-plan.md` moved here from
probe under its own name so existing card references resolve; new `docs/target-host.md`
freezes the minimal host subset as the build target. Cross-references in AGENTS.md, README.md,
DESIGN.md retargeted from `../probe/...` to repo-local paths. Full id map:
`docs/migration-2026-11-25.md`.

## Consequences

Voice work is planned, executed, and recorded here; probe keeps only host-side voice
facts (its host-profile §Audio/Workloads) and the integration point. Cross-board references to
HS-N ids in old decision records resolve via the id map. Publication (VS-28) still gates on
sanitize + fresh git history per owner ruling. The old board's history stays queryable in the
host repo's git; nothing here depends on it at runtime.

