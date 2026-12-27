#!/usr/bin/env python3
"""VS-87 repeat counts: one counted utterance moves the Dolphin list ten
rows, and one counted edit removes three words.

The feature under test: a `repeatable` map entry also answers a trailing
count ("up ten", "up 10", "page down five times"). The daemon dispatches
the entry N times paced (REPEAT_PACE_S), reports ONE segment line with
the digit count ("up 10"), stamps the count on the one Deliver event, and
refuses a count above the ceiling of 50 by name.

Fixture order (each step a readiness gate):
  1. fixture.close_all()
  2. build ~/e2e-repeat-dir: file-01.txt .. file-60.txt (zero-padded so
     the name IS the item index — every readback is a number)
  3. fixture.dolphin(dir) + focus, then `home` — a known start item

Readback: one AT-SPI node dump (probes.atspi_dump) reads the selected
item: the file row whose states carry `selected` (else `focused` — with
keyboard navigation both track the selection); its file-NN name is the
item index. Both stacks read identically.

Step size: the golden image opens Dolphin in its default icon view,
where one `down` moves the selection one visible row = D items (D grid
columns). D is MEASURED in setup — `home`, then one single `down`, then
the item delta — and every expectation below is an exact item index: a
counted ten must land the selection exactly 10*D items away, so a burst
that drops one dispatch reads exactly D items short. The unit tests pin
N dispatches at the executor seam; this scenario pins that all N land.

Phrases and expectations (every phrase exists VERBATIM-normalized in
grammar/commands.toml; the repeatable flag lives in the map):

  | phrase                 | expected event                                 | expected OS effect
  +------------------------+------------------------------------------------+----------------------------
  | home, down x15 (setup) | clean deliver rows keys Home/Down             | index = start + 15*D (gate)
  | up ten                 | deliver keys Up COUNT=10; ONE segment line `up 10` | index -10*D, exactly
  | down ten               | deliver keys Down COUNT=10; segment `down 10`    | index +10*D, back
  | up 10                  | deliver keys Up COUNT=10 (digits parse)          | index -10*D again
  | up sixty               | deliver route=dictate_refused, reason names 60/50, NO segment line | index UNCHANGED
  | alpha bravo ... echo   | deliver route=paste (dictation, lands in Kate)   | doc shows the five words
  | delete word three      | deliver keys Ctrl+BackSpace COUNT=3; segment `delete word 3` | three words gone

The edit lane runs in Kate: a bash prompt under Konsole treats
Ctrl+BackSpace as a single-character delete (readline C-?), so only a
real text widget (Kate, the app b13's editor cells use) can show that
the counted gesture removed exactly THREE words.

Stack notes (docs/VM-PLAYBOOK.md): `xdotool getmouselocation` is dead
headless and kdotool `key` is unimplemented — nothing here touches the
pointer, and every expectation is a numeric or textual readback (item
index, saved file contents), never a screenshot. The injector delivers
at deliver() with the production config, so the count route runs exactly
as the daemon runs it.
"""

from __future__ import annotations

import json
import re
import shlex
import sys
import time
from pathlib import Path

if __package__ in (None, ""):  # direct-run fallback (not how run_scenario imports)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from s2_helpers import kit
else:
    from .s2_helpers import kit

DIR = "/home/tester/e2e-repeat-dir"
FILES = 60  # tall enough that 15 + 10 single steps never clamp
SETUP_DOWNS = 15  # single `down` presses that walk the start item down 15 rows
GUEST_DUMP = "/tmp/e2e-b24-dump.jsonl"
DOLPHIN_TITLE = r"(?i)dolphin"
KATE_TITLE = r"(?i)\bkate\b"
KATE_FILE = "/home/tester/e2e-b24-kate.txt"
PASTE_WORDS = "alpha bravo charlie delta echo"
EDIT_PHRASE = "delete word three"

ROW_NAME = re.compile(r"^file-(\d{2})\.txt$")
COUNT_PHRASES = [
    # (utterance, keysym, count, the ONE segment line the gesture reports)
    ("up ten", "Up", 10, "up 10"),
    ("down ten", "Down", 10, "down 10"),
    ("up 10", "Up", 10, "up 10"),  # digits fold through the same table
]


# -- AT-SPI selection readback --------------------------------------------------


def _selected_row(ctx) -> tuple[int | None, str]:
    """(row index, how it was read): the selected file row's index from a
    fresh node dump. `selected` state first, `focused` as the keyboard-
    navigation proxy; (None, note) when no file row answers."""
    try:
        text = ctx.probes.atspi_dump(ctx.g, GUEST_DUMP)
    except ctx.probes.ProbeError as e:
        return None, f"dump failed: {e}"
    selected: list[int] = []
    focused: list[int] = []
    for line in text.splitlines():
        try:
            node = json.loads(line)
        except json.JSONDecodeError:
            continue
        if node.get("role") not in ("table cell", "list item"):
            continue
        match = ROW_NAME.match(str(node.get("name") or ""))
        if not match:
            continue
        index = int(match.group(1))
        states = node.get("states") or []
        if isinstance(states, str):
            states = states.split(",")
        if "selected" in states:
            selected.append(index)
        if "focused" in states:
            focused.append(index)
    unique_selected = sorted(set(selected))
    unique_focused = sorted(set(focused))
    if len(unique_selected) == 1:
        return unique_selected[0], "selected-state"
    if len(unique_selected) > 1:
        return None, f"multiple selected rows: {unique_selected}"
    if len(unique_focused) == 1:
        return unique_focused[0], "focused-state"
    return None, (
        f"no single selected/focused row "
        f"(selected={unique_selected} focused={unique_focused})"
    )


def _wait_row(ctx, want: int | None, timeout_s: float = 12.0) -> tuple[int | None, str]:
    """Poll the readback until it reads `want` (None: accept the first
    readable answer), returning the last reading either way."""
    deadline = time.monotonic() + timeout_s
    last: tuple[int | None, str] = (None, "no reading")
    while True:
        last = _selected_row(ctx)
        if want is None:
            return last
        if last[0] == want:
            return last
        if time.monotonic() >= deadline:
            return last
        time.sleep(1.0)


# -- segment_shown lines (ctx.inject parses deliver rows only) ------------------


def _segment_lines(ctx, inject_index: int) -> list[dict]:
    """Every segment_shown row of one injection, pulled with its debug dir
    by ctx.inject: rows for the burst check (exactly ONE line per counted
    gesture, text carrying the digit count)."""
    rows: list[dict] = []
    for ev_file in sorted((ctx.art / f"inject-{inject_index}" / "debug").glob("session-*/events.jsonl")):
        for dump_line in ev_file.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(dump_line)
            except json.JSONDecodeError:
                continue
            if row.get("ev") == "segment_shown":
                rows.append(row)
    return rows


def run(ctx) -> int:
    art = ctx.art
    result = {
        "scenario": "b24_repeat_counts",
        "fixture_order": [
            "close_all",
            f"build {DIR}: file-01..file-{FILES}",
            "fixture.dolphin(dir) + focus",
        ],
        "readbacks": [],
        "findings": [],
    }

    def finish(code: int) -> int:
        result["verdict"] = "PASS" if code == 0 else "FAIL"
        result["failed_steps"] = list(ctx.failed_steps)
        path = kit.write_result(art, result)
        ctx.log(f"result.json written: {path}")
        return code

    def record(tag: str, before: int | None, after: int | None, how: str) -> None:
        entry = {"tag": tag, "row_before": before, "row_after": after, "read": how}
        result["readbacks"].append(entry)
        ctx.log(f"b24/{tag}: row {before} -> {after} ({how})")

    # -- fixture ---------------------------------------------------------------
    try:
        ctx.fixture.close_all()
    except Exception as e:
        ctx.fail(f"b24/fixture: close_all raised {e!r}")
        return finish(1)
    ctx.g.sh(
        f"rm -rf {DIR} && mkdir -p {DIR} && "
        f"bash -c \"cd {DIR} && touch file-{{01..{FILES}}}.txt\""
    )
    gate_out = ctx.g.sh_try(f"ls {DIR} | wc -l")
    if gate_out.strip() != str(FILES):
        ctx.fail(f"b24/fixture: {DIR} holds {gate_out.strip()!r} files, expected {FILES}")
        return finish(1)
    ctx.fixture.dolphin(DIR)
    ctx.fixture.focus_window(DOLPHIN_TITLE)

    # -- setup: normalize the start item, MEASURE one step, walk 15 rows ------
    inject_seq = 0

    def inj(phrases: list[str], pause: float | None = None) -> list[dict]:
        """ctx.inject with the segment-line index kept in step: _segment_lines
        reads the debug dir of the injection this counter names."""
        nonlocal inject_seq
        inject_seq += 1
        return ctx.inject(phrases, pause=pause)

    def check_clean(events: list[dict], phrases: list[str], label: str) -> None:
        for gtag in kit.deliver_tags(phrases):
            event_row = kit.event_for(events, gtag, "deliver")
            if not event_row or event_row.get("route") != "command" or event_row.get("error"):
                ctx.fail(f"b24/{label}[{gtag}]: expected a clean deliver row, got {event_row!r}")

    events_home = inj(["home"], pause=0.4)
    check_clean(events_home, ["home"], "setup-home")
    start, how = _wait_row(ctx, None)
    record("setup-home", None, start, how)
    if start is None:
        ctx.fail(f"b24/setup-gate: the file list does not answer the readback ({how})")
        return finish(1)
    if start + SETUP_DOWNS * 2 >= FILES:
        ctx.fail(f"b24/setup-gate: start item {start} leaves no room for the legs")
        return finish(1)

    events_step = inj(["down"], pause=0.4)
    check_clean(events_step, ["down"], "setup-step")
    stepped, how = _wait_row(ctx, None)
    if stepped is None or stepped <= start:
        ctx.fail(
            f"b24/setup-gate: one `down` must move the selection down (start {start}, "
            f"read {stepped!r}, {how})"
        )
        return finish(1)
    step = stepped - start  # items per single step: the icon view's grid columns
    result["findings"].append(
        {
            "single_step_items": step,
            "start_item": start,
            "view": "Dolphin default icon view (one keypress = one grid row)",
        }
    )

    rest = ["down"] * (SETUP_DOWNS - 1)
    events_setup = inj(rest, pause=0.4)
    check_clean(events_setup, rest, "setup-downs")
    if ctx.failed_steps:
        return finish(1)
    target_setup = start + SETUP_DOWNS * step
    row, how = _wait_row(ctx, target_setup, timeout_s=15.0)
    record("setup-downs", start, row, how)
    if row != target_setup:
        ctx.fail(
            f"b24/setup-gate: {SETUP_DOWNS} single downs (step {step}) must read item "
            f"{target_setup}, readback says {row!r} ({how})"
        )
        return finish(1)

    # -- the counted legs: word, down, digits — exactly ten steps each ---------
    for phrase, keysym, count, segment_text in COUNT_PHRASES:
        before = row
        expect_after = before + count * step if keysym == "Down" else before - count * step
        events = inj([phrase])
        gtag = kit.deliver_tags([phrase])[0]
        event_row = kit.event_for(events, gtag, "deliver")
        if (
            not event_row
            or event_row.get("route") != "command"
            or event_row.get("action") != "keys"
            or event_row.get("target") != keysym
            or event_row.get("count") != count
            or event_row.get("error")
        ):
            ctx.fail(
                f"b24/{phrase}[{gtag}]: expected deliver route=command action=keys "
                f"target={keysym} count={count} without error, got {event_row!r}"
            )
            return finish(1)
        seg_rows = _segment_lines(ctx, inject_seq)
        if len(seg_rows) != 1 or seg_rows[0].get("text") != segment_text:
            ctx.fail(
                f"b24/{phrase}: expected exactly ONE segment_shown line {segment_text!r} "
                f"for this injection, got {[seg.get('text') for seg in seg_rows]!r}"
            )
            return finish(1)
        if seg_rows[0].get("kind") != "command":
            ctx.fail(
                f"b24/{phrase}: segment line kind {seg_rows[0].get('kind')!r} != command"
            )
        row, how = _wait_row(ctx, expect_after)
        record(phrase, before, row, how)
        if row != expect_after:
            ctx.fail(
                f"b24/{phrase}: one utterance must move the selection exactly "
                f"{count} single steps = {count * step} items ({before} -> {expect_after}), "
                f"readback says {row!r} ({how})"
            )
            return finish(1)

    # -- the ceiling: refused by name, the selection unmoved --------------------
    events = inj(["up sixty"])
    gtag = kit.deliver_tags(["up sixty"])[0]
    event_row = kit.event_for(events, gtag, "deliver")
    if not event_row or event_row.get("route") != "dictate_refused":
        ctx.fail(
            f"b24/ceiling[{gtag}]: expected deliver route=dictate_refused, "
            f"got {event_row!r}"
        )
        return finish(1)
    reason = str(event_row.get("reason") or "")
    if "60" not in reason or "50" not in reason:
        ctx.fail(
            f"b24/ceiling[{gtag}]: the refusal must name the count and the ceiling, "
            f"reason={reason!r}"
        )
    seg_rows = _segment_lines(ctx, inject_seq)
    if seg_rows:
        ctx.fail(
            f"b24/ceiling: a refused count fires no segment line, got "
            f"{[seg.get('text') for seg in seg_rows]!r}"
        )
    row2, how2 = _wait_row(ctx, row, timeout_s=4.0)
    record("ceiling-up-sixty", row, row2, how2)
    if row2 != row:
        ctx.fail(f"b24/ceiling: the refusal must move nothing; read {row2!r} (was {row})")
    row = row2

    # -- the edit lane: `delete word three` removes three words in Kate ------
    ctx.g.sh(f"printf %s '' > {KATE_FILE}")
    try:
        ctx.fixture.kate_window(KATE_FILE)
        ctx.fixture.focus_window(KATE_TITLE)
    except Exception as e:
        ctx.fail(f"b24/editlane: kate never came up focused: {e!r}")
        return finish(1)
    time.sleep(2.0)  # the editor pane must own focus before the paste
    events = inj([PASTE_WORDS, EDIT_PHRASE], pause=1.5)
    tags = kit.deliver_tags([PASTE_WORDS, EDIT_PHRASE])
    paste_ev = kit.event_for(events, tags[0], "deliver")
    if not paste_ev or paste_ev.get("route") != "paste":
        ctx.fail(
            f"b24/editlane-paste[{tags[0]}]: expected deliver route=paste, got {paste_ev!r}"
        )
        return finish(1)
    edit_ev = kit.event_for(events, tags[1], "deliver")
    if (
        not edit_ev
        or edit_ev.get("route") != "command"
        or edit_ev.get("target") != "Ctrl+BackSpace"
        or edit_ev.get("count") != 3
        or edit_ev.get("error")
    ):
        ctx.fail(
            f"b24/editlane[{tags[1]}]: expected deliver action=keys target=Ctrl+BackSpace "
            f"count=3 without error, got {edit_ev!r}"
        )
        return finish(1)
    seg_rows = _segment_lines(ctx, inject_seq)
    counts = [seg for seg in seg_rows if seg.get("text") == "delete word 3"]
    if len(counts) != 1:
        ctx.fail(
            f"b24/editlane: expected exactly ONE segment line 'delete word 3', got "
            f"{[seg.get('text') for seg in seg_rows]!r}"
        )
    # The saved document on disk is the readback (the b13 kate-lane way):
    # Ctrl+S into the focused Kate, then cat — x11 through the XTEST door,
    # wayland through the daemon's own uinput lane (b13.save_kate).
    if getattr(ctx, "stack", "wayland") == "x11":
        ctx.g.sh_try(f"{ctx.g.env_pre} xdotool key ctrl+s")
    else:
        save_snippet = (
            "import sys; sys.path.insert(0, '/home/tester/linux_voice_access/src'); "
            "from linux_voice_access.uinput import VirtualKeyboard; "
            "VirtualKeyboard().send_paste_chord('ctrl+s')"
        )
        ctx.g.sh_try(f"/home/tester/linux_voice_access/.venv/bin/python -c {shlex.quote(save_snippet)}")
    time.sleep(1.5)  # the save write lands before the cat
    text = ctx.g.sh_try(f"cat {KATE_FILE}")
    result["kate_file_text"] = text.strip()
    ctx.log(f"b24/editlane: kate file reads {text.strip()!r}")
    if "alpha bravo" not in text or "charlie" in text:
        ctx.fail(
            f"b24/editlane: after `{EDIT_PHRASE}` the document must read up to "
            f"'alpha bravo' with no 'charlie'; file: {text.strip()!r}"
        )

    # -- teardown ----------------------------------------------------------------
    try:
        ctx.fixture.close_all()
    except Exception as e:
        ctx.log(f"b24: TEARDOWN close_all raised {e!r}")
    ctx.g.sh_try(f"rm -rf {DIR} {KATE_FILE}")
    return finish(0 if not ctx.failed_steps else 1)
