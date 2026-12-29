---
id: decision-53
title: 'Suite audio is tracked: VS-95 takes move into git'
date: '2026-12-29T03:34:00Z'
status: accepted
---
## Context

The VS-95 recording takes (tests/audio/recordings/wavs/, 17 scripted owner
takes, ~25 MB) were kept out of git by a .gitignore size rule; only their
paired .toml files and manifest rows were tracked. The manifest scorer's
take lane accepted a missing wav as PASS ("wav absent (untracked take)"),
so a checkout without the owner's disk scored those rows green without
running anything — record-180s-tv-or-fan-noise.wav had been silently in
that state ever since VS-99 recorded the take never happened.

## Decision

Owner ruling 2026-12-29: suite audio is part of the codebase; size is not a
reason to keep test fixtures out of git. The 17 takes are tracked (commit
da9135b); the .gitignore size rule is dropped; only derived scoreboards stay
ignored. The scorer's take lane now fails a missing wav.

## Consequences

Every clone can run the full manifest; no hidden green. The take lane
verifies presence and sha256 — the takes are not yet graded through the
pipeline by the pytest suite (tests/bench/run.py grades them, invoked as a
bench), so grading coverage is a separate open question.
The phantom take row that this exposed (record-180s-tv-or-fan-noise, a
recording that was never made, VS-99) was deleted from the generator, the
manifest, and the paired files rather than kept as a reminder. Organic
debug sessions stay out of git unchanged (privacy rule, decision unchanged).

