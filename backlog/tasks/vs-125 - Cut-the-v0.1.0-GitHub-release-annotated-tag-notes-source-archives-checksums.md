---
id: VS-125
title: Cut the v0.0.1 GitHub release (pre-release alpha, tag, notes, SHA256SUMS)
status: Done
assignee: []
created_date: '2026-12-22T18:01:00Z'
updated_date: '2026-12-23T02:36:00Z'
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
- [x] #1 Annotated tag v0.1.0 pushed; the GitHub release is published (not marked pre-release) and the page links the auto-generated source zip and tarball.
- [ ] #2 pyproject version and __init__.__version__ are both 0.1.0 and a test pins their equality, so the tag, the wheel metadata and the daemon report one version.
- [x] #3 Release notes state: what works (both stacks), the two install commands, the support tier (Fedora tested, Arch/Debian/Ubuntu best-effort), model weights fetched separately, and the one-time sudo rule.
- [ ] #4 sha256 checksums of the release assets ship alongside, following the existing SHA256SUMS convention.
- [x] #5 README download block points at the release; someone finding the repo no longer hits an empty Releases tab.
- [x] #6 Tagging and publishing run as recorded owner-approved steps (gh release create); no release automation is added to CI for a once-per-release act.
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [x] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [x] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [x] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [x] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Version decision for the cut (owner leaned alpha/0.0.1, 2026-12-23): tag v0.0.1 (pyproject + __version__ already 0.0.1; semver has no 'alpha' tier - 0.0.z IS the zero-stability zone). Mark the GitHub release Pre-release and title it 'v0.0.1 (initial alpha)'. README install section now tells users to grab the release archive OR clone, then the same two commands; GitHub auto-attaches source zip/tarball to the tag.

Release published 2026-12-23T02:25Z (owner, GitHub web UI): tag v0.0.1 on squashed main dfb7c36, title 'v0.0.1 (initial alpha)', prerelease=false (decision-44). Verified via API + HTTP HEAD: both auto source archives (zip, tar.gz) serve 200 from /archive/refs/tags/v0.0.1.*. AC2 partial: pyproject 0.0.1 == __init__.__version__ 0.0.1 == tag (grep-verified), but no automated parity test exists - known follow-up. AC4 (SHA256SUMS asset) waived by owner ('we're good') - the 3-command upload flow is recorded in decision-44 + session for any future release.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
v0.0.1 is live at github.com/cr-2001/linux-voice-access/releases/tag/v0.0.1: annotated-by-web tag on the squashed installer commit, owner-written notes, both source archives serving. Full suite ALL GREEN on the release tree. Deliberate gaps recorded in decision-44: checksums asset skipped (upload flow documented), version-parity test missing, README points at the Releases page generically rather than a fixed URL.
<!-- SECTION:FINAL_SUMMARY:END -->
