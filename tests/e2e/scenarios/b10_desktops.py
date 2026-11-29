#!/usr/bin/env python3
"""b10_desktops.py — VS-62.9: virtual-desktop commands + move-window
regression (card VS-62.9, VS-31 stay-put ruling).

Fixture order (stated explicitly; each step is a readiness gate):
  1. fixture.close_all()
  2. fixture.set_desktops(5)            — kwinrc hot-reload / scripted
                                          fallback, gated on the count
  3. probes.set_desktop(g, 1)           — pin the VIEW to a known desktop
                                          (documented set_-exception)
  4. launch konsole (fixture.launch)    — new windows land on the current
                                          desktop; found by wmctrl id-set
                                          diff, no title-regex guessing
  5. activate it by id                   — the move_window executor reads
                                          `kdotool getactivewindow` at
                                          delivery time, so the focused
                                          window IS the target

Phrases and expectations (every phrase exists VERBATIM-normalized in
grammar/commands.toml; the map certifies move-window 1..10 only, so
"move window to desktop eleven" is the out-of-range row):

  | phrase                        | expected event                             | expected OS effect
  |-------------------------------+----------------------------------------------+---------------------------
  | desktop three                 | deliver route=command action=kde          | view -> 3 (asserted at
  |                               |   target kwin/Switch to Desktop 3            | the chain's end)
  | desktop next                  | deliver route=command action=kde          | view 3 -> 4
  |                               |   target kwin/Switch to Next Desktop         |
  | desktop previous              | deliver route=command action=kde          | view 4 -> 3 (final read:
  |                               |   target kwin/Switch to Previous Desktop     | view == 3)
  | move window to desktop two    | deliver route=command action=move_window    | konsole's KWin desktop -> 2,
  |                               |   target 2                                   | VIEW UNCHANGED (stay-put)
  | move window to desktop eleven | deliver route=PASTE — the map has ten      | nothing moves: the desktop
  |                               |   number words, so this is dictation        | reads are identical

The lib gap worked around here: ctx.inject blocks until the whole phrase
list is delivered, so probes cannot run BETWEEN phrases of one call. The
view chain 1->3->4->3 is arithmetically exact — a dropped or reordered
view change lands on a desktop other than 3 — and each phrase's own
deliver line proves the KDE shortcut fired; combined, they pin every
step. Flagged in the scenario report per the VS-62 contract.

Window desktop is READ via s2_helpers/kwin_desktops.py: qdbus
introspection (windowList + getWindowInfo) first, kdotool's own verb
second, wmctrl last; the numbering base is CALIBRATED against
probes.desktop() at read time, never assumed. result.json records the
method that answered.
"""
from __future__ import annotations

import re
import sys
import time
from pathlib import Path

if __package__ in (None, ""):  # direct-run fallback (not how run_scenario imports)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from s2_helpers import kit, kwin_desktops as kd
else:
    from .s2_helpers import kit, kwin_desktops as kd

STEP_TABLE = [
    {"phrase": "desktop three / desktop next / desktop previous",
     "expected_event": "three deliver rows, route=command action=kde, "
                       "targets Switch to Desktop 3 / Next / Previous",
     "expected_effect": "view chain 1->3->4->3, asserted by probes.desktop"
                        "() == 3 at the end (per-phrase delivery pinned by "
                        "the rows; intermediate views pinned by the "
                        "arithmetic — see header note)"},
    {"phrase": "move window to desktop two",
     "expected_event": "deliver route=command action=move_window target=2",
     "expected_effect": "konsole's desktop -> 2 (KWin read, calibrated); "
                        "current desktop UNCHANGED (stay-put ruling "
                        "2026-11-28)"},
    {"phrase": "move window to desktop eleven",
     "expected_event": "deliver route=paste (dictation: no eleventh "
                       "move-window phrase exists in the map)",
     "expected_effect": "no move: the window's desktop read stays 2 and "
                        "the view does not move"},
]


def _view(ctx) -> int | None:
    """Current virtual desktop as an int (KWin's 1-based `current`)."""
    try:
        return int(str(ctx.probes.desktop(ctx.g)).strip())
    except (ctx.probes.ProbeError, ValueError) as e:
        ctx.log(f"desktop read failed: {e}")
        return None


def run(ctx) -> int:  # noqa: C901 — linear evidence script, by design
    art = ctx.art
    findings: list[str] = []
    result = {"scenario": "b10_desktops",
              "fixture_order": ["close_all", "set_desktops(5)",
                                "set_desktop(g, 1) [view pin]",
                                "launch konsole [lands on current desktop]",
                                "activate konsole by window id"],
              "step_table": STEP_TABLE, "evidence": [], "findings": findings,
              "window_desktop_reads": []}

    def finish(rc: int) -> int:
        result["verdict"] = "PASS" if rc == 0 else "FAIL"
        result["failed_steps"] = list(ctx.failed_steps)
        path = kit.write_result(art, result)
        ctx.log(f"result.json written: {path}")
        return rc

    # -- fixture --------------------------------------------------------------
    try:
        ctx.fixture.close_all()
        ctx.fixture.set_desktops(5)
    except ctx.probes.ProbeError as e:
        ctx.fail(f"b10/fixture: desktops never reached 5: {e}")
        return finish(1)
    count = ctx.fixture.desktop_count()
    if count != 5:
        ctx.fail(f"b10/desktop-count: expected 5 virtual desktops, got {count}")
        return finish(1)
    try:
        ctx.probes.set_desktop(ctx.g, 1)
    except ctx.probes.ProbeError as e:
        ctx.fail(f"b10/pin-view: could not move the view to desktop 1: {e}")
        return finish(1)
    view0 = _view(ctx)
    if view0 != 1:
        ctx.fail(f"b10/pin-view: probes.desktop() reads {view0!r} after "
                 "set_desktop(g, 1)")
        return finish(1)
    result["view_start"] = view0

    # konsole: new window, found by id-set diff, on the current desktop
    try:
        ids_before = set(kit.window_ids(ctx.g))
    except RuntimeError as e:
        ctx.fail(f"b10/windows: window list unreadable before launch: {e}")
        return finish(1)
    ctx.fixture.launch("konsole")
    konsole_wid = None
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        try:
            rows = kit.window_ids(ctx.g)
        except RuntimeError:
            rows = {}
        # non-empty title required: Konsole maps an untitled transient
        # first; taking it (any-new-id diff) activated a window that was
        # gone when the main window appeared — b10 breaker 2026-11-29
        new = [wid for wid in rows
               if wid not in ids_before and rows[wid]["title"].strip()]
        if new:
            konsole_wid = new[0]
            break
        time.sleep(1.0)
    if konsole_wid is None:
        ctx.fail("b10/konsole: no titled new window appeared after "
                 "launching konsole (window id set unchanged)")
        return finish(1)
    konsole_title = rows[konsole_wid]["title"]
    # window ids are opaque strings (kdotool UUIDs) — no hex()
    result["konsole"] = {"wid": str(konsole_wid), "title": konsole_title}
    if not kit.activate_wid(ctx.g, konsole_wid):
        ctx.fail("b10/focus: konsole never became the active window — "
                 "move_window would speak to the wrong target")
        return finish(1)

    def read_window_desktop(tag: str) -> int | None:
        """Calibrated read of konsole's desktop: the helper's raw number
        minus the offset fixed while the window sat on the known view."""
        got = kd.window_desktops(ctx.g, re.escape(konsole_title))
        entry = {"tag": tag, "methods_tried": got["methods_tried"],
                 "hits": got["hits"][:4], "error": got["error"]}
        result["window_desktop_reads"].append(entry)
        if not got["hits"]:
            ctx.fail(f"b10/window-desktop[{tag}]: {got['error']}; tried "
                     f"{got['methods_tried']}")
            return None
        hit = got["hits"][0]
        if got["methods_tried"][-1].startswith("wmctrl"):
            findings.append("window desktop read fell back to wmctrl's "
                            "desktop column — least trustworthy on pure "
                            "Wayland; see window_desktop_reads")
        return int(hit["desktop"])

    raw_before = read_window_desktop("before-view-chain")
    if raw_before is None:
        return finish(1)
    offset = raw_before - view0  # the read's numbering base, calibrated now
    result["desktop_read_offset"] = offset
    if offset not in (0, -1):
        findings.append(f"unexpected desktop-read base: raw {raw_before} vs "
                        f"KWin current {view0} -> offset {offset} "
                        "(expected 0 for 1-based or -1 for 0-based)")

    # -- the view chain: desktop three / next / previous ----------------------
    phrases = ["desktop three", "desktop next", "desktop previous"]
    tags = kit.deliver_tags(phrases)
    events = ctx.inject(phrases)
    want_targets = {
        tags[0]: "kwin/Switch to Desktop 3",
        tags[1]: "kwin/Switch to Next Desktop",
        tags[2]: "kwin/Switch to Previous Desktop"}
    for gtag, want in want_targets.items():
        ev = kit.event_for(events, gtag, "deliver")
        if (not ev or ev.get("route") != "command"
                or ev.get("action") != "kde" or ev.get("target") != want
                or ev.get("error")):
            ctx.fail(f"b10/view-chain[{gtag}]: expected deliver route=command "
                     f"action=kde target={want!r} without error, got {ev!r}")
        else:
            result["evidence"].append({"row": gtag, "cmd": ev.get("cmd"),
                                       "target": ev.get("target")})
    view_after_chain = _view(ctx)
    result["view_after_chain"] = view_after_chain
    if view_after_chain != 3:
        ctx.fail("b10/view-chain: chain 1->3->4->3 must end on desktop 3 "
                 f"(one dropped or reordered view change breaks this "
                 f"arithmetic), probes.desktop() reads "
                 f"{view_after_chain!r}")
    raw_stay = read_window_desktop("after-view-chain")
    if raw_stay is None:
        return finish(1)
    if raw_stay != raw_before:
        ctx.fail("b10/stay-put-view: switching the VIEW moved the window: "
                 f"desktop read {raw_before} -> {raw_stay} (expected "
                 "unchanged — 'desktop <n>' is a view verb)")

    # re-activate konsole (the view must land on its desktop for the move)
    if not kit.activate_wid(ctx.g, konsole_wid):
        ctx.fail("b10/refocus: konsole never became active again — the "
                 "move_window executor targets the active window")
        return finish(1)
    view_before_move = _view(ctx)
    if view_before_move is None:
        return finish(1)

    # -- move the window, then the out-of-range dictation row -----------------
    phrases = ["move window to desktop two", "move window to desktop eleven"]
    tags = kit.deliver_tags(phrases)
    events = ctx.inject(phrases)
    mv = kit.event_for(events, tags[0], "deliver")
    if (not mv or mv.get("route") != "command"
            or mv.get("action") != "move_window" or mv.get("target") != "2"
            or mv.get("error")):
        ctx.fail("b10/move: expected deliver route=command action=move_window "
                 f"target='2' without error, got {mv!r}")
    oo = kit.event_for(events, tags[1], "deliver")
    if not oo or oo.get("route") != "paste":
        ctx.fail("b10/out-of-range: 'move window to desktop eleven' names a "
                 "desktop the map does not certify (words 1..10 only), so "
                 f"it must take the dictation route, got {oo!r}")
    elif oo.get("action") or oo.get("cmd"):
        ctx.fail(f"b10/out-of-range: dictation row carries command fields: "
                 f"{oo!r}")
    result["evidence"].append({"row": "move", "deliver": str(mv)[:300],
                               "out_of_range": str(oo)[:300]})
    view_after_move = _view(ctx)
    raw_after = read_window_desktop("after-move")
    if raw_after is None:
        return finish(1)
    if view_after_move != view_before_move:
        ctx.fail("b10/stay-put-move: 'move window to desktop two' followed "
                 f"the window: view {view_before_move} -> "
                 f"{view_after_move} (owner ruling 2026-11-28: move only)")
    want_raw = 2 + offset
    if raw_after != want_raw:
        ctx.fail("b10/move-effect: konsole's desktop read "
                 f"{raw_after} after the move, expected {want_raw} "
                 f"(spoken 2 + calibrated offset {offset}); the read used "
                 "the method recorded in window_desktop_reads")
    if raw_after == raw_before:
        ctx.fail("b10/move-effect: the window's desktop read never changed "
                 f"({raw_before}) — the move did not land even though the "
                 "deliver row shows the command fired")
    result["final"] = {"view": view_after_move, "window_raw": raw_after,
                       "offset": offset}
    return finish(0 if not ctx.failed_steps else 1)
