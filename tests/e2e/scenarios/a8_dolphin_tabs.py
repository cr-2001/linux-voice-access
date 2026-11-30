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
     (file-a-001.txt..file-a-500.txt) and /home/tester/e2e-tabB-dir
     (file-b-001.txt..file-b-500.txt) — 1000 empty files, ONE ssh call,
     names unique across the dirs and greppable by prefix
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
  8. Evidence pass B (tab B still active), ONE inject call:
     `click file-b-001.txt`  -> must FIRE (FIRED, deliver carries no
        error) through the Selection.selectChild lane; the fired lane
        string is RECORDED from the sidecar (header action), not gated.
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
     Then spectacle screenshot `selected.png`.
  9. TAB SWITCH leg, ONE inject call: `click e2e-tabA-dir` (the hidden
     page tab, fired through the same Selection lane) then
     `click file-a-001.txt` -> FIRED. GATE: probes.active_window
     (kdotool getactivewindow getwindowname, pinned env) now names
     e2e-tabA-dir — the gate follows the user across switches. Then
     screenshot `switched.png`.

PASS gate: every capture exists AND every post-fix gate green. Any
harness breakage (window count wrong, tabs never formed, capture
missing) ctx.fail()s with its own named step; the captures stay on disk
either way. result.json "repro" keeps the OLD bug-signature reading
(file-a rows pooled) — post-fix it must read False.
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
    touch) rebuilds both fixture dirs and prints the two file counts.
    Idempotent: rm -rf of exactly these two paths first, so re-runs on
    an unrestored guest measure the same tree. Returns False (after a
    named ctx.fail) when the counts never read back."""
    n = FILES_PER_TAB
    cmd = (f"bash -c 'set -e; rm -rf {DIR_A} {DIR_B}; mkdir -p {DIR_A} "
           f"{DIR_B}; touch {DIR_A}/{A_PREFIX}{{001..{n}}}.txt "
           f"{DIR_B}/{B_PREFIX}{{001..{n}}}.txt; "
           f"echo $(ls {DIR_A} | wc -l) $(ls {DIR_B} | wc -l)'")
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
                                "create 2 dirs x FILES_PER_TAB files "
                                "(one bash command)",
                                "dolphin DIR_A DIR_B (tabs of one window)",
                                "exactly-one-window + active-tab title",
                                "raw dump gate (page tabs, file-b present)",
                                "node_rects read-only pass",
                                "inject: what can I click (pool must hold "
                                "only tab B, prune/pages counters)",
                                "inject: click file-b-001 (FIRED); click "
                                "file-a-001 (refused); click file-b-500 "
                                "(fold-refused) -> selected.png",
                                "inject: click e2e-tabA-dir (switch); "
                                "click file-a-001 (FIRED) + title names "
                                "tab A -> switched.png"],
              "phrases_delivered": [
                  "what can I click", f"click {FILE_B}",
                  f"click {FILE_A}", f"click {FILE_B_FOLD}",
                  f"click {A_BASE}", f"click {FILE_A}"],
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
        phrases_b = [f"click {FILE_B}", f"click {FILE_A}",
                     f"click {FILE_B_FOLD}"]
        tags_b = kit.deliver_tags(phrases_b)
        events2 = ctx.inject(phrases_b)
        click_rows: dict[str, dict] = {}
        missing = []
        for label, tag in (("click_b", tags_b[0]), ("click_a", tags_b[1]),
                           ("click_fold", tags_b[2])):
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

        # -- 9. TAB SWITCH leg: click the tab, then its own file ---------
        # The gate follows the user: firing the page tab switches the
        # window, the next walk pools tab A, file-a-001 fires, and KWin
        # agrees the title moved. close_all (every scenario's first
        # call) is the teardown — a crashed leg leaks no switched tab.
        phrases_c = [f"click {A_BASE}", f"click {FILE_A}"]
        tags_c = kit.deliver_tags(phrases_c)
        events3 = ctx.inject(phrases_c)
        ae_sw = kit.event_for(events3, tags_c[0], "atspi")
        de_sw = kit.event_for(events3, tags_c[0], "deliver")
        ae_ca = kit.event_for(events3, tags_c[1], "atspi")
        de_ca = kit.event_for(events3, tags_c[1], "deliver")
        if ae_sw is None or ae_ca is None:
            ctx.fail("a8/atspi-events-switch: the tab-switch capture "
                     "lost an atspi event — the chain is unmeasurable")
            return finish(1)
        sw_row = {"phrase": phrases_c[0],
                  "verdict": str(ae_sw.get("verdict") or ""),
                  "error": kit.truncate(ae_sw.get("detail")
                                        or (de_sw or {}).get("error") or ""),
                  "deliver_error": bool(de_sw and de_sw.get("error"))}
        ca_row = {"phrase": phrases_c[1],
                  "verdict": str(ae_ca.get("verdict") or ""),
                  "error": kit.truncate(ae_ca.get("detail")
                                        or (de_ca or {}).get("error") or ""),
                  "deliver_error": bool(de_ca and de_ca.get("error"))}
        header_ca, pool_ca, _ = kit.sidecar(art, "inject-3", ae_ca)
        if header_ca is not None:
            ca_row["file_a_rows_in_pool"] = _count_prefix(pool_ca or [],
                                                          A_PREFIX)
        header_sw, _, _ = kit.sidecar(art, "inject-3", ae_sw)
        if header_sw is not None:
            sw_row["lane"] = str(header_sw.get("action") or "")
        metrics["tab_switch"] = sw_row
        metrics["click_a_after_switch"] = ca_row
        check("tab-switch-fires",
              sw_row["verdict"] == "FIRED" and not sw_row["deliver_error"],
              f"clicking the page tab {A_BASE!r} read "
              f"{sw_row['verdict']!r} (deliver error="
              f"{sw_row['deliver_error']}) — the Selection lane must "
              "switch tabs")
        check("hidden-name-fires-after-switch",
              ca_row["verdict"] == "FIRED" and not ca_row["deliver_error"],
              f"after the switch, click {FILE_A!r} read "
              f"{ca_row['verdict']!r} — the gate must follow the user: "
              "the former hidden tab is now the selected one and its "
              "names fire")

        # Title truth (pinned env, kdotool getactivewindow getwindowname
        # — probes.active_window). Poll briefly: the switch landed via
        # D-Bus and KWin's caption follows within the inject pacing.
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
        _shot("switched.png")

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
