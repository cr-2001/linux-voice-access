---
id: decision-44
title: v0.0.1 initial alpha release shape
date: '2026-12-23T02:36:00Z'
status: Approved
---
## Context

The owner wants a first public snapshot on the GitHub Releases page while the
project is still single-maintainer alpha. Semver has no "alpha" tier, so the
choice was which number and which release metadata carry the "expect change"
signal.

## Decision

Tag `v0.0.1` on the squashed `main` commit, titled "v0.0.1 (initial alpha)",
published from the GitHub web UI, **not** marked pre-release. Source-only
distribution: the two GitHub-generated source archives are the packages; no
wheels, no installers, no CI release automation for a once-per-release act.
`v` prefix per convention. SHA256SUMS upload was offered and left optional;
not attached to this release.

## Consequences

`0.0.z` plus the title tell users nothing is API-stable yet; future releases
reuse the same web flow (README's Releases-page wording already covers both
download routes). The GitHub "Latest" badge sits on an alpha — acceptable
while there is no other release. Version drift between tag, pyproject and
`__version__` is currently guarded only by human checks; a parity test is a
known follow-up. If update tooling ever consumes this repo's releases,
reconsider the pre-release flag then.

