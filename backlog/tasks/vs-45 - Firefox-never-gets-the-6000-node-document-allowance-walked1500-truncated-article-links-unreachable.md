---
id: VS-45
title: >-
  Firefox never gets the 6000-node document allowance: walked=1500 truncated,
  article links unreachable
status: To Do
assignee: []
created_date: '2026-11-27T18:40:00Z'
labels:
  - needs-host
milestone: m-5
dependencies: []
priority: high
ordinal: 255000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
## Symptom (debug-captures/session-20261127T182722)
Every Firefox walk: walked=1500 truncated:true (ms 218-299, so NOT deadline-bound) - _CAP_DOCUMENT (6000) never applied. Consequence: Wikipedia article links never enter the pool - 'click Python', 'click computer programming', 'click name resolution', 'click login' all NONE on pages where those links exist. The visible-page-first user story dies at the cap.

## Diagnosis
_has_document (atspi.py:1528) pre-scan answers False for Gecko windows. It reads the first 16 children of each of the first 8 windows looking for a role starting 'document'. Gecko apparently keeps the document deeper, or the per-window try/except swallowed role-read exceptions into silence (the same silence pattern as the STATE_ constants bug).

## Fix
1. Trace field per candidate window: {'document': true/false, 'doc_scan_error': ...} so captures say WHY the allowance was skipped - never silent.
2. Scan one level deeper (window > child > grandchild, bounded) and/or raise _DOCUMENT_SCAN_CHILDREN - measure probe cost first (reads, not walks).
3. Firefox dump via bench/probe_atspi.py must show walked>1500 with article links present in --dump-nodes output.

## Acceptance
Host capture: document allowance engaged for Firefox (walked reflects 6000-node room), 'click computer programming' FIRES on the variable-shadowing article; non-document apps still cap at 1500 (konsole dump unchanged).
<!-- SECTION:DESCRIPTION:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->
