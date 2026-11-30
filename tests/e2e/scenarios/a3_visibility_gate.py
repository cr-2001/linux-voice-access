#!/usr/bin/env python3
"""a3_visibility_gate.py — VS-62.3: the VS-47 visibility gate, two windows
plus hidden tabs (card VS-62.3).

Fixture order (stated explicitly; each step is a readiness gate):
  1. fixture.close_all()
  2. fixture.firefox_page(long-article.html)            window 1, tab 1
  3. firefox --profile P --new-tab long-article.html x3  tabs 2-4, the SAME
     file (remote call into the running instance — fixture.firefox_page
     forces --no-remote, correct for a NEW instance, wrong for a new tab
     of a running one; worked around inside this file)
  4. article2.html in a second window (fixture new_window route first,
     remote --new-window fallback if --no-remote + a locked profile makes
     no window); readiness = its title in wmctrl
  5. window 1 activated BY ID (two same-titled windows would defeat a
     title regex); tab count gated at 4 via the page-tab rows of a raised-
     cap atspi dump (lib/probes.py's frozen 3000-node cap cannot see a
     4-tab tree whole — s2_helpers.kit.firefox_dump raises it)

Expected outcomes, DERIVED FROM src/voicectl/atspi.py (not from the card) —
the card phrases step (c) as "name in both windows -> ambiguity report";
the shipped resolver de-duplicates identical name+role pairs (_dedupe,
"the same toolbar in six app windows must not read as six candidates"),
so a cross-window same-name click is a DETERMINISTIC FIRE in the first
walked frame, never an AMBIG verdict. The step table records the
code-derived expectation; the divergence is a finding in result.json.

  frame rule (atspi.py _collect): windows are chosen by the toolkit's
  active/focused state; with no state readable (Gecko frames expose none)
  by the KWin-active-title match; every non-chosen frame gets
  {walked: false, reason: "background"} rows. Visibility gate (VS-47): a
  document that is not showing+visible is never descended into — a hidden
  tab's document, or any pruned document, raises prune.docs_hidden.

  step | phrase                      | expected event                    | expected OS effect
  -----+-----------------------------+-----------------------------------+---------------------
  0      | end                         | deliver command/keys target End;  | active tab scrolled to
         |                             | dump rects settle (a2 helper)     | the page bottom (VS-66:
         |                             |                                   | the box cull refuses the
         |                             |                                   | off-view click below)
  1    | click Deep Reference Lane   | deliver command/atspi target click| w1's ACTIVE tab navigates
       |   (w1 active, 4x page A;    | + atspi verdict FIRED; frames:    | to Beta (wmctrl row w1
       |    w2 = article2, inactive) | Beta frame walked=false reason    | Alpha->Beta); w2 title
       |                             | background; prune.docs_hidden>=3  | unchanged; dump counts
       |                             |   (the 3 hidden tabs)             | shift exactly one tab
  2    | click Contact Page          | atspi verdict NONE (deliver line  | NOTHING navigates: the
       |   (w1 active, now Beta)     | carries the loud error)           | name lives only in w1's
       |                             |                                   | hidden Alpha tabs
  3    | click Return To Alpha       | atspi verdict FIRED; resolution   | w1 (first walked frame)
       |   (both windows show Beta   |   .matches == 1 — two walked      | returns to Alpha; w2
       |    with the same name)      |   frames, one candidate (dedupe)  | stays Beta — no guess
  4    | click Return To Alpha       | atspi verdict FIRED; frames:      | w2 navigates to Alpha;
       |   (w2 activated by id)      |   Alpha frame walked=false reason |   the rule follows focus
       |                             |   background

result.json carries the step table, every frames row, prune counters,
resolution ladders, per-dump link counts and the findings list.
"""
from __future__ import annotations

import re
import sys
import time
from pathlib import Path

if __package__ in (None, ""):  # direct-run fallback (not how run_scenario imports)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from s2_helpers import kit
    from a2_resolver_corpus import scrolled_into_view
else:
    from .s2_helpers import kit
    from .a2_resolver_corpus import scrolled_into_view

GUEST_PAGES = "/home/tester/voicectl/tests/e2e/pages"
LONG_URL = f"file://{GUEST_PAGES}/long-article.html"
ARTICLE2_URL = f"file://{GUEST_PAGES}/article2.html"
FF_PROFILE = "/tmp/e2e-ff-a3"  # own profile: no fixture collision
GUEST_TMP = "/home/tester/e2e-a3"

ALPHA = "E2E Article Alpha"   # tests/e2e/pages/long-article.html <title>
BETA = "E2E Article Beta"     # tests/e2e/pages/article2.html <title>

STEP_TABLE = [
    {"step": "0", "phrase": "end",
     "expected_event": "deliver route=command action=keys target=End; dump "
                       "rects of the deep link settle lifted (a2 helper)",
     "expected_effect": "window 1's active tab scrolled to the bottom, so "
                        "'Deep Reference Lane' is inside the frame box — "
                        "VS-66 (decision-15) makes the off-view click a "
                        "refusal, and a3 measures the VS-47 gate instead"},
    {"step": "1", "phrase": "click Deep Reference Lane",
     "expected_event": "deliver route=command action=atspi target=click; "
                       "atspi verdict FIRED; frames: Beta frame "
                       "walked=false reason=background; prune.docs_hidden"
                       ">=3 (hidden tabs)",
     "expected_effect": "window 1's ACTIVE tab only: wmctrl row w1 title "
                        "Alpha->Beta, w2 title unchanged, dump counts shift "
                        "by exactly one tab (DRL/CP -1, RTA +1)"},
    {"step": "2", "phrase": "click Contact Page",
     "expected_event": "atspi verdict NONE (deliver line carries the "
                       "executor's loud error)",
     "expected_effect": "no navigation anywhere — the name exists only in "
                        "window 1's hidden Alpha tabs, which the VS-47 "
                        "gate prunes"},
    {"step": "3", "phrase": "click Return To Alpha",
     "expected_event": "atspi verdict FIRED with resolution.matches == 1: "
                       "both windows carry the name (same title -> both "
                       "walked) but _dedupe collapses name+role — "
                       "deterministic fire in the first walked frame, NOT "
                       "the ambiguity report the card predicts (divergence "
                       "recorded as a finding)",
     "expected_effect": "window 1 (walked first) returns to Alpha; window 2 "
                        "stays Beta"},
    {"step": "4", "phrase": "click Return To Alpha (window 2 active)",
     "expected_event": "atspi verdict FIRED; frames: Alpha frame "
                       "walked=false reason=background",
     "expected_effect": "window 2 navigates to Alpha — the active-frame "
                        "rule follows the focus, not creation order"},
]


def run(ctx) -> int:  # noqa: C901 — linear evidence script, by design
    art = ctx.art
    findings: list[str] = []
    evidence: list[dict] = []
    dumps: dict[str, str] = {}
    result = {"scenario": "a3_visibility_gate",
              "fixture_order": [
                  "close_all", f"firefox_page({ALPHA}) [window 1 tab 1]",
                  "firefox --new-tab long-article.html x3 [tabs 2-4, same "
                  "file, remote call — fixture forces --no-remote]",
                  f"article2 in window 2 (new-window; remote fallback)",
                  "activate window 1 BY ID; tab count gated to 4 via "
                  "raised-cap page-tab dump"],
              "step_table": STEP_TABLE, "evidence": evidence,
              "findings": findings, "dumps": dumps, "shots": []}

    def finish(rc: int) -> int:
        result["verdict"] = "PASS" if rc == 0 else "FAIL"
        result["failed_steps"] = list(ctx.failed_steps)
        path = kit.write_result(art, result)
        ctx.log(f"result.json written: {path}")
        return rc

    def shot(name: str) -> None:
        try:
            ctx.probes.screenshot(ctx.g, art / name)
            result["shots"].append(name)
        except Exception as e:  # an evidence screenshot must never decide
            findings.append(f"screenshot {name} failed: {e}")

    def title_of(wid: int | None) -> str | None:
        if wid is None:
            return None
        try:
            row = kit.window_ids(ctx.g).get(wid)
        except RuntimeError as e:
            ctx.log(f"wmctrl unreadable: {e}")
            return None
        return row["title"] if row else None

    # -- fixture ------------------------------------------------------------
    try:
        ctx.fixture.close_all()
        ctx.fixture.firefox_page(LONG_URL, profile=FF_PROFILE)
        for _ in range(3):
            # new TAB of the running instance: remote-handled, so no
            # --no-remote (a second --no-remote process on a locked
            # profile opens nothing)
            ctx.fixture.launch("firefox", "--profile", FF_PROFILE,
                               "--new-tab", LONG_URL)
            time.sleep(2.0)  # one bounded settle before the next request
        try:
            ctx.fixture.firefox_page(ARTICLE2_URL, new_window=True,
                                     profile=FF_PROFILE)
        except ctx.probes.ProbeError:
            # --no-remote + an in-use profile = no window on this build:
            # the standard remote --new-window call is the fallback
            ctx.log("fixture new-window gated out — remote --new-window "
                    "fallback")
            findings.append("fixture.firefox_page(new_window=True) never "
                            "formed a window (--no-remote on a locked "
                            "profile); used the remote --new-window "
                            "fallback inside this scenario")
            ctx.fixture.launch("firefox", "--profile", FF_PROFILE,
                               "--new-window", ARTICLE2_URL)
            ctx.fixture.wait_window(re.escape(BETA), timeout=30)
    except ctx.probes.ProbeError as e:
        ctx.fail(f"a3/fixture: fixture state never formed: {e}")
        return finish(1)

    try:
        base = kit.window_ids(ctx.g)
    except RuntimeError as e:
        ctx.fail(f"a3/baseline-windows: wmctrl unreadable: {e}")
        return finish(1)
    w1 = next((wid for wid, w in base.items() if ALPHA in w["title"]), None)
    w2 = next((wid for wid, w in base.items() if BETA in w["title"]), None)
    if not w1 or not w2:
        ctx.fail(f"a3/baseline-windows: expected one window per page title, "
                 f"got {[w['title'] for w in base.values()]}")
        return finish(1)
    titles0 = {w1: base[w1]["title"], w2: base[w2]["title"]}

    # activate window 1, then gate the tab count through the dump itself
    if not kit.activate_wid(ctx.g, w1):
        ctx.fail("a3/activate-w1: window 1 never became the active window "
                 "(kdotool getactivewindow disagreed)")
        return finish(1)

    def dump(tag: str, local: str) -> list[dict] | None:
        try:
            rows = kit.firefox_dump(ctx.g, f"{GUEST_TMP}-{tag}.jsonl",
                                    art / local)
        except RuntimeError as e:
            ctx.fail(f"a3/dump-{tag}: {e}")
            return None
        dumps[tag] = local
        return rows

    before = None
    for attempt in (1, 2, 3):
        before = dump(f"before{attempt}", f"dump-before{attempt}.jsonl")
        if before is None:
            return finish(1)
        tabs = kit.count_page_tabs(before, ALPHA)
        ctx.log(f"dump-before{attempt}: {len(before)} rows, "
                f"{tabs} Alpha page-tab row(s)")
        if tabs >= 4:
            break
        time.sleep(2.0)  # readiness poll: new tabs are still arriving
    else:
        ctx.fail("a3/fixture-tabs: window 1 never reached 4 tabs of "
                 f"{ALPHA!r} in the AT-SPI tree after 3 dump gates — the "
                 "--new-tab remote calls did not open tabs")
        return finish(1)
    dumps["before"] = dumps.pop(f"before{attempt}")
    counts_before = {
        "Deep Reference Lane": kit.count_rows(before, "link",
                                              "Deep Reference Lane"),
        "Contact Page": kit.count_rows(before, "link", "Contact Page"),
        "Return To Alpha": kit.count_rows(before, "link", "Return To Alpha"),
        "page tabs (Alpha)": kit.count_page_tabs(before, ALPHA)}
    result["counts_before"] = counts_before
    if counts_before["Contact Page"] < 4:
        findings.append(f"before-dump shows only "
                        f"{counts_before['Contact Page']} Contact Page "
                        "rows — every tab's document should be in the raw "
                        "probe dump (the probe has no visibility gate)")

    # -- step 0 (VS-66): scroll the deep link into view ------------------------
    # Since the box cull (decision-15) `click Deep Reference Lane` at the top
    # of the page is a REFUSED off-view command — a7 owns that refusal proof
    # and a2 step C owns the refuse→scroll→fire arc. a3 measures the VS-47
    # hidden-tab gate, so its step-1 click must start with the link ON
    # SCREEN: one injected `end` chord (map HS-76.15), settle-gated with a2's
    # dump helper (the dump rect moves; three stable polls AND a real lift).
    # Window 1 is already the active window (activate_wid gate above), which
    # is also what steps 2-4 rely on for the chord to reach it.
    inj = 0  # tracks ctx's inject order: the pulled debug dir is
             # <art>/inject-<N>/debug for the Nth ctx.inject call
    deep_ys_before = [r["rect"][1] for r in before
                      if r.get("role") == "link"
                      and kit.norm(str(r.get("name", "")))
                      == kit.norm("Deep Reference Lane")
                      and kit.norm(ALPHA) in kit.norm(str(r.get("frame", "")))
                      and isinstance(r.get("rect"), list)
                      and len(r.get("rect", [])) == 4]
    events_end = ctx.inject(["end"])
    inj += 1
    de_end = kit.event_for(events_end, kit.deliver_tags(["end"])[0],
                           "deliver")
    if not (de_end and de_end.get("action") == "keys"
            and de_end.get("target") == "End" and not de_end.get("error")):
        ctx.fail(f"a3/end-route: expected deliver action=keys target=End "
                 f"(the map's End chord, HS-76.15), got {de_end!r}")
        return finish(1)
    scroll = scrolled_into_view(ctx, "Deep Reference Lane", ALPHA,
                                f"{GUEST_TMP}-settle.jsonl",
                                min(deep_ys_before) if deep_ys_before
                                else None)
    result["scroll"] = scroll
    if not scroll["settled"]:
        ctx.fail(f"a3/scroll-settled: 'Deep Reference Lane' never came to "
                 f"rest on screen (polls={scroll['polls']}, y "
                 f"{scroll['y_before']} -> {scroll['y_last']}) — the End "
                 "chord never reached window 1")
        return finish(1)

    # -- step 1: click Deep Reference Lane (window 1 active, scrolled in) -----
    phrases = ["click Deep Reference Lane"]
    tags = kit.deliver_tags(phrases)
    events = ctx.inject(phrases)
    inj += 1
    tag = f"inject-{inj}"
    shot("a3-step1.png")
    step1: dict = {"step": "1", "phrases": phrases, "inject_tag": tag}
    evidence.append(step1)
    ev = kit.event_for(events, tags[0], "deliver")
    at = kit.event_for(events, tags[0], "atspi")
    step1["deliver"] = kit.truncate(ev or "", 400)
    if not ev or ev.get("route") != "command" or ev.get("action") != "atspi" \
            or ev.get("target") != "click" or ev.get("error"):
        ctx.fail("a3/step1-deliver: expected deliver route=command "
                 f"action=atspi target=click without error, got {ev!r}")
    if not at or at.get("verdict") != "FIRED":
        ctx.fail(f"a3/step1-verdict: expected atspi verdict FIRED for "
                 f"'Deep Reference Lane', got {at!r}")
        return finish(1)
    header, _nodes, path = kit.sidecar(art, tag, at)
    step1["atspi_detail"] = kit.truncate(at.get("detail", ""))
    if header is None:
        ctx.fail("a3/step1-sidecar: no AT-SPI capture file behind the atspi "
                 "event — the walk left no frames/prune evidence")
    else:
        frames = kit.frame_rows(header)
        step1["frames"] = frames
        step1["prune"] = header.get("prune")
        step1["gate"] = header.get("gate")
        step1["candidates"] = header.get("candidates")
        step1["picked_frame"] = header.get("picked_frame")
        step1["sidecar"] = path.name if path else ""
        walked_false = [f for f in frames if f["walked"] is False]
        for f in walked_false:
            if f["reason"] != "background":
                ctx.fail(f"a3/step1-frames: un-walked frame {f['name']!r} "
                         f"carries reason {f['reason']!r}, expected "
                         f"'background' (atspi._collect's only skip reason)")
        beta_bg = [f for f in frames
                   if kit.norm(BETA) in kit.norm(f["name"] or "")]
        if not beta_bg:
            ctx.fail("a3/step1-frames: the trace lists no frame for the "
                     f"{BETA!r} window — expected one row per window of the "
                     f"focused app, got {[f['name'] for f in frames]}")
        elif not all(f["walked"] is False and f["reason"] == "background"
                     for f in beta_bg):
            ctx.fail(f"a3/step1-frames: the inactive {BETA!r} window was "
                     f"not excluded: {beta_bg}")
        prune = header.get("prune") or {}
        if header.get("gate") in (None, "", "unavailable") \
                or not prune.get("docs_hidden"):
            ctx.fail("a3/step1-prune: VS-47 visibility gate left no hidden-"
                     f"document evidence: gate={header.get('gate')!r} "
                     f"prune={prune!r} — expected docs_hidden >= 3 (the "
                     "three hidden Alpha tabs)")
        else:
            step1["prune_ok"] = True
    t1 = title_of(w1)
    t2 = title_of(w2)
    if not (t1 and kit.norm(BETA) in kit.norm(t1)):
        ctx.fail(f"a3/step1-navigation: window 1's active tab did not "
                 f"navigate to the Beta page: title {t1!r}")
    if t2 != titles0[w2]:
        ctx.fail(f"a3/step1-background-unchanged: the inactive window's "
                 f"title changed: {titles0[w2]!r} -> {t2!r}")
    mid = dump("mid", "dump-mid.jsonl")
    if mid is not None:
        counts_mid = {
            "Deep Reference Lane": kit.count_rows(mid, "link",
                                                  "Deep Reference Lane"),
            "Contact Page": kit.count_rows(mid, "link", "Contact Page"),
            "Return To Alpha": kit.count_rows(mid, "link", "Return To Alpha"),
            "page tabs (Alpha)": kit.count_page_tabs(mid, ALPHA)}
        result["counts_mid"] = counts_mid
        want = {"Deep Reference Lane": counts_before["Deep Reference Lane"] - 1,
                "Contact Page": counts_before["Contact Page"] - 1,
                "Return To Alpha": counts_before["Return To Alpha"] + 1}
        bad = {k: (v, counts_mid[k]) for k, v in want.items()
               if counts_mid[k] != v}
        if bad:
            ctx.fail(f"a3/step1-dump-diff: exactly ONE tab changed trees, "
                     f"expected counts {want}, got {counts_mid} "
                     f"(mismatched: {bad}) — the invisible (hidden-tab and "
                     "background-window) trees must be untouched")

    # -- steps 2+3 in one inject (window 1 is still active) -------------------
    if not kit.activate_wid(ctx.g, w1):
        ctx.fail("a3/re-activate-w1: window 1 lost focus and never regained "
                 "it — steps 2-3 would speak to the wrong window")
        return finish(1)
    phrases = ["click Contact Page", "click Return To Alpha"]
    tags = kit.deliver_tags(phrases)
    events = ctx.inject(phrases)
    inj += 1
    tag = f"inject-{inj}"
    shot("a3-step2-3.png")
    step2: dict = {"step": "2", "phrases": phrases, "inject_tag": tag}
    evidence.append(step2)
    ev_none = kit.event_for(events, tags[0], "deliver")
    at_none = kit.event_for(events, tags[0], "atspi")
    if not ev_none or ev_none.get("route") != "command" \
            or not ev_none.get("error"):
        ctx.fail("a3/step2-deliver: a no-match click must stay a command "
                 "(loud, consumed, error-bearing) — expected deliver "
                 f"route=command WITH an error, got {ev_none!r}")
    if not at_none or at_none.get("verdict") != "NONE":
        ctx.fail("a3/step2-verdict: 'Contact Page' exists only in hidden "
                 "Alpha tabs; expected atspi verdict NONE, got "
                 f"{at_none!r}")
    step2["atspi_none"] = kit.truncate(at_none or "", 300)
    t1_after_none = title_of(w1)
    if t1_after_none and kit.norm("Contact Page") in kit.norm(t1_after_none):
        ctx.fail("a3/step2-effect: a hidden-tab name must never fire — "
                 f"window 1 shows {t1_after_none!r}")
    ev_fire = kit.event_for(events, tags[1], "deliver")
    at_fire = kit.event_for(events, tags[1], "atspi")
    step2["atspi_fired"] = kit.truncate(at_fire or "", 300)
    if not at_fire or at_fire.get("verdict") != "FIRED":
        ctx.fail("a3/step3-verdict: expected atspi verdict FIRED for "
                 f"'Return To Alpha', got {at_fire!r}")
        return finish(1)
    header3, _n3, path3 = kit.sidecar(art, tag, at_fire)
    if header3 is not None:
        step3 = {"step": "3", "frames": kit.frame_rows(header3),
                 "resolution": header3.get("resolution"),
                 "prune": header3.get("prune"),
                 "sidecar": path3.name if path3 else ""}
        evidence.append(step3)
        matches = (header3.get("resolution") or {}).get("matches") or []
        step3["matches_count"] = len(matches)
        if len(matches) != 1:
            ctx.fail(f"a3/step3-dedupe: 'Return To Alpha' is present in "
                     "both windows' walked frames; _dedupe must collapse "
                     f"them to ONE candidate, trace shows {matches!r}")
        if (header3.get("resolution") or {}).get("rung") not in (1, 2):
            findings.append(f"step3 resolved on rung "
                            f"{header3['resolution'].get('rung')} — "
                            "expected rung 2 (exact after normalize)")
        findings.append("card VS-62.3 expects an AMBIGUITY report for a "
                        "name present in both windows; src/voicectl/atspi."
                        "py _dedupe collapses identical name+role "
                        "candidates before the executor counts them, so "
                        "the shipped contract is a deterministic FIRED in "
                        "the first walked frame — asserted that, not the "
                        "card wording")
    else:
        ctx.fail("a3/step3-sidecar: no AT-SPI capture behind the fired "
                 "click — the dedupe evidence is missing")
    if not ev_fire or ev_fire.get("route") != "command":
        ctx.fail(f"a3/step3-deliver: expected deliver route=command, got "
                 f"{ev_fire!r}")
    t1 = title_of(w1)
    t2 = title_of(w2)
    if not (t1 and kit.norm(ALPHA) in kit.norm(t1)):
        ctx.fail("a3/step3-effect: window 1 (walked first) should have "
                 f"navigated back to Alpha, title is {t1!r}")
    if t2 != titles0[w2]:
        ctx.fail(f"a3/step3-background-fire: the background window moved: "
                 f"{titles0[w2]!r} -> {t2!r}")

    # -- step 4: activate window 2 (by id), click its unique link -------------
    if not kit.activate_wid(ctx.g, w2):
        ctx.fail("a3/activate-w2: window 2 never became the active window")
        return finish(1)
    phrases = ["click Return To Alpha"]
    tags = kit.deliver_tags(phrases)
    events = ctx.inject(phrases)
    inj += 1
    tag = f"inject-{inj}"
    shot("a3-step4.png")
    step4: dict = {"step": "4", "phrases": phrases, "inject_tag": tag}
    evidence.append(step4)
    at4 = kit.event_for(events, tags[0], "atspi")
    if not at4 or at4.get("verdict") != "FIRED":
        ctx.fail("a3/step4-verdict: with window 2 active, 'Return To Alpha' "
                 f"is on screen there; expected FIRED, got {at4!r}")
    else:
        header4, _n4, path4 = kit.sidecar(art, tag, at4)
        if header4 is not None:
            frames4 = kit.frame_rows(header4)
            step4["frames"] = frames4
            step4["prune"] = header4.get("prune")
            step4["sidecar"] = path4.name if path4 else ""
            alpha_bg = [f for f in frames4
                        if kit.norm(ALPHA) in kit.norm(f["name"] or "")]
            if not alpha_bg:
                ctx.fail("a3/step4-frames: the trace lists no frame for the "
                         f"{ALPHA!r} window (window 1), got "
                         f"{[f['name'] for f in frames4]}")
            elif not all(f["walked"] is False
                         and f["reason"] == "background" for f in alpha_bg):
                ctx.fail(f"a3/step4-frames: window 1 was not excluded while "
                         f"window 2 was active: {alpha_bg}")
        else:
            ctx.fail("a3/step4-sidecar: no AT-SPI capture behind the fired "
                     "click — the frames evidence is missing")
    t2 = title_of(w2)
    if not (t2 and kit.norm(ALPHA) in kit.norm(t2)):
        ctx.fail("a3/step4-effect: window 2's active tab did not navigate "
                 f"to Alpha: title {t2!r}")
    t1 = title_of(w1)
    if t1 is not None and kit.norm(ALPHA) not in kit.norm(t1):
        ctx.fail(f"a3/step4-background-unchanged: window 1 was untouched "
                 f"by step 4, but now reads {t1!r} (expected Alpha)")

    return finish(0 if not ctx.failed_steps else 1)
