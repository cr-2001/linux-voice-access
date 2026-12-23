---
id: VS-125
title: Cut the v0.0.1 GitHub release (pre-release alpha, tag, notes, SHA256SUMS)
status: To Do
assignee: []
created_date: '2026-12-22T18:01:00Z'
updated_date: '2026-12-23T01:53:00Z'
labels: []
milestone: m-11
dependencies:
  - VS-124
priority: medium
ordinal: 352000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As a GitHub visitor, I want a tagged release page, so that I can download a dated snapshot and read what is in it without reading the issue log. The user report is explicit: they want a release on the page; the answer keeps it source-only with honest support tiers.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 Annotated tag v0.1.0 pushed; the GitHub release is published (not marked pre-release) and the page links the auto-generated source zip and tarball.
- [ ] #2 pyproject version and __init__.__version__ are both 0.1.0 and a test pins their equality, so the tag, the wheel metadata and the daemon report one version.
- [ ] #3 Release notes state: what works (both stacks), the two install commands, the support tier (Fedora tested, Arch/Debian/Ubuntu best-effort), model weights fetched separately, and the one-time sudo rule.
- [ ] #4 sha256 checksums of the release assets ship alongside, following the existing SHA256SUMS convention.
- [ ] #5 README download block points at the release; someone finding the repo no longer hits an empty Releases tab.
- [ ] #6 Tagging and publishing run as recorded owner-approved steps (gh release create); no release automation is added to CI for a once-per-release act.
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Version decision for the cut (owner leaned alpha/0.0.1, 2026-12-23): tag v0.0.1 (pyproject + __version__ already 0.0.1; semver has no 'alpha' tier - 0.0.z IS the zero-stability zone). Mark the GitHub release Pre-release and title it 'v0.0.1 (initial alpha)'. README install section now tells users to grab the release archive OR clone, then the same two commands; GitHub auto-attaches source zip/tarball to the tag.
<!-- SECTION:NOTES:END -->
