#!/usr/bin/env python3
"""a8_dolphin_tabs.py — VS-67 REGRESSION LEG: Dolphin must never pool a
hidden tab's content as clickable (card VS-67). Two tabs in ONE window,
the LAST tab active: `what can I click` pools and lists ONLY the active
tab's items, the hidden-tab click is refused, and a tab click switches
tabs such that the next click lands there. The bug itself measured
(repro run a8_dolphin_tabs-20261130T170201): 9 of 62 pool rows named
file-a-* while tab B was active, hidden cells lying states
[active,focused,showing,visible] at in-window rects. The shipped fix
(atspi.py `_tab_axis`): the tab list's Selection interface decides which
stacked page is walked, off_tabs/tabs_unjudged count the verdicts, the
trace carries `pages` rows {name,states,walked,reason}; actionless list
rows fire through the parent-list Selection.selectChild lane (VS-25,
reported as action "Selection"). PASS here = everything post-fix green;
the old repro reading (file-a rows pooled) is now the failure.

Why the states/box gates could never catch it (kept for the record): a
Qt tab page is a plain container, so the VS-47 subtree gate (document*/
menu roles only) never cuts it; QStackedLayout keeps hidden pages laid
out, so the VS-66 box gate passes their cells too; both tabs live in
the one walked frame, so VS-43's window choice cannot help. Only the
tab structure is truth. The scale (FILES_PER_TAB=500 per tab, the
owner's "hundreds to thousands") still outruns the walk budget
(truncated=true at walked 1103-1225, the 1.5 s deadline) — recorded,
never gated.

Canonical state (fixture order, stated explicitly — each call is a
gate):
  1. fixture.close_all()  (also the teardown: a crashed tab-switch leg
     never leaks a switched tab to the next scenario)
  2. one bash brace-expansion command creates /home/tester/e2e-tabA-dir
     (file-a-001.txt..file-a-500.txt + the e2e-sub-open folder) and
     /home/tester/e2e-tabB-dir (file-b-001.txt..file-b-500.txt + the
     e2e-sub-open folder) — 1000 empty files, ONE ssh call, names unique
     across the dirs and greppable by prefix (counts read back with
     find -maxdepth 1 -type f so the folders never skew them)
  3. fixture.launch("dolphin", DIR_A, DIR_B) — KF6 Dolphin opens
     multiple url arguments as TABS OF ONE WINDOW (verified against the
     source: main.cpp -> DolphinMainWindow::openDirectories -> Dolphin-
     TabWidget::openDirectories opens the first url activated and every
     following url via openNewTab; the last tab, dirB, is active).
     dolphinrc RememberOpenedTabs=false is written first so session
     restore can never add windows/tabs. GATE: the KWin window list
     (probes.windows — the harness's wmctrl, stack-agnostic) shows
     EXACTLY ONE Dolphin window whose title names dirB. Two or more
     windows => named fail: the tab mechanism needs the fallback
     (kdotool Ctrl+T + type location).
  4. active tab = dirB, asserted from that same window title
     (fixture titles are basename-based and deterministic — a6).
  5. raw-tree content gate (probes.atspi_dump): the raw dump must carry
     >= 2 `page tab` rows for Dolphin and the ACTIVE view's
     file-b-001.txt — the tree is committed before any command. The
     RAW dump still carries the hidden view's 500 file-a-* rows (the
     fix gates the WALK, not Qt's tree) — counted, never gated.
     ScreenSaver GetActive must be false (the falsified-tree warning —
     a locked session would fake a thin walk).
  6. s4_helpers/kit.node_rects read-only rect pass over Dolphin — the
      lying-cell evidence surface (VS-67 AC #2), now expected to show
      hidden rows NOT in the pool (ac2_hidden_cells_lie tally).
  7. Evidence pass A (tab B active): `what can I click` — gates:
     no-hidden-tab-pooling (ZERO file-a-* rows in the sidecar pool —
     the old repro reading is the failure), prune off_tabs == 1 and
     tabs_unjudged == 0, `pages` rows exactly one selected-tab + one or
     more off-tab with the tab names (fresh session only — kit.sidecar
     resolves by the event's own _session), pool-sane >= 10,
     one-walked-frame, list-route/answered.
  8. evidence pass B (tab B still active), ONE inject call, REFUSALS
     FIRST and the firing open click LAST: the refusals run before the
     opening click because its Return-Open steals the focused identity
     and every later phrase would resolve in the opener's tree (live
     run 204312: the file-a refusal FIRED on a Kate recent-files
     entry).
     `click file-a-001.txt`  -> must be REFUSED, never fire. Strict
        NONE is recorded, but the gate accepts NONE or AMBIG: the pool
        holds ~40 sibling names at edit-distance 1 ("file b 001 txt" vs
        "file a 001 txt" normalizes to a 0.857 difflib ratio), so
        resolver rung 5 can answer an ambiguity report instead of the
        no-match refusal. Either way nothing fires; the sidecar's
        resolution.rung + candidates say which.
     `click file-b-500.txt`  -> fold honesty (decision-15 must not
        regress): the past-fold name stays refused — same
        NONE-or-AMBIG shape, strict reading recorded.
     `click file-b-001.txt`  -> must FIRE (FIRED, deliver carries no
        error) through the Selection.selectChild lane; the fired lane
        string is RECORDED from the sidecar (header action), not gated.
     Then the opener cleanup (click-b's own Return opens the default
     app ASYNC — a Kate window lands 1-3 s late, live run 204312; gate
     opener-cleanup-passB: no opener window survives, Dolphin active),
     then spectacle screenshot `selected.png`.
  9. TAB SWITCH leg, TWO inject calls (reordered after run 204312):
     `click e2e-tabA-dir` (the hidden page tab, fired through the same
     Selection lane) — GATE FIRST: probes.active_window (kdotool
     getactivewindow getwindowname, pinned env) now names
     e2e-tabA-dir, the gate follows the user across switches; a page
     tab gets no Return so nothing can open before the title. THEN
     `click file-a-001.txt` -> FIRED, opener cleanup
     (gate opener-cleanup-switch), then screenshot `switched.png`
     (file-a-001 selected, Dolphin active, no Kate).

PASS gate: every capture exists AND every post-fix gate green. Any
harness breakage (window count wrong, tabs never formed, capture
missing) ctx.fail()s with its own named step; the captures stay on disk
either way. result.json "repro" keeps the OLD bug-signature reading
(file-a rows pooled) — post-fix it must read False.

VS-25.1 OPEN LEGS (added 2026-11-30; this scenario passes ONLY with the
VS-25.1 code — pre-code the open-fields gates fail with a named step):
the click lane now clears the parent selection before selecting a row,
and presses Return ONLY when the selection is certain — exactly one
item, the row focusable, a keyboard wired. Two new legs measure it,
between the VS-67 legs, and every new event row must carry
selection_count (int|null), key ("Return"|null), open_note (null|reason
string) — missing keys read as the old event shape and fail clearly:
  * 8b single-selection file-open leg (tab B still active), TWO injects:
    `click file-b-002.txt` (X1) then `click file-b-003.txt` (X2), never
    one inject. WHY: the Return opens the file with the desktop's REAL
    handler — measured live 2026-11-30: Kate — and containment is not
    available (a same-session xdg-mime default of org.kde.dolphin
    .desktop is ignored, the KService cache keeps serving Kate; crash
    run 20261130T203135 + a manual inject both proved it). The opened
    editor steals the focused identity, and every inject resolves
    against the focused window: a second click delivered from X1's
    inject would walk KATE's tree (manual inject on the Kate window
    answered AMBIG with kate nodes). So each click owns one inject,
    each followed by the cleanup an owner would do — and the open is
    ASYNC (live run 204312: the Kate window maps 1-3 s AFTER the
    Return), so the kill must POLL, not snapshot-diff: _clean_opener
    hunts OPEN_WINDOW_TITLE_MATCH titles every 0.7 s for 5 s, pkills
    the opener process blunt, and re-focuses Dolphin. The same
    cleanup guards pass B (gate opener-cleanup-passB), the tab-switch
    leg's file click (opener-cleanup-switch) and the folder leg's
    start (folder-leg-extra-windows-closed). GATES per click: FIRED,
    the new fields present, selection_count == 1 (the owner gate — X1
    proves clear-then-select against pass B's selection of file-b-001,
    X2 proves it ACROSS the clicks with 002 cleared), and key "Return"
    XOR open_note holding the honest skip reason. Screenshot
    `openfiles.png` after X2's cleanup: exactly file-b-003.txt
    selected (002 must NOT stay selected — that is the clear leg), no
    editor over the list.
  * 9b open-folder leg, LAST (after the tab-switch leg, so the title
    assertions cannot clash): in the now-active tab A,
    `click e2e-sub-open` (the folder the fixture made in BOTH dirs).
    The Return must NAVIGATE: probes.active_window names e2e-sub-open
    within 8 s of polling. Screenshot `openfolder.png`: the folder view
    inside the tab (title bar e2e-sub-open, empty pane).
Teardown (a finally around the whole run, so early exits still land):
close every Dolphin-titled AND opener-titled (Kate) window still on
the desktop. An opener the polled cleanup could not close is already
named by its gate, and the next scenario's close_all pkills it.
"""
from __future__ import annotations

import json
import re
import sys
import time
import traceback
from pathlib import Path

if __package__ in (None, ""):  # direct-run fallback (not how run_scenario
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # imports us
    from s1_helpers import atspi_evidence_helpers as kit
    from s4_helpers import kit as rectkit
else:
    from .s1_helpers import atspi_evidence_helpers as kit
    from .s4_helpers import kit as rectkit

#: Owner scale note on VS-67 ("real tabs hold hundreds to thousands of
# files"): 500 empty files per tab keeps the corpus at that scale AND
# pushes the 1500-node WALK_CAP interaction into the measured evidence.
FILES_PER_TAB = 500
DIR_A = "/home/tester/e2e-tabA-dir"   # the HIDDEN first tab
DIR_B = "/home/tester/e2e-tabB-dir"   # the ACTIVE second tab
A_BASE = "e2e-tabA-dir"
B_BASE = "e2e-tabB-dir"
A_PREFIX = "file-a-"
B_PREFIX = "file-b-"
FILE_A = f"{A_PREFIX}001.txt"         # name present ONLY in the hidden tab
FILE_B = f"{B_PREFIX}001.txt"         # name present ONLY in the active tab
FILE_B_FOLD = f"{B_PREFIX}500.txt"    # active-tab name PAST the fold
FILE_B_2 = f"{B_PREFIX}002.txt"       # single-selection leg, first click
FILE_B_3 = f"{B_PREFIX}003.txt"       # single-selection leg, opening click
SUB_BASE = "e2e-sub-open"             # folder inside BOTH tab dirs; its
                                      # Return must navigate (open-folder leg)
#: keys the VS-25.1 code adds to the list-row atspi events (daemon.py
# forwards them where action/verdict are copied). Missing keys = the old
# event shape: THIS SCENARIO PASSES ONLY WITH THE VS-25.1 CODE — the
# field-presence gates fail clearly (named open-fields-* steps) pre-code.
OPEN_FIELDS = ("selection_count", "key", "open_note")
#: The app a fired Return-open launches maps its window LATE — live run
# 204312 measured Kate landing 1-3 s after the click, which is why
# opener cleanup is a polled title match (_clean_opener), never a
# pre/post window snapshot diff. Today the opener is Kate; extend the
# title words + process names together when the guest's default handler
# changes and nothing else.
OPEN_WINDOW_TITLE_MATCH = ("kate",)   #: case-insensitive substring of
                                      # the opener's window title
OPEN_WINDOW_PROCESSES = ("kate",)     # blunt-close targets (pkill -x)
OPEN_CLEAN_S = 5.0                    # poll budget per cleanup pass
OPEN_POLL_S = 0.7                     # pause between window listings
GUEST_TMP = "/home/tester/e2e-a8"     # absolute: probes shlex-quotes the
                                      # remote path, "~/" would not expand
DOLPHIN_WM = r"(?i)dolphin"
#: Sanity only (measured run 2026-11-30): the VS-66 box gate legitimately
# culls the off-fold cells of BOTH tabs (out_of_view ~956, decision-15),
# so the pool honestly reads tens (~15-40 in-fold cells per tab, pool=62
# measured). This floor only screams "the walk answered nothing at all".
POOL_SANE = 10
#: raw-tree settle: the same 5x15 s shape as a7's content gate
TREE_ATTEMPTS = 5
TREE_WAIT_S = 15

# ---------------------------------------------------------------------------
# THE LEG IS FLIPPED (2026-11-30, VS-67 fixed in-tree — card AC #4).
# This module used to PASS on the bug reproducing; it is now the
# regression leg. Old reading -> new reading, for the record:
#   * a8/repro (file-a rows pooled > 0 = PASS)  ->  a8/no-hidden-tab-
#     pooling (file-a rows pooled MUST be 0; the old reading fails).
#     metrics.repro keeps the bug-signature boolean and must read False.
#   * click verdicts "recorded, never gated" (pre-fix both read ERROR:
#     list rows had no fire lane)  ->  click-b (active tab) and the
#     tab-switch + switch-then-click chain are HARD FIRED gates (the
#     Selection.selectChild lane, VS-25); click-a is a HARD never-fires
#     gate; the fold name (file-b-500.txt) is a HARD never-fires gate.
#     Refusals accept NONE or AMBIG (difflib rung 5 vs the ~40 sibling
#     names at ratio >= 0.8 can legitimately answer AMBIG); the strict
#     reading + sidecar resolution.rung are recorded so the capture
#     says WHICH refusal it was. The fired LANE string ("Selection"?)
#     is recorded from the sidecar header, not gated, until the first
#     fixed build's capture shape is seen.
#   * NEW: prune off_tabs == 1 AND tabs_unjudged == 0 for the listing
#     walk, and the sidecar's `pages` rows carry exactly one
#     selected-tab (walked) + >=1 off-tab (not walked) naming the tabs.
# Unchanged legs (must stay green in every world): fixture-dirs,
# tab-mechanism window count, active-tab-is-b, saver-off, two-page-tabs,
# active-view-enumerated, pool-sane, capture-presence, one-walked-frame.
# ---------------------------------------------------------------------------


def _make_fixture_dirs(ctx) -> bool:
    """ONE guest bash command (brace expansion, 1000 empty files in one
    touch) rebuilds both fixture dirs — each ALSO gains the e2e-sub-open
    folder (the VS-25.1 open-folder leg navigates into it; it lives in
    BOTH dirs so the name resolves whichever tab is active) — and prints
    the two file counts. Idempotent: rm -rf of exactly these two paths
    first, so re-runs on an unrestored guest measure the same tree. The
    counts read files only (find -maxdepth 1 -type f) so the subdirs
    never skew them. Returns False (after a named ctx.fail) when the
    counts never read back."""
    n = FILES_PER_TAB
    cmd = (f"bash -c 'set -e; rm -rf {DIR_A} {DIR_B}; mkdir -p {DIR_A} "
           f"{DIR_B} {DIR_A}/{SUB_BASE} {DIR_B}/{SUB_BASE}; "
           f"touch {DIR_A}/{A_PREFIX}{{001..{n}}}.txt "
           f"{DIR_B}/{B_PREFIX}{{001..{n}}}.txt; "
           f"echo $(find {DIR_A} -maxdepth 1 -type f | wc -l) "
           f"$(find {DIR_B} -maxdepth 1 -type f | wc -l)'")
    out = ctx.g.sh_try(cmd, timeout=180)
    want = f"{n} {n}"
    if want not in out:
        ctx.fail(f"a8/fixture-dirs: the single brace-expansion create did "
                 f"not echo {want!r}, got {out.strip()[:120]!r}")
        return False
    ctx.log(f"a8: {n}+{n} fixture files created in one command")
    return True


def _dolphin_windows(ctx) -> list[tuple[str, str]]:
    """(wid, title) for every managed window whose title says Dolphin."""
    return [(wid, w["title"]) for wid, w in ctx.probes.windows(ctx.g).items()
            if "dolphin" in w["title"].lower()]


def _count_prefix(rows: list[dict], prefix: str) -> int:
    """Rows whose element name starts with the greppable file prefix."""
    return sum(1 for r in rows
               if str(r.get("name") or "").lower().startswith(prefix))


def _in_box(rect: object, box: object) -> bool:
    """Does an element rect [x,y,w,h] touch the window box [x,y,w,h]?
    Same AABB semantics as the product's box gate: "in box" is simply
    NOT fully outside (edge-tangent counts outside there, so a positive
    overlap is required here too)."""
    if not (isinstance(rect, list) and isinstance(box, list)
            and len(rect) == 4 and len(box) == 4
            and all(isinstance(v, (int, float)) for v in rect + box)):
        return False
    x, y, w, h = rect
    bx, by, bw, bh = box
    return x < bx + bw and y < by + bh and x + w > bx and y + h > by


def _lie_tally(pool_rows: list[dict], prefix: str, info: dict,
               box: object) -> dict:
    """VS-67 AC #2's 'hidden cells lie' tally for one name class of the
    POOL (the rows the daemon actually offers as clickable): row count,
    how many report states superset {showing, visible} — the states the
    VS-47 gate would trust — and how many carry a rect that touches the
    walked window's box, the join to the node_rects pass by element
    name. A pool row with an unjoined name counts rect_unknown, never
    as a cull: absence of evidence is not evidence of gating."""
    rows = [r for r in pool_rows
            if str(r.get("name") or "").lower().startswith(prefix)]
    shown = 0
    joined = 0
    inb = 0
    for r in rows:
        nm = str(r.get("name") or "").lower()
        states = {str(s).lower() for s in (r.get("states") or [])}
        src = info.get(nm) or {}
        if not states:
            states = set(src.get("states") or ())
        if {"showing", "visible"} <= states:
            shown += 1
        rect = src.get("rect")
        if rect is not None:
            joined += 1
            if _in_box(rect, box):
                inb += 1
    return {"rows": len(rows), "states_superset_showing_visible": shown,
            "rect_joined": joined, "rect_in_window_box": inb,
            "rect_unknown": len(rows) - joined}


def _close_windows(ctx, wids: list[str]) -> list[str]:
    """Ask KWin to close these window ids (kdotool closewindow, braced id
    — the same kdotool dialect as focus_window — then the xdotool
    windowclose fallback), polling probes.windows for the goodbye.
    Returns the ids STILL listed after 6 s: the Return legs tolerate a
    file-open window APPEARING, so this is the tolerated fallback kill;
    a window that refuses to die is the caller's named finding."""
    for wid in wids:
        s = str(wid).strip().strip("{}")
        ctx.g.sh_try(f"{ctx.g.env_pre} kdotool closewindow {{{s}}}")
        ctx.g.sh_try(f"{ctx.g.env_pre} xdotool windowclose {s}")
    deadline = time.monotonic() + 6.0
    while True:
        alive = set(ctx.probes.windows(ctx.g))
        left = [w for w in wids if w in alive]
        if not left or time.monotonic() >= deadline:
            return left


def _open_fields_ok(check, label: str, ae: dict) -> bool:
    """Every VS-25.1 event must carry selection_count, key and open_note.
    A row missing ANY of them is the OLD event shape (pre-code daemon):
    the named gate says exactly that, because this scenario is written
    to pass only post-code — silently skipping the new gates would let a
    stale build read green."""
    missing = [k for k in OPEN_FIELDS if k not in ae]
    return check(f"open-fields-{label}", not missing,
                 f"the {label} atspi event carries no "
                 f"{', '.join(missing)!r} — old event shape (pre VS-25.1 "
                 "code); the selection-open gates below need the "
                 "forwarded fields, and this scenario passes only with "
                 "the new build")


def _open_key_note(check, label: str, ae: dict) -> bool:
    """key/open_note consistency: the key lane either fired (key ==
    "Return", open_note null) or skipped (key null, open_note the reason
    string). A row reading both or neither lies about what the Return
    lane did; an unusable value is named too — the value must stay
    HONEST either way."""
    key = ae.get("key")
    note = ae.get("open_note")
    if key is not None and key != "Return":
        return check(f"open-return-{label}", False,
                     f"key field reads {key!r} — the only key the lane "
                     "can press is 'Return'")
    if key == "Return" and note is not None:
        return check(f"open-return-{label}", False,
                     f"key=='Return' but open_note also reads "
                     f"{note!r} — fired and skipped at once; the pair "
                     "lies")
    if key is None:
        ok = isinstance(note, str) and bool(note.strip())
        return check(f"open-skip-note-{label}", ok,
                     f"key is null so open_note must record the skip "
                     f"reason, got {note!r} — a null key with a null/blank "
                     "note is an unreported skip")
    return check(f"open-return-{label}", True,
                 "key=='Return' with open_note null — the lane pressed "
                 "the key after a certain single selection")


def _is_opener(title: str) -> bool:
    """Does this window title belong to the opener app (the app a fired
    Return opened the file with — Kate on the live guest)?"""
    t = str(title or "").lower()
    return any(word in t for word in OPEN_WINDOW_TITLE_MATCH)


def _clean_opener(ctx, reason: str) -> dict:
    """The owner-style cleanup after every click whose Return may have
    opened a file. THE OPEN IS ASYNC (live run 204312: the Kate window
    maps 1-3 s AFTER the click, so the old pre/post window snapshot diff
    closed nothing and the next click resolved against Kate's tree):
    this POLLS. For OPEN_CLEAN_S, every OPEN_POLL_S, list the windows
    and close every opener-titled one via _close_windows (late mappers
    get caught by a later poll). Then pkill -x every
    OPEN_WINDOW_PROCESSES name (|| true — the blunt close for a window
    KWin never listed), sleep 0.4 so dying maps leave the KWin list, run
    a final closing pass, and re-focus Dolphin (the opener stole the
    focused identity; the next inject must resolve against the Dolphin
    tree). Logs how many windows it closed. Returns
    {closed, survivors, active, focused} for the caller's gate: closed
    = wid->title of the windows it killed, survivors = [(wid, title)]
    still listed, active = the post-focus active-window title, focused
    = Dolphin ended up active."""
    closed: dict[str, str] = {}
    deadline = time.monotonic() + OPEN_CLEAN_S
    while True:
        found = {wid: w["title"] for wid, w in
                 ctx.probes.windows(ctx.g).items()
                 if _is_opener(w["title"]) and wid not in closed}
        if found:
            left = _close_windows(ctx, list(found))
            closed.update({wid: t for wid, t in found.items()
                           if wid not in left})
        if time.monotonic() >= deadline:
            break
        time.sleep(OPEN_POLL_S)
    for proc in OPEN_WINDOW_PROCESSES:
        ctx.g.sh_try(f"pkill -x {proc}; true")
    time.sleep(0.4)
    late = {wid: w["title"] for wid, w in ctx.probes.windows(ctx.g).items()
            if _is_opener(w["title"]) and wid not in closed}
    if late:
        left = _close_windows(ctx, list(late))
        closed.update({wid: t for wid, t in late.items() if wid not in left})
    survivors = [(wid, str(w["title"])) for wid, w in
                 ctx.probes.windows(ctx.g).items() if _is_opener(w["title"])]
    if closed:
        ctx.log(f"a8: opener cleanup ({reason}): closed {len(closed)} "
                f"window(s) {kit.truncate(closed, 160)}")
    focus_err = ""
    try:
        ctx.fixture.focus_window(r"Dolphin")
    except ctx.probes.ProbeError as e:
        focus_err = str(e)
    try:
        act = ctx.probes.active_window(ctx.g)
    except ctx.probes.ProbeError as e:
        act = f"<probe error: {e}>"
    focused = not focus_err and "dolphin" in act.lower()
    if not focused:
        ctx.log(f"a8: opener cleanup ({reason}): focus did NOT land on "
                f"Dolphin (active={act!r}, error={focus_err!r})")
    return {"closed": closed, "survivors": survivors, "active": act,
            "focused": focused}


def _teardown(ctx) -> None:
    """Scenario teardown, run from a finally so early exits still land
    here: close every Dolphin window AND every opener window (Kate)
    still on the desktop — the main window, any window a Return spawned,
    and any opener a per-click _clean_opener could not kill (such a
    survivor is already named by its gate; the next scenario's
    close_all pkills it too). Logging only: result.json is already
    written at this point, so a teardown miss logs an honest TEARDOWN
    line, never mutates the verdict."""
    try:
        wids = [wid for wid, w in ctx.probes.windows(ctx.g).items()
                if re.search(DOLPHIN_WM, w["title"])
                or _is_opener(w["title"])]
        left = _close_windows(ctx, wids)
        if left:
            ctx.log(f"a8: TEARDOWN — window(s) {left} survived the "
                    "close (the next scenario's close_all pkills them)")
    except Exception as e:  # noqa: BLE001 — teardown never raises
        ctx.log(f"a8: TEARDOWN close-window raised {e!r}")


def run(ctx) -> int:  # noqa: C901 — linear repro script, by design
    art = ctx.art
    stack = getattr(ctx, "stack", "wayland")
    findings: list[str] = []
    notes: list[str] = []
    checks: list[dict] = []
    result = {"scenario": "a8_dolphin_tabs", "card": "VS-67",
              "stack": stack,
              "leg": "regression-leg (flipped 2026-11-30 after the "
                     "tab-structure fix + VS-25 Selection fire lane)",
              "subject": "hidden-tab content must NOT pool as clickable; "
                         "active-tab clicks fire; tab clicks switch tabs",
              "pass_semantics": ("PASS = every post-fix gate green; the "
                                 "old repro reading (file-a rows pooled) "
                                 "is now a named failure"),
              "fixture_order": ["close_all",
                                "create 2 dirs x FILES_PER_TAB files + "
                                "e2e-sub-open each (one bash command)",
                                "dolphin DIR_A DIR_B (tabs of one window)",
                                "exactly-one-window + active-tab title",
                                "raw dump gate (page tabs, file-b present)",
                                "node_rects read-only pass",
                                "inject: what can I click (pool must hold "
                                "only tab B, prune/pages counters)",
                                "inject: click file-a-001 (refused); "
                                "click file-b-500 (fold-refused); click "
                                "file-b-001 (FIRED, LAST — refusals "
                                "before the opener steals focus) + "
                                "opener cleanup -> selected.png",
                                "inject X1: click file-b-002 (FIRED; its "
                                "Return opens the default app ASYNC, so "
                                "the polled opener cleanup closes it and "
                                "re-focuses Dolphin)",
                                "inject X2: click file-b-003 (FIRED, "
                                "selection_count 1 ACROSS the clicks) + "
                                "same cleanup -> openfiles.png",
                                "inject: click e2e-tabA-dir (switch) + "
                                "title names tab A FIRST",
                                "inject: click file-a-001 (FIRED) + "
                                "opener cleanup -> switched.png",
                                "inject: folder-leg opener cleanup, then "
                                "click e2e-sub-open (Return navigates; "
                                "title names e2e-sub-open within 8 s) -> "
                                "openfolder.png",
                                "teardown: close dolphin+opener windows "
                                "(finally)"],
              "phrases_delivered": [
                  "what can I click",
                  f"click {FILE_A}", f"click {FILE_B_FOLD}",
                  f"click {FILE_B}",
                  f"click {FILE_B_2}", f"click {FILE_B_3}",
                  f"click {A_BASE}", f"click {FILE_A}",
                  f"click {SUB_BASE}"],
              "checks": checks, "findings": findings, "notes": notes,
              "metrics": {}, "repro": None}
    metrics: dict = result["metrics"]

    def check(name: str, ok: bool, detail: str) -> bool:
        checks.append({"check": name, "pass": bool(ok), "detail": detail})
        if not ok:
            ctx.fail(f"a8/{name}: {detail}")
        return bool(ok)

    def finish(rc: int) -> int:
        result["verdict"] = "PASS" if rc == 0 else "FAIL"
        result["failed_steps"] = list(ctx.failed_steps)
        path = kit.write_result(art, result)
        ctx.log(f"result.json written: {path}")
        return rc

    try:
        # -- 1/2. clean slate + the 1000-file corpus, one command ---------
        try:
            ctx.fixture.close_all()
        except ctx.probes.ProbeError as e:
            ctx.fail(f"a8/close-all: the desktop never went quiet: {e}")
            return finish(1)
        if not _make_fixture_dirs(ctx):
            return finish(1)

        # Session restore is a confounder: RememberOpenedTabs defaults
        # true, and a restored pre-run tab would move both the window
        # gate and the tree. dolphinrc (never kwinrc — VS-36 v3), before
        # the launch, like ensure_runtime writes the locker knobs.
        ctx.g.sh_try("kwriteconfig6 --file dolphinrc --group General "
                     "--key RememberOpenedTabs false")

        # -- 3. open BOTH dirs as tabs of ONE window ----------------------
        # The mechanism, verified against Dolphin's source (no VM needed):
        # main.cpp passes every positional url to openDirectories, which
        # opens the first activated and every later one as a new tab in
        # the SAME window; the last url (DIR_B) ends up active. There is
        # no --new-tab CLI option upstream (KDE discuss 25962).
        attempt = f"dolphin {DIR_A} {DIR_B}"
        ctx.log(f"a8: tab attempt -> {attempt}")
        ctx.fixture.launch("dolphin", DIR_A, DIR_B)
        try:
            ctx.fixture.wait_window(DOLPHIN_WM, timeout=30)
        except ctx.probes.ProbeError as e:
            ctx.fail(f"a8/dolphin-window: no Dolphin window formed after "
                     f"{attempt!r}: {e}")
            return finish(1)
        wins = _dolphin_windows(ctx)
        titles = [t for _wid, t in wins]
        result["window_list"] = titles  # the wmctrl-equivalent truth, logged
        for line in titles:
            ctx.log(f"a8: dolphin window: {line}")
        if len(wins) != 1:
            ctx.fail(f"a8/tab-mechanism: {attempt!r} produced {len(wins)} "
                     f"Dolphin window(s) {titles} — KF6 did not open them "
                     "as tabs of one window; the tab mechanism needs the "
                     "fallback (kdotool Ctrl+T + type location)")
            return finish(1)
        _wid1, title1 = wins[0]

        # -- 4. the ACTIVE tab is dirB (basename title) -------------------
        metrics["active_window_title"] = title1
        check("active-tab-is-b", B_BASE in title1 and A_BASE not in title1,
              f"the single Dolphin window is titled {title1!r} — expected "
              f"the active tab to name {B_BASE!r} and never {A_BASE!r} "
              "(a title naming dirA would mean dirA is not a hidden tab)")

        # Falsification guard FIRST (playbook): a blanked/locked session
        # strips SHOWING everywhere and every count below would honestly
        # measure chrome — fail loudly, never measure a fake.
        saver = ctx.g.sh_try(f"{ctx.g.env_pre} busctl --user call "
                             "org.freedesktop.ScreenSaver /ScreenSaver "
                             "org.freedesktop.ScreenSaver GetActive 2>&1")
        check("saver-off", "false" in saver,
              f"screensaver engaged ({saver.strip()[:60]!r}) — unlock the "
              "guest or revert; a locked session fakes the pool counts")

        # -- 5. raw-tree content gate before any command ------------------
        # Gated: >=2 page tabs for Dolphin and the ACTIVE view's
        # FILE_B present. NOT gated: FILE_A's raw presence — that belongs
        # to the hypothesis; a fix that strips hidden cells from the raw
        # tree entirely must still pass this fixture leg (the repro gate
        # then honestly reads false).
        wanted_raw = kit.norm(FILE_B)
        raw_rows: list[dict] = []
        for attempt_n in range(1, TREE_ATTEMPTS + 1):
            try:
                page_text = ctx.probes.atspi_dump(
                    ctx.g, f"{GUEST_TMP}-tabs.jsonl",
                    art / "dump-a8-tabs.jsonl")
            except ctx.probes.ProbeError as e:
                ctx.fail(f"a8/dump-tabs: {e}")
                return finish(1)
            raw_rows = kit.rows_for(kit.parse_dump(page_text),
                                    app_re=DOLPHIN_WM)
            raw_names = {kit.norm(str(r.get("name", ""))) for r in raw_rows}
            tab_rows = [r for r in raw_rows if r.get("role") == "page tab"]
            if len(tab_rows) >= 2 and wanted_raw in raw_names:
                break
            ctx.log(f"a8: raw tree not settled (attempt {attempt_n}: "
                    f"tabs={len(tab_rows)}, file-b present="
                    f"{wanted_raw in raw_names}) — waiting {TREE_WAIT_S}s")
            time.sleep(TREE_WAIT_S)
        tab_rows = [r for r in raw_rows if r.get("role") == "page tab"]
        metrics["page_tab_names"] = [str(r.get("name", ""))
                                     for r in tab_rows]
        check("two-page-tabs", len(tab_rows) >= 2,
              f"the raw dump shows {len(tab_rows)} page tab row(s) for "
              "Dolphin — one window with two tabs must carry two (the "
              "window gate said one window; tabs missing from the tree is "
              "a harness breakage, not a non-repro)")
        raw_names = {kit.norm(str(r.get("name", ""))) for r in raw_rows}
        check("active-view-enumerated", wanted_raw in raw_names,
              f"{FILE_B!r} is not in the raw dump of the ACTIVE view — "
              "the file list never entered the accessibility tree, so no "
              "pool count below would mean anything")
        metrics["raw_dump_file_a_rows"] = _count_prefix(raw_rows, A_PREFIX)
        metrics["raw_dump_file_b_rows"] = _count_prefix(raw_rows, B_PREFIX)
        result["raw_dump"] = str(art / "dump-a8-tabs.jsonl")

        # -- 6. read-only rect pass (VS-67 AC #2 measurement surface) -----
        # Why did VS-66's box gate not cull the hidden cells? The answer
        # is in their rect answers: null ((0,0,0,0), kept by design) or
        # inside the window box (QStackedLayout keeps hidden pages
        # laid out). Recorded, never gated — a6 owns the rect kit.
        rect_rows, rout = rectkit.node_rects(ctx.g, DOLPHIN_WM, "tabs", "a8")
        rectkit.write_text(art, "rects-dolphin-tabs.jsonl",
                           "\n".join(json.dumps(r, ensure_ascii=False)
                                     for r in rect_rows))
        ra = [r for r in rect_rows
              if str(r.get("name") or "").lower().startswith(A_PREFIX)]
        metrics["rects_rows"] = len(rect_rows)
        metrics["rects_file_a_rows"] = len(ra)
        metrics["rects_file_a_null"] = sum(
            1 for r in ra if r.get("rect") in (None, [0, 0, 0, 0],
                                               (0, 0, 0, 0)))
        if rout.startswith("ERR") or not rect_rows:
            notes.append(f"node_rects pass thin ({len(rect_rows)} rows) — "
                         "rect evidence incomplete, pool evidence stands "
                         "alone")

        # -- 7. evidence pass A: the production listing -------------------
        # "Dolphin" verbatim: focus_window's search runs in GUEST tool
        # regex dialect (kdotool), where the (?i) Python spelling is not
        # promised; the window title always carries the exact word.
        ctx.fixture.focus_window(r"Dolphin")  # the walk targets the focused
                                              # app; make that Dolphin
        events1 = ctx.inject(["what can I click"])
        de1 = kit.event_for(events1, "i1", "deliver")
        ae1 = kit.event_for(events1, "i1", "atspi")
        check("list-route",
              de1 is not None and de1.get("route") == "command"
              and de1.get("action") == "atspi" and de1.get("target")
              == "list" and not de1.get("error"),
              f"expected deliver route=command action=atspi target=list "
              f"with no error, got {de1!r}")
        if ae1 is None:
            ctx.fail("a8/atspi-event-list: the listing wrote no atspi "
                     "event — the debug capture lost the walk")
            return finish(1)
        check("list-app-dolphin",
              "dolphin" in str(ae1.get("app") or "").lower(),
              f"the walk answered for app {ae1.get('app')!r} — expected "
              "Dolphin to be the focused identity")
        check("list-answered", ae1.get("verdict") == "ONE",
              f"listing verdict {ae1.get('verdict')!r} "
              f"(detail: {kit.truncate(ae1.get('detail'))}) — an empty or "
              "errored listing means nothing was pooled")
        pool1 = ae1.get("nodes") or 0
        check("pool-sane", pool1 >= POOL_SANE,
              f"pool={pool1} < {POOL_SANE} — the walk answered nothing "
              "worth the name: the box gate legitimately thins the pool "
              f"to tens at this corpus (~62 measured, out_of_view ~956), "
              "but not to zero — that is falsification, not a fixed gate")

        header1, pool_rows1, path1 = kit.sidecar(art, "inject-1", ae1)
        if header1 is None:
            ctx.fail(f"a8/sidecar-listing: the atspi event names dump "
                     f"{ae1.get('file')!r} but the pulled debug dir has "
                     "no such file — the node dump IS the deliverable")
            return finish(1)
        pool_rows1 = pool_rows1 or []
        a_in_pool = _count_prefix(pool_rows1, A_PREFIX)
        b_in_pool = _count_prefix(pool_rows1, B_PREFIX)

        # What can I click's spoken 15-line list is the same pool through
        # describe() (cap 15, card: it fills with hidden-tab rows first);
        # the sidecar's pool rows are its machine-readable superset — the
        # count below is the "file-a-* reached the list/pool" measure.
        detail1 = str(ae1.get("detail") or "")
        m1 = re.search(r"listed (\d+)(?: of (\d+))?", detail1)
        listing_shown = int(m1.group(1)) if m1 else None
        listing_total = int(m1.group(2) or m1.group(1)) if m1 else None
        frames1 = kit.frames_of(header1)
        walked_frames = [f for f in frames1 if f.get("walked")]
        check("one-walked-frame", len(walked_frames) == 1,
              f"frames rows {kit.truncate(frames1)!r} — exactly one walked "
              "frame (one window, its active tab)")
        # The atspi event row is {ts, ev, sid, g, app, query, verdict,
        # nodes, walked, ms, truncated, detail, file} (live-confirmed
        # 2026-11-30): pool size = nodes, budget exhaustion = truncated.
        metrics["pool_size"] = int(ae1.get("nodes") or 0)
        metrics["pool_sidecar_rows"] = len(pool_rows1)
        metrics["walked"] = int(ae1.get("walked") or 0)
        metrics["truncated"] = bool(ae1.get("truncated"))
        metrics["listing_detail"] = kit.truncate(detail1)
        metrics["listing_shown"] = listing_shown
        metrics["listing_total"] = listing_total
        metrics["hidden_tab_rows_in_pool"] = a_in_pool
        metrics["active_tab_rows_in_pool"] = b_in_pool
        metrics["frames_rows"] = frames1
        metrics["prune"] = header1.get("prune")
        metrics["gate"] = header1.get("gate")
        result["sidecar_listing"] = str(path1)
        if metrics["truncated"]:
            notes.append(f"walk truncated (pool={pool1}, walked="
                         f"{metrics['walked']}, 1.5 s budget at this "
                         "corpus, measured 1103-1225) — "
                         "hidden_tab_rows_in_pool is a LOWER bound, a "
                         "positive count still proves the bug")

        # -- VS-67 AC #2: the "hidden cells lie" tally ----------------------
        # Per name class over the POOL rows: how many still report the
        # showing+visible pair VS-47 would trust, and how many carry a
        # rect touching the walked window's box (measured run: hidden
        # file-a cells report both — states AND rect cannot separate
        # them; that is precisely why the fix needs the tab structure).
        # Rects join to the node_rects pass by element name; the box is
        # the walked frame's own box key. The rect pass is CAP-limited
        # (measured: 381 rows, tab A only), so the full-coverage raw
        # probe dump backfills the names it never reached.
        box = next((f.get("box") for f in walked_frames
                    if isinstance(f.get("box"), list)), None)
        info_by_name: dict[str, dict] = {}
        for r in list(rect_rows) + raw_rows:
            nm = str(r.get("name") or "").lower()
            if nm and nm not in info_by_name:
                info_by_name[nm] = {"rect": r.get("rect"),
                                    "states": r.get("states") or []}
        if box is None:
            notes.append("no walked-frame box in the sidecar — "
                         "ac2_hidden_cells_lie rect columns read "
                         "in-box=False for every row")
        metrics["ac2_hidden_cells_lie"] = {
            "window_box": box,
            "file_a_hidden_tab": _lie_tally(pool_rows1, A_PREFIX,
                                            info_by_name, box),
            "file_b_active_tab": _lie_tally(pool_rows1, B_PREFIX,
                                            info_by_name, box)}

        # -- post-fix regression gates on the listing sidecar -------------
        # THE flipped gate: the old repro reading (hidden-tab rows in
        # the pool) is now the failure.
        check("no-hidden-tab-pooling", a_in_pool == 0,
              f"{a_in_pool} file-a-* row(s) sit in the pool while tab B "
              "is active — the tab-structure gate (Selection over the "
              "stacked pages) must prune every off-tab row before the "
              "pool is built")
        check("active-tab-still-pooled", b_in_pool > 0,
              f"zero file-b-* rows in the pool — the gate must prune "
              "hidden pages, not the selected tab's content "
              f"(pool={pool1}, walked={ae1.get('walked')}, "
              "truncated="
              f"{ae1.get('truncated')})")
        prune1 = header1.get("prune") or {}
        check("tab-counters", prune1.get("off_tabs") == 1
              and prune1.get("tabs_unjudged") == 0,
              f"prune={prune1!r} — with one hidden tab the walked "
              "window must show off_tabs==1 and tabs_unjudged==0 "
              "(a 0 means the axis never judged, an N>1 or unjudged>0 "
              "means it judged wrong or not at all)")
        pages1 = header1.get("pages") or []
        sel = [p for p in pages1 if p.get("reason") == "selected-tab"]
        off = [p for p in pages1 if p.get("reason") == "off-tab"]
        check("pages-structure", len(sel) == 1 and sel[0].get("walked")
              and len(off) >= 1 and not any(p.get("walked") for p in off),
              f"pages rows {kit.truncate(pages1, 400)!r} — the fresh "
              "session must carry exactly one walked selected-tab row "
              "and >=1 walked=False off-tab row (axis-off leg rows like "
              "no-container/ambiguous-container mean the gate was off)")
        pages_names = " ".join(str(p.get("name") or "") for p in pages1)
        check("pages-tab-names", B_BASE in pages_names
              and A_BASE in pages_names,
              f"pages rows {kit.truncate(pages1, 400)!r} — the capture "
              f"must name BOTH tabs ({A_BASE!r}, {B_BASE!r}); this is "
              "what the off_tabs counter is asserting about")

        # -- 8. evidence pass B: named clicks (tab B active) --------------
        # click-b must FIRE (Selection.selectChild lane, VS-25); click-a
        # (hidden tab) and the past-fold name must be REFUSED and must
        # never fire. NONE-or-AMBIG per the module comment: the pool's
        # ~40 sibling names sit at difflib ratio >= 0.8, so rung 5 may
        # answer AMBIG where a plain name would answer NONE — both are
        # refusals; the strict reading and the answering rung are
        # recorded so the capture says which one this was.
        # REFUSALS FIRST, the firing open click LAST (live run 204312):
        # click-b's Return maps Kate mid-inject and the editor steals
        # the focused identity, so every LATER phrase resolves in the
        # OPENER's tree — 'click file-a-001.txt' then FIRED on a Kate
        # recent-files entry and the refusal gates silently measured
        # the wrong app. Delivering the refusals first runs them while
        # Dolphin still holds focus; the opener lands only after the
        # trio has asserted everything. Each gate keys off the event
        # carrying ITS OWN phrase's delivery tag (kit.deliver_tags over
        # this list), so reordering cannot cross-wire the assertions.
        phrases_b = [f"click {FILE_A}", f"click {FILE_B_FOLD}",
                     f"click {FILE_B}"]
        tags_b = kit.deliver_tags(phrases_b)
        events2 = ctx.inject(phrases_b)
        click_rows: dict[str, dict] = {}
        missing = []
        for label, tag in (("click_a", tags_b[0]),
                           ("click_fold", tags_b[1]),
                           ("click_b", tags_b[2])):
            ae = kit.event_for(events2, tag, "atspi")
            de = kit.event_for(events2, tag, "deliver")
            if ae is None:
                missing.append(f"{label} (g={tag})")
                continue
            row = {"phrase": phrases_b[int(tag[1:]) - 1],
                   "verdict": str(ae.get("verdict") or ""),
                   "error": kit.truncate(ae.get("detail")
                                         or (de or {}).get("error") or ""),
                   "deliver_error": bool(de and de.get("error"))}
            header_x, pool_x, _path = kit.sidecar(art, "inject-2", ae)
            if header_x is None:
                notes.append(f"{label} sidecar missing "
                             f"({ae.get('file')!r}) — lane/rung not "
                             "recordable")
            else:
                res = header_x.get("resolution") or {}
                row["lane"] = str(header_x.get("action") or "")
                row["rung"] = res.get("rung")
                row["candidates"] = [m.get("name")
                                     for m in (res.get("matches") or [])[:3]]
                row["sidecar_pool_rows"] = len(pool_x or [])
                row["file_a_rows_in_pool"] = _count_prefix(pool_x or [],
                                                           A_PREFIX)
            click_rows[label] = row
        if missing:
            ctx.fail(f"a8/atspi-events-clicks: the click capture lost "
                     f"{', '.join(missing)} — the verdicts are "
                     "unmeasurable")
            return finish(1)
        metrics.update(click_rows)
        check("active-click-fires",
              click_rows["click_b"]["verdict"] == "FIRED"
              and not click_rows["click_b"]["deliver_error"],
              f"click-b verdict {click_rows['click_b']['verdict']!r}, "
              f"deliver error={click_rows['click_b']['deliver_error']} — "
              "the active tab's own name must fire (Selection.selectChild "
              "lane); recorded: "
              f"{kit.truncate(click_rows['click_b'])}")
        check("hidden-click-refused",
              click_rows["click_a"]["verdict"] in ("NONE", "AMBIG"),
              f"click-a (hidden-tab name) verdict "
              f"{click_rows['click_a']['verdict']!r} — must refuse, "
              "never fire (recorded: "
              f"{kit.truncate(click_rows['click_a'])})")
        check("fold-click-refused",
              click_rows["click_fold"]["verdict"] in ("NONE", "AMBIG"),
              f"click on the past-fold name {FILE_B_FOLD!r} verdict "
              f"{click_rows['click_fold']['verdict']!r} — decision-15 "
              "cull must keep it refused while unscrolled (recorded: "
              f"{kit.truncate(click_rows['click_fold'])})")
        for label, strict in (("click_a", "hidden-tab click refused"),
                              ("click_fold", "fold click refused")):
            verdict = click_rows[label]["verdict"]
            if verdict == "NONE":
                notes.append(f"{strict} as clean NONE (rung="
                             f"{click_rows[label].get('rung')})")
            elif verdict == "AMBIG":
                notes.append(f"{strict} as AMBIG ambiguity report "
                             f"(rung={click_rows[label].get('rung')}, "
                             f"candidates="
                             f"{click_rows[label].get('candidates')}) — "
                             "rung-5 near-sibling effect, still refused")

        # Pass B is NOT opener-free (live run 204312: click-b's FIRED
        # selection + Return mapped a Kate window late). The polled
        # cleanup closes it and re-focuses Dolphin before the shot and
        # the open leg — selected.png must see the file list, and the
        # open leg must resolve against the Dolphin tree, not Kate's.
        clean_b = _clean_opener(ctx, "pass B")
        metrics["opener_cleanup_passB"] = {
            "closed": clean_b["closed"], "survivors": clean_b["survivors"]}
        check("opener-cleanup-passB",
              not clean_b["survivors"] and clean_b["focused"],
              f"after pass B: opener survivors {clean_b['survivors']!r}, "
              f"active window {clean_b['active']!r} — click-b's Return "
              "opens the default app ASYNC (run 204312); selected.png "
              "and the whole open leg below need a clean, "
              "Dolphin-focused desktop")

        # Vision artifact after the click leg: tab B active, file-b-001
        # selected, no file-a row selected anywhere (probes.screenshot:
        # grim first, spectacle -b -n -o fallback, non-empty verified).
        def _shot(name: str) -> None:
            try:
                ctx.probes.screenshot(ctx.g, art / name)
                check(f"vision-{name}", (art / name).stat().st_size > 0,
                      f"{name} is empty — no visual evidence for the "
                      "vision pass")
            except (ctx.probes.ProbeError, OSError) as e:
                ctx.fail(f"a8/vision-{name}: {kit.truncate(e)}")

        _shot("selected.png")

        # -- 8b. VS-25.1 SINGLE-SELECTION OPEN leg (tab B still active) --
        # The owner's gate: a fresh click always lands on exactly ONE
        # selection (clear-then-select), and the Return lane opens only
        # when that is CERTAIN. TWO injects: X1 clicks file-b-002 (its
        # count==1 reading is the clear-before-select proof against pass
        # B's selection of file-b-001), X2 clicks file-b-003 (its
        # count==1 is the owner gate ACROSS the clicks — 002 cleared).
        # TWO because the Return opens the file with the desktop's real
        # handler — Kate live-measured, xdg defaults do not take for a
        # fresh same-session set — and the editor steals the focused
        # identity: a click from X1's inject after the Return would walk
        # Kate's tree. So each click is one inject, each followed by
        # owner-style cleanup: close every window that appeared since
        # the recorded pre-click list (fallback kill), re-focus Dolphin.
        # openfiles.png lands after X2's cleanup: ONLY file-b-003.txt
        # selected, no editor over the list.
        def _open_click(label: str, phrase: str) -> bool:
            """One opening click + gates, then the polled opener
            cleanup (_clean_opener: close every late-mapping opener
            window, pkill the blunt process, re-focus Dolphin). False =
            the capture lost the event (caller finishes 1); gate
            failures themselves ride on check() like every other leg."""
            evs = ctx.inject([phrase])
            tag = kit.deliver_tags([phrase])[0]
            ae_o = kit.event_for(evs, tag, "atspi")
            de_o = kit.event_for(evs, tag, "deliver")
            if ae_o is None:
                ctx.fail(f"a8/atspi-event-{label}: the opening-click "
                         f"capture lost {phrase!r} (g={tag}) — the open "
                         "gates are unmeasurable")
                return False
            row = {"phrase": phrase,
                   "verdict": str(ae_o.get("verdict") or ""),
                   "selection_count": ae_o.get("selection_count"),
                   "key": ae_o.get("key"),
                   "open_note": ae_o.get("open_note"),
                   "deliver_error": bool(de_o and de_o.get("error"))}
            metrics[label] = row
            fired = check(f"{label}-fires",
                          row["verdict"] == "FIRED"
                          and not row["deliver_error"],
                          f"{label} ({phrase!r}) verdict "
                          f"{row['verdict']!r}, deliver error="
                          f"{row['deliver_error']} — recorded: "
                          f"{kit.truncate(row)}")
            if fired and _open_fields_ok(check, label, ae_o):
                check(f"single-selection-{label}",
                      ae_o.get("selection_count") == 1,
                      f"selection_count reads "
                      f"{ae_o.get('selection_count')!r} after "
                      f"{phrase!r} — the owner gate: the lane clears the "
                      "parent selection before selecting, so every "
                      "fresh click lands on exactly one item (X1 proves "
                      "it against pass B's selection, X2 across the "
                      "clicks; null = the count was unreadable, which "
                      "also blocks the key)")
                _open_key_note(check, label, ae_o)
            # The Return opened the file with the desktop's default app
            # (Kate on the live guest) — and mapped it 1-3 s LATE (run
            # 204312), so the cleanup POLLS for opener-titled windows
            # instead of diffing window snapshots, then re-focuses
            # Dolphin: the next inject must resolve against the
            # Dolphin tree, never Kate's.
            clean = _clean_opener(ctx, label)
            metrics[f"{label}_spawned_windows"] = clean["closed"]
            check(f"{label}-windows-closed",
                  not clean["survivors"] and clean["focused"],
                  f"{label}: opener windows closed={clean['closed']!r}, "
                  f"survivors={clean['survivors']!r}, active="
                  f"{clean['active']!r} — a surviving opener (or focus "
                  "left on it) makes the next click and the openfiles "
                  "shot measure Kate, not the file list")
            return True

        if not _open_click("click_b2", f"click {FILE_B_2}"):
            return finish(1)
        if not _open_click("click_b3", f"click {FILE_B_3}"):
            return finish(1)
        _shot("openfiles.png")

        # -- 9. TAB SWITCH leg: tab click + title FIRST, then the file --
        # The gate follows the user: firing the page tab switches the
        # window and KWin agrees the title moved; only THEN the file
        # click runs in the switched-to tab. REORDERED after live run
        # 204312: the old ONE-inject order clicked the file before the
        # title poll, its Return mapped Kate, and title-follows-tab read
        # 'file-a-001.txt — Kate'. A page-tab click fires no key lane
        # (not a list row) so nothing opens between the switch and the
        # title; the file click gets its own inject + polled opener
        # cleanup, and switched.png sees file-a-001 selected, Dolphin
        # active, no Kate. close_all (every scenario's first call) is
        # the teardown — a crashed leg leaks no switched tab.
        phrases_sw = [f"click {A_BASE}"]
        tags_sw = kit.deliver_tags(phrases_sw)
        events_sw = ctx.inject(phrases_sw)
        ae_sw = kit.event_for(events_sw, tags_sw[0], "atspi")
        de_sw = kit.event_for(events_sw, tags_sw[0], "deliver")
        if ae_sw is None:
            ctx.fail("a8/atspi-event-switch: the tab-click capture lost "
                     "its atspi event — the chain is unmeasurable")
            return finish(1)
        sw_row = {"phrase": phrases_sw[0],
                  "verdict": str(ae_sw.get("verdict") or ""),
                  "error": kit.truncate(ae_sw.get("detail")
                                        or (de_sw or {}).get("error") or ""),
                  "deliver_error": bool(de_sw and de_sw.get("error"))}
        # Runner dirs are inject-<call number>: 1 listing (pass A), 2
        # click trio (pass B), 3 open click X1 (file-b-002), 4 open click
        # X2 (file-b-003), 5 this tab click, 6 the post-switch file
        # click, 7 folder (9b). (8b's open clicks and this split shifted
        # these from inject-3.)
        header_sw, _, _ = kit.sidecar(art, "inject-5", ae_sw)
        if header_sw is not None:
            sw_row["lane"] = str(header_sw.get("action") or "")
        metrics["tab_switch"] = sw_row
        check("tab-switch-fires",
              sw_row["verdict"] == "FIRED" and not sw_row["deliver_error"],
              f"clicking the page tab {A_BASE!r} read "
              f"{sw_row['verdict']!r} (deliver error="
              f"{sw_row['deliver_error']}) — the Selection lane must "
              "switch tabs")

        # Title truth BEFORE any file click (pinned env, kdotool
        # getactivewindow getwindowname — probes.active_window). The
        # switch landed via D-Bus; KWin's caption follows within the
        # poll. Nothing can open a window in this window of time — the
        # page tab gets no Return.
        title_now = ""
        for _ in range(8):
            try:
                title_now = ctx.probes.active_window(ctx.g)
            except ctx.probes.ProbeError as e:
                title_now = f"<probe error: {e}>"
            if A_BASE in title_now:
                break
            time.sleep(1)
        metrics["title_after_switch"] = title_now
        check("title-follows-tab", A_BASE in title_now,
              f"the active window title reads {title_now!r} after "
              f"switching tabs — it must name {A_BASE!r}")

        phrases_ca = [f"click {FILE_A}"]
        tags_ca = kit.deliver_tags(phrases_ca)
        events_ca = ctx.inject(phrases_ca)
        ae_ca = kit.event_for(events_ca, tags_ca[0], "atspi")
        de_ca = kit.event_for(events_ca, tags_ca[0], "deliver")
        if ae_ca is None:
            ctx.fail("a8/atspi-event-click-a: the post-switch file-click "
                     "capture lost its atspi event — the chain is "
                     "unmeasurable")
            return finish(1)
        ca_row = {"phrase": phrases_ca[0],
                  "verdict": str(ae_ca.get("verdict") or ""),
                  "error": kit.truncate(ae_ca.get("detail")
                                        or (de_ca or {}).get("error") or ""),
                  "deliver_error": bool(de_ca and de_ca.get("error"))}
        header_ca, pool_ca, _ = kit.sidecar(art, "inject-6", ae_ca)
        if header_ca is not None:
            ca_row["file_a_rows_in_pool"] = _count_prefix(pool_ca or [],
                                                          A_PREFIX)
        metrics["click_a_after_switch"] = ca_row
        check("hidden-name-fires-after-switch",
              ca_row["verdict"] == "FIRED" and not ca_row["deliver_error"],
              f"after the switch, click {FILE_A!r} read "
              f"{ca_row['verdict']!r} — the gate must follow the user: "
              "the former hidden tab is now the selected one and its "
              "names fire")
        clean_sw = _clean_opener(ctx, "switch file click")
        metrics["opener_cleanup_switch"] = {
            "closed": clean_sw["closed"], "survivors": clean_sw["survivors"]}
        check("opener-cleanup-switch",
              not clean_sw["survivors"] and clean_sw["focused"],
              f"after the post-switch file click: opener survivors "
              f"{clean_sw['survivors']!r}, active window "
              f"{clean_sw['active']!r} — the Return opened the default "
              "app async (run 204312 stole the title check here once); "
              "switched.png below needs file-a-001 selected under a "
              "focused Dolphin")
        _shot("switched.png")

        # -- 9b. VS-25.1 OPEN-FOLDER leg, LAST (tab A is now active) -----
        # LAST on purpose: the navigation renames the window title, so
        # it runs after every title assertion that expects the tab
        # names. The fixture folder lives in BOTH dirs; with tab A the
        # walked tab its row fires through the same list lane, and with
        # a certain single selection the lane presses Return — on a
        # folder that NAVIGATES the tab, and the active title is the
        # proof. The leg opens with an opener cleanup (fact 2/3: pass
        # B's, X1's, X2's and the switch file click's Returns may each
        # have mapped a late Kate): _clean_opener closes every opener-
        # titled window and re-focuses Dolphin, so the leg's baseline is
        # a no-opener desktop; then the click, then the title poll.
        clean_f = _clean_opener(ctx, "folder leg")
        metrics["folder_leg_opener_cleanup"] = {
            "closed": clean_f["closed"], "survivors": clean_f["survivors"]}
        check("folder-leg-extra-windows-closed",
              not clean_f["survivors"] and clean_f["focused"],
              f"at the folder leg's start: opener survivors "
              f"{clean_f['survivors']!r}, active window "
              f"{clean_f['active']!r} — a surviving opener (or focus "
              "left on it) means the folder click and openfolder.png "
              "below land in / measure the wrong window")
        phrases_f = [f"click {SUB_BASE}"]
        tags_f = kit.deliver_tags(phrases_f)
        events_f = ctx.inject(phrases_f)
        ae_f = kit.event_for(events_f, tags_f[0], "atspi")
        de_f = kit.event_for(events_f, tags_f[0], "deliver")
        if ae_f is None:
            ctx.fail("a8/atspi-event-folder: the open-folder capture "
                     "wrote no atspi event — the leg is unmeasurable")
            return finish(1)
        folder_row = {
            "phrase": phrases_f[0],
            "verdict": str(ae_f.get("verdict") or ""),
            "selection_count": ae_f.get("selection_count"),
            "key": ae_f.get("key"),
            "open_note": ae_f.get("open_note"),
            "deliver_error": bool(de_f and de_f.get("error"))}
        metrics["folder_open"] = folder_row
        fired_f = check("folder-click-fires",
                        folder_row["verdict"] == "FIRED"
                        and not folder_row["deliver_error"],
                        f"clicking the folder row read "
                        f"{folder_row['verdict']!r} (deliver error="
                        f"{folder_row['deliver_error']}) — recorded: "
                        f"{kit.truncate(folder_row)}")
        if fired_f and _open_fields_ok(check, "folder", ae_f):
            check("single-selection-folder",
                  ae_f.get("selection_count") == 1,
                  f"selection_count reads "
                  f"{ae_f.get('selection_count')!r} after the folder "
                  "click — the owner gate: exactly one item must be "
                  "certain before the key lane may press Return")
            _open_key_note(check, "folder", ae_f)
        # The navigation proof (same pinned kdotool probe as the switch
        # leg): the active title follows the tab into e2e-sub-open. The
        # 8 s poll absorbs the D-Bus + KWin caption lag; a null key with
        # a skip reason above reads as an honest title failure here.
        title_nav = ""
        for _ in range(8):
            try:
                title_nav = ctx.probes.active_window(ctx.g)
            except ctx.probes.ProbeError as e:
                title_nav = f"<probe error: {e}>"
            if SUB_BASE in title_nav:
                break
            time.sleep(1)
        metrics["title_after_folder_open"] = title_nav
        check("title-follows-folder", SUB_BASE in title_nav,
              f"the active window title reads {title_nav!r} after the "
              f"folder click — the Return lane must NAVIGATE the tab "
              f"into {SUB_BASE!r} (event: {kit.truncate(folder_row)})")
        _shot("openfolder.png")

        # -- bug-signature reading (recorded; the gate above enforces) ---
        repro = a_in_pool > 0
        result["repro"] = repro
        metrics["repro_bug_signature"] = {
            "hidden_rows_pooled_while_tab_b_active": repro,
            "expected_post_fix": False}
        if repro:
            ctx.log(f"a8: BUG SIGNATURE STILL PRESENT — file-a rows in "
                    f"pool={a_in_pool} (named above; clicks recorded: "
                    f"a={click_rows['click_a']['verdict']}, "
                    f"b={click_rows['click_b']['verdict']}, "
                    f"fold={click_rows['click_fold']['verdict']})")

        headers = ["check", "pass", "detail"]
        result["checks_table"] = kit.table_text(
            headers, [[c["check"], "PASS" if c["pass"] else "FAIL",
                       kit.truncate(c["detail"], 90)] for c in checks])
        ctx.log("checks:\n" + result["checks_table"])
        return finish(0 if not ctx.failed_steps else 1)
    except Exception:
        ctx.fail("a8/raised: scenario crashed:\n"
                 + traceback.format_exc()[-1200:])
        return finish(1)
    finally:
        # (e): early exits still land here — close every Dolphin window
        # (main + spawned alike). Logging only, never flips the verdict.
        _teardown(ctx)
