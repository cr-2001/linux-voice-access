---
id: VS-36
title: >-
  Replace WM_CLASS identity with KWin DBus app_id (single implementation, both
  stacks)
status: To Do
assignee: []
created_date: '2026-11-26T21:00:00Z'
updated_date: '2026-11-26T21:01:00Z'
labels: []
milestone: m-0
dependencies: []
priority: high
ordinal: 245000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Owner ruling 2026-11-26 (conversation): app identity for the per-app tables ([exec].paste_keys_by_class, map in_ overrides, overview route) must be ONE implementation working on X11 and Wayland — not an xlib branch plus a KWin branch. Mechanism: qdbus org.kde.KWin /KWin activeWindow() (returns X11 hex id or wayland:N string) then informationFromWindowId(id) -> QVariantMap; read app_id, else wm_class lower-cased (KWin 5.21+ string-id API; the numeric queryWindowInfo is X11-only and deprecated — do not use). Rationale: voicectl already depends on the session bus (kde executor, overview probe, tray), lookup is once per utterance so subprocess latency is noise, two mechanisms = two failure modes. Consequences to handle: flatpak-style reverse-DNS app_ids (org.mozilla.firefox) will not match WM_CLASS-keyed tables — exact-match then documented aliasing, no fuzzy matching; pynput/python-xlib import in text.py goes away (PTT listener unaffected — VS-33 replaces it on Wayland); DE-independence is deliberately given up (KDE-only daemon, AGENTS.md target). Unblocks the VS-32 Wayland paste caveat: without it every app gets the default chord and Konsole silently fails. Evidence to collect first: one informationFromWindowId dump per app class on the live X11 host (owner command in the AC).
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 focused_window_class is one implementation: org.kde.KWin /KWin activeWindow() -> informationFromWindowId(id), reading app_id (empty -> wm_class fallback, lower-cased) on both stacks; the python-xlib/xprop path is deleted, pynput stays only for the PTT listener
- [ ] #2 Startup readiness line names the identity source (reuse the qdbus-qt6/qdbus6/qdbus fallback chain from executors); KWin-bus failure degrades to None identity with the existing once-logged visible warning, never a silent wrong-app guess
- [ ] #3 X11 live drill: konsole + firefox + qutebrowser focused, debug log shows per-app overrides (in_ / paste_keys_by_class) resolving through KWin DBus as today; qdbus informationFromWindowId output recorded once in the task notes for key-shape evidence
- [ ] #4 Unit tests cover the reply parsing (app_id present / only wm_class / both empty) and the table lookup order with a stubbed qdbus runner; full suite green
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
Created from owner challenge to VS-32 scoping: "byte-identical X11" was migrated probe card wording, not an owner requirement; owner philosophy = single modern path (cf. toggle-only, uinput-on-X11-today, wl-copy switch).
<!-- SECTION:NOTES:END -->
