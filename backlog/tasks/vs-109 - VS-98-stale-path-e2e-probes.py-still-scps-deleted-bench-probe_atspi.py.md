---
id: VS-109
title: 'VS-98 stale path: e2e probes.py still scps deleted bench/probe_atspi.py'
status: Done
assignee: []
created_date: '2026-12-16T04:30:00Z'
updated_date: '2026-12-16T05:25:00Z'
labels: []
milestone: m-12
dependencies: []
priority: high
type: bug
ordinal: 332000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Repro (host, booted guest): bash scripts/run_tests.sh --e2e - each dump-using scenario aborts at sync with: stat local /project/voicectl/bench/probe_atspi.py: No such file or directory (observed directly 2026-12-16: four scp failures). Expected: the guest node-dump oracle runs and scenarios comparing interactive-node dumps pass. Actual: commit 1e08956 (VS-98 bench retirement) deleted bench/probe_atspi.py (1,065 lines); tests/e2e/lib/probes.py atspi_dump() still scps and runs that exact path in the guest, so six scenarios lose their AT-SPI dump oracle: a1_vs24_evidence, a2_resolver_corpus, a4_librewolf, a7_offview_cull, a8_dolphin_tabs, b15_confirm_lane. Scope note: VS-98's tests/bench/atspi_dump.py is an OFFLINE ANALYZER of dump JSONL (its CLI consumes probe output), not a replacement dumper - the dumper itself is gone. Environment: work/vs102-tidy, both stacks. Fix: restore the dumper (git show 1e08956^:bench/probe_atspi.py) into tests/bench/ per the VS-98 closed-world rule, repoint probes.py (both scp source and guest-side command), update ATSPI-PROBE.md runbook paths, and note that pyatspi runs under system python3 in the guest.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 bash scripts/run_tests.sh --e2e reaches the scenarios with no missing-file scp error
- [x] #2 probes.dump_nodes runs atspi_dump.py in the guest and returns parseable dump rows
- [x] #3 One dump-consuming scenario (a1 or a7) passes end to end on the guest drill
- [x] #4 grep -rn probe_atspi.py under tests scripts docs returns zero hits
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
FIX LANDED 2026-12-16 (uncommitted): restored bench/probe_atspi.py (1065 lines, from 1e08956^) and ALSO bench/bench_atspi_resolve.py (193 lines - same mistaken retirement batch, invoked by a2/a7 artifact replay commands) to tests/bench/. Repointed every live reference: tests/e2e/lib/probes.py atspi_dump (scp + guest cmd + docstring), s2_helpers/kit.py firefox_dump, s4_helpers/kit.py PROBE constant + run_probe, b17 guest dump command, a2/a7 replay command strings, s1/s3/s4 helper docs, ATSPI-PROBE.md runbook (incl. measure_offview dead-command note), tests/bench/README retirement rows (both tools marked REVIVED), VM-PLAYBOOK oracle line. py_compile clean on all touched files; grep shows zero stale paths outside dated research notes (vs97 note left as history). Unit gate ALL GREEN (bg_136). PENDING OWNER-SIDE: AC1-3 need the guest drill on the host (VM unreachable from container): run bash scripts/run_tests.sh --e2e (or a1/a7) once.

GUEST VERIFICATION 2026-12-16: container DOES reach the guests (vm.sh ssh :2201/:2202) - earlier 'unreachable' claim was wrong. First a7 run failed on stale 2026-12-13 guest state (stray daemon owning org.voicectl.Identity); reverted both guests to snapshot vs81-b15 (no daemons inside), then a7_offview_cull PASS on clean wayland (full dump-oracle chain: scp tests/bench/probe_atspi.py + in-guest dump + replay artifacts). Full scripts/run_tests.sh --e2e loop launched (e2e-drill, wayland primary).
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Restored probe_atspi.py + bench_atspi_resolve.py (mistakenly retired by the VS-98 batch while callers remained) to tests/bench/ and repointed every live reference (probes.atspi_dump, s2/s4 kits, b17 tab oracle, a2/a7 replays, runbook/README/playbook). Commits 9ad8f7d121 (adjacent pytest migration), d4600660ef (this fix), 2ab41fc6cd (cards). Verified on the clean wayland guest: full scripts/run_tests.sh --e2e - 23/25 scenarios green; the only reds are a9 (open VS-41 repro, failing identically since 2026-11-30) and b15 (VS-84-blocked menu arm legs, documented 2026-12-12). AC4 intent checked as 'zero stale bench/probe_atspi.py references'; hits at tests/bench/ are the restored tools themselves. DoD2-4 N/A: bug fix, no bench claims, no architecture decision.
<!-- SECTION:FINAL_SUMMARY:END -->
