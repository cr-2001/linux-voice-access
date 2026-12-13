---
id: VS-37
title: 'File KDE bug: KWin reconfigure wipes Alt+Tab focus chain (Plasma 6.5)'
status: To Do
assignee: []
created_date: '2026-11-27T00:11:00Z'
updated_date: '2026-12-13T08:37:00Z'
labels:
  - upstream
  - identity
milestone: m-11
dependencies: []
priority: low
type: bug
ordinal: 246000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Draft the report from the pinned source chain and file it at bugs.kde.org
(product: kwin). Full evidence: docs/research/kwin-finegrained-load.md §7 +
docs/research/kwin-reconfigure-scope.md; host proof 2026-11-26 (Fedora 43,
Plasma 6.5.x, X11): manual `qdbus org.kde.KWin /KWin reconfigure` causes a
black-screen flash AND destroys Alt+Tab recency — with identical window
uuid ({dd2d0d01-…} via /KWin queryWindowInfo) and identical pid/lstart
before/after, proving NO compositor restart.

Report body essentials:
- Repro: build a known Alt+Tab order; `qdbus org.kde.KWin /KWin reconfigure`;
  the chain is rewritten into window management order (cycle hits random
  windows until recency is re-established).
- Chain (kwin v6.5.0): Workspace::slotReconfigure (workspace.cpp:865) →
  evaluateWindowRules per window (:880-881) → Window::applyWindowRules
  re-applies unchanged values incl. setOnActivities (window.cpp:4429) →
  setOnActivities calls updateActivities(false) despite the guard at :3207
  covering only doSetOnActivities (:3214) → updateActivities →
  focusChain()->update(this, MakeFirst) unguarded (:3251) →
  makeFirstInChain rewrites global + per-desktop chains
  (focuschain.cpp:63-106).
- Suggested fix: skip updateActivities when the activity list is unchanged,
  or make applyWindowRules skip no-op re-applies.
- Secondary: one-second black flash on the same signal, decoration-reload
  path suspected (workspace.cpp:164 DecorationBridge) — not proven,
  mention as observation.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [ ] #1 report filed at bugs.kde.org (product kwin) and the report URL recorded on this card
<!-- AC:END -->
