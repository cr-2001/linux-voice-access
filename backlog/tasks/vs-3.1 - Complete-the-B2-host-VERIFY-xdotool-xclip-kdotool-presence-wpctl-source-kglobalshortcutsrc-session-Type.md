---
id: VS-3.1
title: >-
  Complete the B2 host VERIFY: xdotool/xclip/kdotool presence, wpctl source,
  kglobalshortcutsrc, session Type
status: Done
assignee:
  - '@owner'
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-25T22:21:00Z'
labels:
  - stt
  - h
  - host-check
  - owner-pending
  - split-from-HS-76
  - from-HS-HS-76.1
milestone: m-0
dependencies: []
parent_task_id: VS-3
priority: medium
ordinal: 134000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want Complete the host pre-flight (xdotool/xclip/kdotool/wpctl/X11), so the daemon build starts from a verified environment.

The four one-liners that are the remaining host prerequisites (the session type is X11 by owner statement, never re-verified).

---
Migrated from probe HS-76.1 2026-11-25 (plan HS-176). Original created 2026-11-08T06:24:00Z, last updated 2026-11-22T22:07:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 The four one-liners are run on the host and their output recorded: dnf list installed xdotool xclip kdotool; wpctl status source name; ls ~/.config/kglobalshortcutsrc; loginctl show-session <id> -p Type.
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
Split from HS-76 2026-11-08.
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
B2 host VERIFY complete 2026-11-22 via bench/b0_hostfacts.sh (read-only), output recorded at voicectl/bench/results/hostfacts.md. Facts: session Type = x11 (XDG_SESSION_TYPE; the loginctl show-session probe in the script failed its session-id lookup, the env var answers the question); xdotool INSTALLED, xclip+kdotool+wtype+ydotool absent (kdotool arrives as a venv pip dep, xclip is a one-line dnf step at B2); default PipeWire source = 'USB Microphone Analog Stereo' (owner's storage mic, detected, vol 71%, onboard ALC897 muted); kglobalshortcutsrc present. Extra: AT-SPI registry not running (v1.5 lane prereq, not a B1 gate), qdbus unavailable from the shell (KWin-scripting note for the kde executor), offload 464G free. DoD #1 (outbox header) n/a — the repo's read-only bench script was the vehicle, not an outbox change; DoD #3 n/a — verify, no change. B1 is green for setup_env.sh + record_corpus.sh.
<!-- SECTION:FINAL_SUMMARY:END -->
