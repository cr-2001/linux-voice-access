---
id: VS-3.3
title: >-
  Implement the router + keys/text/kde/launch executors with the tray kill
  switch
status: Done
assignee:
  - '@agent'
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-25T22:21:00Z'
labels:
  - stt
  - h
  - direct
  - split-from-HS-76
  - from-HS-HS-76.3
milestone: m-0
dependencies: []
parent_task_id: VS-3
priority: medium
ordinal: 136000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want Build the router + executors + tray kill switch, so commands route through a sha256-audited map and the mic state is visible.

Slice 2: exact-phrase match against the versioned sha256-audited TOML command map (Vosk closed-grammar front for the command lane) routes to the keys / text (clipboard+paste) / kde (kglobalaccel, kdotool) / launch (systemd-run --user) executors; no match = dictation paste. Tray shows capture state (red while mic live); kill switch = wpctl mute-all + daemon suspend.

---
Migrated from probe HS-76.3 2026-11-25 (plan HS-176). Original created 2026-11-08T06:24:00Z, last updated 2026-11-24T16:40:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 A mapped phrase fires its executor with no LLM in the path; an unmapped phrase pastes as dictation.
- [x] #2 The tray state tracks capture live and the kill switch mutes all plus suspends the daemon.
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
1. New grammar.py: load+validate versioned command map TOML (exact-phrase match after normalization), sha256-verified against grammar/SHA256SUMS (fail-closed), duplicate-say and schema errors at startup. Sample grammar/commands.toml ships with per-app [command.in] overrides. 2. New executors.py: run(cmd, app_class) -> keys (xdotool key), kde (kdotool/qdbus6/qdbus invokeShortcut fallback chain), launch (systemd-run --user); argv-only (no shell), per-app target override via the shipped chord_for_app lookup, injectable subprocess for tests, missing-tool errors name the package. 3. daemon.py (integration owner: main agent): match BEFORE paste in the live worker and the non-live path; map loaded+validated at startup (rc 2, sha256 logged); [exec].command_map path config; no match = today's paste path byte-identical. 4. tests: test_grammar.py, test_executors.py (subagents), test_commands.py wiring (main); full suite re-run green. 5. README + DESIGN changelog.

2026-11-24 live follow-ups (owner's konsole warning line): (1) grammar was compiled per decode — now cached per (rate,grammar) with Reset (0a10bda), bench/check_map_vocab.py added: 'open konsole' is DEAD as gate command (vosk OOV), map rephrase = owner decision, 5/6 phrases ok. (2) ring cap 2.0s truncated the left context of EVERY command segment (segment pops +1.5s end-silence after closing) — live slices were tail-only while fixtures carry full +-0.5s; cap 8.0s fixes (covers segments to 6s), pinned byte-identical (9494364). Both need one restart.

Owner ruled 2026-11-24: map rephrased 'open konsole' -> 'open console' (c17ae5e); check_map_vocab now 6/6, no dead commands.
<!-- SECTION:PLAN:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Split from HS-76 2026-11-08.

Router shipped (uncommitted): deliver() seam on both delivery paths (live worker paste seam + non-live release path) in daemon.py; grammar.py map loader (normalize/exact-match/sha256 fail-closed audit, 58 checks, agent GrammarLoader), executors.py keys|kde|launch argv-only dispatch with kdotool->qdbus6->qdbus fallback (28 checks, agent Executors3), test_commands.py wiring 17 checks (miss=byte-identical dictation incl. no focus query; hit=action-not-paste with per-app target; failed command loud+consumed, never pasted; shipped map 'PAUSE!!' fires, sentence-with-phrase stays dictation; tampered map -> main() rc 2). Sample map grammar/commands.toml default-ON: page up/down (Next/Prior, Konsole Shift+), play/pause media keys, show overview, open konsole. All 5 suites green. AC#2 (tray state + kill switch) shipped earlier 8aa19cc; AC#1 needs owner host acceptance: restart daemon, say 'page down' in Konsole (scrolls, nothing typed), dictate a sentence containing 'page down' (pastes as text). kdotool absent on host -> kde action degrades honestly until owner installs it.
<!-- SECTION:NOTES:END -->

## Comments

<!-- COMMENTS:BEGIN -->
created: 2026-11-25T22:21:00Z

---

Security review done pre-acceptance (decision-323, docs/voicectl-security-review-2026-11-23.md): packages/models/telemetry all clean with hash-level provenance; two leak fixes in voicectl 9722ac4 (journal transcript tty-gated, mid-utterance wav unlink). Acceptance steps unchanged; KWS official tarball deleted upstream - local copy verified via HF mirror, fetch line needs re-pointing during command-lane work.

---
<!-- COMMENTS:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Command router shipped and owner-accepted on the host 2026-11-23. deliver() seam on both paths: exact normalized phrase in the audited map -> keys/kde/launch executor; miss -> paste unchanged. Owner evidence from the host session: 'page down' fires scrolling repeatedly; a longer sentence containing 'page down' pastes as text (verified in the omp terminal, used for live dictation); a 'play' match fired the keys executor (command log line). Two host findings are explicitly NOT router defects and split out: VAD eats the leading word of short utterances (HS-76.7, High - the root cause of inconsistent command hits) and the XF86AudioPlay keysym reaches no player on this desktop (HS-77.6 - delivery mechanism, likely MPRIS/playerctl). kde action argv wrong -> HS-77.3. Headless proof: 5 suites green (grammar 58, executors 28, commands 17, paste 42, live 51). AC#2 (tray + kill switch) shipped 8aa19cc, re-verified in the host session (tray appindicator live).
<!-- SECTION:FINAL_SUMMARY:END -->
