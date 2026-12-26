#!/usr/bin/env python3
"""a7_offview_cull.py —: the production walk culls pool nodes whose
rect lies fully outside the walked window's frame box (card A7). "What the
speaker cannot see is never interactable" — a below-the-fold link is gone
from the pool until the user scrolls it in.

Canonical state (fixture order, stated explicitly — each call is a gate):
  1. fixture.close_all()
  2. fixture.firefox_page(long-article.html)   — one window, top of page,
     unscrolled (exactly a2's window-1 state, minus the second window)
  3. fixture.focus_window(<the page's title>)  — the daemon walks the
     FOCUSED app with the KWin caption as active_title
  3b. raw-tree content gate: the probe dump must carry EVERY named link
     the page HTML guarantees; the first production walk that visits less
     than WALKED_FLOOR triggers ONE accessibility re-activation
     (IsEnabled false->true — makes Gecko rebuild its lazy subtree) and a
     re-tag
  4. (step C only) open_firefox_tabs(...) from a2_resolver_corpus brings
     window 1 to >= 2 `page tab` rows — the dump-gated tab helper — so the
     first tab's document is a hidden one

What this proves, in order. Measured reference for this exact fixture
(the repo page, guests 2026-11-30, both stacks): walked ~105-111, pool 8,
~32-33 rows culled outside the frame box [0,0,1280,754]-ish, 0 unjudged.
(The 904/470/26-of-444 triple in bench/offview-2026-11-29.md measures a
richer bench page that no longer exists — provenance reported to the
owner; it is NOT this scenario's floor source.)

  A. `show numbers` answers with the visible band only: verdict ONE,
     the atspi event's pool count <= POOL_CEILING (order of the measured
     8 — Firefox chrome, tab strip, and the top of the article), the
     sidecar's pool rows contain NO below-the-fold page link (Deep
     Reference Lane, Contact Page) and DO contain the page-top nav link
     (Chapter One Origin, taken from the fixture page itself).
  B. The trace says so honestly, from the same capture: prune.out_of_view
     >= OUT_OF_VIEW_FLOOR (clickables only; measured 3 top-of-fixture,
     51 scrolled-wiki), the walked frames
     row carries `box` (a
     full-screen-ish [x,y,w,h]) and its own `out_of_view` >= the floor,
     truncated False — the walk still VISITED the whole page (walked >=
     WALKED_FLOOR) and only its below-the-fold rows left the pool. The
     prune dict also answers for the unjudged class (rects_unjudged,
     boxes_unjudged present; both 0 on this Gecko page, as measured).
  C. The old hidden-document pruning keeps its own axis: open a second
     tab, re-tag, and the new capture shows docs_hidden >= 1 while
     out_of_view stays within tolerance of the step-B count — the hidden
     document's nodes are never re-counted as out_of_view (no
     double-cull) and its pruning did not shrink the visible band either.
  D. `click Deep Reference Lane` is refused while it stays below the
     fold: verdict NONE with the deliver line carrying the executor's
     loud error, and the window title proves nothing navigated. (The
     scrolled-into-view FIRE of the same phrase is a2's scroll step.)
  E. Scroll regression (both stacks): End chord, dump-gated
     settle, re-tag — BOTH below-the-fold names must now be IN the pool
     and above-fold ones out. Gecko reports the fixture's (and Wikipedia's)
     wrapper <section> with above-screen extents once scrolled; a box test
     on every node blacked the article out at that container, so the box
     test judges clickables only and containers are always descended.

Artifacts: <art>/dump-a7-page.jsonl (the raw rect-carrying node dump of
the fixture state — replays through tests/bench/bench_atspi_resolve.py), the
per-command sidecars + events.jsonl under inject-N/debug/, result.json.

Exit 0 = the cull holds end-to-end (pool size, pool membership, counted
culled rows, frame box on the frames row) and the old prune keys still
count their own documents separately.
"""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path

if __package__ in (None, ""):  # direct-run fallback (not how run_scenario
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # imports us
    from s1_helpers import atspi_evidence_helpers as kit
    from a2_resolver_corpus import PROFILE, open_firefox_tabs
else:
    from .s1_helpers import atspi_evidence_helpers as kit
    from .a2_resolver_corpus import PROFILE, open_firefox_tabs, scrolled_into_view

PAGES = Path(__file__).resolve().parents[1] / "pages"
GUEST_PAGES = "/home/tester/linux_voice_access/tests/e2e/pages"
LONG_URL = f"file://{GUEST_PAGES}/long-article.html"
GUEST_TMP = "/home/tester/e2e-a7"  # absolute: probes.atspi_dump shlex-quotes
# the remote path, so "~/" would not expand

#: below-the-fold names of tests/e2e/pages/long-article.html: the rail link
#: four containers deep and the footer link. Both are IN the raw tree (the
#: probe dump proves it) and must be OUT of the daemon's pool (the sidecar
#: proves it) until someone scrolls.
DEEP_LINK_NAME = "Deep Reference Lane"
FOOTER_LINK_NAME = "Contact Page"
CLICK_PHRASE = f"click {DEEP_LINK_NAME}"

#: The ceilings/floors bracket the repo page's MEASURED committed-tree
#: numbers, both stacks: wayland walked 111 / pool 8 / out_of_view 32;
#: x11 walked 105 / pool 8 / out_of_view 33. A missing cull
#: leaks ~90 rows into the pool, a swallowed pool reads 0, a vanished
#: counter reads None — all trip these brackets.
POOL_CEILING = 60
#: clickables only (containers are never box-
#: judged, so paragraphs/sections do not inflate the count): the top
#: fixture walk culls exactly the below-the-fold links (measured 3, both
#: stacks); the scrolled wiki leg culled 51 above-fold ones (mirror).
OUT_OF_VIEW_FLOOR = 2
WALKED_FLOOR = 90
#: the warm retry's walk budget after re-activating accessibility
WARM_WAIT_S = 20
#: step C: opening a tab must not move out_of_view by more than this — the
#: hidden document is counted under docs_hidden, its rows never migrate
#: into out_of_view (the no-double-cull proof)
OOV_DRIFT_TOL = 60
#: E2: the bug was found on en.wikipedia.org/wiki/Variable_shadowing and a
#: hand-built local page never reproduced its broken scrolled extents
#: (seven CSS wrapper variants report honest rects), so the fixture is a
#: vendored copy of the article itself: real HTML, both style bundles,
#: JS stripped, title retitled (tests/e2e/pages/wiki-probe*, CC BY-SA
#: text, fetched 2026-12-24). Owner ruling 2026-12-24: no live websites
#: in the suite — the live URL made this leg depend on guest network.
WIKI_URL = f"file://{GUEST_PAGES}/wiki-probe.html"
WIKI_TITLE = "Probe Item 2 - Wikipedia"
WIKI_NAMES = ("overloading", "type polymorphism", "name binding")


def run(ctx) -> int:
    art = ctx.art
    stack = getattr(ctx, "stack", "wayland")
    findings: list[str] = []
    notes: list[str] = []
    checks: list[dict] = []
    result = {
        "scenario": "a7_offview_cull",
        "stack": stack,
        "fixture_order": [
            "close_all",
            "firefox_page(long-article)",
            "focus_window(window 1)",
            "open_firefox_tabs(>=2 on window 1) [step C]",
        ],
        "checks": checks,
        "findings": findings,
        "notes": notes,
        "dumps": {},
        "replay": {},
    }

    def check(name: str, ok: bool, detail: str, hard: bool = True) -> bool:
        checks.append({"check": name, "pass": bool(ok), "detail": detail})
        if not ok and hard:
            ctx.fail(f"a7/{name}: {detail}")
        if not ok and not hard:
            findings.append(f"{name}: {detail}")
        return bool(ok)

    def finish(rc: int) -> int:
        result["verdict"] = "PASS" if rc == 0 else "FAIL"
        result["failed_steps"] = list(ctx.failed_steps)
        path = kit.write_result(art, result)
        ctx.log(f"result.json written: {path}")
        return rc

    # page facts straight from the fixture HTML — the scenario speaks only
    # names the page itself guarantees
    alpha_title = kit.page_title(PAGES / "long-article.html")
    link_texts = [lk["text"] for lk in kit.page_links(PAGES / "long-article.html")]
    if DEEP_LINK_NAME not in link_texts or FOOTER_LINK_NAME not in link_texts:
        ctx.fail(
            f"a7/fixture-page: {DEEP_LINK_NAME!r}/{FOOTER_LINK_NAME!r} "
            f"not in the fixture's links {link_texts} — the page "
            "changed under the scenario, re-pin it before running"
        )
        return finish(1)
    top_link = link_texts[0]  # <nav> right under <h1>: always visible

    # -- fixture ----------------------------------------------------------------
    try:
        ctx.fixture.close_all()
        ctx.fixture.firefox_page(LONG_URL, profile=PROFILE)
        ctx.fixture.focus_window(re.escape(alpha_title))
    except ctx.probes.ProbeError as e:
        ctx.fail(f"a7/fixture: single-window Firefox state never formed: {e}")
        return finish(1)

    # A blanked/locked session falsifies AT-SPI (VM-PLAYBOOK): the lock
    # surface occludes every window, Gecko strips SHOWING from documents,
    # and every gate below would honestly measure chrome only. Fail loudly
    # here instead of feeding the walk a poisoned tree.
    saver = ctx.g.sh_try(
        f"{ctx.g.env_pre} busctl --user call "
        "org.freedesktop.ScreenSaver /ScreenSaver "
        "org.freedesktop.ScreenSaver GetActive 2>&1"
    )
    check(
        "saver-off",
        "false" in saver,
        f"screensaver engaged ({saver.strip()[:60]!r}) — unlock the guest "
        "(sudo loginctl unlock-session) or revert; a locked session "
        "strips SHOWING and fakes a thin walk",
    )

    wid1 = ""
    try:
        for wid, w in ctx.probes.windows(ctx.g).items():
            if kit.title_matches(w["title"], alpha_title):
                wid1 = wid
                break
    except ctx.probes.ProbeError as e:
        ctx.fail(f"a7/windows: wmctrl unreadable: {e}")
        return finish(1)
    if not wid1:
        ctx.fail(f"a7/windows: no window carries {alpha_title!r}")
        return finish(1)

    # -- raw tree evidence BEFORE any command (rect-carrying probe dump) ----------
    # Gate: the raw dump must carry EVERY named link the page HTML guarantees
    # — the page is small (nav 2 + rail + footer), so names are a complete
    # content commit signal. The repo page's committed tree measures ~50
    # dump rows, walked ~105-111, out_of_view ~32-33, both stacks.
    # Build-waiting proper happens on the PRODUCTION walk
    # below (one re-activation retry): only the walk's own numbers prove a
    # tree is materialized enough to measure the cull against.
    wanted_raw = {
        kit.norm(str(lk["text"]))
        for lk in kit.page_links(PAGES / "long-article.html")
        if str(lk["text"]).strip()
    }
    page_text = ""
    for attempt in range(1, 7):
        try:
            page_text = ctx.probes.atspi_dump(
                ctx.g, f"{GUEST_TMP}-page.jsonl", art / "dump-a7-page.jsonl"
            )
        except ctx.probes.ProbeError as e:
            ctx.fail(f"a7/dump-page: {e}")
            return finish(1)
        raw_rows = kit.rows_for(kit.parse_dump(page_text), app_re=r"firefox")
        raw_names = {kit.norm(str(r.get("name", ""))) for r in raw_rows}
        if wanted_raw <= raw_names:
            break
        ctx.log(
            f"a7: dump still lacks page links (attempt {attempt}, "
            f"have {sorted(raw_names)[:4]}...) — waiting 15s"
        )
        time.sleep(15)
    result["dumps"]["page"] = str(art / "dump-a7-page.jsonl")
    result["replay"] = {
        "host_file": str(art / "dump-a7-page.jsonl"),
        "guest_file": f"{GUEST_TMP}-page.jsonl",
        "command": (
            f"~/linux_voice_access/.venv/bin/python tests/bench/bench_atspi_resolve.py {GUEST_TMP}-page.jsonl"
        ),
        "note": "the RAW tree (every row, rect included) — the cull gates "
        "the daemon's pool only, never the probe's dump",
    }
    raw_rows = kit.rows_for(kit.parse_dump(page_text), app_re=r"firefox")
    raw_names = {kit.norm(str(r.get("name", ""))) for r in raw_rows}
    check(
        "raw-tree-complete",
        kit.norm(DEEP_LINK_NAME) in raw_names and kit.norm(top_link) in raw_names,
        f"{DEEP_LINK_NAME!r} or {top_link!r} missing from the RAW dump — "
        "the page never fully entered the accessibility tree, so a "
        "missing pool name would prove nothing",
    )
    deep_ys = [
        r["rect"][1]
        for r in raw_rows
        if kit.norm(str(r.get("name", ""))) == kit.norm(DEEP_LINK_NAME)
        and isinstance(r.get("rect"), list)
        and len(r["rect"]) == 4
    ]
    result["deep_link_raw_ys"] = deep_ys

    if stack != "wayland":
        # The hint lane ships refused on X11 (stack gate); the cull legs
        # below need the tag walk, so this stack records the refusal only.
        events1 = ctx.inject(["show numbers"])
        de1 = kit.event_for(events1, "i1", "deliver")
        check(
            "x11-refusal",
            de1 is not None and "not available on X11" in str(de1.get("error") or ""),
            f"expected the shipped X11 hint-lane refusal, got {de1!r}",
        )
        result["x11_skip"] = "hint lane refused on X11 — cull legs not run"
        return finish(1 if ctx.failed_steps else 0)

    # -- A+B. one `show numbers`, asserted from the event AND the sidecar ----
    events1 = ctx.inject(["show numbers"])
    de1 = kit.event_for(events1, "i1", "deliver")
    ae1 = kit.event_for(events1, "i1", "atspi_trace")
    check(
        "numbers-route",
        de1 is not None
        and de1.get("route") == "command"
        and de1.get("action") == "atspi"
        and de1.get("target") == "show_numbers"
        and not de1.get("error"),
        f"expected deliver route=command action=atspi target=show_numbers with no error, got {de1!r}",
    )
    if ae1 is None:
        check(
            "atspi-event",
            False,
            "no atspi event for i1 — the debug capture lost the walk entirely",
        )
        return finish(1)
    # Gecko builds its document subtree lazily after a11y activation, and
    # a young tree walks THIN but honestly (walked ~60, out_of_view ~3 on
    # both stacks). ONE retry: re-activate
    # accessibility exactly the way the daemon enables it (IsEnabled
    # false->true — proven live to make Gecko rebuild the tree), then
    # re-tag. If the retry still walks thin, the tree is honestly thin
    # and the floors below fail loudly.
    if (ae1.get("walked") or 0) < WALKED_FLOOR:
        ctx.log(
            f"a7: walk visited only {ae1.get('walked')} nodes — "
            "re-activating accessibility for one retry"
        )
        ctx.g.sh_try(
            f"{ctx.g.env_pre} busctl --user set-property "
            "org.a11y.Bus /org/a11y/bus org.a11y.Status "
            "IsEnabled b false"
        )
        time.sleep(2)
        ctx.g.sh_try(
            f"{ctx.g.env_pre} busctl --user set-property "
            "org.a11y.Bus /org/a11y/bus org.a11y.Status "
            "IsEnabled b true"
        )
        time.sleep(WARM_WAIT_S)
        events1 = ctx.inject(["show numbers"])
        de1 = kit.event_for(events1, "i1", "deliver")
        ae1 = kit.event_for(events1, "i1", "atspi_trace")
        if ae1 is None:
            check("atspi-event", False, "no atspi event after the re-activation retry")
            return finish(1)
        result["warm_retry"] = True
    check(
        "numbers-verdict",
        ae1.get("verdict") == "ONE",
        f"expected verdict ONE for a listing, got {ae1.get('verdict')!r} "
        f"(detail: {kit.truncate(ae1.get('detail'))})",
    )
    pool1 = ae1.get("nodes") or 0
    check(
        "pool-small",
        0 < pool1 <= POOL_CEILING,
        f"atspi event pool={pool1} — measured 8 kept on this page, both "
        f"stacks; >{POOL_CEILING} means the "
        "cull leaked, 0 means the walk answered nothing at all",
    )
    m1 = re.search(r"tagged (\d+) of (\d+)", str(ae1.get("detail") or ""))
    check(
        "tagging-detail",
        bool(m1) and int(m1.group(1)) > 0,
        f"expected 'tagged N of M' with N>0 in the detail, got {kit.truncate(ae1.get('detail'))}",
    )
    check(
        "walk-visited-all",
        (ae1.get("walked") or 0) >= WALKED_FLOOR,
        f"walked={ae1.get('walked')} — the cull keeps nodes out of the "
        f"POOL, the walk must still have VISITED the page (measured 105-111 "
        f"on a committed tree, both stacks; floor {WALKED_FLOOR})",
    )
    check(
        "no-truncation",
        not ae1.get("truncated"),
        f"truncated flag set (nodes={pool1}, walked={ae1.get('walked')}) "
        "— the walk was cut, so the cull counts below are partial",
    )

    header1, pool_rows1, path1 = kit.sidecar(art, "inject-1", ae1)
    if header1 is None:
        check(
            "sidecar-present",
            False,
            f"atspi event names dump {ae1.get('file')!r} but the pulled debug dir has no such file",
        )
        return finish(1)
    result["sidecar_listing"] = str(path1)
    result["trace_single_tab"] = {
        "frames": kit.frames_of(header1),
        "docs": kit.docs_of(header1),
        "prune": header1.get("prune"),
        "gate": header1.get("gate"),
        "truncated": header1.get("truncated"),
        "walked": header1.get("walked"),
    }

    pool_names1 = {kit.norm(str(r.get("name", ""))) for r in (pool_rows1 or [])}
    check(
        "pool-has-top-link",
        kit.norm(top_link) in pool_names1,
        f"{top_link!r} (nav link at the very top of the page, read from "
        f"the fixture HTML) not in the {len(pool_rows1 or [])}-row pool — "
        "a visible page element must survive the cull",
    )
    check(
        "pool-culls-deep-link",
        kit.norm(DEEP_LINK_NAME) not in pool_names1,
        f"{DEEP_LINK_NAME!r} IS in the pool at the top of the page — "
        "below-the-fold rows must be culled until scrolled in",
    )
    check(
        "pool-culls-footer-link",
        kit.norm(FOOTER_LINK_NAME) not in pool_names1,
        f"{FOOTER_LINK_NAME!r} IS in the pool at the top of the page — "
        "the footer sits ~30 paragraphs down",
    )
    if all(isinstance(r.get("name"), str) for r in (pool_rows1 or [])):
        notes.append(
            f"pool rows carry page chrome too: "
            f"{len(pool_rows1 or [])} row(s) around the measured 8 "
            "+ tab-strip/toolbar slack"
        )

    prune1 = header1.get("prune") or {}
    oov1 = prune1.get("out_of_view")
    check(
        "prune-out-of-view",
        isinstance(oov1, int) and oov1 >= OUT_OF_VIEW_FLOOR,
        f"prune={prune1!r} — out_of_view must be an int >= "
        f"{OUT_OF_VIEW_FLOOR} on a committed tree (measured 3: only "
        "below-the-fold CLICKABLES count since 2026-11-30)",
    )
    for k in ("rects_unjudged", "boxes_unjudged"):
        v = prune1.get(k)
        check(
            f"prune-{k.replace('_', '-')}-present",
            isinstance(v, int),
            f"prune dict lacks the int key {k!r}: {prune1!r} — unjudged "
            "nodes are kept AND counted (VS-66 AC #3)",
        )
        if isinstance(v, int) and v != 0:
            findings.append(
                f"prune.{k}={v} on a page measured at 0 "
                "unjudged — rect reads that raise fall in here; "
                "kept-and-counted is legal, the number is the "
                "signal"
            )
    walked_frames = [f for f in kit.frames_of(header1) if f.get("walked")]
    check(
        "one-walked-frame",
        len(walked_frames) == 1,
        f"frames rows: {kit.frames_of(header1)!r} — one focused window "
        "means exactly one walked row",
    )
    if walked_frames:
        fr = walked_frames[0]
        box = fr.get("box")
        box_ok = (
            isinstance(box, list)
            and len(box) == 4
            and all(isinstance(v, (int, float)) for v in box)
            and box[2] >= 1000
            and box[3] >= 500
        )
        check(
            "frame-box-fullscreen",
            box_ok,
            f"walked frames row {fr!r} — box must be the frame's "
            "[x,y,w,h] covering the screen (measured [0,0,1280,754])",
        )
        fo = fr.get("out_of_view")
        check(
            "frame-row-out-of-view",
            isinstance(fo, int) and fo >= OUT_OF_VIEW_FLOOR,
            f"walked frames row out_of_view={fo!r} — the per-frame count "
            f"must reach >= {OUT_OF_VIEW_FLOOR} too (prune sums all "
            "frames)",
        )
        if box_ok and deep_ys:
            bottom = box[1] + box[3]
            result["deep_link_below_fold"] = max(deep_ys) >= bottom
            check(
                "deep-link-below-fold",
                max(deep_ys) >= bottom,
                f"the RAW dump already places {DEEP_LINK_NAME!r} at "
                f"y={max(deep_ys)} vs box bottom {bottom} — below-fold "
                "geometry is the cull's premise",
            )

    # -- C. second tab: docs_hidden and out_of_view are separate axes ------------
    tabs = open_firefox_tabs(ctx, LONG_URL, PROFILE, alpha_title, want=2)
    check(
        "tabs-on-window-1",
        tabs >= 2,
        f"window 1 showed {tabs} page-tab row(s) in the dump, wanted >= 2",
    )

    events2 = ctx.inject(["show numbers"])
    ae2 = kit.event_for(events2, "i1", "atspi_trace")
    if ae2 is None:
        check(
            "atspi-event-2tab",
            False,
            "no atspi event for the second listing — the debug capture lost it",
        )
        return finish(1)
    check(
        "list-verdict-2tab",
        ae2.get("verdict") == "ONE",
        f"expected verdict ONE again with a hidden tab present, got {ae2.get('verdict')!r}",
    )
    pool2 = ae2.get("nodes") or 0
    check(
        "pool-small-2tab",
        0 < pool2 <= POOL_CEILING,
        f"pool={pool2} with a hidden tab — the hidden document must add "
        f"nothing to the visible band (<= {POOL_CEILING})",
    )
    header2, _pool_rows2, path2 = kit.sidecar(art, "inject-2", ae2)
    if header2 is None:
        check(
            "sidecar-present-2tab",
            False,
            f"atspi event names dump {ae2.get('file')!r} but the pulled debug dir has no such file",
        )
        return finish(1)
    result["sidecar_hidden_tab"] = str(path2)
    prune2 = header2.get("prune") or {}
    result["trace_hidden_tab"] = {
        "prune": prune2,
        "frames": kit.frames_of(header2),
        "walked": header2.get("walked"),
    }
    dh = prune2.get("docs_hidden")
    check(
        "docs-hidden-counted",
        isinstance(dh, int) and dh >= 1,
        f"prune={prune2!r} — with a hidden tab open docs_hidden must be "
        ">= 1 (the old VS-47 pruning keeps counting its own documents)",
    )
    oov2 = prune2.get("out_of_view")
    drift = abs(oov2 - oov1) if isinstance(oov2, int) and isinstance(oov1, int) else None
    check(
        "no-double-cull",
        drift is not None and drift <= OOV_DRIFT_TOL,
        f"out_of_view {oov1!r} (1 tab) -> {oov2!r} (2 tabs), drift "
        f"{drift!r} — the hidden document is counted under docs_hidden "
        f"ONLY; its rows must not migrate into out_of_view "
        f"(tolerance {OOV_DRIFT_TOL})",
    )

    # -- D. the below-the-fold click is refused (loud, consumed) ------------------
    events3 = ctx.inject([CLICK_PHRASE])
    de3 = kit.event_for(events3, "i1", "deliver")
    ae3 = kit.event_for(events3, "i1", "atspi_trace")
    check(
        "click-route",
        de3 is not None
        and de3.get("route") == "command"
        and de3.get("action") == "atspi"
        and de3.get("target") == "click",
        f"deliver event: {de3!r}",
    )
    check(
        "deliver-error-loud",
        bool(de3 and de3.get("error")),
        f"a culled name must stay a command (loud, consumed, "
        f"error-bearing) like the a3 step-2 no-match shape; deliver: "
        f"{de3!r}",
    )
    verdict3 = ae3.get("verdict") if ae3 else "no atspi event"
    detail3 = kit.truncate(ae3.get("detail")) if ae3 else ""
    check(
        "click-refused-while-off-view",
        ae3 is not None and ae3.get("verdict") == "NONE",
        f"expected NONE below the fold, got {verdict3!r} (detail: {detail3})",
    )
    result["atspi_event_click"] = (
        (
            {
                k: ae3.get(k)
                for k in (
                    "app",
                    "query",
                    "verdict",
                    "nodes",
                    "walked",
                    "ms",
                    "truncated",
                    "detail",
                    "file",
                )
            }
        )
        if ae3
        else None
    )
    try:
        title_now = (ctx.probes.windows(ctx.g).get(wid1) or {}).get("title", "")
    except ctx.probes.ProbeError as e:
        ctx.fail(f"a7/after-click-windows: {e}")
        title_now = ""
    check(
        "nothing-navigated",
        kit.title_matches(title_now, alpha_title),
        f"window {wid1} shows {title_now!r} after the refused click — it "
        f"must still carry {alpha_title!r}",
    )

    # -- E. scrolling makes the article clickable (regression) -----------------
    # Measured on both stacks (Wikipedia): scrolled to
    # the bottom, Gecko reports the article's wrapper section with extents
    # ABOVE the screen (y scroll-shifted, height viewport-pinned, showing
    # flipped false) while every leaf inside it stays correct. A box test on
    # EVERY node blacks the article out at that one container (pool 71->5,
    # walked 269->66, out_of_view 26->4); the box test may only judge the
    # clickables themselves. The fixture's body is wrapped in exactly that
    # <section> shape, so this step is the scenario's regression: after the
    # End chord settles, the below-the-fold names must BE in the pool.
    events4 = ctx.inject(["end"])
    de4 = kit.event_for(events4, "i1", "deliver")
    check(
        "end-route",
        de4 is not None
        and de4.get("route") == "command"
        and de4.get("action") == "keys"
        and de4.get("target") == "End"
        and not de4.get("error"),
        f"expected the map's End chord (HS-76.15), got {de4!r}",
    )
    scroll = scrolled_into_view(ctx, DEEP_LINK_NAME, alpha_title, f"{GUEST_TMP}-settle.jsonl", None)
    result["scroll"] = scroll
    check(
        "scroll-settled",
        scroll["settled"],
        f"the deep link's dump rects never came to rest after End "
        f"(polls={scroll['polls']}, y_last={scroll['y_last']}) — the "
        "chord never reached window 1",
    )
    events5 = ctx.inject(["show numbers"])
    ae5 = kit.event_for(events5, "i1", "atspi_trace")
    check(
        "bottom-walk-answered",
        ae5 is not None and ae5.get("verdict") == "ONE",
        f"listing after scroll: {ae5!r}",
    )
    if ae5 is not None:
        header5, pool_rows5, _ = kit.sidecar(art, "inject-5", ae5)
        if header5 is None:
            check("sidecar-5-present", False, f"no sidecar behind {ae5.get('file')!r}")
        else:
            pool_names5 = {kit.norm(str(r.get("name", ""))) for r in (pool_rows5 or [])}
            result["trace_scrolled"] = {
                "prune": header5.get("prune"),
                "walked": header5.get("walked"),
                "pool": len(pool_rows5 or []),
            }
            check(
                "pool-has-deep-link-when-scrolled",
                kit.norm(DEEP_LINK_NAME) in pool_names5,
                f"{DEEP_LINK_NAME!r} still culled after scrolling to it — "
                "a wrapper container with wrong extents must not black "
                "out the article (measured 2026-11-30, both stacks)",
            )
            check(
                "pool-has-footer-link-when-scrolled",
                kit.norm(FOOTER_LINK_NAME) in pool_names5,
                f"{FOOTER_LINK_NAME!r} still culled after scrolling to it",
            )
            check(
                "culled-now-above-fold",
                (header5.get("prune") or {}).get("out_of_view", 0) > 0,
                f"after End the ABOVE-fold links must leave the pool: "
                f"prune={header5.get('prune')!r}",
            )

    # -- E2. the vendored real page: same HTML+CSS, local, same guest --------
    # Same browser, same article markup, no network: the regression that
    # matters runs against the exact page the bug was found on, vendored
    # under tests/e2e/pages/. Window never forms -> loud SKIP note, never a
    # silent pass; page loads but links missing -> FAIL.
    try:
        ctx.fixture.firefox_page(WIKI_URL, new_window=True)
    except (ctx.probes.ProbeError, RuntimeError) as e:
        notes.append(
            f"E2/wiki SKIP: window never formed ({kit.truncate(e)}) "
            "— firefox never opened the vendored page; "
            "the real-page regression did NOT run"
        )
    else:
        loaded = False
        for attempt in range(1, 13):
            try:
                wiki_text = ctx.probes.atspi_dump(
                    ctx.g, f"{GUEST_TMP}-wiki.jsonl", art / "dump-a7-wiki.jsonl"
                )
            except ctx.probes.ProbeError as e:
                ctx.log(f"E2/wiki: dump failed ({kit.truncate(e)})")
                time.sleep(10)
                continue
            hits = sum(wiki_text.lower().count(f'"name": "{n}"'.lower()) for n in WIKI_NAMES)
            ctx.log(f"E2/wiki poll {attempt}: name-rows={hits}")
            if hits >= 3:
                loaded = True
                break
            time.sleep(10)
        if not loaded:
            notes.append(
                "E2/wiki SKIP: article never loaded in 120 s — "
                "offline guest? the real-page regression did NOT "
                "run"
            )
        else:
            try:
                ctx.fixture.focus_window(re.escape(WIKI_TITLE))
            except ctx.probes.ProbeError as e:
                ctx.fail(f"a7/wiki-focus: {e}")
            else:
                ev_w1 = ctx.inject(["end"])
                de_w1 = kit.event_for(ev_w1, "i1", "deliver")
                check(
                    "wiki-end-route",
                    de_w1 is not None
                    and de_w1.get("action") == "keys"
                    and de_w1.get("target") == "End"
                    and not de_w1.get("error"),
                    f"End chord for the wiki window: {de_w1!r}",
                )
                scroll_w = scrolled_into_view(
                    ctx, "Overloading", WIKI_TITLE, f"{GUEST_TMP}-wiki-settle.jsonl", None
                )
                result["wiki_scroll"] = scroll_w
                check(
                    "wiki-scroll-settled",
                    scroll_w["settled"],
                    f"'Overloading' rects never settled after End (polls={scroll_w['polls']})",
                )
                ev_w2 = ctx.inject(["show numbers"])
                ae_w = kit.event_for(ev_w2, "i1", "atspi_trace")
                check(
                    "wiki-walk-answered",
                    ae_w is not None and ae_w.get("verdict") == "ONE",
                    f"listing over the wiki window: {ae_w!r}",
                )
                if ae_w is not None:
                    header_w, pool_w, path_w = kit.sidecar(art, "inject-7", ae_w)
                    result["wiki_sidecar"] = str(path_w)
                    if header_w is None:
                        check(
                            "wiki-sidecar-present", False, f"no sidecar behind {ae_w.get('file')!r}"
                        )
                    else:
                        pool_names_w = {kit.norm(str(r.get("name", ""))) for r in (pool_w or [])}
                        result["wiki_trace"] = {
                            "prune": header_w.get("prune"),
                            "walked": header_w.get("walked"),
                            "pool": len(pool_w or []),
                        }
                        missing = [n for n in WIKI_NAMES if kit.norm(n) not in pool_names_w]
                        check(
                            "wiki-bottom-links-pooled",
                            not missing,
                            f"visible bottom-of-page wiki links missing "
                            f"from the pool after scrolling to them: "
                            f"{missing} — this is the 2026-11-30 "
                            "container-rect blackout",
                        )
                        check(
                            "wiki-walk-descended",
                            (ae_w.get("walked") or 0) >= 90,
                            f"walked={ae_w.get('walked')} — the wiki "
                            "article must be enumerated (measured 269 "
                            "at top, 378-tree)",
                        )

    headers = ["check", "pass", "detail"]
    result["checks_table"] = kit.table_text(
        headers,
        [
            [c["check"], "PASS" if c["pass"] else "FAIL", kit.truncate(c["detail"], 90)]
            for c in checks
        ],
    )
    ctx.log("checks:\n" + result["checks_table"])
    return finish(0 if not ctx.failed_steps else 1)
