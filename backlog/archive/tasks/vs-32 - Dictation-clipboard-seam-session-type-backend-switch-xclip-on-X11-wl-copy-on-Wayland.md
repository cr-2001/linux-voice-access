---
id: VS-32
title: >-
  Dictation clipboard seam: session-type backend switch (xclip on X11, wl-copy
  on Wayland)
status: Done
assignee:
  - '@agent'
created_date: '2026-11-26T18:53:00Z'
updated_date: '2026-11-26T21:17:00Z'
labels: []
milestone: m-0
dependencies: []
priority: medium
ordinal: 241000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Wayland ruling (decision-6 item 3): dictation text must reach the clipboard on both stacks. wl-copy speaks the compositor data-control protocol and cannot work on X11; xclip needs X selections and only half-works under Wayland via the XWayland bridge. Runtime selection: daemon startup reads XDG_SESSION_TYPE, picks the tool behind the one seam in the text executor, logs the chosen tool at startup like the engine diagnostics. No neutral clipboard library (none exists). Evidence: docs/research/wayland-voice-control-feasibility-2026-11-25.md rows 15 + per-component table; Handy documents the same per-desktop switch.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 Backend picked at startup from XDG_SESSION_TYPE (wayland -> wl-copy, x11 -> xclip) and named in one startup line; unknown value degrades to xclip with a visible warning
- [x] #2 wl-copy presence + version >= 2.3.0 checked at startup on Wayland with an honest missing_reason-style line naming the fix (VS-9 pattern); a failed check disables the paste route visibly, never silently
- [x] #3 X11 behavior byte-identical to today (paste route unchanged, replay suite unchanged); unit test covers the switch decision + version gate with a stubbed environment
- [ ] #4 Wayland acceptance: owner drill on a Plasma Wayland session - dictated text lands in Konsole via wl-copy + paste chord (blocked until a Wayland session exists on the host; record in bench/results)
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
OWNER SCOPE RULING 2026-11-26: no Wayland session will be started for acceptance now. AC#4 (live Plasma-Wayland drill) DEFERRED - owner will run Wayland later and report bugs; acceptance for this task = X11 no-regression (live drill on the X session + unchanged replay/suite) + headless unit coverage of the Wayland decision path. Paste chord must also work under Wayland (owner: "implement it so that it works") - the text executor synthesizes its chord through the VS-14 uinput VirtualKeyboard when running on the uinput backend, pynput/XTEST path stays byte-identical on X11.

Interpretation ruling 2026-11-26 (owner): AC#3 "byte-identical to today" = no user-visible X11 behavior regression (its scope: the clipboard switch this card implements), NOT frozen syscalls; owner explicitly does not require preserving X11-era implementations (cf. uinput live on X11). App-identity unification moved to VS-36 (out of this card).

Implemented 2026-11-26 (subagent ClipboardSeam + central verify), headless-proven + live startup proofs. AC1: clipboard_tool() decision table, one startup line, unknown -> xclip+warning — all three live-run in container (wayland->disabled+gate line, x11->xclip line, unset->warning line). AC2: version probe only on Wayland, >=2.3.0 gate, disabled = visible raise per attempt + startup availability warning share the ONE decision. AC3: X11 route unchanged (existing paste/overview suites pass untouched; daemon reaches paste_text with pre-VS-32 kwargs when defaults), paste-chord + overview typing now ride the VS-14 keyboard when present (send_chord meta->super mapping, type_text printable-ASCII table, unicode skipped+counted never approximated); full 17-file suite green by exit code. wl-clipboard PRIMARY kept via -p flags (save/restore invariant survives); wl-copy default both-selections write documented. AC4 DEFERRED per owner ruling above (Wayland drill at cutover). PENDING OWNER: X-session no-regression sanity (restart, dictate one line into any app).
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Dictation clipboard tool is now chosen once at startup from XDG_SESSION_TYPE (xclip on x11; wl-copy >= 2.3.0 on Wayland, visibly disabled with an install message when absent; unknown -> xclip with a warning) and named in one startup line. Paste chord and overview typing ride the VS-14 uinput VirtualKeyboard when the uinput backend is live (send_chord / type_text with honest unicode skip counts); pynput and xdotool-type remain the X11 paths. PRIMARY-selection invariant preserved on wl-clipboard via -p flags. AC#4 (live Wayland drill) deferred by owner ruling — acceptance was X11 no-regression, confirmed live by the owner (session-20261126T211614: 3 pastes + command routes, zero errors) after 17/17 headless suites green. Wayland app-identity follow-up recorded as VS-36.
<!-- SECTION:FINAL_SUMMARY:END -->
