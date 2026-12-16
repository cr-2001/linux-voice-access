#!/usr/bin/env python
"""The hint-label core: numbering, spoken numbers, chip placement.

Run: python tests/test_hints.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voicectl import hints  # noqa: E402

from _support import check, summary  # noqa: E402


def row(i, rect, role="push button", name=""):
    r = {"id": i, "role": role, "name": name, "actions": ["click"],
         "states": [], "path": f"frame/./{role}", "app": "a", "frame": "f"}
    if rect is not None:
        r["rect"] = list(rect)
    return r


# --- spoken numbers ---------------------------------------------------------

def test_number_to_words_spells_the_canonical_words_and_raises_outside_the_supported_range():
    check("1=one", hints.number_to_words(1) == "one")
    check("11=eleven", hints.number_to_words(11) == "eleven")
    check("21=twenty one", hints.number_to_words(21) == "twenty one")
    check("100=one hundred (no and)",
          hints.number_to_words(100) == "one hundred")
    check("102=one hundred two", hints.number_to_words(102) == "one hundred two")
    check("999=nine hundred ninety nine",
          hints.number_to_words(999) == "nine hundred ninety nine")
    bad = 0
    for n in (0, -1, 1000):
        try:
            hints.number_to_words(n)
            bad += 1
        except ValueError:
            pass
    check("out of range raises", bad == 0)


def test_words_to_number_inverts_number_to_words_for_every_number_from_1_to_999():
    bad = [n for n in range(1, 1000)
           if hints.WORDS_TO_NUMBER.get(hints.number_to_words(n)) != n]
    check("every 1..999 round-trips through the table", not bad)


def test_spoken_number_folds_written_digits_the_article_a_and_mixed_case_words_into_the_number():
    check("digits pass", hints.spoken_number("42") == 42)
    check("digits padded", hints.spoken_number("007") == 7)
    check("a -> one", hints.spoken_number("a") == 1)
    check("an -> one", hints.spoken_number("an") == 1)
    check("A upper folds", hints.spoken_number("A") == 1)
    check("words pass", hints.spoken_number("twenty one") == 21)
    check("hundred and dropped",
          hints.spoken_number("one hundred and two") == 102)
    check("case and spaces", hints.spoken_number("  Twenty   One ") == 21)


def test_spoken_number_returns_none_for_every_input_that_is_not_one_number_from_1_to_999():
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


def ten_taggable_rows():
    """Ten distinct 40x20 rects along one line: a walk that numbers 1..10."""
    return [row(i + 1, [100 + i * 50, 300, 40, 20]) for i in range(10)]


def test_build_tags_skips_rows_without_a_usable_rect_and_numbers_the_rest_in_walk_order():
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


def test_build_tags_drops_a_rect_nested_inside_another_rect_so_the_ancestor_keeps_the_tag():
    rows = [row(1, [100, 100, 200, 100]), row(2, [120, 120, 40, 40])]
    tags = hints.build_tags(rows, visible_box=BOX)
    check("nested rect keeps ancestor", [t.node_id for t in tags] == [1])
    check("ancestor keeps number 1", tags[0].num == 1)


def test_a_cap_of_four_truncates_a_ten_row_walk_to_four_tags():
    check("cap truncates", len(hints.build_tags(ten_taggable_rows(), cap=4,
                                                visible_box=BOX)) == 4)


def test_names_mode_still_numbers_every_tag_in_walk_order():
    names = hints.build_tags(ten_taggable_rows(), mode="names",
                             visible_box=BOX)
    check("names mode: num still assigned",
          [t.num for t in names] == list(range(1, 11)))


def test_names_mode_labels_each_tag_with_the_element_accessible_name():
    rows_named = [row(1, [100, 300, 40, 20], name="Save"),
                  row(2, [200, 300, 40, 20], name="Cancel")]
    names = hints.build_tags(rows_named, mode="names", visible_box=BOX)
    check("names mode label = accessible name",
          [t.label for t in names] == ["Save", "Cancel"])


def test_chip_positions_place_a_chip_on_its_rect_and_step_colliding_chips_down_one_chip_height():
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


def test_build_tags_drops_rows_whose_chips_cannot_fit_inside_the_visible_box_before_numbering():
    # De-overlap must not push a chip below the visible box: a row whose
    # chip cannot fit drops before numbering, so numbering stays contiguous.
    box = (0, 0, 200, 60)
    # x steps of 4 keep the rects distinct (fully nested rects are deduped
    # by the containment rule) but far too close for chips: every placement
    # after the first collides.
    rows = [row(i + 1, [10 + 4 * i, 10, 60, 40]) for i in range(6)]
    tags = hints.build_tags(rows, visible_box=box)
    check("only chips that fit inside the box are kept", len(tags) == 2)
    check("numbering stays contiguous", [t.num for t in tags] == [1, 2])
    ys = [c["y"] for c in hints.chips(tags)]
    check("no chip is painted below the visible box",
          all(y + hints.CHIP_H <= 60 for y in ys))
    check("the first chip sits ON its rect", ys == [10, 34])


def test_chips_emits_only_the_num_label_x_and_y_keys_per_tag():
    rows = [row(1, [100, 100, 40, 20], name="OK")]
    payload = hints.chips(hints.build_tags(rows, visible_box=BOX))
    check("payload keys", payload == [
        {"num": 1, "label": "1", "x": 100, "y": 100}])


for _test in (test_number_to_words_spells_the_canonical_words_and_raises_outside_the_supported_range,
              test_words_to_number_inverts_number_to_words_for_every_number_from_1_to_999,
              test_spoken_number_folds_written_digits_the_article_a_and_mixed_case_words_into_the_number,
              test_spoken_number_returns_none_for_every_input_that_is_not_one_number_from_1_to_999,
              test_build_tags_skips_rows_without_a_usable_rect_and_numbers_the_rest_in_walk_order,
              test_build_tags_drops_a_rect_nested_inside_another_rect_so_the_ancestor_keeps_the_tag,
              test_a_cap_of_four_truncates_a_ten_row_walk_to_four_tags,
              test_names_mode_still_numbers_every_tag_in_walk_order,
              test_names_mode_labels_each_tag_with_the_element_accessible_name,
              test_chip_positions_place_a_chip_on_its_rect_and_step_colliding_chips_down_one_chip_height,
              test_build_tags_drops_rows_whose_chips_cannot_fit_inside_the_visible_box_before_numbering,
              test_chips_emits_only_the_num_label_x_and_y_keys_per_tag):
    print(f"--- {_test.__name__}")
    _test()

summary()
