#!/usr/bin/env python3
"""b18b_close_link.py — VS-79: a confirmed numbered click on a link whose
name contains 'close' must NAVIGATE, both on a byte-faithful fixture that
mirrors the Wikipedia 'Close' page (long article, ~30 close-named links,
several below the fold, one above) and on the real page when the guest has
network.

The contrast is measured, not assumed: the same walk, the same panel, the
same YES, across four target kinds on the same page —
  W  a close-named link near the top     (the owner's failing target)
  E  a close-named link clipped at the viewport bottom edge (variant)
  C  the tier-2 'cancel' link            (b18's proven-working control)
  S  a safe link, no confirmation at all (the page navigates by click)
plus the real https://en.wikipedia.org/wiki/Close leg. Every leg records
its confirm outcome values and the daemon's voicectl.confirm lines, so a
non-fire distinguishes EXPIRED (revalidation refused) from FIRE FAILED
(the fire raised) from FIRED-but-the-page-never-moved (the action no-oped).
Navigation proof is page-side: the fixture titles itself from its own
location (vs79.html -> vs79-target.html changes the window title), the
real leg compares the article title against its captured baseline.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
if __package__ in (None, ""):  # direct-run fallback (not how run_scenario
    sys.path.insert(0, str(HERE.parents[1]))  # imports us
    from s3_helpers import kit
    from b15_confirm_lane import pyside_installed
    from b18_numbered_confirm import (tagged, say_num, report,
                                      outcomes, ff_title, set_confirm)
else:
    from .s3_helpers import kit
    from .b15_confirm_lane import pyside_installed
    from .b18_numbered_confirm import (tagged, say_num, report,
                                       outcomes, ff_title, set_confirm)

YES = "yes"
PANEL_CONFIRM_S = 30          # the arm must outlive the injector's pacing
PAGE = "VS79PAGE CLOSE"       # fixture <title> (prefix: the page appends
TARGET = "VS79TARGET ARRIVED" # its own filename on load)
CLOSE_A = "Close (2007 film)"     # in-viewport reproduction target
CLOSE_LIST = "Close (TV series)"  # list-row target (the real page's shape:
                                  # Gecko chips the 'list item', not the link)
CLOSE_EDGE = "Close (2012 film)"  # bottom-edge variant
CANCEL = "Cancel account"         # tier-2 control (b18's working word)
SAFE = "Read the notes"           # no confirmation at all
PAGES = kit.GUEST_PAGES
URL_79 = f"file://{PAGES}/vs79.html"
WIKI = "https://en.wikipedia.org/wiki/Close#Music"
# the anchor lands the viewport inside the disambiguation list (measured:
# at the page top the banner eats every screen and no close-named row is
# in view — the walk never sees the target). The address soft-redirects
# to the dictionary entry; the leg records what actually loaded.
CONFIRM_LINE = r"voicectl\.confirm: (ARMED|FIRED|EXPIRED|FIRE FAILED|FAILED|CANCELLED|CLEARED|NOT_ARMED)"


def guest_egress(ctx) -> bool:
    """Does the guest reach the real page? Measured, never assumed."""
    out = ctx.g.sh_try("curl -sI --max-time 10 "
                       "https://en.wikipedia.org/wiki/Close | head -1")
    ok = "200" in out
    ctx.log(f"guest egress probe: {out.strip()!r} -> {ok}")
    return ok


def confirm_lines(inj) -> list[str]:
    """Every gate line of the run, in stream order — the measurement the
    card asks for: which outcome the gate itself reported."""
    return report(inj, CONFIRM_LINE)


def nav_ok(ctx, want: str, timeout: float = 10.0) -> bool:
    ok, _ = kit.poll(lambda: want in ff_title(ctx), timeout, 1.0)
    return ok


def close_chip(rows) -> tuple[int | None, str, str]:
    """(num, role, exact name) of the first tagged on-screen actionable
    row whose name CONTAINS a standalone 'close' WORD (the real page: the
    labels are whatever the article lists, so the pick is by the word,
    not a fixture name; and on Gecko a list-marked link row answers role
    'list item' with the bullet in its name, so both shapes count).
    Candidates whose name does not OPEN with the word are skipped: the
    table-of-contents entries ('Other uses', 'See also') contain 'close'
    only as part of a same-page anchor jump, which can never change the
    window title; 'Close (Kim Wilde album) ...' is a real navigation.
    Bare short 'close' (the redirect header link, same document) is out
    by the length floor."""
    rx = re.compile(r"^\W*close\b", re.I)
    cands = [r for r in (rows or [])
             if r.get("role") in ("link", "list item")
             and len(str(r.get("name", ""))) >= 8
             and rx.search(str(r.get("name", "")))]
    cands.sort(key=lambda r: (r.get("rect") or [0, 10**6])[1])
    if not cands:
        return None, "", ""
    r = cands[0]
    return int(r["num"]), str(r["role"]), str(r["name"])


def chip_named(rows, want: str) -> tuple[int | None, str, str]:
    """(num, role, exact name) of the first tagged row whose name IS
    `want`, allowing Gecko's bullet-prefixed list-row spelling."""
    for r in rows or []:
        name = str(r.get("name", ""))
        if name == want or name.endswith(want):
            return int(r["num"]), str(r.get("role", "")), name
    return None, "", ""


def run(ctx) -> int:
    steps: list[dict] = []
    notes: list[str] = []
    legs: dict[str, dict] = {}
    state = {"ff": False}   # firefox started? (teardown guard)
    stack = getattr(ctx, "stack", "wayland")
    result: dict = {
        "scenario": "b18b_close_link", "card": "VS-79", "stack": stack,
        "legs": legs, "steps": steps, "notes": notes,
    }

    def finish(rc: int) -> int:
        if state["ff"]:
            ctx.g.sh_try("pkill firefox; true")
            ctx.log("teardown: firefox killed (guest left clean)")
        result["verdict"] = "PASS" if rc == 0 else "FAIL"
        result["failed_steps"] = list(ctx.failed_steps)
        path = kit.write_result(ctx.art, result)
        ctx.log(f"result.json written: {path}")
        return rc

    def step(name: str, phrase: str, expect: str, observed: str,
             ok: bool) -> bool:
        if not kit.record(steps, name, phrase, expect, observed, ok):
            ctx.fail(f"b18b/{name}: expected {expect}, got {observed}")
            return False
        return True

    def inject_checked(tag: str, phrases: list[str]):
        try:
            return kit.inject(ctx, phrases), None
        except (kit.KitError, RuntimeError) as e:
            ctx.fail(f"b18b/inject-{tag}: {e}")
            return None, finish(1)

    def census(tag: str) -> list[dict] | None:
        """Warm Gecko's lazy tree (a fresh page answers the first walk
        short), then take the tagged rows of the LAST capture (b18's
        measured recipe)."""
        inj, rc = inject_checked(
            tag, ["show numbers", "hide numbers",
                  "show numbers", "hide numbers"])
        if inj is None:
            return None
        return tagged(inj)

    def arm_yes_leg(name: str, num: int, exact: str, role: str,
                    nav_probe) -> None:
        """One confirmation leg on the ACTIVE page: show numbers, click the
        chip, YES. Records ARMED, the outcome values, every gate line, and
        the navigation proof. Never returns early: every leg is a
        measurement, red ones included."""
        inj, rc = inject_checked(f"{name}-leg",
                                 ["show numbers", "", say_num(num), "", "",
                                  YES])
        if inj is None:
            return
        leg = legs.setdefault(name, {})
        leg["phrases"] = list(inj.phrases)
        leg["chip"] = {"num": num, "role": role, "name": exact}
        leg["outcomes"] = outcomes(inj)
        leg["confirm_lines"] = confirm_lines(inj)
        armed = report(inj, rf"ARMED '{re.escape(exact)}' "
                            rf"\({re.escape(role)}\)")
        step(f"{name}-armed", say_num(num),
             f"the gate's line: ARMED '{exact}' ({role}) — the panel "
             "names the real row",
             f"{armed[:1]}", bool(armed))
        step(f"{name}-yes-fired", YES,
             "the confirm events are [ARMED, FIRED]",
             f"outcomes={leg['outcomes']} lines={leg['confirm_lines'][:4]}",
             leg["outcomes"] == ["ARMED", "FIRED"])
        ok_nav = nav_probe()
        step(f"{name}-navigated", YES,
             "the tab shows the link's target (page-side proof)",
             f"title={ff_title(ctx)!r}", ok_nav)
        leg["title_after"] = ff_title(ctx)

    def named_leg(name: str, phrase: str, expect_name: str,
                  nav_probe) -> None:
        """The confirmation leg X11 can reach: the SAME pool, resolution,
        tier and gate as the numbered path, addressed by name instead of
        by a chip the stack gate refuses. Records arm, outcomes, gate
        lines and the navigation proof; red legs are kept, not skipped."""
        inj, rc = inject_checked(f"{name}-leg", [phrase, "", YES])
        if inj is None:
            return
        leg = legs.setdefault(name, {})
        leg["phrases"] = list(inj.phrases)
        leg["outcomes"] = outcomes(inj)
        leg["confirm_lines"] = confirm_lines(inj)
        armed = report(inj, rf"ARMED '{re.escape(expect_name)}' \(link\)")
        step(f"{name}-armed", phrase,
             f"the gate's line: ARMED '{expect_name}' (link) — resolution "
             "reached the LINK, not the bullet-named container row",
             f"{armed[:1]}", bool(armed))
        step(f"{name}-yes-fired", YES,
             "the confirm events are [ARMED, FIRED]",
             f"outcomes={leg['outcomes']} lines={leg['confirm_lines'][:4]}",
             leg["outcomes"] == ["ARMED", "FIRED"])
        ok_nav = nav_probe()
        step(f"{name}-navigated", YES,
             "the tab shows the link's target (page-side proof)",
             f"title={ff_title(ctx)!r}", ok_nav)
        leg["title_after"] = ff_title(ctx)

    def warm_named(tag: str) -> None:
        """Lazy-Gecko warm-up without the overlay: 'what can i click'
        runs the same walk and says the tree is there."""
        inject_checked(tag, ["what can i click", "", "what can i click"])

    def reopen_fixture() -> bool:
        ctx.fixture.firefox_page(URL_79)
        ok, _ = kit.poll(lambda: PAGE in ff_title(ctx), 30.0, 1.0)
        return ok

    def named_section() -> int:
        """X11: the hint overlay is refused by the stack gate (b18 pins
        that refusal), so the VS-79 decision is pinned on the named path
        — same walk, same pool, same confirmation lane."""
        warm_named("n-warm")
        named_leg("N1", "click close (2007 film)", CLOSE_A,
                  lambda: nav_ok(ctx, TARGET))
        if not reopen_fixture():
            ctx.fail("b18b/leg N2: page never re-opened")
            return finish(1)
        warm_named("n-warm2")
        named_leg("N2", "click close (tv series)", CLOSE_LIST,
                  lambda: nav_ok(ctx, TARGET))
        if not have_net:
            notes.append("leg N-WIKI skipped: guest has no route to "
                         "en.wikipedia.org (curl probe above)")
            return finish(0 if not ctx.failed_steps else 1)
        ctx.fixture.firefox_page(WIKI)
        ok, _ = kit.poll(
            lambda: re.search(r"(?i)(wikipedia|wiktionary)", ff_title(ctx)),
            60.0, 2.0)
        if not ok:
            ctx.fail(f"b18b/leg N-WIKI: the real page never loaded "
                     f"(title={ff_title(ctx)!r})")
            return finish(1)
        notes.append(f"wiki page as loaded: {ff_title(ctx)!r} "
                     f"(requested {WIKI!r})")
        warm_named("n-warm3")
        base = ff_title(ctx)
        named_leg("N-WIKI", "click close (kim wilde album)",
                  "Close (Kim Wilde album)",
                  lambda: kit.poll(
                      lambda: ff_title(ctx) != base
                      and "Mozilla Firefox" in ff_title(ctx), 15.0, 1.0)[0])
        return finish(0 if not ctx.failed_steps else 1)

    # -- setup ---------------------------------------------------------------
    ctx.fixture.close_all()
    if not step("pyside6-present", "(fixture)",
                "python3-pyside6 installed in the guest (idempotent guard)",
                "see the 'guest PySide6' log line", pyside_installed(ctx)):
        return finish(1)
    set_confirm(ctx, "on", PANEL_CONFIRM_S)
    result["app_versions"] = ctx.g.sh_try(
        "rpm -q konsole firefox 2>&1").strip().replace("\n", " | ")
    have_net = guest_egress(ctx)

    # -- the fixture page (byte-faithful structure mirror) -------------------
    state["ff"] = True
    ctx.fixture.firefox_page(URL_79)
    ok, _ = kit.poll(lambda: PAGE in ff_title(ctx), 30.0, 1.0)
    if not ok:
        ctx.fail(f"b18b/fixture: firefox never showed {PAGE} "
                 f"(title={ff_title(ctx)!r})")
        return finish(1)
    if stack != "wayland":
        # X11: the stack gate refuses the hint overlay (b18 pins that
        # refusal) — the numbered chip legs are kwin_wayland-only there.
        return named_section()
    rows = census("census1")
    if rows is None:
        return finish(1)
    legs.setdefault("census1", {})["rows"] = rows
    n_close, role_close, exact_close = chip_named(rows, CLOSE_A)
    n_cancel, role_cancel, exact_cancel = chip_named(rows, CANCEL)
    n_edge, role_edge, exact_edge = chip_named(rows, CLOSE_EDGE)
    close_total = sum(1 for r in rows
                      if r.get("role") in ("link", "list item")
                      and "close" in str(r.get("name", "")).lower())
    step("fixture-close-links-tagged", "show numbers",
         f"the in-view close-named row carries a chip (chips for "
         f"'{CLOSE_A}' and '{CANCEL}'; close-named chips total {close_total})",
         f"close=({n_close},{role_close}) cancel=({n_cancel},{role_cancel}) "
         f"edge=({n_edge},{role_edge})",
         n_close is not None and n_cancel is not None)
    if ctx.failed_steps:
        return finish(1)

    # -- leg W: the owner's reproduction (in-viewport close row) ------------
    arm_yes_leg("W", n_close, exact_close, role_close,
                lambda: nav_ok(ctx, TARGET))

    # -- leg C: the same page, the working word (b18's contrast) -------------
    ctx.fixture.firefox_page(URL_79)
    ok, _ = kit.poll(lambda: PAGE in ff_title(ctx), 30.0, 1.0)
    if not ok:
        ctx.fail("b18b/leg C: page never re-opened")
        return finish(1)
    rows = census("census2")
    if rows is None:
        return finish(1)
    legs.setdefault("census2", {})["rows"] = rows
    n2, role_cancel, exact_cancel = chip_named(rows, CANCEL)
    if n2 is None:
        ctx.fail("b18b/leg C: 'Cancel account' lost its chip on re-open")
        return finish(1)
    n_cancel = n2
    arm_yes_leg("C", n_cancel, exact_cancel, role_cancel,
                lambda: nav_ok(ctx, TARGET))

    # -- leg S: a safe link navigates without any confirmation ---------------
    ctx.fixture.firefox_page(URL_79)
    ok, _ = kit.poll(lambda: PAGE in ff_title(ctx), 30.0, 1.0)
    if not ok:
        ctx.fail("b18b/leg S: page never re-opened")
        return finish(1)
    rows = census("census3")
    if rows is None:
        return finish(1)
    legs.setdefault("census3", {})["rows"] = rows
    n_safe, _role_safe, exact_safe = chip_named(rows, SAFE)
    if n_safe is None:
        step("fixture-safe-link-tagged", "show numbers",
             f"'{SAFE}' carries a chip", f"tagged={json.dumps(rows)[:200]}",
             False)
    else:
        inj, rc = inject_checked("S-leg", ["show numbers", "", say_num(n_safe)])
        if inj is not None:
            leg = legs.setdefault("S", {})
            leg["outcomes"] = outcomes(inj)
            leg["confirm_lines"] = confirm_lines(inj)
            ok_nav = nav_ok(ctx, TARGET)
            step("safe-link-navigated", say_num(n_safe),
                 "no confirm event at all and the tab navigated (the page "
                 "and the numbered click are both alive)",
                 f"outcomes={leg['outcomes']} title={ff_title(ctx)!r}",
                 leg["outcomes"] == [] and ok_nav)

    # -- leg E: the bottom-edge close link (in-view vs clipped variant) ------
    if n_edge is None:
        notes.append("leg E skipped: the bottom-edge link drew no chip "
                     "(build_tags cull is itself the measurement)")
    else:
        ctx.fixture.firefox_page(URL_79)
        ok, _ = kit.poll(lambda: PAGE in ff_title(ctx), 30.0, 1.0)
        if ok:
            rows = census("census4")
            n4, r4, e4 = chip_named(rows, CLOSE_EDGE)
            if n4 is not None:
                n_edge, role_edge, exact_edge = n4, r4, e4
                arm_yes_leg("E", n_edge, exact_edge, role_edge,
                            lambda: nav_ok(ctx, TARGET))
            else:
                notes.append("leg E skipped on re-census: the edge chip "
                             "disappeared (measurement, not a failure)")
        else:
            ctx.fail("b18b/leg E: page never re-opened")

    # -- leg L: the LIST-ROW shape (the real page's markup) ------------------
    ctx.fixture.firefox_page(URL_79)
    ok, _ = kit.poll(lambda: PAGE in ff_title(ctx), 30.0, 1.0)
    if not ok:
        ctx.fail("b18b/leg L: page never re-opened")
        return finish(1)
    rows = census("census5")
    if rows is None:
        return finish(1)
    legs.setdefault("census5", {})["rows"] = rows
    n_list, role_list, exact_list = chip_named(rows, CLOSE_LIST)
    step("fixture-list-row-tagged", "show numbers",
         f"the close-named row of the list block carries a chip "
         f"(role recorded: the owner's page numbers these rows)",
         f"chip=({n_list},{role_list},{exact_list!r})", n_list is not None)
    if n_list is not None:
        arm_yes_leg("L", n_list, exact_list, role_list,
                    lambda: nav_ok(ctx, TARGET))

    # -- leg WIKI: the real page (egress-gated, recorded either way) ---------
    if not have_net:
        notes.append("leg WIKI skipped: guest has no route to "
                     "en.wikipedia.org (curl probe above)")
        return finish(0 if not ctx.failed_steps else 1)
    ctx.fixture.firefox_page(WIKI)
    ok, _ = kit.poll(
        lambda: re.search(r"(?i)(wikipedia|wiktionary)", ff_title(ctx)),
        60.0, 2.0)
    if not ok:
        ctx.fail(f"b18b/leg WIKI: the real page never loaded "
                 f"(title={ff_title(ctx)!r})")
        return finish(1)
    # Measured: the article soft-redirects to the dictionary entry — the
    # owner typed the Wikipedia address and this is the page his chips
    # numbered, so the leg runs on whatever the address resolves to and
    # records it.
    notes.append(f"wiki page as loaded: {ff_title(ctx)!r} "
                 f"(requested {WIKI!r})")
    rows = census("census-wiki")
    if rows is None:
        return finish(1)
    legs.setdefault("census-wiki", {})["rows"] = rows
    n_wiki, role_wiki, name_wiki = close_chip(rows)
    step("wiki-close-link-tagged", "show numbers",
         "a row whose name contains 'close' carries a chip on the real "
         "article", f"num={n_wiki} role={role_wiki!r} name={name_wiki!r} "
         f"title={ff_title(ctx)!r}", n_wiki is not None)
    if n_wiki is None:
        notes.append(f"wiki tagged rows (no close chip): "
                     f"{json.dumps(rows)[:600]}")
        return finish(1)
    # Baseline BEFORE the leg: the navigation proof compares the title
    # against what the page said when the arm went up, not after.
    base = ff_title(ctx)
    inj, rc = inject_checked("wiki-leg", ["show numbers", "", say_num(n_wiki),
                                          "", "", YES])
    if inj is None:
        return finish(1)
    leg = legs.setdefault("WIKI", {})
    leg["outcomes"] = outcomes(inj)
    leg["confirm_lines"] = confirm_lines(inj)
    leg["chip"] = {"num": n_wiki, "role": role_wiki, "name": name_wiki}
    armed = report(inj, rf"ARMED '{re.escape(name_wiki)}' "
                        rf"\({re.escape(role_wiki)}\)")
    step("wiki-armed", say_num(n_wiki), "the gate armed for the close-named "
         "row", f"{armed[:1]}", bool(armed))
    step("wiki-yes-fired", YES, "the confirm events are [ARMED, FIRED]",
         f"outcomes={leg['outcomes']} lines={leg['confirm_lines'][:4]}",
         leg["outcomes"] == ["ARMED", "FIRED"])
    ok_nav, _ = kit.poll(lambda: ff_title(ctx) != base
                         and "Mozilla Firefox" in ff_title(ctx), 15.0, 1.0)
    step("wiki-navigated", YES,
         "the window title moved off its baseline to the target article "
         "(title proof)",
         f"baseline={base!r} now={ff_title(ctx)!r}", ok_nav)
    leg["title_after"] = ff_title(ctx)

    return finish(0 if not ctx.failed_steps else 1)


if __name__ == "__main__":  # never run this way against a guest
    raise SystemExit("run through tests/e2e/run_scenario.py --scenario "
                     "b18b_close_link")
