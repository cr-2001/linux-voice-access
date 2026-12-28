"""The spoken confirmation lane on a real desktop — pytest e2e (both stacks).

What the file measures: a destructive action never runs on the first
utterance. The shipped `close window` map row arms instead — the panel names
the action and the countdown, and only `yes` or the phrase the panel shows
fires the stored window-close, exactly once. Any other utterance ends the arm
with nothing executed and still takes its ordinary dictation route. With
`[exec] confirm = "off"` there is no arm and the first contact fires.
Numbered chips follow the same rule: a safe name selects, a dangerous-NAMED
link arms and navigates only on the answer, a never-permit name stays refused
numbered or not, and an ambiguous name numbers its candidates and asks
instead of guessing.

The oracles, in the contract's order: the lane's events.jsonl rows
(`ev:"confirm"`, outcome/kind/label), the deliver and atspi_trace rows, the
app-side window list plus process table (a close is proved gone both ways),
the Firefox window title for a navigation, and one pixel assert naming the
panel band and its geometry. The daemon's ARMED verb is only the cue that
takes the mid-arm desktop grab; it is never the assertion.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from e2e.lib import kit
from e2e.lib.evidence import CONFIRM_YES, InjectEvidence
from e2e.lib.focus_ops import focus_cmd
from e2e.lib.poll import wait_for
from linux_voice_access import hints

pytestmark = pytest.mark.e2e

# The shipped map's first confirm = true row: it arms the lane, and KWin's
# own Window Close action runs only on the answer.
CLOSE_WINDOW = "close window"
ARM_KIND = "command"  # the map row's arm kind in the confirm events
CONFIRM_PHRASE = f"confirm {CLOSE_WINDOW}"  # the words the panel shows
UNRELATED = "hello there"  # any other utterance: the arm dies, the words route
# The dedicated fixture window's own title (konsole --nofork = one process
# per window), so the KWin list match can only be this run's window.
WINDOW_TITLE = "E2ECONFIRMLANE"
PANEL_CONFIRM_S = 30  # the arm must outlive the mid-arm desktop grab
SHORT_CONFIRM_S = 8  # legs with no grab need no arm held open
ARMED_LINE = r"linux_voice_access\.confirm: ARMED"  # grab cue, not an assert
OFF_POSTURE_LINE = r"confirm: OFF"  # the named startup posture line
DICTATION_ROUTES = ("paste", "type", "type_trimmed", "dictation")
# The overlay's own chip census: the first show warms Gecko's lazy a11y tree
# (a cold first walk answers short), the second settled show is the census.
CHIP = "show numbers"  # the phrase that puts the numbered chips on screen
HIDE = "hide numbers"  # and the phrase that takes them (a dialogue) down
WARM = [CHIP, HIDE]  # one throwaway show/hide warms Gecko's lazy a11y tree
WARM_CENSUS = [*WARM, *WARM]  # the settled second show is the census
PAGE_A = "VS78PAGE A"  # vs78a.html: the tab a numbered chip selects
PAGE_B = "VS78PAGE B"  # vs78b.html: the tab shown before that select
CATALOG_LINK = "Format drive"  # a never-permit catalog name
CLOSE_LINK = "Close (2007 film)"  # vs79.html: an armable name that navigates
ARRIVED = "VS79TARGET ARRIVED"  # the link's own target page title
PICK = "VS58 Open report"  # vs58a.html: ONE name, a link AND a check box
PICK_PAGE = "VS58PAGE PICK"  # the fixture's own title (it appends its file)
TARGET_PAGE = "VS58TARGET ARRIVED"  # only the marker link leads there
DECOY = "VS58 Decoy page"  # same shape, never a candidate
CLICK_PICK = f"click {PICK.lower()}"  # the phrase that opens the dialogue
# Warm the tree, then speak the name two candidates share: the dialogue.
DIALOGUE_OPEN = [*WARM, CLICK_PICK]
PROMPT_PHRASE = len(DIALOGUE_OPEN)  # the ambiguous name of that set
ANSWER_PHRASE = PROMPT_PHRASE + 1  # the phrase that follows: a number or not
# The daemon prints the prompt line only after the chips drew, so it is the
# cue that the dialogue is answerable.
DIALOGUE_LINE = r"\d+ of \d+ elements in \S+ match that name — say a number"
DIALOGUE_WAIT_S = 25.0


def confirm_outcomes(inj) -> list[str]:
    """The lane's transitions for one finished run, in event order. The
    ARMED row carries the arming phrase's tag and the answer another, so
    the filter is the event, never one phrase."""
    return [str(row.get("outcome")) for row in inj.events if row.get("ev") == "confirm"]


def fired_captures(inj) -> list[dict]:
    """The atspi captures that fired an element — the walk's own decision,
    independent of the confirm lane."""
    return [
        row
        for row in inj.events
        if row.get("ev") == "atspi_trace" and row.get("verdict") == "FIRED"
    ]


def lane_evidence(inj) -> str:
    """The lane's own rows for one finished run, compact enough to quote in
    a failure line: the confirm transitions and every walk decision."""
    rows = [row for row in inj.events if row.get("ev") in ("confirm", "atspi_trace")]
    return f"outcomes={confirm_outcomes(inj)} rows={rows}"


def atspi_row(inj, phrase_index: int) -> dict:
    """The walk's own decision row for one spoken phrase (1-based) of the
    run — verdict plus the detail naming what it resolved."""
    return inj.atspi(inj.g_of(phrase_index)) or {}


def dialogue_up(inj) -> dict:
    """The capture of the phrase that owes a number dialogue: verdict AMBIG
    naming an up session — a name that resolved or refused is not the
    dialogue this lane answers."""
    opened = atspi_row(inj, PROMPT_PHRASE)
    assert opened.get("verdict") == "AMBIG", f"the shared name resolved itself: {opened}"
    assert "session up" in str(opened.get("detail")), f"no dialogue opened: {opened}"
    return opened


def dialogue_candidates(inj) -> list[dict]:
    """The number dialogue's OWN chip rows, per candidate (num/role/name):
    the machine-readable half of "the chips went on the candidates only",
    read from the capture that carried the prompt."""
    return [row for row in (kit.tagged_rows(inj) or []) if row.get("name") == PICK]


def tagged_names(inj) -> list[str]:
    """Every element name the run's dialogue tagged — a candidate set the
    fixture does not name is a wrong set."""
    return [str(row.get("name")) for row in (kit.tagged_rows(inj) or [])]


def chip_said(number: int) -> str:
    """The numbered click for one overlay chip, in spoken words."""
    return f"click {hints.number_to_words(number)}"


def presence(ctx, pid: str) -> str:
    """The dedicated window as the two independent oracles see it, for a
    failure line: the KWin window list and the process table."""
    listed = [win["title"] for win in kit.titled_windows(ctx, WINDOW_TITLE)]
    alive = str(pid) in kit.proc_pids(ctx, "konsole")
    return f"kwin-list={listed} pid={pid} process={'alive' if alive else 'gone'}"


async def window_closed_awaited(ctx, pid: str) -> None:
    """The fixture window is gone from the KWin list AND its process is
    dead — awaited once, both oracles in one predicate."""

    def both_oracles_gone():
        listed = kit.titled_windows(ctx, WINDOW_TITLE)
        alive = str(pid) in kit.proc_pids(ctx, "konsole")
        return (not listed and not alive) or None

    await wait_for(
        f"the {WINDOW_TITLE} window gone from the KWin list and pid {pid} dead",
        both_oracles_gone,
        timeout=15.0,
        interval=1.0,
    )


def ff_hooks(ctx, page_title: str) -> list[str]:
    """Focus choreography for every leg that walks the fixture page: the
    verified focus lane takes the seat for the Firefox window whose caption
    names this page, and the desktop agrees before the first phrase lands.
    A census without hooks walks whatever owns the seat — the confirm-arm
    legs leave a Konsole on top, and its toolbar then wears the chips
    (chip_of(role="link") answered None against the

    New Tab/Copy/Paste/Find rows of that Konsole)."""
    return [
        "after:0:run:" + focus_cmd(ctx, re.escape(page_title), app_name="firefox"),
        "after:0:wait_active:firefox",
    ]


async def page_opened(ctx, page: str, marker: str) -> None:
    """A repo fixture page in its own Firefox tab, awaited through the
    window title: these pages title themselves from their own location, so
    the KWin title is the page-side oracle for what is shown."""
    ctx.fixture.firefox_page(f"file://{kit.GUEST_PAGES}/{page}")
    await wait_for(
        f"firefox shows {marker!r}",
        lambda: marker in kit.ff_title(ctx) or None,
        timeout=30.0,
        interval=1.0,
    )


# --------------------------------------------------------------------------
# THE ARM: answer it and the stored close fires once
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "answer", [CONFIRM_YES, CONFIRM_PHRASE], ids=["spoken-yes", "shown-phrase"]
)
async def test_answering_an_armed_window_close_with_yes_or_the_shown_phrase_fires_it_once(
    ctx, desktop, shots, answer
):
    """`close window` arms and shows its gestures; the panel must be on
    screen while the arm is live, and the answer — the short `yes` or the
    phrase the panel itself shows — fires the stored KWin close once.
    Gone means the KWin list lost the window AND its process is dead."""
    kit.pyside_ready(ctx)  # an arm whose surface cannot come up fails closed
    kit.set_confirm(ctx, "on", PANEL_CONFIRM_S)
    _wid, pid = await kit.spawn_titled_window(ctx, WINDOW_TITLE)
    stack = getattr(ctx, "stack", "wayland")
    baseline = shots.take(f"{stack}-close-baseline")
    inj, error, armed_shot = await kit.inject_and_grab(
        ctx,
        [CLOSE_WINDOW, answer],
        shots,
        f"{stack}-close-armed",
        ARMED_LINE,
        baseline=baseline,
    )
    assert error is None, f"the armed run failed: {error} (shot={armed_shot})"
    assert inj is not None and armed_shot is not None, "no run and no mid-arm grab"
    evidence = InjectEvidence(inj)
    outcomes = confirm_outcomes(inj)
    shape, painted = kit.changed_band(Path(baseline), Path(armed_shot), *kit.PANEL_BAND)
    assert painted, f"the confirmation panel never painted — {shape}"
    assert outcomes == ["ARMED", "FIRED"], (
        f"{answer!r} must arm once and fire once — outcomes={outcomes} "
        f"presence={presence(ctx, pid)}"
    )
    armed = evidence.armed(ARM_KIND, inj.g_of(1))
    assert len(armed) == 1, f"expected one command arm on the arming phrase: {outcomes}"
    assert armed[0].get("label") == CLOSE_WINDOW, f"the arm names no window close: {armed[0]}"
    assert len(evidence.fired(ARM_KIND)) == 1, f"the stored close fired {outcomes}"
    await window_closed_awaited(ctx, pid)


async def test_an_unrelated_word_cancels_the_arm_and_is_then_routed_normally(ctx, desktop):
    """An armed close answered by neither gesture dies: the arm ends without
    firing, the window survives, and the utterance itself is still the
    router's — it takes its ordinary dictation route afterwards."""
    kit.pyside_ready(ctx)
    kit.set_confirm(ctx, "on", PANEL_CONFIRM_S)
    _wid, pid = await kit.spawn_titled_window(ctx, WINDOW_TITLE)
    inj = await kit.inject(ctx, [CLOSE_WINDOW, UNRELATED])
    evidence = InjectEvidence(inj)
    outcomes = confirm_outcomes(inj)
    assert outcomes[:1] == ["ARMED"], f"nothing armed: {outcomes}"
    assert outcomes[1:] in (["CANCELLED"], ["CLEARED"]), (
        f"the arm must die on the answer, not fire: {outcomes}"
    )
    assert evidence.fired(ARM_KIND) == [], f"an unrelated word fired the arm: {outcomes}"
    assert kit.titled_windows(ctx, WINDOW_TITLE), (
        f"the window closed on a cancelled arm — {presence(ctx, pid)}"
    )
    assert str(pid) in kit.proc_pids(ctx, "konsole"), presence(ctx, pid)
    route = evidence.route(inj.g_of(2))
    assert route in DICTATION_ROUTES, (
        f"{UNRELATED!r} lost its ordinary route after the cancel: route={route!r}"
    )


async def test_with_confirmation_off_the_first_contact_fires_without_an_arm(ctx, desktop):
    """`[exec] confirm = "off"` removes the lane: the same shipped close row
    delivers as a command on the FIRST utterance, no ARMED row is written
    anywhere in the run, and the injector's startup posture names the off
    mode once."""
    kit.set_confirm(ctx, "off", SHORT_CONFIRM_S)
    _wid, pid = await kit.spawn_titled_window(ctx, WINDOW_TITLE)
    inj = await kit.inject(ctx, [CLOSE_WINDOW])
    evidence = InjectEvidence(inj)
    assert confirm_outcomes(inj) == [], (
        f"confirm=off armed anyway: {confirm_outcomes(inj)} {presence(ctx, pid)}"
    )
    assert evidence.route(inj.g_of(1)) == "command", (
        f"the first contact did not route the close: {evidence.deliver(inj.g_of(1))}"
    )
    posture = evidence.lines_matching(OFF_POSTURE_LINE)
    assert len(posture) == 1, f"the off posture line, once expected: {posture}"
    await window_closed_awaited(ctx, pid)


# --------------------------------------------------------------------------
# NUMBERED CHIPS: a safe name selects, a dangerous name arms, a catalog
# name stays refused
# --------------------------------------------------------------------------


def require_chip_lane(ctx) -> None:
    """The numbered chips are hint-overlay surfaces, and the product stack
    gate ships the overlay on kwin_wayland only (layer-shell). The chip legs
    below are wayland items; the X11 side of the gate is measured, asserted
    itself by test_the_hint_lane_still_refuses_its_numbered_chips_on_x11."""
    if getattr(ctx, "stack", "wayland") != "wayland":
        pytest.skip("the numbered chip lane exists on kwin_wayland only")


async def test_a_numbered_chip_click_selects_the_named_tab(ctx, desktop):
    """Firefox's page tabs carry chips too, and `click <number>` on a tab
    keeps the tab's own select action: the active tab moves to the fixture
    page the chip named, and a safe name arms nothing."""
    require_chip_lane(ctx)
    kit.set_confirm(ctx, "on", PANEL_CONFIRM_S)
    await page_opened(ctx, "vs78a.html", PAGE_A)
    await page_opened(ctx, "vs78b.html", PAGE_B)
    hooks = ff_hooks(ctx, PAGE_B)  # PAGE_B is the shown tab: it names the window
    rows = await kit.tagged(ctx, WARM_CENSUS, hooks=hooks)
    tab = kit.chip_of(rows, role="page tab", name=PAGE_A)
    assert tab is not None, f"the fixture tab carries no chip: {rows}"
    inj = await kit.inject(ctx, [CHIP, chip_said(tab)], hooks=hooks)
    assert confirm_outcomes(inj) == [], f"a tab select armed the lane: {lane_evidence(inj)}"
    await wait_for(
        f"the active firefox tab became {PAGE_A!r}",
        lambda: PAGE_A in kit.ff_title(ctx) or None,
        timeout=15.0,
        interval=1.0,
    )


async def test_a_close_named_link_arms_its_numbered_click_and_a_yes_navigates_there(ctx, desktop):
    """A numbered click on a link whose NAME is dangerous keeps the
    confirmation: the chip arms the link's own jump action, and the spoken
    `yes` follows that one link, which the target page's own title proves."""
    require_chip_lane(ctx)
    kit.pyside_ready(ctx)
    kit.set_confirm(ctx, "on", PANEL_CONFIRM_S)
    await page_opened(ctx, "vs79.html", "VS79PAGE CLOSE")
    hooks = ff_hooks(ctx, "VS79PAGE CLOSE")
    rows = await kit.tagged(ctx, WARM_CENSUS, hooks=hooks)
    chip = kit.chip_of(rows, role="link", name=CLOSE_LINK)
    assert chip is not None, f"the close-named link carries no chip: {rows}"
    inj = await kit.inject(ctx, [CHIP, chip_said(chip), CONFIRM_YES], hooks=hooks)
    outcomes = confirm_outcomes(inj)
    assert outcomes == ["ARMED", "FIRED"], (
        f"the numbered close-named click must arm and fire once: {outcomes} "
        f"title={kit.ff_title(ctx)!r}"
    )
    assert len(InjectEvidence(inj).fired("click")) == 1, f"not exactly one click fired: {outcomes}"
    await wait_for(
        f"the confirmed link navigated to {ARRIVED!r}",
        lambda: ARRIVED in kit.ff_title(ctx) or None,
        timeout=15.0,
        interval=1.0,
    )


async def test_a_catalogued_dangerous_name_stays_refused_even_when_numbered(ctx, desktop):
    """The never-permit catalog is decided before the lane exists, so
    numbering the chip changes nothing: the catalog-named link fires
    nothing, arms nothing, and the page it sits on is still shown."""
    require_chip_lane(ctx)
    kit.set_confirm(ctx, "on", PANEL_CONFIRM_S)
    await page_opened(ctx, "vs78a.html", PAGE_A)
    hooks = ff_hooks(ctx, PAGE_A)
    rows = await kit.tagged(ctx, WARM_CENSUS, hooks=hooks)
    chip = kit.chip_of(rows, role="link", name=CATALOG_LINK)
    assert chip is not None, f"the catalog-named link carries no chip: {rows}"
    inj = await kit.inject(ctx, [CHIP, chip_said(chip)], hooks=hooks)
    assert confirm_outcomes(inj) == [], f"a catalog name armed the lane: {lane_evidence(inj)}"
    assert fired_captures(inj) == [], f"a catalog name fired an element: {lane_evidence(inj)}"
    assert PAGE_A in kit.ff_title(ctx), (
        f"the catalog click went somewhere: title={kit.ff_title(ctx)!r}"
    )


# --------------------------------------------------------------------------
# THE NUMBER DIALOGUE: an ambiguous name asks instead of guessing
# --------------------------------------------------------------------------


async def test_an_ambiguous_spoken_click_numbers_the_candidates_and_a_spoken_number_picks_one(
    ctx, desktop
):
    """One name on a link and a check box is two candidates, so the walk
    asks: the chips go on the candidates only and the daemon asks for a
    number. The number spoken here is the one the dialogue's OWN chip rows
    gave the marker link, and the answer fires just that candidate — the
    target page can only be the link's."""
    require_chip_lane(ctx)
    kit.set_confirm(ctx, "off", SHORT_CONFIRM_S)
    await page_opened(ctx, "vs58a.html", PICK_PAGE)
    # The dialogue needs TWO candidates named PICK in a walkable tree; the
    # tab's content rows land only after Gecko's lazy activation (kit
    # wait_named_rows also triggers it). min_count=2: the link AND the
    # check box.
    await kit.wait_named_rows(ctx, PICK, min_count=2)
    hooks = ff_hooks(ctx, PICK_PAGE)
    dialogue = await kit.inject(ctx, [*DIALOGUE_OPEN, HIDE], hooks=hooks)
    spoken_number = kit.chip_of(dialogue_candidates(dialogue), role="link")
    assert spoken_number is not None, "the number dialogue tagged no marker link"
    stream = await kit.stream_start(ctx, hooks=hooks)
    for phrase in DIALOGUE_OPEN[:-1]:
        await stream.send(phrase)
    # The click leg lands milliseconds behind the chip-dismiss and can hit
    # the daemon's capture-pending refusal; say it again (kit retry).
    await stream.send_until_capture_valid(DIALOGUE_OPEN[-1], DIALOGUE_LINE, timeout=DIALOGUE_WAIT_S)
    await stream.send(hints.number_to_words(spoken_number))
    inj = await stream.finish()
    dialogue_up(inj)
    rows = dialogue_candidates(inj)
    assert kit.chip_of(rows, role="link") == spoken_number, (
        f"the dialogue numbered its link elsewhere than {spoken_number}: {rows}"
    )
    assert {str(row.get("role")) for row in rows} == {"link", "check box"}, (
        f"the candidates are not the fixture's two kinds: {rows}"
    )
    assert DECOY not in tagged_names(inj), f"the decoy was tagged too: {rows}"
    answer = atspi_row(inj, ANSWER_PHRASE)
    assert answer.get("verdict") == "FIRED", f"the number answered nothing: {answer}"
    assert "link" in str(answer.get("detail")), f"the pick was not the link: {answer}"
    assert len(fired_captures(inj)) == 1, (
        f"the number fired more than one element: {lane_evidence(inj)}"
    )
    await wait_for(
        f"the picked candidate navigated to {TARGET_PAGE!r}",
        lambda: TARGET_PAGE in kit.ff_title(ctx) or None,
        timeout=15.0,
        interval=1.0,
    )


async def test_dismissing_the_number_dialogue_fires_nothing_and_the_utterance_routes_normally(
    ctx, desktop
):
    """An unmapped sentence in place of the number ends the dialogue: the
    chips come down, no candidate is fired, the fixture page is still shown,
    and the sentence itself takes its ordinary dictation route."""
    require_chip_lane(ctx)
    kit.set_confirm(ctx, "off", SHORT_CONFIRM_S)
    await page_opened(ctx, "vs58a.html", PICK_PAGE)
    # Same settle-wait as the pick test: the dialogue needs the link AND the
    # check box named PICK walkable, or the dialogue never prompts.
    await kit.wait_named_rows(ctx, PICK, min_count=2)
    stream = await kit.stream_start(ctx, hooks=ff_hooks(ctx, PICK_PAGE))
    for phrase in DIALOGUE_OPEN[:-1]:
        await stream.send(phrase)
    # The click leg carries the same capture-pending race as the pick
    # test's: the dialogue line only arrives when the click lands.
    await stream.send_until_capture_valid(DIALOGUE_OPEN[-1], DIALOGUE_LINE, timeout=DIALOGUE_WAIT_S)
    await stream.send(UNRELATED)
    inj = await stream.finish()
    assert fired_captures(inj) == [], f"the dismissed dialogue fired: {lane_evidence(inj)}"
    assert confirm_outcomes(inj) == [], f"the dialogue wrote confirm rows: {lane_evidence(inj)}"
    route = InjectEvidence(inj).route(inj.g_of(ANSWER_PHRASE))
    assert route in DICTATION_ROUTES, f"{UNRELATED!r} lost its route: route={route!r}"
    assert PICK_PAGE in kit.ff_title(ctx), f"a candidate navigated: title={kit.ff_title(ctx)!r}"


# --------------------------------------------------------------------------
# THE STACK GATE: the numbered lane is Wayland-only, loudly
# --------------------------------------------------------------------------


async def test_the_hint_lane_still_refuses_its_numbered_chips_on_x11(ctx, desktop):
    """The hint overlay ships behind the daemon's stack gate, so on X11 the
    lane answers `show numbers` with its own loud refusal at the deliver
    seam and arms nothing — the refusal the numbered legs cannot reach."""
    if getattr(ctx, "stack", "wayland") == "wayland":
        pytest.skip("the numbered chip lane exists on kwin_wayland only")
    kit.set_confirm(ctx, "on", PANEL_CONFIRM_S)
    inj = await kit.inject(ctx, [CHIP])
    refused = InjectEvidence(inj).lines_matching(r"hint overlay is not available on X11 yet")
    assert len(refused) == 1, f"expected the one self-reported refusal: {refused}"
    assert confirm_outcomes(inj) == [], f"the refused lane armed anyway: {lane_evidence(inj)}"
