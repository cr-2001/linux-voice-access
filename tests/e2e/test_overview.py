"""Dictation typed into the KWin overview on a real desktop — pytest e2e.

The overview opens on its spoken command with the fixture konsole
active, so an unfocused Enter would re-activate konsole. Dictating
another window's name must take the TYPE route — the overlay's search
field lives in the compositor's own layer, where the paste chord never
lands, so dictation reaches it as keystrokes — and the desktop holds
exactly one window whose title carries that name. "enter" then makes
THAT window active: the functional proof that the typed string
filtered the grid and drove the selection. Evidence is the deliver row
of each phrase, KWin's activeEffects read, the window list, and the
awaited active-window read after the Enter — no pixels, no stderr
wording.
"""

from __future__ import annotations

import re

import pytest

from e2e.lib import guest as guest_mod
from e2e.lib import kit
from e2e.lib.focus_ops import focus_cmd, send_chord
from e2e.lib.poll import wait_for

pytestmark = pytest.mark.e2e

SHOW_OVERVIEW = "show overview"
ENTER = "enter"
KONSOLE_RE = r"(?i)konsole"


def typed_fire(ctx) -> None:
    """The posture this item measures, stated PER ITEM so no item can
    inherit another's config: both rows fire on first contact (confirm
    off) and the paste gate is off — the overview lane TYPES, so a gate
    verdict would be an unmeasured second opinion on a paste that
    never happens."""
    kit.set_confirm(ctx, "off", 8)
    guest_mod.set_config_keys(ctx.g, ctx.log, "exec", 'paste_gate = "off"\n', ("paste_gate",))


def overview_open(ctx) -> bool:
    """KWin's activeEffects tracks RUNNING effect instances: it names
    the overview exactly while the effect is up."""
    return re.search(r"\boverview\b", ctx.probes.effects(ctx.g), re.I) is not None


async def await_overview(ctx, want: bool, timeout: float = 15.0) -> None:
    label = "open" if want else "closed"
    await wait_for(
        f"the overview to read {label}",
        lambda: (overview_open(ctx) == want) or None,
        timeout=timeout,
        interval=0.5,
    )


def deliver_row(inj) -> dict:
    """The single deliver row of this run's one phrase."""
    return inj.deliver(inj.g_of(1)) or {}


def close_overview(ctx) -> None:
    """Best-effort reset: an effect left running would be inherited by
    the next item, so Escape (the compositor's own way out of an
    effect, the desktop fixture's reset move) closes it if it is up.
    An unreadable effect list is logged, never raised over the test."""
    try:
        still_open = overview_open(ctx)
    except ctx.probes.ProbeError as e:
        ctx.log(f"overview read failed during teardown: {e}")
        return
    if still_open:
        send_chord(ctx, "Escape")


async def test_dictating_a_window_name_into_the_open_overview_filters_to_it_and_enter_activates_the_match(
    ctx, desktop, shots
):
    """One flow, three phrases: "show overview" with konsole active,
    then the fixture page's title dictated into the open overview —
    the grid's premise is that exactly one window list row carries
    that name — then "enter", which must activate THAT window, not the
    pre-selected konsole. Every transition is awaited: activeEffects
    for the open, the route=type row for the dictation, active_wait
    for the activation."""
    typed_fire(ctx)
    name = kit.page_title(kit.PAGES_DIR / "long-article.html")  # the page <title> doubles as the window name
    await wait_for(
        "exactly one desktop window carrying the fixture page title",
        lambda: (kit.window_count_matching(ctx, re.escape(name))[0] == 1) or None,
        timeout=15.0,
        interval=1.0,
    )
    opened = await kit.inject(
        ctx,
        [SHOW_OVERVIEW],
        hooks=[
            "after:0:run:" + focus_cmd(ctx, KONSOLE_RE, app_name="konsole"),
            "after:0:wait_active:konsole",
        ],
    )
    row = deliver_row(opened)
    assert (row.get("route"), row.get("action"), row.get("target")) == (
        "command",
        "kde",
        "kwin/Overview",
    ) and not row.get("error"), (
        f"{opened.tag}: {SHOW_OVERVIEW!r} delivered as {kit.truncate(row)} — expected "
        "route=command action=kde target='kwin/Overview' without an error"
    )
    await await_overview(ctx, True)
    try:
        typed = await kit.inject(ctx, [name])
        routes = [str(r.get("route")) for r in typed.delivers(typed.g_of(1))]
        assert routes == ["type"], (
            f"{typed.tag}: the dictated name routed as {routes} — expected exactly "
            "route=type (keystrokes into the overlay search field, never a paste "
            f"chord): {[kit.truncate(r) for r in typed.delivers(typed.g_of(1))]!r}"
        )
        entered = await kit.inject(ctx, [ENTER])
        row = deliver_row(entered)
        assert (row.get("route"), row.get("action"), row.get("target")) == (
            "command",
            "keys",
            "Return",
        ) and not row.get("error"), (
            f"{entered.tag}: {ENTER!r} delivered as {kit.truncate(row)} — expected "
            "route=command action=keys target='Return' without an error"
        )
        landed, active = await kit.active_wait(ctx, re.escape(name), timeout=12.0)
        assert landed, (
            f"{entered.tag}: Enter activated {active!r}, not the one window titled "
            f"{name!r} — the typed name never filtered the grid to its match"
        )
        try:
            shots.take("overview-entered-match")
        except ctx.probes.ProbeError as e:
            ctx.log(f"shot overview-entered-match failed: {e}")
    finally:
        close_overview(ctx)
