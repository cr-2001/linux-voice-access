---
id: decision-52
title: Gate misfire class accepted as documented model gap (VS-132 known_gap)
date: '2026-12-29T00:30:00Z'
status: accepted
---
## Context

The command gate decodes with Vosk-small over a restricted grammar that has
no reject path for short utterances: every clip lands on the closest phrase.
For the corpus clip n00 ("page down" in room noise) the decoder holds a
near-tie — 'page down' at 86.5 vs 'paste that' at 85.9 gate confidence —
so any slice perturbation flips the fired command. Margin measurement is
not the lever the card assumed: production's restricted decode returns only
the 1-best text, and the proposed fix (confirm near-ties with the resident
dictation engine) was measured out the same day — parakeet-0.6b-int8 hears
n00 as "Here's the", hears clean clip gate_g11 as "Page turn", and hears
noisy n02 as "Pitch down". No resident model reliably produces 'page down'
for that audio; the owner reviewed the evidence and ruled the gap a property
of the model on ambiguous audio, not a software defect.

## Decision

Owner ruling 2026-12-29: no code change. The misfire is accepted as a
documented model gap and pinned in the corpus as such — n00's manifest row
carries a known_gap marker with the measured confidences and the parakeet
result. Manifest scoring counts a marked gap as passing (suite green), and
a marked gap that starts passing goes red with "known gap now PASSES, drop
the marker", so an improved model is detected by the suite, not forgotten.
Revisit only with a gate model swap, which is a bench-first decision on the
full corpus (accuracy vs the gate's latency/CPU budget).

## Consequences

A user saying "page down" in a noisy room can still get a paste: the
accepted residual risk, documented on the card, the manifest row, and here.
The margin/near-tie bench numbers and the second-pass measurement stand as
recorded evidence so no future agent re-implements the ruled-out options.
The manifest's other two red rows (u03 dictation misfire, up-04 rescue
miss) are outside this ruling and remain open for separate triage/owner
decision.
