"""Spoken repeat counts on a real desktop — pytest e2e.

A repeatable map row also answers a trailing count: "up ten" dispatches
the gesture ten times paced and reports exactly one segment line naming
the digit count, while a count above the 50 ceiling is refused by name.
The readbacks are numbers, not pixels: the Dolphin list's selected row
(file-NN names ARE item indices, read from a fresh node dump) for
gestures, and the saved Kate document for edits. The single-step size is
measured once because the icon view moves a whole grid row per keypress.
"""

from __future__ import annotations

import json
import re

import pytest

from e2e.lib import guest as guest_mod
from e2e.lib import kit
from e2e.lib.focus_ops import focus_cmd
from e2e.lib.poll import wait_for

pytestmark = pytest.mark.e2e

DIR = "/home/tester/e2e-counted-dir"
DIR_BASE = "e2e-counted-dir"  # the title anchor: only this window carries the name
FILES = 60  # tall for every view; the counted leg's room is asserted, not assumed
KATE_FILE = "/home/tester/e2e-counted-kate.txt"
KATE_BASE = "e2e-counted-kate.txt"
GUEST_DUMP = "/tmp/e2e-counted-dump.jsonl"
ROW_NAME = re.compile(r"^file-(\d{2})\.txt$")
PASTE_WORDS = "alpha bravo charlie delta echo"


@pytest.fixture(scope="module")
def indexed_files(ctx, desktop) -> None:
    """The indexed list opened in Dolphin: file-01..file-60, so the name
    of the selected row is its index and every expectation is a number."""
    out = ctx.g.sh(
        f"rm -rf {DIR} && mkdir -p {DIR} && bash -c \"cd {DIR} && "
        f"touch file-{{01..{FILES}}}.txt\" && ls {DIR} | wc -l"
    )
    assert out.strip() == str(FILES), f"{DIR} reads back {out.strip()!r} files"
    ctx.fixture.dolphin(DIR)


def set_posture(ctx) -> None:
    """The posture every item measures on, stated PER ITEM: the paste gate
    off (the counted editlane dictates without an editability probe)."""
    guest_mod.set_config_keys(ctx.g, ctx.log, "exec", 'paste_gate = "off"\n', ("paste_gate",))


def focus_dolphin(ctx) -> None:
    """The verified focus lane before any key lands: our Dolphin window
    (the fixture folder names its title, the desktop's own never does)
    must own the window manager AND the accessibility seat."""
    ctx.g.sh(focus_cmd(ctx, rf"(?i){re.escape(DIR_BASE)}", app_name="dolphin"))


def row_index(node: dict) -> int | None:
    """The file row's index from its file-NN node name; None for any other
    node of the dump."""
    if node.get("role") not in ("table cell", "list item"):
        return None
    match = ROW_NAME.match(str(node.get("name") or ""))
    return int(match.group(1)) if match else None


def row_indices(ctx) -> tuple[list[int], list[int]]:
    """(selected, focused) file-row indices from a fresh node dump, each a
    sorted unique list; a failed dump answers as empty lists and the
    caller reports the miss."""
    try:
        text = ctx.probes.atspi_dump(ctx.g, GUEST_DUMP, app_re="dolphin")
    except ctx.probes.ProbeError:
        return [], []
    selected: list[int] = []
    focused: list[int] = []
    for line in text.splitlines():
        try:
            node = json.loads(line)
        except json.JSONDecodeError:
            continue
        index = row_index(node)
        if index is None:
            continue
        states = node.get("states") or []
        states = states.split(",") if isinstance(states, str) else states
        if "selected" in states:
            selected.append(index)
        if "focused" in states:
            focused.append(index)
    return sorted(set(selected)), sorted(set(focused))


def selected_row(ctx) -> tuple[int | None, str]:
    """(row index, how it was read): the selected file row — `selected`
    state first, `focused` as the keyboard-navigation proxy; (None, note)
    when no single file row answers."""
    selected, focused = row_indices(ctx)
    if len(selected) == 1:
        return selected[0], "selected-state"
    if len(focused) == 1:
        return focused[0], "focused-state"
    return None, f"no single selected row (selected={selected} focused={focused})"


async def wait_row(ctx, want: int, *, timeout: float = 20.0) -> int:
    """The selection sits exactly on item `want` — each poll is a fresh
    dump, so a burst that dropped one dispatch reads short and fails."""

    def at_place() -> int | None:
        row, _ = selected_row(ctx)
        return row if row == want else None

    return await wait_for(
        f"the selection at item {want}", at_place, timeout=timeout, interval=1.0
    )


async def settle_row(ctx, *, timeout: float = 20.0) -> int:
    """The selection has stopped moving: two fresh reads a second apart
    name the same row. The walk-in position is measured, never predicted
    — a grid view moves a whole row of columns per step, so any predicted
    position would be an assumption about the desktop's view."""
    last: int | None = None

    def steady() -> int | None:
        nonlocal last
        row, _ = selected_row(ctx)
        if row is None or row != last:
            last = row
            return None
        return row

    return await wait_for(
        "the selection to settle", steady, timeout=timeout, interval=1.0
    )


def segment_rows(inj) -> list[dict]:
    """Every segment_shown row of one finished run — a counted gesture
    reports exactly one line, and a refusal reports none."""
    rows: list[dict] = []
    for events_file in sorted((inj.art_dir / "debug").glob("session-*/events.jsonl")):
        for line in events_file.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if row.get("ev") == "segment_shown":
                rows.append(row)
    return rows


def assert_counted_deliver(inj, phrase: int, keysym: str, count: int) -> None:
    """One clean deliver row carrying the keysym and the parsed count."""
    row = inj.deliver(inj.g_of(phrase)) or {}
    assert (
        row.get("route") == "command"
        and row.get("action") == "keys"
        and row.get("target") == keysym
        and row.get("count") == count
        and not row.get("error")
    ), (
        f"{inj.tag}: expected one clean {keysym} delivery with count={count}, "
        f"got {kit.truncate(row)}"
    )


async def test_a_counted_gesture_moves_exactly_that_many_steps(ctx, desktop, indexed_files):
    """One `up ten` moves the selection exactly ten measured steps, and
    the run reports its gesture in one segment line — the line COUNT, so
    the check is one report per gesture whatever its wording."""
    set_posture(ctx)
    focus_dolphin(ctx)
    await kit.inject(ctx, ["home"], pause=0.4)
    start, how = selected_row(ctx)
    assert start is not None, f"the file list never answered the readback: {how}"
    await kit.inject(ctx, ["down"], pause=0.4)
    stepped, how = selected_row(ctx)
    assert stepped is not None, f"the list went unreadable after one step: {how}"
    step = stepped - start
    assert step >= 1, f"one `down` moved nothing (start {start}, read {stepped}, {how})"
    await kit.inject(ctx, ["down"] * 14, pause=0.4)  # walk into the list
    row = await settle_row(ctx)
    assert row - 10 * step >= 1, (
        f"the counted leg needs room above the top: row {row} at step {step} — "
        "the list is too short for `up ten` from here"
    )
    inj = await kit.inject(ctx, ["up ten"])
    assert_counted_deliver(inj, 1, "Up", 10)
    reports = [str(s.get("text")) for s in segment_rows(inj)]
    assert len(reports) == 1, f"one counted gesture must report one line, got {reports}"
    await wait_row(ctx, row - 10 * step)


async def test_more_than_fifty_repetitions_are_refused_and_the_selection_does_not_move(
    ctx, desktop, indexed_files
):
    """A count above the 50 ceiling is refused by name — the refusal
    names both the count and the ceiling — and the refusal fires
    nothing: the selected row is exactly where it was."""
    set_posture(ctx)
    before, how = selected_row(ctx)
    assert before is not None, f"no selection to hold still: {how}"
    inj = await kit.inject(ctx, ["up sixty"])
    row = inj.deliver(inj.g_of(1)) or {}
    assert row.get("route") == "dictate_refused", (
        f"{inj.tag}: a count above the ceiling must refuse, got {kit.truncate(row)}"
    )
    reason = str(row.get("reason") or "")
    assert "60" in reason and "50" in reason, (
        f"the refusal must name the count and the ceiling, reason={reason!r}"
    )
    held, how = selected_row(ctx)
    assert held == before, f"the refused count moved the selection {before} -> {held} ({how})"


async def test_a_counted_edit_lands_in_the_document_once(ctx, desktop, indexed_files):
    """`delete word three` delivers Ctrl+BackSpace three times: in Kate —
    the one app where the chord is a real word delete — the counted edit
    removes exactly three words, and the saved document reads exactly
    the two the count spared."""
    set_posture(ctx)
    ctx.g.sh(f"printf %s '' > {KATE_FILE}")
    ctx.fixture.kate_window(KATE_FILE)
    ctx.fixture.focus_window(rf"(?i){KATE_BASE}")
    landed, active = await kit.active_wait(ctx, rf"(?i){KATE_BASE}", 12.0)
    assert landed, f"the witness editor never became the active window: {active!r}"
    inj = await kit.inject(ctx, [PASTE_WORDS, "delete word three"], pause=1.5)
    paste = inj.deliver(inj.g_of(1)) or {}
    assert paste.get("route") == "paste", (
        f"{inj.tag}: the dictation must paste, got {kit.truncate(paste)}"
    )
    assert_counted_deliver(inj, 2, "Ctrl+BackSpace", 3)
    await kit.save_kate(ctx, KATE_FILE, "alpha bravo")
    text = kit.guest_cat(ctx, KATE_FILE)
    assert text.strip() == "alpha bravo", (
        f"`delete word three` must leave exactly 'alpha bravo': {text.strip()[:120]!r}"
    )
