"""The AT-SPI pool's visibility rules on a long Firefox page — pytest e2e.

Six items, one behavior each: a below-the-fold link is refused and the
page does not move; one scroll cycle makes the same phrase navigate; the
pool's membership follows the viewport; a tab that is not shown adds
nothing clickable; a name carried by two same-titled windows resolves to
one candidate and fires in the focused window; and the capture's hunt row
answers for the window the walk took. Evidence is machine evidence — the
deliver row, the walk's atspi_trace verdict, the capture's pool rows for
one membership check per posture, and the KWin window list — never a
screenshot.

The desktop is session-scoped, so every item states the page posture it
measures (the browser's own chord, sent through the verified focus lane as
a hook inside its own run) instead of inheriting the previous item's
scroll position.
"""

from __future__ import annotations

import asyncio
import re

import pytest

from e2e.lib import atspi_dump
from e2e.lib import guest as guest_mod
from e2e.lib import kit
from e2e.lib.evidence import InjectEvidence
from e2e.lib.focus_ops import focus_cmd
from e2e.lib.poll import wait_for

pytestmark = pytest.mark.e2e

BETA_URL = f"file://{kit.GUEST_PAGES}/article2.html"
FF_PROFILE = "/tmp/e2e-ff"  # the profile the desktop fixture's Firefox runs on
ALPHA = kit.page_title(kit.PAGES_DIR / "long-article.html")
BETA = kit.page_title(kit.PAGES_DIR / "article2.html")
FF_TITLE = r"(?i)Mozilla Firefox"

# Names tests/e2e/pages/long-article.html and article2.html guarantee.
DEEP_LINK = "Deep Reference Lane"  # four containers deep, past the two-dozen mark
RETURN_LINK = "Return To Alpha"  # article2.html's only link
NAV_LINK = "Chapter One Origin"  # the nav row at the very top of the page
CLICK_DEEP = f"click {DEEP_LINK}"
CLICK_RETURN = f"click {RETURN_LINK}"
CLICK_NAV = f"click {NAV_LINK}"
TOP_CHORD = "ctrl+Home"
BOTTOM_CHORD = "ctrl+End"


def set_walk_posture(ctx) -> None:
    """The posture every item measures on, stated PER ITEM so no item can
    inherit another's config: the paste gate off (no item here dictates a
    word, so a gate verdict would be an unmeasured second opinion) and
    command toasts off (a toast card sits in the page's box). Both writes
    turn a surface off; the walk, the cull and the command map stay as
    synced."""
    guest_mod.set_config_keys(ctx.g, ctx.log, "exec", 'paste_gate = "off"\n', ("paste_gate",))
    guest_mod.set_config_keys(
        ctx.g, ctx.log, "overlay", "command_toasts = false\n", ("command_toasts",)
    )


def page_hooks(ctx, chord: str = "", title_rx: str = FF_TITLE) -> list[str]:
    """One run's choreography: activate the browser through the verified
    focus lane — which types the page chord only after the window manager
    and the accessibility seat both agree on the window — then block on the
    desktop agreeing the browser owns the seat. That wait is the settle
    every scroll leg awaits before the phrase is delivered. `title_rx` names
    the window once more than one Firefox window is on the desktop."""
    return [
        "after:0:run:"
        + focus_cmd(ctx, title_rx, keys=(chord,) if chord else (), app_name="firefox"),
        "after:0:wait_active:firefox",
    ]


def evidence_shot(ctx, shots, name: str) -> None:
    """One full-desktop shot for the artifact dir: evidence for the human
    read, never part of a verdict, so a failed shot is logged."""
    try:
        shots.take(name)
    except ctx.probes.ProbeError as e:
        ctx.log(f"shot {name} failed: {e}")


def click_rows(inj, phrases: list[str]) -> tuple[dict, dict]:
    """The two machine rows a spoken click leaves behind, found through the
    shared evidence model so the measured phrase is the last phrase, not a
    confirming one."""
    evidence = InjectEvidence(inj)
    tag = evidence.verdict_of(phrases)
    deliver, trace = evidence.deliver(tag), inj.atspi(tag)
    assert deliver and trace, f"{inj.tag}: no deliver/atspi_trace row for {tag} in {inj.events!r}"
    return deliver, trace


def assert_fired(inj, phrases: list[str], name: str) -> dict:
    """The click was a clean command: route=command, no executor error, and
    the walk answered FIRED. Returns the walk row for the leg that reads
    more out of it."""
    deliver, trace = click_rows(inj, phrases)
    assert deliver.get("route") == "command" and not deliver.get("error"), (
        f"{inj.tag}: {name!r} delivered as {kit.truncate(deliver)} — expected "
        "route=command with no error"
    )
    assert trace.get("verdict") == "FIRED", (
        f"{inj.tag}: {name!r} read {trace.get('verdict')!r} — expected FIRED "
        f"(detail: {kit.truncate(trace.get('detail'))})"
    )
    return trace


def assert_refused(inj, phrases: list[str], name: str) -> None:
    """A culled name stays a command and stays loud: the deliver line carries
    the executor's error and the walk answers NONE — nothing fired."""
    deliver, trace = click_rows(inj, phrases)
    assert deliver.get("route") == "command" and deliver.get("error"), (
        f"{inj.tag}: {name!r} delivered as {kit.truncate(deliver)} — expected "
        "route=command carrying an error"
    )
    assert trace.get("verdict") == "NONE", (
        f"{inj.tag}: {name!r} read {trace.get('verdict')!r} — expected NONE "
        f"(detail: {kit.truncate(trace.get('detail'))})"
    )


async def settle_pool(ctx, chord: str, want: bool, what: str) -> None:
    """Poll production censuses until the pool reflects the posture the
    chord encodes. Each poll re-sends the chord, so the census loop IS the
    settle wait: Gecko flips a scrolled node's `showing` ~2 s after the
    scroll , and a phrase delivered ~0.5 s behind the

    chord walks the stale tree — that race is why every measured leg must
    sit on a posture this helper has already seen."""
    deep = kit.norm(DEEP_LINK)
    # wait_for's predicate is sync by contract; the censuses await, so
    # this leg polls with its own loop.
    loop = asyncio.get_running_loop()
    deadline = loop.time() + 60.0
    while True:
        if await _pool_has(ctx, chord, deep, want):
            return
        if loop.time() >= deadline:
            raise kit.KitError(f"settle_page: {what} not reached within 60 s")
        await asyncio.sleep(3.0)


def require_chip_lane(ctx) -> None:
    """These items measure the viewport-tracked pool through the production
    numbered-chip listing (`show numbers`), and the product ships the hint
    overlay behind its stack gate — layer-shell surface, kwin_wayland only.
    On X11 the lane answers with its loud refusal (covered as the expectation
    by test_confirm_lane), so the census has nothing to read here."""
    if getattr(ctx, "stack", "wayland") != "wayland":
        pytest.skip("the numbered chip lane exists on kwin_wayland only")


async def settle_page(ctx, end_at: str = "top") -> None:
    """Once per item: prove the PRODUCTION walk tracks the viewport before
    measuring on it. For seconds after a fresh load Gecko marks every node
    showing (a top-of-page walk FIRED the

    below-the-fold link that the identical census culled correctly minutes
    later). Two production censuses — scrolled down, the deep link must be
    IN the pool; scrolled up, it must be OUT — force the bookkeeping on.
    Raw AT-SPI states cannot stand in: they never cull (the walk decides
    by capture geometry). A timeout here is a setup fault, loudly.
    `end_at` orders the legs so the LAST census leaves the page in the
    posture the item's measured leg then re-states with its chord — a
    no-op there, never a scroll whose `showing` flip the measured phrase
    would race."""
    down = ("the production pool to contain the deep link once scrolled down", BOTTOM_CHORD, True)
    scroll_up = ("the production pool to cull the deep link once scrolled back up", TOP_CHORD, False)
    for what, chord, want in (
        (scroll_up, down) if end_at == "bottom" else (down, scroll_up)
    ):
        await settle_pool(ctx, chord, want, what)


async def _pool_has(ctx, chord: str, deep: str, want: bool) -> bool:
    names = await walked_pool(ctx, chord)
    return (deep in names) is want


async def walked_pool(ctx, chord: str) -> set[str]:
    """One production walk, read once: the names its own capture put in the
    pool. Membership only — the caller asserts presence or absence, never a
    count."""
    phrases = ["show numbers"]
    inj = await kit.inject(ctx, phrases, hooks=page_hooks(ctx, chord))
    tag = InjectEvidence(inj).verdict_of(phrases)
    trace = inj.atspi(tag)
    assert trace and trace.get("verdict") == "ONE", f"{inj.tag}: the listing answered {trace!r}"
    header, rows, _path = kit.sidecar(ctx.art, inj.tag, trace)
    assert header and rows is not None, (
        f"{inj.tag}: no pool rows behind the capture {trace.get('file')!r}"
    )
    return {kit.norm(str(row.get("name", ""))) for row in rows}


def page_tab_count(ctx, page_title: str) -> int:
    """`page tab` rows carrying this page title, counted from a fresh
    AT-SPI dump: the tab structure the KWin caption cannot show, because
    one caption names the shown tab only."""
    try:
        text = ctx.probes.atspi_dump(
            ctx.g, "/home/tester/e2e-atspi-pool-tabs.jsonl", None, app_re="firefox"
        )
    except ctx.probes.ProbeError as e:
        raise kit.KitError(f"the tab census never answered: {e}") from e
    return kit.count_page_tabs(atspi_dump.parse_dump(text), page_title)


def windows_showing(ctx, page_title: str) -> list[str]:
    """Window ids whose KWin caption names this page, sorted so the same
    desktop always yields the same pick."""
    return sorted(wid for wid, row in kit.window_ids(ctx.g).items() if page_title in row["title"])


def window_title(ctx, wid: str) -> str:
    """One window's caption, or "" when it is gone."""
    return (kit.window_ids(ctx.g).get(wid) or {}).get("title", "")


# --------------------------------------------------------------------------
# THE CULL FIRST (a refusal must change nothing for the legs that follow)
# --------------------------------------------------------------------------


async def test_a_link_below_the_fold_is_refused_and_the_page_does_not_move(ctx, desktop, shots):
    """The fixture page's deepest link is refused while it sits below the
    walked window's box, and the window still shows the article: a refusal,
    not a miss, and no navigation."""
    require_chip_lane(ctx)
    set_walk_posture(ctx)
    await settle_page(ctx)
    inj = await kit.inject(ctx, [CLICK_DEEP], hooks=page_hooks(ctx, TOP_CHORD))
    assert_refused(inj, [CLICK_DEEP], DEEP_LINK)
    caption = kit.ff_title(ctx)
    assert ALPHA in caption, (
        f"{inj.tag}: the refused click moved the page — the window reads {caption!r}, "
        f"expected it to still show {ALPHA!r}"
    )
    evidence_shot(ctx, shots, "deep-link-refused-below-fold")


async def test_scrolling_makes_the_same_link_clickable_and_clicking_it_navigates(
    ctx, desktop, shots
):
    """One scroll cycle, the same phrase, the same window: the page chord
    brings the link into the viewport, the walk fires it, and the window's
    own caption arrives at the target page."""
    require_chip_lane(ctx)
    set_walk_posture(ctx)
    # End at the bottom: the click below re-states ctrl+End, which must be
    # a no-op — a phrase ~0.5 s behind a real scroll races the showing flip
    # and the walk honestly answers "nothing clickable".
    await settle_page(ctx, end_at="bottom")
    inj = await kit.inject(ctx, [CLICK_DEEP], hooks=page_hooks(ctx, BOTTOM_CHORD))
    assert_fired(inj, [CLICK_DEEP], DEEP_LINK)
    await wait_for(
        f"the Firefox window to show {BETA!r}",
        lambda: BETA if BETA in kit.ff_title(ctx) else None,
        timeout=25.0,
        interval=1.0,
    )
    evidence_shot(ctx, shots, "deep-link-fired-after-scroll")


async def test_the_walk_culls_off_view_nodes_and_readmits_them_scrolled(ctx, desktop, shots):
    """The pool read once per posture — the membership fact and nothing
    else: the deep link is out of the pool at the top of the page and in it
    once the page is scrolled down to it."""
    require_chip_lane(ctx)
    set_walk_posture(ctx)
    back = await kit.inject(ctx, [CLICK_RETURN], hooks=page_hooks(ctx, TOP_CHORD))
    assert_fired(back, [CLICK_RETURN], RETURN_LINK)
    await wait_for(
        f"the browser to show {ALPHA!r} again",
        lambda: ALPHA if ALPHA in kit.ff_title(ctx) else None,
        timeout=25.0,
        interval=1.0,
    )
    await settle_page(ctx)
    at_top = await walked_pool(ctx, TOP_CHORD)
    assert kit.norm(DEEP_LINK) not in at_top, (
        f"{back.tag}: {DEEP_LINK!r} was in the pool at the top of the page — a below-the-fold "
        f"row must stay out until it is scrolled in ({sorted(at_top)[:6]})"
    )
    evidence_shot(ctx, shots, "pool-at-top")
    # Settle the bottom posture with census polls first, so the measured
    # walk below lands on an already-flipped tree (settle_pool docstring).
    await settle_pool(ctx, BOTTOM_CHORD, True, "the production pool to contain the deep link once scrolled down")
    at_bottom = await walked_pool(ctx, BOTTOM_CHORD)
    assert kit.norm(DEEP_LINK) in at_bottom, (
        f"{back.tag}: {DEEP_LINK!r} was still out of the pool after the page was scrolled to it "
        f"— a wrong container extent must not black out the article ({sorted(at_bottom)[:6]})"
    )
    evidence_shot(ctx, shots, "pool-scrolled-to-bottom")


async def test_a_hidden_tab_adds_nothing_clickable(ctx, desktop, shots):
    """A second tab leaves the first one's document unshown while it still
    holds that link on its own screen: the name stays refused, and the
    window does not move."""
    set_walk_posture(ctx)
    shown = await kit.open_firefox_tabs(ctx, BETA_URL, FF_PROFILE, BETA, want=1)
    assert shown >= 1, f"the {BETA!r} tab never joined the tab strip ({shown} page-tab row(s))"
    hidden = page_tab_count(ctx, ALPHA)
    caption = kit.ff_title(ctx)
    assert hidden >= 1 and BETA in caption, (
        f"expected an unshown {ALPHA!r} tab behind the shown {BETA!r} one, "
        f"saw {hidden} {ALPHA!r} page-tab row(s) and the caption {caption!r}"
    )
    inj = await kit.inject(ctx, [CLICK_DEEP], hooks=page_hooks(ctx))
    assert_refused(inj, [CLICK_DEEP], DEEP_LINK)
    after = kit.ff_title(ctx)
    assert BETA in after, (
        f"{inj.tag}: the refused click navigated — the window reads {after!r}, "
        f"expected the shown tab's own page {BETA!r}"
    )
    evidence_shot(ctx, shots, "hidden-tab-refused")


# --------------------------------------------------------------------------
# TWO WINDOWS (the frame rule and the de-duplication, from the same capture)
# --------------------------------------------------------------------------


async def test_a_name_repeated_across_windows_resolves_only_in_the_focused_window(
    ctx, desktop, shots
):
    """Two windows carrying the same caption and the same link name: the
    repeated name is one candidate, it fires once, and the window the
    desktop calls active is the one that moves — the other keeps its page.
    Activation is by id, because a title regex cannot separate them."""

    def two_windows() -> list[str] | None:
        pair = windows_showing(ctx, BETA)
        return pair if len(pair) >= 2 else None

    set_walk_posture(ctx)
    ctx.fixture.launch("firefox", "--profile", FF_PROFILE, "--new-window", BETA_URL)
    pair = await wait_for(f"two windows showing {BETA!r}", two_windows, timeout=40.0, interval=1.0)
    target, other = pair[0], pair[-1]
    assert await kit.activate_wid(ctx.g, target), (
        f"{target}: never became the active window (ids {pair} carry {BETA!r})"
    )
    # Streamed with @retry, not a batch inject: a freshly opened Gecko
    # tree can still be settling when the walk starts, and the product
    # answers that with its capture-pending refusal ("the screen is
    # still changing — say it again"). That refusal is correct behavior
    # and it asks the speaker to repeat; @retry repeats the instant the
    # walk lands and keeps the phrase's group, so every index-based
    # oracle below reads exactly one delivery.
    stream = await kit.stream_start(ctx)
    await stream.send_until_capture_valid(CLICK_RETURN, r"command 'click' -> atspi", timeout=45.0)
    inj = await stream.finish()
    assert_fired(inj, [CLICK_RETURN], RETURN_LINK)
    fired = [
        event
        for event in inj.events
        if event.get("ev") == "atspi_trace" and event.get("verdict") == "FIRED"
    ]
    assert len(fired) == 1, (
        f"{inj.tag}: {RETURN_LINK!r} fired {len(fired)} times in one walk — "
        "a name repeated across windows must resolve to one candidate"
    )
    await wait_for(
        f"window {target} to show {ALPHA!r}",
        lambda: ALPHA if ALPHA in window_title(ctx, target) else None,
        timeout=25.0,
        interval=1.0,
    )
    stayed = window_title(ctx, other)
    assert BETA in stayed, (
        f"the unfocused window moved: {other} reads {stayed!r} — the rule follows "
        f"the focus, and only {target} was active"
    )
    evidence_shot(ctx, shots, "same-name-two-windows")


async def test_the_document_hunt_answers_for_every_walked_window(ctx, desktop, shots):
    """The hunt behind a fired click, read from its own capture: exactly one
    window was walked, that window's hunt row says it reached the document,
    and the name it resolved came back as a single candidate."""
    set_walk_posture(ctx)
    # Only one window carries the Alpha caption now, so the page title is the
    # only handle that separates it from the second Beta window.
    inj = await kit.inject(
        ctx, [CLICK_NAV], hooks=page_hooks(ctx, TOP_CHORD, rf"(?i){re.escape(ALPHA)}")
    )
    trace = assert_fired(inj, [CLICK_NAV], NAV_LINK)
    header, _rows, path = kit.sidecar(ctx.art, inj.tag, trace)
    assert header, f"{inj.tag}: no capture behind the fired click ({trace.get('file')!r})"
    walked = [row for row in kit.frame_rows(header) if row.get("walked")]
    candidates = (header.get("resolution") or {}).get("matches") or []
    assert len(walked) == 1 and walked[0].get("document") is True and len(candidates) == 1, (
        f"{inj.tag}: hunt rows {kit.truncate(walked, 200)} with {len(candidates)} "
        f"candidate(s) for {NAV_LINK!r} — the walk takes one window, its hunt row "
        f"answers document=True there, and a unique name resolves once ({path})"
    )
    evidence_shot(ctx, shots, "hunt-answered")
