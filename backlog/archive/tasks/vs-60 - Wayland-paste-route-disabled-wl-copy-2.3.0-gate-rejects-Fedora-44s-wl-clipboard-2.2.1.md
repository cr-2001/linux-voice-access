---
id: VS-60
title: >-
  Wayland paste route disabled: wl-copy >= 2.3.0 gate rejects Fedora 44's
  wl-clipboard 2.2.1
status: Done
assignee: []
created_date: '2026-11-29T04:10:00Z'
updated_date: '2026-11-29T04:13:00Z'
labels: []
milestone: m-0
dependencies: []
priority: high
type: bug
ordinal: 270000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Owner report 2026-11-29: the host booted into Wayland after the Fedora 44 upgrade; dictation never lands - the daemon logs 'clipboard: disabled - wl-copy >= 2.3.0 not found (dnf install wl-clipboard)' although wl-clipboard-2.2.1^git20251124.e808203-2.fc44 IS installed. The gate is VS-32's; its floor was never justified against our argv. Upstream evidence: 2.3.0 (2026-03-22) adds only ext-data-control-v1 + --sensitive/x-kde-passwordManagerHint; the 2.2.0 manpage already documents -p/--primary and -t/--type for both tools, and wl-paste -n predates 2.0. Our pinned argv (wl-paste -n [-p], wl-copy -t text/plain [-p]) needs nothing from 2.3.0. Fedora 44, Debian trixie and Ubuntu resolute all ship 2.2.1. Fix: lower _WL_MIN_VERSION to (2,2,0), update the message/docs, re-pin the decision table incl. the host version-string shape.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 clipboard_tool accepts wl-copy >= 2.2.0 on Wayland and still disables below it; tests pin the boundary and a real Fedora version string (wl-clipboard v2.2.1 (+git.20251124.e808203))
- [x] #2 disabled message, README/example config and DESIGN say >= 2.2.0 consistently
- [x] #3 tests/test_paste.py green; test_lockgate.py and test_paste.py clipboard suites unaffected
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Plan

<!-- SECTION:PLAN:BEGIN -->
1. Lower _WL_MIN_VERSION + rewrite its comment with the argv-justified floor; update _CLIPBOARD_DISABLED. 2. daemon.py + voicectl.example.toml comments. 3. tests/test_paste.py: re-pin 2.2/2.3 boundary checks, add Fedora version-string check. 4. DESIGN.md §6 line + changelog entry. 5. Run test_paste.py + test_lockgate.py.
<!-- SECTION:PLAN:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Upstream evidence (bugaevc/wl-clipboard): v2.3.0 released 2026-03-22 adds ext-data-control-v1 + --sensitive only; v2.2.0 manpage (data/wl-clipboard.1 @ tag v2.2.0) documents -p/--primary and -t/--type for wl-copy AND wl-paste; wl-paste -n predates 2.0. Fedora 44 ships 2.2.1^git20251124.e808203 (owner dnf: already installed), Debian trixie 2.2.1, Ubuntu resolute 2.2.1. _wl_argv's full argv is satisfiable since 2.2.0, so _WL_MIN_VERSION=(2,2,0). Tests: test_paste.py decision table re-pinned (2.2.0 floor accepted, 2.1.9 rejected, Fedora snapshot string 'wl-clipboard v2.2.1 (+git.20251124.e808203)' accepted) - ALL CHECKS PASSED; test_lockgate.py + test_overview_type.py unchanged green.

LIVE PROOF 2026-11-29: owner restarted the daemon on the Fedora 44 Wayland session and dictation lands again ('it's working again'). AC pending-item closed.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
The VS-32 Wayland clipboard gate required wl-clipboard >= 2.3.0, but 2.3.0's delta (ext-data-control-v1, --sensitive) is nothing our paste route invokes - the pinned argv (wl-paste -n [-p] / wl-copy -t text/plain [-p]) exists since 2.2.0 per upstream's own manpage. The floor disabled dictation paste on the owner's new Fedora 44 Wayland session despite a working 2.2.1^git install. Floor lowered to 2.2.0 in text.py; disabled message, daemon/example-config comments, DESIGN §6 and the test decision table follow; a check pinning the Fedora version-string shape is the regression test. Headless proof: test_paste.py, test_lockgate.py, test_overview_type.py all green. Live proof pending owner daemon restart: startup must log 'clipboard: wl-copy (wayland)' and dictation must land. If a paste later comes out empty while wl-copy exits 0, the next suspect is KWin's own Wayland clipboard implementation (upstream 2.2.0 notes call it broken to a degree) - file per the decision-9 cutover-drill rule, not wl-clipboard.
<!-- SECTION:FINAL_SUMMARY:END -->
