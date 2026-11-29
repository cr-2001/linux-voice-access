#!/usr/bin/env python3
"""a2_resolver_corpus.py — VS-62.2: resolver corpus + VS-45 document-hunt
regression (card A2).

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
     window, the name is cross-window-ambiguous and the click would (and
     must) not fire — reported as a finding and the expectations switch to
     AMBIG instead of silently passing.
  B. The click fires the document hunt: after ONE injected
     `click Deep Reference Lane` (the link sits four containers deep in a
     30-paragraph page), the atspi event must read verdict FIRED with
     truncated False at the 6000-node document allowance
     (src/voicectl/atspi.py _CAP_DOCUMENT), and the per-command sidecar's
     trace keys must show it: frames[] rows with document True on the
     walked window (the hunt answered), docs[] naming the page, and the
     title rule having matched the focused window.
  C. The navigation happened: the window id that carried the Alpha title
     now carries the article2 page title (probes.windows).
  D. The corpus: before/after node dumps of BOTH windows land in the
     artifact dir for offline replay:
        .venv/bin/python bench/bench_atspi_resolve.py <artifact>/dump-corpus-after.jsonl

Exit 0 = VS-45 held: unique name, hunt engaged, no truncation, click fired,
navigation visible.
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
#: div.nested>a in tests/e2e/pages/long-article.html)
DEEP_LINK_NAME = "Deep Reference Lane"
CLICK_PHRASE = f"click {DEEP_LINK_NAME}"

#: src/voicectl/atspi.py: WALK_CAP (ordinary window) vs _CAP_DOCUMENT (a
#: window whose scan found a document). walked > WALK_CAP on an untruncated
#: walk is direct evidence the larger allowance carried the hunt.
WALK_CAP = 1500
CAP_DOCUMENT = 6000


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
                 "the dump; the resolver's visibility gate prunes them, the "
                 "sidecar's resolution.matches count is the truth")
    result["deep_link_frames"] = deep_frames

    if not have_name:
        return finish(1)

    # -- B. fire the hunt ----------------------------------------------------------
    events = ctx.inject([CLICK_PHRASE])
    inject_tag = "inject-1"

    # -- C. navigation visible ------------------------------------------------------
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

    # -- events + sidecar -------------------------------------------------------------
    de = kit.event_for(events, "i1", "deliver")
    ae = kit.event_for(events, "i1", "atspi")
    check("deliver-route",
          de is not None and de.get("route") == "command"
          and de.get("action") == "atspi" and de.get("target") == "click",
          f"deliver event: {de!r}")
    if ae is None:
        check("atspi-event", False, "no atspi event for i1 — the debug "
              "capture lost the decision entirely")
        return finish(1)

    verdict = ae.get("verdict")
    expect_verdict = "FIRED" if unique_win1 else "AMBIG"
    check("verdict", verdict == expect_verdict,
          f"expected {expect_verdict}, got {verdict!r} "
          f"(detail: {kit.truncate(ae.get('detail'))})")
    check("no-truncation", not ae.get("truncated"),
          f"truncated flag set on the walk (nodes={ae.get('nodes')}, "
          f"walked={ae.get('walked')}, ms={ae.get('ms')}) — the VS-45 "
          f"document allowance ({CAP_DOCUMENT}) did not carry the page",
          hard=unique_win1)
    check("walk-size", (ae.get("walked") or 0) > 0
          and (ae.get("nodes") or 0) > 0,
          f"walked={ae.get('walked')} nodes={ae.get('nodes')} — empty pool "
          "means the hunt never had a tree to answer from")
    if (ae.get("walked") or 0) > WALK_CAP and not ae.get("truncated"):
        notes.append(f"walked {ae['walked']} nodes (> the {WALK_CAP} ordinary "
                     "cap) without truncation: direct evidence the larger "
                     "document allowance did the work")
    result["atspi_event"] = {k: ae.get(k) for k in
                             ("app", "query", "verdict", "nodes", "walked",
                              "ms", "truncated", "detail", "file")}
    if ae.get("query") is not None:
        check("resolver-query",
              str(ae.get("query")) == kit.norm(DEEP_LINK_NAME),
              f"resolver received {ae.get('query')!r}, expected "
              f"{kit.norm(DEEP_LINK_NAME)!r} (the normalized argument)")

    header, side_rows, side_path = kit.sidecar(art, inject_tag, ae)
    if header is None:
        check("sidecar-present", False,
              f"atspi event names dump {ae.get('file')!r} but the pulled "
              "debug dir has no such file")
    else:
        result["sidecar"] = str(side_path)
        result["trace"] = {"frames": kit.frames_of(header),
                           "docs": kit.docs_of(header),
                           "truncated": header.get("truncated"),
                           "prune": header.get("prune"),
                           "gate": header.get("gate"),
                           "states_api": header.get("states_api"),
                           "picked_frame": header.get("picked_frame"),
                           "resolution": header.get("resolution"),
                           "title_refreshed": header.get("title_refreshed"),
                           "walked": header.get("walked")}
        walked_frames = [f for f in kit.frames_of(header) if f.get("walked")]
        hunt_ok = bool(walked_frames) and all(
            f.get("document") is True for f in walked_frames)
        if not hunt_ok:
            findings.append(
                "ROOT CAUSE of hunt-answered, live-measured 2026-11-29: "
                "Firefox's frame exposes 31 children and the 25 collapsed "
                "menu-bar children come FIRST — 'document web' sits at "
                "index >= 25, past _DOCUMENT_SCAN_CHILDREN=24, so the "
                "pre-scan answers document:False while the full walk "
                "clearly finds the document (docs[] row 'document web'). "
                "The silent-False mode VS-45 exists to prevent, reintroduced "
                "by the scan's BREADTH cap. Product fix (owner decision — "
                "outside VS-62 scope): drop the breadth cap and let "
                "_DOCUMENT_SCAN_READS bound the walk of children, or scan "
                "the tail too; the existing contract test (t_document_scan) "
                "pins behavior, not the number 24")
        check("hunt-answered", hunt_ok,
              f"walked frames rows: {walked_frames!r} — document hunt must "
              "answer True for every walked window")
        scan_err = [f for f in walked_frames if f.get("doc_scan_error")]
        check("no-doc-scan-error", not scan_err,
              f"doc_scan_error rows: {scan_err!r}", hard=False)
        no_match = [f for f in walked_frames if f.get("title") == "no-match"]
        check("title-matched", not no_match,
              f"frames rows with title=no-match: {no_match!r} "
              f"(title_refreshed={header.get('title_refreshed')!r})",
              hard=False)
        docs = kit.docs_of(header)
        check("docs-named", bool(docs),
              "trace docs[] is empty — the walk could not say which page "
              "any window shows", hard=False)
        if docs:
            check("document-role",
                  any(str(d.get("role", "")).startswith("document")
                      for d in docs),
                  f"docs[] names no document role: {docs!r}", hard=False)
            uris = [str(d.get("uri") or "") for d in docs]
            if not any("long-article" in u for u in uris):
                findings.append(
                    f"docs[] uris never mention long-article: {uris} — a "
                    "document whose attributes do not answer gets uri \"\" "
                    "(legal), but page identity is then unevidenced")
        if str(header.get("states_api") or "") == "unknown":
            findings.append("states_api=unknown: every frames row is a "
                            "no-states-fallback walk — window selection "
                            "rests on the title rule alone (VS-45 context)")
        res = header.get("resolution") or {}
        matches = res.get("matches") or []
        if unique_win1 and verdict == "FIRED":
            check("resolution-unique", len(matches) == 1,
                  f"resolution.matches shows {len(matches)} candidates "
                  f"({matches!r}) for a name unique to window 1")
        notes.append(f"rung={res.get('rung')} alias={res.get('alias')} "
                     f"role_filter={res.get('role_filter')}")

    if unique_win1:
        check("navigation-happened", beta_title in title_after,
              f"window {wid1} showed {alpha_title!r} before the click and "
              f"{title_after!r} after — expected the article2 title "
              f"({beta_title!r}) once the deep link fired")
    else:
        notes.append(f"ambiguous name fired nothing; window 1 title after "
                     f"the refused utterance: {title_after!r}")
    if de is not None and unique_win1 and de.get("error"):
        check("no-deliver-error", False,
              f"deliver carried an error for the expected-fired click: "
              f"{kit.truncate(de.get('error'))}")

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
                    "sidecar lines of inject-1/debug/... replay the tree of "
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
