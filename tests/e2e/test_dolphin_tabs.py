"""Dolphin's selected-tab gate on a real desktop — pytest e2e.

One Dolphin window holds two fixture folders as two tabs, the second one
shown. The hidden tab's file names are never clickable; a spoken tab click
switches tabs and the window caption follows; the formerly hidden tab's
names fire once it is the shown one; and a spoken folder click lands on
exactly one selection and navigates the tab. Evidence is the deliver row,
the walk's atspi_trace verdict with its selection_count, and the KWin
caption — never a screenshot. The volume is deliberately small: the gate
judges tab structure, not list length.
"""

from __future__ import annotations

import pytest

from e2e.lib import guest as guest_mod
from e2e.lib import kit
from e2e.lib.focus_ops import focus_cmd

pytestmark = pytest.mark.e2e

DIR_A = "/home/tester/e2e-tabA-dir"  # the tab that starts hidden
DIR_B = "/home/tester/e2e-tabB-dir"  # the tab that starts shown
TAB_A = "e2e-tabA-dir"
TAB_B = "e2e-tabB-dir"
SUB_FOLDER = "e2e-sub-open"  # inside BOTH dirs, so the name resolves in either tab
FILES_PER_TAB = 50
FILE_A = "file-a-001.txt"  # a name the hidden tab holds alone
FILE_B = "file-b-001.txt"  # a name the shown tab holds alone
CLICK_A = f"click {FILE_A}"
CLICK_B = f"click {FILE_B}"
CLICK_TAB_A = f"click {TAB_A}"
CLICK_FOLDER = f"click {SUB_FOLDER}"
# Only our window can carry a fixture caption, so the desktop's own Dolphin
# window stays out of every focus move here.
DOLPHIN_TITLE = rf"(?i)({TAB_A}|{TAB_B}|{SUB_FOLDER})"


@pytest.fixture(scope="module")
def tabbed(ctx, desktop) -> None:
    """Both fixture dirs as tabs of one Dolphin window, the last url shown:
    session restore written off first (a restored tab would move the caption
    and the tree alike), fifty files per dir in one brace expansion, then
    the launch that makes each url a tab. The window's readiness is awaited
    inside each run's focus hook, which fails the run if it never lands."""
    ctx.g.sh_try("kwriteconfig6 --file dolphinrc --group General --key RememberOpenedTabs false")
    create = (
        f"bash -c 'set -e; rm -rf {DIR_A} {DIR_B}; "
        f"mkdir -p {DIR_A} {DIR_B} {DIR_A}/{SUB_FOLDER} {DIR_B}/{SUB_FOLDER}; "
        f"touch {DIR_A}/file-a-{{001..{FILES_PER_TAB}}}.txt "
        f"{DIR_B}/file-b-{{001..{FILES_PER_TAB}}}.txt; "
        f"echo $(find {DIR_A} -maxdepth 1 -type f | wc -l) "
        f"$(find {DIR_B} -maxdepth 1 -type f | wc -l)'"
    )
    out = ctx.g.sh_try(create, timeout=180)
    want = f"{FILES_PER_TAB} {FILES_PER_TAB}"
    assert want in out, f"the fixture dirs never read back {want}: {out.strip()[:160]!r}"
    ctx.fixture.launch("dolphin", DIR_A, DIR_B)
    ctx.log(f"dolphin tabs: {DIR_A} then {DIR_B} (the last url is the shown tab)")


def set_click_posture(ctx) -> None:
    """The posture every item measures on, stated PER ITEM so no item can
    inherit another's config: the paste gate off (no item here dictates a
    word, so a gate verdict would be an unmeasured second opinion) and
    command toasts off (a toast card would sit over the file list). Both
    writes turn a surface off; the walk and the command map stay as synced."""
    guest_mod.set_config_keys(ctx.g, ctx.log, "exec", 'paste_gate = "off"\n', ("paste_gate",))
    guest_mod.set_config_keys(
        ctx.g, ctx.log, "overlay", "command_toasts = false\n", ("command_toasts",)
    )


def dolphin_hooks(ctx) -> list[str]:
    """One run's choreography: activate our Dolphin window through the
    verified focus lane — it types nothing until the window manager and the
    accessibility seat both agree on the window — then block on the desktop
    agreeing the file view owns the seat."""
    return [
        "after:0:run:" + focus_cmd(ctx, DOLPHIN_TITLE, app_name="dolphin"),
        "after:0:wait_active:dolphin",
    ]


def evidence_shot(ctx, shots, name: str) -> None:
    """One full-desktop shot for the artifact dir: evidence for the human
    read, never part of a verdict, so a failed shot is logged."""
    try:
        shots.take(name)
    except ctx.probes.ProbeError as e:
        ctx.log(f"shot {name} failed: {e}")


def click_rows(inj, phrase_no: int) -> tuple[dict, dict]:
    """The two machine rows a spoken click leaves behind, found by the
    1-based phrase number of the run: an @retry keeps a phrase's group,
    so one phrase is one `g` however often a refusal spoke it."""
    tag = inj.g_of(phrase_no)
    deliver, trace = inj.deliver(tag), inj.atspi(tag)
    assert deliver and trace, f"{inj.tag}: no deliver/atspi_trace row for {tag} in {inj.events!r}"
    return deliver, trace


def assert_fired(inj, phrase_no: int, name: str) -> dict:
    """The click was a clean command: route=command, no executor error, and
    the walk answered FIRED. Returns the walk row for the leg that reads
    more out of it."""
    deliver, trace = click_rows(inj, phrase_no)
    assert deliver.get("route") == "command" and not deliver.get("error"), (
        f"{inj.tag}: {name!r} delivered as {kit.truncate(deliver)} — expected "
        "route=command with no error"
    )
    assert trace.get("verdict") == "FIRED", (
        f"{inj.tag}: {name!r} read {trace.get('verdict')!r} — expected FIRED "
        f"(detail: {kit.truncate(trace.get('detail'))})"
    )
    return trace


def assert_refused(inj, phrase_no: int, name: str) -> None:
    """The name is never clickable: route=command carrying the executor's
    error, and a walk verdict that refuses instead of firing. A file list
    holds ~50 sibling names one character apart, so the refusal reads either
    a clean no-match or an ambiguity report; both are refusals, and neither
    may fire."""
    deliver, trace = click_rows(inj, phrase_no)
    assert deliver.get("route") == "command" and deliver.get("error"), (
        f"{inj.tag}: {name!r} delivered as {kit.truncate(deliver)} — expected "
        "route=command carrying an error"
    )
    assert trace.get("verdict") in ("NONE", "AMBIG"), (
        f"{inj.tag}: {name!r} read {trace.get('verdict')!r} — expected a refusal "
        f"(detail: {kit.truncate(trace.get('detail'))})"
    )


async def speak_click(ctx, phrase: str):
    """One spoken click, spoken again if the hub's cold first walk is
    still in flight: that refusal says "the screen is still changing —
    say it again" and @retry repeats the phrase the instant the walk
    lands, keeping its group. Any click result line — fired or refused —
    answers the phrase."""
    stream = await kit.stream_start(ctx, hooks=dolphin_hooks(ctx))
    await stream.send_until_capture_valid(phrase, r"command 'click' -> atspi", timeout=45.0)
    return await stream.finish()


def kill_opened_windows(ctx, before: list[str]) -> None:
    """Teardown for a fired file row: its Return opens the desktop's real
    handler; kill the process owning each newcomer window. Teardown does
    not ask the window manager for favors."""
    pids = sorted(
        {
            str(info["pid"])
            for wid, info in kit.window_ids(ctx.g).items()
            if wid not in before and int(info.get("pid") or -1) > 0
        }
    )
    for pid in pids:
        ctx.g.sh_try(f"kill {pid}")


# --------------------------------------------------------------------------
# THE REFUSAL FIRST (it must change nothing for the legs that follow)
# --------------------------------------------------------------------------


async def test_a_hidden_tab_contents_are_never_clickable(ctx, desktop, tabbed, shots):
    """The hidden tab's own file name is refused while the other tab is
    shown; the shown tab's own file name firing in the same run is the proof
    that the tree answered at all, so the refusal means hidden, not empty."""
    set_click_posture(ctx)
    before = list(kit.window_ids(ctx.g))
    # The refusal must answer despite the hub's cold first walk; see
    # speak_click for how the "say it again" refusal gets repeated.
    stream = await kit.stream_start(ctx, hooks=dolphin_hooks(ctx))
    await stream.send_until_capture_valid(CLICK_A, r"command 'click' -> atspi", timeout=45.0)
    # The premise check sits between the two phrases: the refusal opened
    # nothing, so the front window is still the shown tab; the fired click
    # presses Return and the desktop's editor takes the front over.
    landed, active = await kit.active_wait(ctx, TAB_B, timeout=15.0)
    assert landed, (
        f"{stream.tag}: the shown tab's caption never named {TAB_B!r} — the premise of a "
        f"hidden first tab is gone, the desktop says {active!r}"
    )
    await stream.send(CLICK_B)
    inj = await stream.finish()
    assert_refused(inj, 1, FILE_A)
    assert_fired(inj, 2, FILE_B)
    evidence_shot(ctx, shots, "hidden-tab-refused")
    kill_opened_windows(ctx, before)


async def test_a_spoken_tab_click_switches_tabs_and_the_title_follows(ctx, desktop, tabbed, shots):
    """Clicking the hidden tab's page tab row switches the window: the walk
    fires it and the caption moves to the other folder. A page tab carries
    no key lane, so nothing can open between the switch and the caption."""
    set_click_posture(ctx)
    inj = await speak_click(ctx, CLICK_TAB_A)
    assert_fired(inj, 1, TAB_A)
    landed, active = await kit.active_wait(ctx, TAB_A, timeout=15.0)
    assert landed, (
        f"{inj.tag}: the caption never followed the tab click — it reads {active!r}, "
        f"expected {TAB_A!r}"
    )
    evidence_shot(ctx, shots, "tab-switched")


async def test_the_formerly_hidden_tab_clicks_work_after_the_switch(ctx, desktop, tabbed, shots):
    """The gate follows the user: the very phrase the first item refused
    fires once its tab is the shown one."""
    set_click_posture(ctx)
    before = list(kit.window_ids(ctx.g))
    inj = await speak_click(ctx, CLICK_A)
    assert_fired(inj, 1, FILE_A)
    evidence_shot(ctx, shots, "hidden-name-fired")
    kill_opened_windows(ctx, before)


async def test_a_spoken_folder_click_selects_it_exactly_once(ctx, desktop, tabbed, shots):
    """One folder, one selection: the click fires carrying selection_count 1
    — the row lane clears the parent's selection before selecting, and only a
    certain single item may carry the Return — and the caption follows the
    tab into the folder it navigated."""
    set_click_posture(ctx)
    inj = await speak_click(ctx, CLICK_FOLDER)
    trace = assert_fired(inj, 1, SUB_FOLDER)
    assert trace.get("selection_count") == 1, (
        f"{inj.tag}: the folder click reported selection_count="
        f"{trace.get('selection_count')!r} — exactly one item must be certain before "
        f"the lane may press Return (row: {kit.truncate(trace, 240)})"
    )
    landed, active = await kit.active_wait(ctx, SUB_FOLDER, timeout=15.0)
    assert landed, (
        f"{inj.tag}: the caption never named the navigated folder — it reads {active!r}, "
        f"expected {SUB_FOLDER!r}"
    )
    evidence_shot(ctx, shots, "folder-navigated")
