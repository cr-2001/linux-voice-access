#!/usr/bin/env python
"""tests/test_hints.py — the hint-label core (VS-8): numbering, spoken
numbers, chip placement.

Run:  <venv>/bin/python tests/test_hints.py   (plain script, no framework)

`voicectl.hints` holds every decision of the hint pipeline that does not need
a display or an accessibility bus: which walk rows become tags, what number
they carry, how a spoken number decodes back to one, and where chips land.
Decision-22 makes the refusal behavior load-bearing (a wrong click is worse
than a no-op), so the None answers get as many checks as the decoded ones.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voicectl import hints  # noqa: E402

FAILS: list[str] = []


def check(name: str, cond: bool) -> None:
    if not cond:
        FAILS.append(name)
    print(f"  {'ok' if cond else 'FAIL'}  {name}")


def row(i, rect, role="push button", name=""):
    r = {"id": i, "role": role, "name": name, "actions": ["click"],
         "states": [], "path": f"frame/./{role}", "app": "a", "frame": "f"}
    if rect is not None:
        r["rect"] = list(rect)
    return r


# --- spoken numbers ---------------------------------------------------------

def t_number_words_canonical():
    check("1=one", hints.number_words(1) == "one")
    check("11=eleven", hints.number_words(11) == "eleven")
    check("21=twenty one", hints.number_words(21) == "twenty one")
    check("100=one hundred (no and)",
          hints.number_words(100) == "one hundred")
    check("102=one hundred two", hints.number_words(102) == "one hundred two")
    check("999=nine hundred ninety nine",
          hints.number_words(999) == "nine hundred ninety nine")
    bad = 0
    for n in (0, -1, 1000):
        try:
            hints.number_words(n)
            bad += 1
        except ValueError:
            pass
    check("out of range raises", bad == 0)


def t_words_inverse_exact():
    bad = [n for n in range(1, 1000)
           if hints.WORDS_TO_NUMBER.get(hints.number_words(n)) != n]
    check("every 1..999 round-trips through the table", not bad)


def t_spoken_number_folds():
    check("digits pass", hints.spoken_number("42") == 42)
    check("digits padded", hints.spoken_number("007") == 7)
    check("a -> one", hints.spoken_number("a") == 1)
    check("an -> one", hints.spoken_number("an") == 1)
    check("A upper folds", hints.spoken_number("A") == 1)
    check("words pass", hints.spoken_number("twenty one") == 21)
    check("hundred and dropped",
          hints.spoken_number("one hundred and two") == 102)
    check("case and spaces", hints.spoken_number("  Twenty   One ") == 21)


def t_spoken_number_refuses():
    check("empty", hints.spoken_number("") is None)
    check("zero refused", hints.spoken_number("0") is None)
    check("over 999 refused", hints.spoken_number("1000") is None)
    check("word out of range refused",
          hints.spoken_number("one thousand") is None)
    check("unknown word", hints.spoken_number("blue") is None)
    check("digit-by-digit not folded", hints.spoken_number("two two") is None)
    check("mixed", hints.spoken_number("2 one") is None)
    check("hundred without leader", hints.spoken_number("hundred") is None)
    check("only-and refused", hints.spoken_number("and") is None)


# --- rows -> tags -----------------------------------------------------------

BOX = (0, 0, 1280, 800)


def t_build_tags_skips_and_numbers():
    rows = [row(1, [0, 0, 1280, 24], role="menu", name="Menubar"),
            row(2, [100, 200, 80, 30], name="OK"),
            row(2, [100, 200, 80, 30], name="same"),        # identical rect
            row(4, [400, 30, 200, 20], role="link", name="l"),
            row(5, None, name="no rect"),
            row(6, [10, 900, 40, 20]),                        # off-screen y
            row(7, [600, 780, 100, 30])]                     # crosses bottom
    tags = hints.build_tags(rows, visible_box=BOX)
    check("menu-at-y=0 ghost skipped", 1 not in [t.node_id for t in tags])
    check("no-rect row skipped", 5 not in [t.node_id for t in tags])
    check("off-box row dropped", 6 not in [t.node_id for t in tags])
    check("walk order numbers", [t.num for t in tags] == [1, 2, 3])
    check("node ids kept", [t.node_id for t in tags] == [2, 4, 7])
    check("labels are the numbers", [t.label for t in tags] == ["1", "2", "3"])
    check("rect clamped to box",
          (tags[-1].y, tags[-1].h) == (780, 20))


def t_nested_rect_deduped():
    rows = [row(1, [100, 100, 200, 100]), row(2, [120, 120, 40, 40])]
    tags = hints.build_tags(rows, visible_box=BOX)
    check("nested rect keeps ancestor", [t.node_id for t in tags] == [1])
    check("ancestor keeps number 1", tags[0].num == 1)


def t_cap_and_mode():
    rows = [row(i + 1, [100 + i * 50, 300, 40, 20]) for i in range(10)]
    check("cap truncates", len(hints.build_tags(rows, cap=4,
                                                visible_box=BOX)) == 4)
    names = hints.build_tags(rows, mode="names", visible_box=BOX)
    check("names mode: num still assigned",
          [t.num for t in names] == list(range(1, 11)))
    rows_named = [row(1, [100, 300, 40, 20], name="Save"),
                  row(2, [200, 300, 40, 20], name="Cancel")]
    names = hints.build_tags(rows_named, mode="names", visible_box=BOX)
    check("names mode label = accessible name",
          [t.label for t in names] == ["Save", "Cancel"])


def t_chip_positions_chain():
    rows = [row(1, [100, 100, 40, 20]), row(2, [105, 102, 40, 20])]
    tags = hints.build_tags(rows, visible_box=BOX)
    pos = hints.chip_positions(tags)
    check("chip sits ON its rect: top-left inside (VS-78 owner ruling)",
          pos[0] == (100, 100))
    check("colliding chip steps down one chip height",
          pos[1] == (105, 126))
    shifted = (300, 200, 800, 400)
    edge = hints.build_tags([row(1, [300, 200, 41, 26])],
                            visible_box=shifted)
    check("a rect at a translated box top keeps its chip inside the box, "
          "not in the title-bar band above the client",
          hints.chips(edge)[0]["y"] == 200)


def t_chip_placement_stays_in_box():
    # VS-78 (owner capture, kwin_wayland): the greedy de-overlap descent
    # walked colliding chips down past the bottom of the screen — numbers
    # the speaker can neither see nor aim at (a phantom wall pushed the tab
    # chips off the desktop entirely). A row whose chip cannot fit inside
    # the visible box drops before numbering, and numbering stays
    # contiguous.
    box = (0, 0, 200, 60)
    # x steps of 4 keep the rects distinct (a fully nested rect is deduped
    # by the containment rule, which is a different feature) but far too
    # close for chips: every placement after the first collides.
    rows = [row(i + 1, [10 + 4 * i, 10, 60, 40]) for i in range(6)]
    tags = hints.build_tags(rows, visible_box=box)
    check("only chips that fit inside the box are kept", len(tags) == 2)
    check("numbering stays contiguous", [t.num for t in tags] == [1, 2])
    ys = [c["y"] for c in hints.chips(tags)]
    check("no chip is painted below the visible box",
          all(y + hints.CHIP_H <= 60 for y in ys))
    check("the first chip sits ON its rect", ys == [10, 34])


def t_chips_payload():
    rows = [row(1, [100, 100, 40, 20], name="OK")]
    payload = hints.chips(hints.build_tags(rows, visible_box=BOX))
    check("payload keys", payload == [
        {"num": 1, "label": "1", "x": 100, "y": 100}])


for _test in (t_number_words_canonical, t_words_inverse_exact,
              t_spoken_number_folds, t_spoken_number_refuses,
              t_build_tags_skips_and_numbers, t_nested_rect_deduped,
              t_cap_and_mode, t_chip_positions_chain,
              t_chip_placement_stays_in_box, t_chips_payload):
    print(f"--- {_test.__name__}")
    _test()

if FAILS:
    print(f"\n{len(FAILS)} CHECK(S) FAILED:")
    for name in FAILS:
        print(f"  - {name}")
    raise SystemExit(1)
print("\nALL CHECKS PASSED")
