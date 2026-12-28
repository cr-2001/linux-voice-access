"""Spoken mouse buttons on a real desktop — pytest e2e.

`right click <name>` and `middle click <name>` deliver a real mouse
button at the named element's center — never the element's own action,
never a left-click fallback. The evidence is the deliver row, the walk's
FIRED verdict, and the application's own reaction read back through the
accessibility tree: a context menu opens under the right button, a tab
closes under the middle one, nothing else moves.
"""

from __future__ import annotations

import re

import pytest

from e2e.lib import guest as guest_mod, kit
from e2e.lib.evidence import InjectEvidence
from e2e.lib.focus_ops import focus_cmd, send_chord
from e2e.lib.poll import wait_for

pytestmark = pytest.mark.e2e

VS127 = f"file://{kit.GUEST_PAGES}/vs127.html"
VS127_TITLE = "VS127 PILOT"
PLUMMET = "plummetlink"  # the page's named right-click target
PROFILE = "/tmp/e2e-ff"  # the session desktop's own Firefox profile
ARTICLE2 = f"file://{kit.GUEST_PAGES}/article2.html"
ARTICLE2_TITLE = kit.page_title(kit.PAGES_DIR / "article2.html")
DUMP = "/tmp/e2e-pointer-dump.jsonl"


def set_posture(ctx) -> None:
    """The posture every item measures on, stated PER ITEM: the paste gate
    off — no item here dictates a word, so the gate is not the subject."""
    guest_mod.set_config_keys(ctx.g, ctx.log, "exec", 'paste_gate = "off"\n', ("paste_gate",))


def assert_button_fired(inj, run: list[str], button: str) -> None:
    """A clean command of the named button, fired at the resolved element."""
    evidence = InjectEvidence(inj)
    tag = evidence.verdict_of(run)
    deliver = evidence.deliver(tag)
    assert (
        deliver
        and deliver.get("route") == "command"
        and deliver.get("target") == button
        and not deliver.get("error")
    ), f"{inj.tag}: {button} delivered as {kit.truncate(deliver)} — expected a clean command"
    trace = inj.atspi(tag) or {}
    assert trace.get("verdict") == "FIRED", (
        f"{inj.tag}: {button} read {trace.get('verdict')!r} — expected FIRED "
        f"(detail: {kit.truncate(trace.get('detail'))})"
    )


def read_pointer(ctx) -> tuple[int, int]:
    """(x, y) of the pointer in scene coordinates: kdotool, or xdotool on X11."""
    if ctx.stack == "x11":
        out = ctx.g.sh(f"{ctx.g.env_pre} xdotool getmouselocation --shell")
        x_rule, y_rule = r"X=(\d+)", r"Y=(\d+)"
    else:
        out = ctx.g.sh(f"{ctx.g.env_pre} kdotool getmouselocation")
        x_rule, y_rule = r"x:(\d+)", r"y:(\d+)"
    return (int(re.search(x_rule, out).group(1)), int(re.search(y_rule, out).group(1)))


async def test_a_spoken_right_click_opens_the_context_menu_on_the_named_target(ctx, desktop):
    """A right click at the named link fires the real button: the walk
    answers FIRED, Firefox's context menu answers as a popup-menu node in
    the same tree, and nothing else moved — the title stands and the
    pointer is back where it started."""
    set_posture(ctx)
    ctx.fixture.firefox_page(VS127)
    ctx.g.sh(focus_cmd(ctx, rf"(?i){re.escape(VS127_TITLE)}", app_name="firefox"))
    started = read_pointer(ctx)
    title = kit.ff_title(ctx)
    run = ["show numbers", "hide numbers", f"right click {PLUMMET}"]
    inj = await kit.inject(ctx, run)  # the show warms Gecko's lazy tree first
    assert_button_fired(inj, run, "right_click")
    dump_path = ctx.art / "menu-dump.jsonl"

    def popup_nodes() -> list[dict] | None:
        # This Firefox publishes the context menu root as role 'menu'
        # (not 'popup menu'), so the menu-open evidence is its items:
        # menu-item rows with real rects and showing+visible states.
        # A closed menu exposes no visible item anywhere in the tree.
        try:
            rows = kit.firefox_dump(ctx.g, DUMP, dump_path)
        except RuntimeError as e:  # a cold tree can answer short — the poll retries
            ctx.log(f"menu dump: {e}")
            return None
        items = [
            row
            for row in rows
            if row.get("role") == "menu item"
            and {"showing", "visible"} <= set(row.get("states") or [])
        ]
        return items or None

    await wait_for("the context menu items", popup_nodes, timeout=30.0, interval=2.0)
    assert kit.ff_title(ctx) == title, (
        f"the right click navigated: title {kit.ff_title(ctx)!r} was {title!r}"
    )
    ended = read_pointer(ctx)
    assert max(abs(ended[0] - started[0]), abs(ended[1] - started[1])) <= 6, (
        f"the buttoned click did not restore the pointer: {started} -> {ended}"
    )
    send_chord(ctx, "Escape")  # drop the menu so the next item reaches the page


async def test_a_spoken_middle_click_closes_the_named_tab(ctx, desktop):
    """`middle click <tab name>` closes exactly that tab: the AT-SPI
    page-tab census for its name drops to zero and the Firefox window
    itself survives the closed tab."""
    set_posture(ctx)
    ctx.fixture.launch("firefox", "--profile", PROFILE, "--new-tab", ARTICLE2)
    dump_path = ctx.art / "tabs-dump.jsonl"
    window, _ = kit.window_count_matching(ctx, r"(?i)Mozilla Firefox")

    def named_tabs() -> int | None:
        try:
            rows = kit.firefox_dump(ctx.g, DUMP, dump_path)
        except RuntimeError as e:  # a tree mid-repaint answers short — poll again
            ctx.log(f"tab dump: {e}")
            return None
        return kit.count_page_tabs(rows, ARTICLE2_TITLE)

    await wait_for("a second named tab", lambda: named_tabs() or None, timeout=60.0, interval=2.0)
    ctx.g.sh(focus_cmd(ctx, r"(?i)Mozilla Firefox", app_name="firefox"))
    run = [f"middle click {ARTICLE2_TITLE}"]
    inj = await kit.inject(ctx, run)
    assert_button_fired(inj, run, "middle_click")
    await wait_for(
        "the named tab closed", lambda: named_tabs() == 0 or None, timeout=30.0, interval=2.0
    )
    kept, hits = kit.window_count_matching(ctx, r"(?i)Mozilla Firefox")
    assert kept == window, (
        f"closing the named tab took the window with it: {hits} (was {window} window(s))"
    )
