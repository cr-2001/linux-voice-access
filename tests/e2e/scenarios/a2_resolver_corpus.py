#!/usr/bin/env python3
"""a2_resolver_corpus.py — VS-62.2: resolver corpus + VS-45 document-hunt
regression under the VS-66 off-view cull (card A2).

Canonical state (fixture order, stated explicitly — each call is a gate):
  1. fixture.close_all()
  2. fixture.firefox_page(long-article.html)            — window 1
  3. fixture.firefox_page(article2.html, new_window=True) — window 2
  4. open_firefox_tabs(...)  — >= 3 `page tab` rows on window 1's frame,
     gated by an atspi dump (the KWin-agnostic truth), with a kdotool
     ctrl+t/type fallback if `firefox --new-tab` cannot reach a --no-remote
     instance
  5. focus window 1 — the daemon walks the FOCUSED app with the KWin caption
     as active_title (Gecko frames expose no focus state, VS-43)

What this proves, in order:

  A. Uniqueness BEFORE firing: the before-dump shows every "Deep Reference
     Lane" link row on window 1's frame. If any row's frame names another
     window, the name is cross-window-ambiguous — reported as a finding;
     the fired click then expects AMBIG instead of FIRED. (The dump is the
     raw tree: the VS-66 cull gates the daemon's pool, never the probe.)
  B. The cull refuses the below-the-fold click (VS-66): ONE injected
     `click Deep Reference Lane` on the un-scrolled page — the link sits
     four containers deep, far below the 1280x754 frame box — must read
     verdict NONE with the deliver line carrying the executor's loud
     error, exactly the shape a3 step 2 pins for a pruned name. The walk
     itself still reached the document: frames[] rows answer document True
     on the walked window, truncated is False at the 6000-node document
     allowance (src/voicectl/atspi.py _CAP_DOCUMENT), and the sidecar's
     prune.out_of_view counts the cull — the VS-45 document-allowance
     proof SURVIVES the cull because the document node itself is
     state-visible and gets descended into; only its below-the-fold rows
     leave the pool. Pool stays small (<= POOL_CEILING), and nothing
     navigates.
  C. Scroll makes it clickable: ONE injected `end` (the map's End chord,
     grammar/commands.toml HS-76.15 — deliver action=keys target=End),
     the scroll settling gated by repeated node dumps (the deep link's
     rect stops lifting; bench/probe_atspi.py persists per-node rects),
     then the SAME click phrase must read verdict FIRED and window 1's id
     must carry the article2 page title (probes.windows).
  D. The corpus: before/after node dumps of BOTH windows land in the
     artifact dir for offline replay:
        .venv/bin/python bench/bench_atspi_resolve.py <artifact>/dump-corpus-after.jsonl

Exit 0 = VS-45 held AND VS-66 holds: unique name, hunt engaged, no
truncation, below-the-fold click refused (NONE + loud error + cull
counted), and the same click fired with visible navigation once scrolled
into view.
"""
from __future__ import annotations

import re
import shlex
import sys
import time
from pathlib import Path

if __package__ in (None, ""):  # direct-run fallback (not how run_scenario
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # imports us
    from s1_helpers import atspi_evidence_helpers as kit
else:
    from .s1_helpers import atspi_evidence_helpers as kit

PAGES = Path(__file__).resolve().parents[1] / "pages"
GUEST_PAGES = "/home/tester/voicectl/tests/e2e/pages"
LONG_URL = f"file://{GUEST_PAGES}/long-article.html"
ARTICLE2_URL = f"file://{GUEST_PAGES}/article2.html"
PROFILE = "/tmp/e2e-ff"
GUEST_TMP = "/home/tester/e2e-a2"  # absolute: probes.atspi_dump shlex-quotes
                                    # the remote path, so "~/" would not expand

#: the one page-guaranteed name this scenario speaks; the deep link is the
#: only name the VS-45 hunt has to dig for (div.column>div.rail>div.well>
#: div.nested>a in tests/e2e/pages/long-article.html) and, since VS-66, the
#: one below-the-fold name the cull keeps out of the pool until scrolled in
DEEP_LINK_NAME = "Deep Reference Lane"
CLICK_PHRASE = f"click {DEEP_LINK_NAME}"

#: src/voicectl/atspi.py: WALK_CAP (ordinary window) vs _CAP_DOCUMENT (a
#: window whose scan found a document). walked > WALK_CAP on an untruncated
#: walk is direct evidence the larger allowance carried the hunt.
WALK_CAP = 1500
CAP_DOCUMENT = 6000

#: VS-66 expectations measured on this exact fixture (repo page, guests
#: 2026-11-30, both stacks: pool 8 kept of ~105 visited, ~32-33 outside the
#: frame box; see bench/results/offview-2026-11-29.md — the older
#: 470/26/444 triple measured a richer bench page that never lived in git).
#: POOL_CEILING is a generous ceiling over the kept pool (chrome + tab strip
#: + visible page); OUT_OF_VIEW_FLOOR a floor under the ~32-33 culled — the
#: assertions catch a cull that vanished or swallowed the whole pool, not
#: the last decimal.
POOL_CEILING = 60
OUT_OF_VIEW_FLOOR = 25


def run(ctx) -> int:  # noqa: C901 — linear regression script, by design
    art = ctx.art
    findings: list[str] = []
    notes: list[str] = []
    checks: list[dict] = []
    result = {"scenario": "a2_resolver_corpus",
              "fixture_order": ["close_all", "firefox_page(long-article)",
                                "firefox_page(article2, new_window)",
                                f"open_firefox_tabs(>=3 on window 1)",
                                "focus_window(window 1)"],
              "checks": checks, "findings": findings, "notes": notes,
              "dumps": {}, "replay": {}}

    def check(name: str, ok: bool, detail: str, hard: bool = True) -> bool:
        checks.append({"check": name, "pass": bool(ok), "detail": detail})
        if not ok and hard:
            ctx.fail(f"a2/{name}: {detail}")
        if not ok and not hard:
            findings.append(f"{name}: {detail}")
        return bool(ok)

    def finish(rc: int) -> int:
        result["verdict"] = "PASS" if rc == 0 else "FAIL"
        result["failed_steps"] = list(ctx.failed_steps)
        path = kit.write_result(art, result)
        ctx.log(f"result.json written: {path}")
        return rc

    # -- fixture ---------------------------------------------------------------
    alpha_title = kit.page_title(PAGES / "long-article.html")
    beta_title = kit.page_title(PAGES / "article2.html")
    try:
        ctx.fixture.close_all()
        ctx.fixture.firefox_page(LONG_URL)
        ctx.fixture.firefox_page(ARTICLE2_URL, new_window=True)
    except ctx.probes.ProbeError as e:
        ctx.fail(f"a2/fixture: two-window Firefox state never formed: {e}")
        return finish(1)

    def titled(pattern: str) -> tuple[str, str] | None:
        try:
            wins = ctx.probes.windows(ctx.g)
        except ctx.probes.ProbeError as e:
            ctx.fail(f"a2/windows: wmctrl unreadable: {e}")
            return None
        for wid, w in wins.items():
            if re.search(pattern, w["title"], re.I):
                return wid, w["title"]
        return None

    w1 = titled(re.escape(alpha_title))
    w2 = titled(re.escape(beta_title))
    if not w1 or not w2 or w1[0] == w2[0]:
        ctx.fail(f"a2/windows: expected two distinct windows carrying "
                 f"{alpha_title!r} and {beta_title!r}, got "
                 f"{w1!r} and {w2!r}")
        return finish(1)
    wid1 = w1[0]

    # -- >= 3 tabs on window 1 ---------------------------------------------------
    tabs = open_firefox_tabs(ctx, LONG_URL, PROFILE, alpha_title, want=3)
    check("tabs-on-window-1", tabs >= 3,
          f"window 1 showed {tabs} page-tab row(s) in the dump, wanted >= 3")

    try:
        ctx.fixture.focus_window(re.escape(alpha_title))
    except ctx.probes.ProbeError as e:
        ctx.fail(f"a2/focus-window-1: {e}")
        return finish(1)

    # -- A. uniqueness BEFORE the fire + corpus before-dump -----------------------
    try:
        before_text = ctx.probes.atspi_dump(
            ctx.g, f"{GUEST_TMP}-corpus-before.jsonl",
            art / "dump-corpus-before.jsonl")
    except ctx.probes.ProbeError as e:
        ctx.fail(f"a2/dump-corpus-before: {e}")
        return finish(1)
    result["dumps"]["before"] = str(art / "dump-corpus-before.jsonl")
    before_rows = kit.parse_dump(before_text)
    fx_rows = kit.rows_for(before_rows, app_re=r"firefox")
    check("corpus-has-window-2",
          bool(kit.rows_for(fx_rows, frame_re=re.escape(beta_title))),
          "article2 window exposed no interactive rows in the before-dump")

    deep_rows = [r for r in fx_rows
                 if r.get("role") == "link"
                 and kit.norm(r.get("name", "")) == kit.norm(DEEP_LINK_NAME)]
    deep_frames = sorted({kit.frame_title(r.get("frame", ""))
                          for r in deep_rows})
    foreign = [f for f in deep_frames
               if not kit.title_matches(f, alpha_title)]
    have_name = check("deep-name-present", bool(deep_rows),
                      f"{DEEP_LINK_NAME!r} absent from the before-dump — the "
                      "page never entered the accessibility tree")
    unique_win1 = check(
        "deep-name-unique-to-window-1", bool(deep_rows) and not foreign,
        f"{DEEP_LINK_NAME!r} rows sit on frames {deep_frames}; foreign: "
        f"{foreign} — across-window ambiguity must NOT fire",
        hard=False)
    if not unique_win1:
        findings.append(
            f"expected verdict switches to AMBIG: {DEEP_LINK_NAME!r} exists "
            f"outside window 1 ({foreign}); a cross-window click is refused "
            "by the ambiguity rule, navigation will not happen")
    notes.append(f"{DEEP_LINK_NAME!r}: {len(deep_rows)} dump row(s) across "
                 f"{len(deep_frames)} frame(s) — hidden tabs leak rows into "
                 "the dump; the resolver's pool (dump-unscaled) is gated by "
                 "VS-47 states AND the VS-66 off-view cull, and it is the "
                 "pool that answers, never the dump")
    result["deep_link_frames"] = deep_frames

    # scroll baseline: the on-screen frame's own row rects (probe persists
    # them since 2026-11-29); None on a probe build without rects, which the
    # settle gate degrades on instead of dying on. min = the topmost row:
    # hidden tabs of this same page may keep stale rects, the scrolling
    # active tab is the row that rises highest
    deep_ys = [r["rect"][1] for r in deep_rows
               if kit.title_matches(kit.frame_title(r.get("frame", "")),
                                    alpha_title)
               and isinstance(r.get("rect"), list) and len(r["rect"]) == 4]
    deep_y_before = min(deep_ys) if deep_ys else None

    if not have_name:
        return finish(1)

    # -- B. the below-the-fold click is culled (VS-66) -----------------------------
    events1 = ctx.inject([CLICK_PHRASE])
    refused = {"inject_tag": "inject-1"}
    de1 = kit.event_for(events1, "i1", "deliver")
    ae1 = kit.event_for(events1, "i1", "atspi")
    check("deliver-route",
          de1 is not None and de1.get("route") == "command"
          and de1.get("action") == "atspi" and de1.get("target") == "click",
          f"deliver event: {de1!r}")
    check("deliver-error-loud", bool(de1 and de1.get("error")),
          f"a culled name must stay a command (loud, consumed, "
          f"error-bearing) like the a3 step-2 no-match shape; deliver: "
          f"{de1!r}")
    if ae1 is None:
        check("atspi-event", False, "no atspi event for i1 — the debug "
              "capture lost the decision entirely")
        return finish(1)

    # The VS-66 reversal: this exact click used to expect FIRED + navigation.
    # With the cull ON the below-the-fold link is not in the pool, so the
    # resolver can only answer NONE — a FIRED here means the cull leaked.
    check("verdict-culled", ae1.get("verdict") == "NONE",
          f"expected NONE (off-view cull keeps {DEEP_LINK_NAME!r} out of "
          f"the pool until scrolled), got {ae1.get('verdict')!r} "
          f"(detail: {kit.truncate(ae1.get('detail'))})")
    check("no-truncation", not ae1.get("truncated"),
          f"truncated flag set on the walk (nodes={ae1.get('nodes')}, "
          f"walked={ae1.get('walked')}, ms={ae1.get('ms')}) — the VS-45 "
          f"document allowance ({CAP_DOCUMENT}) did not carry the page",
          hard=True)
    check("walk-size", (ae1.get("walked") or 0) > 0
          and (ae1.get("nodes") or 0) > 0,
          f"walked={ae1.get('walked')} nodes={ae1.get('nodes')} — empty pool "
          "means the hunt never had a tree to answer from")
    check("pool-small-after-cull",
          0 < (ae1.get("nodes") or 0) <= POOL_CEILING,
          f"pool={ae1.get('nodes')} with the cull ON — measured 26 kept of "
          f"470 (bench offview-2026-11-29); ceiling {POOL_CEILING}")
    if (ae1.get("walked") or 0) > WALK_CAP and not ae1.get("truncated"):
        notes.append(f"walked {ae1['walked']} nodes (> the {WALK_CAP} "
                     "ordinary cap) without truncation: direct evidence the "
                     "larger document allowance did the work")
    refused["atspi_event"] = {k: ae1.get(k) for k in
                              ("app", "query", "verdict", "nodes", "walked",
                               "ms", "truncated", "detail", "file")}
    result["atspi_events"] = {"refused": refused["atspi_event"]}
    if ae1.get("query") is not None:
        check("resolver-query",
              str(ae1.get("query")) == kit.norm(DEEP_LINK_NAME),
              f"resolver received {ae1.get('query')!r}, expected "
              f"{kit.norm(DEEP_LINK_NAME)!r} (the normalized argument)")

    header1, _rows1, path1 = kit.sidecar(art, "inject-1", ae1)
    if header1 is None:
        check("sidecar-present", False,
              f"atspi event names dump {ae1.get('file')!r} but the pulled "
              "debug dir has no such file")
    else:
        refused["sidecar"] = str(path1)
        prune1 = header1.get("prune") or {}
        refused["trace"] = {"frames": kit.frames_of(header1),
                            "docs": kit.docs_of(header1),
                            "truncated": header1.get("truncated"),
                            "prune": prune1,
                            "gate": header1.get("gate"),
                            "resolution": header1.get("resolution"),
                            "walked": header1.get("walked")}
        result["trace_refused"] = refused["trace"]
        # VS-66 counted, not silent: the cull has to say how much it culled.
        oov1 = prune1.get("out_of_view")
        check("out-of-view-counted",
              isinstance(oov1, int) and oov1 >= OUT_OF_VIEW_FLOOR,
              f"prune={prune1!r} — out_of_view must be present and >= "
              f"{OUT_OF_VIEW_FLOOR} on this page (measured 32-33); the "
              "hidden-tab documents count under docs_hidden, never here")
        for k in ("rects_unjudged", "boxes_unjudged"):
            notes.append(f"refused-walk prune.{k}={prune1.get(k)!r} "
                         "(unjudged: kept + counted — VS-66 AC #3)")
        walked_frames = [f for f in kit.frames_of(header1) if f.get("walked")]
        hunt_ok = bool(walked_frames) and all(
            f.get("document") is True for f in walked_frames)
        if not hunt_ok:
            findings.append(
                "hunt-answered REGRESSION: the walk never reached its "
                "document, so the big allowance stayed unengaged. "
                "Historic shape (live 2026-11-29, the bug this scenario "
                "caught): a separate pre-scan saw only the frame's first "
                "24 children; Firefox's page sits at child ~26 behind 25 "
                "collapsed menus, so it answered document:False in "
                "silence. Fixed 2026-11-29: the pre-scan is deleted — "
                "the walk raises its own allowance at the first "
                "on-screen document node it pops (t_document_allowance "
                "pins the 31-children shape). Under VS-66 this must STILL "
                "hold: the document node is state-visible, so the walk "
                "descends into it and only its below-the-fold rows leave "
                "the pool")
        check("hunt-answered", hunt_ok,
              f"walked frames rows: {walked_frames!r} — document hunt must "
              "answer True for every walked window")
        no_match = [f for f in walked_frames if f.get("title") == "no-match"]
        check("title-matched", not no_match,
              f"frames rows with title=no-match: {no_match!r} "
              f"(title_refreshed={header1.get('title_refreshed')!r})",
              hard=False)
        docs = kit.docs_of(header1)
        check("docs-named", bool(docs),
              "trace docs[] is empty — the walk could not say which page "
              "any window shows", hard=False)
        if docs:
            check("document-role",
                  any(str(d.get("role", "")).startswith("document")
                      for d in docs),
                  f"docs[] names no document role: {docs!r}", hard=False)
        res1 = header1.get("resolution") or {}
        matches1 = res1.get("matches") or []
        check("resolution-empty", not matches1,
              f"resolution.matches shows {matches1!r} — a culled name must "
              "resolve to zero candidates inside the pool")
        notes.append(f"refused walk: rung={res1.get('rung')} "
                     f"alias={res1.get('alias')} "
                     f"role_filter={res1.get('role_filter')}")

    # -- C. nothing navigated; then End, settle, and the same click fires -------
    title_still = ""
    try:
        title_still = (ctx.probes.windows(ctx.g).get(wid1) or {}).get(
            "title", "")
    except ctx.probes.ProbeError as e:
        ctx.fail(f"a2/still-windows: {e}")
    check("no-navigation-while-off-view", beta_title not in title_still,
          f"window {wid1} shows {title_still!r} after the culled click — "
          f"it must still carry {alpha_title!r}; a below-the-fold link is "
          "not clickable until scrolled in")

    try:
        ctx.fixture.focus_window(re.escape(alpha_title))
    except ctx.probes.ProbeError as e:
        ctx.fail(f"a2/focus-before-end: the End chord must reach window 1: {e}")
        return finish(1)
    events2 = ctx.inject(["end"])
    de2 = kit.event_for(events2, "i1", "deliver")
    check("end-route",
          de2 is not None and de2.get("route") == "command"
          and de2.get("action") == "keys" and de2.get("target") == "End"
          and not de2.get("error"),
          f"expected deliver route=command action=keys target=End (the "
          f"map's End chord, HS-76.15), got {de2!r}")

    scroll = scrolled_into_view(ctx, DEEP_LINK_NAME, alpha_title,
                                f"{GUEST_TMP}-settle.jsonl", deep_y_before)
    result["scroll"] = scroll
    check("scroll-settled", scroll["settled"],
          f"the {DEEP_LINK_NAME!r} dump row never came to rest "
          f"(polls={scroll['polls']}, y {scroll['y_before']} -> "
          f"{scroll['y_last']}) — the End chord never landed or the page "
          "kept moving")

    events3 = ctx.inject([CLICK_PHRASE])
    fired = {"inject_tag": "inject-3"}
    de3 = kit.event_for(events3, "i1", "deliver")
    ae3 = kit.event_for(events3, "i1", "atspi")
    check("deliver-route-fire",
          de3 is not None and de3.get("route") == "command"
          and de3.get("action") == "atspi" and de3.get("target") == "click",
          f"deliver event: {de3!r}")

    # -- C'. navigation visible ----------------------------------------------------
    after_wins = {}
    title_after = ""
    deadline = time.monotonic() + 15.0
    while True:  # poll the load, never one blind sleep > 2 s
        try:
            after_wins = ctx.probes.windows(ctx.g)
        except ctx.probes.ProbeError as e:
            ctx.fail(f"a2/after-windows: {e}")
            break
        title_after = (after_wins.get(wid1) or {}).get("title", "")
        if beta_title in title_after or time.monotonic() >= deadline:
            break
        time.sleep(1.0)

    if ae3 is None:
        check("atspi-event-fire", False, "no atspi event for the fired "
              "click — the debug capture lost the decision entirely")
        return finish(1)
    verdict = ae3.get("verdict")
    expect_verdict = "FIRED" if unique_win1 else "AMBIG"
    check("verdict-fired", verdict == expect_verdict,
          f"expected {expect_verdict} once the link is scrolled into view, "
          f"got {verdict!r} (detail: {kit.truncate(ae3.get('detail'))})")
    check("no-truncation-fire", not ae3.get("truncated"),
          f"truncated flag set on the fired walk (nodes={ae3.get('nodes')}, "
          f"walked={ae3.get('walked')}) — VS-45 allowance lost after scroll")
    check("pool-small-fire",
          0 < (ae3.get("nodes") or 0) <= POOL_CEILING,
          f"pool={ae3.get('nodes')} after scrolling — the cull keeps only "
          f"the visible band (<= {POOL_CEILING}) at either scroll position")
    fired["atspi_event"] = {k: ae3.get(k) for k in
                            ("app", "query", "verdict", "nodes", "walked",
                             "ms", "truncated", "detail", "file")}
    result["atspi_events"]["fired"] = fired["atspi_event"]

    header3, side_rows, path3 = kit.sidecar(art, "inject-3", ae3)
    if header3 is None:
        check("sidecar-present-fire", False,
              f"atspi event names dump {ae3.get('file')!r} but the pulled "
              "debug dir has no such file")
    else:
        fired["sidecar"] = str(path3)
        fired["trace"] = {"frames": kit.frames_of(header3),
                          "docs": kit.docs_of(header3),
                          "truncated": header3.get("truncated"),
                          "prune": header3.get("prune"),
                          "gate": header3.get("gate"),
                          "states_api": header3.get("states_api"),
                          "picked_frame": header3.get("picked_frame"),
                          "resolution": header3.get("resolution"),
                          "title_refreshed": header3.get("title_refreshed"),
                          "walked": header3.get("walked")}
        result["trace_fired"] = fired["trace"]
        walked_frames = [f for f in kit.frames_of(header3) if f.get("walked")]
        hunt_ok = bool(walked_frames) and all(
            f.get("document") is True for f in walked_frames)
        check("hunt-answered-fire", hunt_ok,
              f"walked frames rows: {walked_frames!r} — the fired walk must "
              "answer document True too (VS-45 holds at both scroll "
              "positions)")
        rre = header3.get("role_read_errors", 0)
        check("no-role-read-errors", not rre,
              f"role_read_errors={rre!r} — role reads raised during the "
              "walk (nodes counted out, not silently skipped)", hard=False)
        no_match = [f for f in walked_frames if f.get("title") == "no-match"]
        check("title-matched-fire", not no_match,
              f"frames rows with title=no-match: {no_match!r} "
              f"(title_refreshed={header3.get('title_refreshed')!r})",
              hard=False)
        docs = kit.docs_of(header3)
        check("docs-named-fire", bool(docs),
              "trace docs[] is empty on the fired walk", hard=False)
        if docs:
            uris = [str(d.get("uri") or "") for d in docs]
            if not any("long-article" in u for u in uris):
                findings.append(
                    f"docs[] uris never mention long-article: {uris} — a "
                    "document whose attributes do not answer gets uri \"\" "
                    "(legal), but page identity is then unevidenced")
        if str(header3.get("states_api") or "") == "unknown":
            findings.append("states_api=unknown: every frames row is a "
                            "no-states-fallback walk — window selection "
                            "rests on the title rule alone (VS-45 context)")
        res3 = header3.get("resolution") or {}
        matches3 = res3.get("matches") or []
        if unique_win1 and verdict == "FIRED":
            check("resolution-unique", len(matches3) == 1,
                  f"resolution.matches shows {len(matches3)} candidates "
                  f"({matches3!r}) for a name unique to window 1")
        notes.append(f"fired walk: rung={res3.get('rung')} "
                     f"alias={res3.get('alias')} "
                     f"role_filter={res3.get('role_filter')}")

    if unique_win1:
        check("navigation-happened", beta_title in title_after,
              f"window {wid1} showed {alpha_title!r} before the fired click "
              f"and {title_after!r} after — expected the article2 title "
              f"({beta_title!r}) once the scrolled-in deep link fired")
    else:
        notes.append(f"ambiguous name fired nothing; window 1 title after "
                     f"the refused utterance: {title_after!r}")
    if de3 is not None and unique_win1 and verdict == "FIRED" \
            and de3.get("error"):
        check("no-deliver-error", False,
              f"deliver carried an error for the expected-fired click: "
              f"{kit.truncate(de3.get('error'))}")

    # -- D. corpus after, both windows ------------------------------------------
    try:
        after_text = ctx.probes.atspi_dump(
            ctx.g, f"{GUEST_TMP}-corpus-after.jsonl",
            art / "dump-corpus-after.jsonl")
        result["dumps"]["after"] = str(art / "dump-corpus-after.jsonl")
        after_rows = kit.parse_dump(after_text)
        both = {
            "window-1-frame-rows": len(kit.rows_for(
                after_rows, frame_re=re.escape(title_after or alpha_title))),
            "window-2-frame-rows": len(kit.rows_for(
                after_rows, frame_re=re.escape(beta_title))),
        }
        result["corpus_row_counts"] = both
        result["replay"] = {
            "host_file": str(art / "dump-corpus-after.jsonl"),
            "guest_file": f"{GUEST_TMP}-corpus-after.jsonl",
            "command": ("~/voicectl/.venv/bin/python "
                        "bench/bench_atspi_resolve.py "
                        f"{GUEST_TMP}-corpus-after.jsonl"),
            "note": "run inside the venv on a machine with the dump; the "
                    "sidecar lines of inject-3/debug/... replay the tree of "
                    "the fired decision itself (same schema)",
            "sidecar_rows": len(side_rows or [])}
    except ctx.probes.ProbeError as e:
        ctx.fail(f"a2/dump-corpus-after: corpus dump after the fire failed: "
                 f"{e}")

    headers = ["check", "pass", "detail"]
    result["checks_table"] = kit.table_text(
        headers, [[c["check"], "PASS" if c["pass"] else "FAIL",
                   kit.truncate(c["detail"], 90)] for c in checks])
    ctx.log("checks:\n" + result["checks_table"])
    return finish(0 if not ctx.failed_steps else 1)


def scrolled_into_view(ctx, name: str, frame_title: str, guest_path: str,
                       y_before: int | None, min_lift: int = 120,
                       timeout_s: float = 45.0) -> dict:
    """Poll the node dump until the rect set of `name`'s rows on the
    `frame_title` window comes to rest with its topmost row high above
    `y_before` (the `end` chord having scrolled it into view). Returns
    {"settled", "y_before", "y_last", "lift", "polls"}; asserting is the
    caller's job.

    bench/probe_atspi.py --dump-nodes persists a per-node absolute rect
    (VS-66), so the dump IS the scroll probe: a page still animating answers
    with a different rect.y set between consecutive dumps. Hidden tabs of
    the same page can keep stale rects, so the gate tracks the WHOLE sorted
    y-set for stability and the TOPMOST y for the lift — the scrolling
    active tab's row is the one that rises above the others. Settled = the
    same y-set on three consecutive polls AND, when a pre-End top y was
    readable, a lift of at least `min_lift` px up-screen — stable-but-unmoved
    means the chord never reached the page, which is NOT settled. Each poll
    is a walk itself, so nothing here sleeps longer than 2 s (the kit's
    gate rule).
    """
    want = kit.norm(name)

    def deep_ys(rows: list[dict]) -> tuple:
        ys = sorted(r["rect"][1] for r in rows
                    if r.get("role") == "link"
                    and kit.norm(str(r.get("name", ""))) == want
                    and kit.title_matches(kit.frame_title(r.get("frame",
                                                                "")),
                                          frame_title)
                    and isinstance(r.get("rect"), list) and len(r["rect"])
                    == 4)
        return tuple(ys)

    deadline = time.monotonic() + timeout_s
    last: tuple | None = None
    stable = 0
    polls = 0
    ys: tuple = ()
    while time.monotonic() < deadline:
        try:
            text = ctx.probes.atspi_dump(ctx.g, guest_path, None)
        except ctx.probes.ProbeError as e:
            ctx.log(f"scroll gate: dump failed ({kit.truncate(e)}), retrying")
            time.sleep(2.0)
            continue
        polls += 1
        ys = deep_ys(kit.parse_dump(text))
        if not ys:
            ctx.log(f"scroll gate: poll {polls}: no rect-bearing "
                    f"{name!r} row yet")
            time.sleep(2.0)
            continue
        stable = stable + 1 if last is not None and ys == last else 0
        last = ys
        top = ys[0]
        lift = None if y_before is None else y_before - top
        ctx.log(f"scroll gate: poll {polls}: ys={list(ys)} top={top} "
                f"lift={lift} stable={stable}")
        if stable >= 2 and (lift is None or lift >= min_lift):
            return {"settled": True, "y_before": y_before, "y_last": top,
                    "lift": lift, "polls": polls}
        time.sleep(2.0)
    top = ys[0] if ys else None
    lift = None if y_before is None or top is None else y_before - top
    return {"settled": False, "y_before": y_before, "y_last": top,
            "lift": lift, "polls": polls}


def open_firefox_tabs(ctx, url: str, profile: str, frame_title: str,
                      want: int, timeout_s: float = 150.0) -> int:
    """Bring window 1 (identified by frame_title) to >= `want` tabs and
    return the observed `page tab` row count.

    Route 1: `firefox --profile P --new-tab URL` hands the URL to the
    running instance of that profile — the front window receives the tab,
    so focus_window runs before every launch, and the route is tried twice.
    Route 2 (once route 1 had two attempts without reaching `want` — a
    --no-remote instance may refuse the remote handoff on this build):
    kdotool ctrl+t + type + Return into the focused window. Readiness is an
    atspi-dump poll (page tabs counted per frame, the KWin-agnostic truth);
    the dump itself is the poll, no blind sleep exceeds 2 s.
    """
    gate_frame = re.escape(kit.norm(frame_title))
    deadline = time.monotonic() + timeout_s
    launches = 0
    observed = 0
    while time.monotonic() < deadline:
        try:
            text = ctx.probes.atspi_dump(
                ctx.g, "/home/tester/e2e-a2-tabgate.jsonl", None)
        except ctx.probes.ProbeError as e:
            ctx.log(f"tab gate: dump failed ({kit.truncate(e)}), retrying")
            time.sleep(2.0)
            continue
        observed = kit.count_page_tabs(kit.parse_dump(text), gate_frame)
        ctx.log(f"tab gate: {observed} page-tab row(s) on {frame_title!r}")
        if observed >= want:
            return observed
        try:
            ctx.fixture.focus_window(re.escape(frame_title))
        except ctx.probes.ProbeError as e:
            ctx.log(f"tab gate: focus failed: {kit.truncate(e)}")
        if launches < 2:
            ctx.fixture.launch("firefox", "--profile", profile,
                               "--new-tab", url)
            launches += 1
        else:
            if launches == 2:
                launches = 3  # log the switch exactly once
                ctx.log("tab gate: --new-tab did not reach the target — "
                        "switching to injected new-tab / URL / enter")
            # kdotool has no key/type verbs (live 2026-11-29) and xdotool
            # can't reach Wayland-native Firefox — the injector's uinput
            # path is the key route: "new tab" and "enter" are mapped
            # commands, the bare URL dictation-types verbatim.
            ctx.inject(["new tab", url, "enter"])
        time.sleep(2.0)
    ctx.log(f"tab gate timed out after {timeout_s:.0f} s with {observed} "
            "tab(s)")
    return observed
