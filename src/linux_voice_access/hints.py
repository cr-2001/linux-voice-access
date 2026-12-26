"""hints.py — the hint-label core: rows in, chips out. Pure functions only.

No daemon imports, no I/O: `build_tags` turns the `interactive` walk rows that
`linux_voice_access.atspi_host` answers (every wire row carries its rect) into placed, numbered
`Tag`s; `OverlayHelper` renders their `chips()` payload; `spoken_number` decodes
what the user said back into the number on a chip. Keeping the whole decision
surface here means the numbering, the spoken-number folding and the chip
placement all get tested without a display (tests/test_hints.py) — the daemon
just wires them up.

Rulings this encodes:
  - digit hints, never letter codes; both `show numbers` and `show names`;
  - the spoken number accepts digit transcriptions, folds "a"/"an" -> one and
    drops "and", and refuses anything else rather than guessing;
  - a count cap is a walk budget, not a legibility ceiling — the cap that
    lands here truncates the walk order, nothing more.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TypedDict

#: Chip box the overlay draws; the anchor and the de-overlap chain both use it.
CHIP_W = 36
CHIP_H = 24
_RECT_FIELDS = 4  # a row rect is (x, y, w, h)
_MIN_VISIBLE_PX = 8  # on-screen sliver thinner than this counts as off-screen
_TWO_DIGIT_CEILING = 100  # number_to_words: tens arithmetic below this

#: The largest hint number the spoken-number table knows. A walk cap above
#: this only means some numbers were never tagged — it never breaks decoding.
MAX_NUMBER = 999


# ---------------------------------------------------------------------------
# spoken numbers


def number_to_words(number: int) -> str:
    """Canonical words for 1..999: "one hundred two" — no commas, no "and",
    a single space between words. The words_to_number table is the exact
    inverse of this, so the two cannot drift apart."""
    if not 1 <= number <= MAX_NUMBER:
        raise ValueError(f"number_to_words: {number} outside 1..999")
    ones = [
        "one",
        "two",
        "three",
        "four",
        "five",
        "six",
        "seven",
        "eight",
        "nine",
        "ten",
        "eleven",
        "twelve",
        "thirteen",
        "fourteen",
        "fifteen",
        "sixteen",
        "seventeen",
        "eighteen",
        "nineteen",
    ]
    tens = ["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
    if number <= len(ones):  # the ones table spells one..nineteen
        return ones[number - 1]
    if number < _TWO_DIGIT_CEILING:
        tens_digit, remainder = divmod(number, 10)
        return tens[tens_digit - 2] + ("" if remainder == 0 else " " + ones[remainder - 1])
    hundreds_digit, remainder = divmod(number, 100)
    return (
        ones[hundreds_digit - 1]
        + " hundred"
        + ("" if remainder == 0 else " " + number_to_words(remainder))
    )


#: "twenty one" -> 21 for every 1..999; built from number_to_words so the table
#: and the canonical spelling are one source.
def _number_table() -> dict[str, int]:
    table = {}
    for number in range(1, MAX_NUMBER + 1):
        table.setdefault(number_to_words(number), number)
    return table


WORDS_TO_NUMBER: dict[str, int] = _number_table()


def spoken_number(arg: str) -> int | None:
    """Decode the words after `click` into a hint number, or None to refuse.

    - bare digits ("42", the STT sometimes transcribing digits) are accepted;
    - "a" / "an" fold to one ("click a" is "click one");
    - a stray "and" ("one hundred and two") is dropped;
    - anything else — an unknown word, an out-of-range number, mixed digits
      and words — answers None. Guessing is forbidden: a wrong click on a
      destructive button is worse than a no-op."""
    words = str(arg).strip().lower().split()
    if not words:
        return None
    joined = " ".join(words)
    if joined.isdigit():
        number = int(joined)
        return number if 1 <= number <= MAX_NUMBER else None
    if all(word.isdigit() for word in words):
        # "two two" style digit-by-digit transcriptions are not folded —
        # "two two" is ambiguous between 22 and two separate numbers.
        return None
    words = ["one" if word in ("a", "an") else word for word in words]
    words = [word for word in words if word != "and"]
    if not words:
        return None
    return WORDS_TO_NUMBER.get(" ".join(words))


# ---------------------------------------------------------------------------
# rows -> tags


@dataclass(frozen=True)
class Tag:
    """One hint: `label` is what the chip shows (the number in numbers mode,
    the accessible name in names mode), `rect_x/rect_y/rect_w/rect_h` the
    element's rect the chip anchors to, `node_id` the atspi_host handle to
    activate on a hit,
    `bottom` the visible-box floor the chip's de-overlap descent may not
    leave (None = unbounded, a tag built without a box)."""

    label: str
    num: int
    rect_x: int
    rect_y: int
    rect_w: int
    rect_h: int
    node_id: int
    bottom: int | None = None


class HintRow(TypedDict):
    """One walk row handed to `build_tags`: the `atspi_host` handle (`id`),
    the element's `role` and `name`, and the (x, y, w, h) extents `rect` the
    chip anchors to (None for an element the walk could not place)."""

    id: int
    role: str
    name: str
    rect: list[int] | None


def _rect_contains_rect(outer: tuple[int, int, int, int], inner: tuple[int, int, int, int]) -> bool:
    outer_x, outer_y, outer_w, outer_h = outer
    inner_x, inner_y, inner_w, inner_h = inner
    return (
        outer_x <= inner_x
        and outer_y <= inner_y
        and outer_x + outer_w >= inner_x + inner_w
        and outer_y + outer_h >= inner_y + inner_h
    )


def _first_free_chip_position(
    placed: list[tuple[int, int]], start_x: int, start_y: int, bottom: int | None
) -> tuple[int, int] | None:
    # A `bottom` (visible box floor) bounds the descent: no room returns None
    # and the caller drops the row, because a phantom row would push the real
    # chips past the bottom of the screen.
    chip_x, chip_y = start_x, start_y
    while any(
        abs(chip_x - placed_x) < CHIP_W and abs(chip_y - placed_y) < CHIP_H
        for placed_x, placed_y in placed
    ):
        chip_y += CHIP_H
        if bottom is not None and chip_y + CHIP_H > bottom:
            return None
    return chip_x, chip_y


def build_tags(
    rows: list[HintRow],
    *,
    mode: str = "numbers",
    cap: int = 40,
    visible_box: tuple[int, int, int, int] | None = None,
) -> list[Tag]:
    """Turn walk rows (with `rect`) into numbered, placed tags.

    In walk order: skip a row with no usable rect; skip a menu bar row whose y
    is the window's top — screen y 0, or the `visible_box` top when a
    translated walk moved the window origin — because Firefox's hidden
    GTK menubar tags there and would
    eat tag one; clamp a row's rect to `visible_box` and drop it when less
    than 8 px of it survive (a clipped sliver is not clickable-adjacent);
    drop a row whose rect is contained in an earlier kept row's rect — the
    actionable ancestor keeps the number, so a button inside its own frame
    does not split one visual element across two numbers; drop a row whose
    chip finds no slot inside the box (_first_free_chip_position). Then number what
    is left 1..N (walk order), cut at `cap`, and anchor each chip per
    _first_free_chip_position."""
    kept: list[tuple[int, int, int, int]] = []
    placed: list[tuple[int, int]] = []
    tags: list[Tag] = []
    # The menu skip follows the WINDOW origin, not the screen's y=0: the
    # hidden GTK menubar ghosts anchor at the frame's rect origin,
    # and a translated walk puts that origin wherever KWin placed the window
    # (visible_box top). Without a box the old screen-top rule stands.
    menu_top = visible_box[1] if visible_box is not None else 0
    floor = visible_box[1] + visible_box[3] if visible_box is not None else None
    for row in rows:
        rect = row.get("rect")
        if not rect or len(rect) != _RECT_FIELDS:
            continue
        row_x, row_y, row_w, row_h = rect
        if row_w <= 0 or row_h <= 0:
            continue
        if row.get("role") == "menu" and row_y == menu_top:
            continue
        if visible_box is not None:
            box_x, box_y, box_w, box_h = visible_box
            clamped_x = max(row_x, box_x)
            clamped_y = max(row_y, box_y)
            clamped_w = min(row_x + row_w, box_x + box_w) - clamped_x
            clamped_h = min(row_y + row_h, box_y + box_h) - clamped_y
            if clamped_w < _MIN_VISIBLE_PX or clamped_h < _MIN_VISIBLE_PX:
                continue
            row_x, row_y, row_w, row_h = clamped_x, clamped_y, clamped_w, clamped_h
        if any(_rect_contains_rect(kept_rect, (row_x, row_y, row_w, row_h)) for kept_rect in kept):
            continue
        slot = _first_free_chip_position(placed, row_x, row_y, floor)
        if slot is None:
            continue
        kept.append((row_x, row_y, row_w, row_h))
        placed.append(slot)
        num = len(kept)
        if num > cap:
            break
        label = str(row.get("name") or row.get("id", ""))[:48] if mode == "names" else str(num)
        tags.append(
            Tag(
                label=label,
                num=num,
                rect_x=row_x,
                rect_y=row_y,
                rect_w=row_w,
                rect_h=row_h,
                node_id=int(row.get("id", 0)),
                bottom=floor,
            )
        )
    return tags


def chip_positions(tags: list[Tag]) -> list[tuple[int, int] | None]:
    """Final chip (x, y) per tag, walk order, with the greedy de-overlap
    of _first_free_chip_position: top-left inside the rect, stepping down while the slot
    stays above the tag's box floor (a tag built without a box descends
    unbounded). A tag whose floor leaves no room gets None — build_tags
    drops those rows before numbering, so None only appears when loose
    tags are handed in directly."""
    placed: list[tuple[int, int]] = []
    out: list[tuple[int, int] | None] = []
    for tag in tags:
        slot = _first_free_chip_position(placed, tag.rect_x, tag.rect_y, tag.bottom)
        if slot is not None:
            placed.append(slot)
        out.append(slot)
    return out


def chips(tags: list[Tag]) -> list[dict[str, object]]:
    """The overlay payload: {"num","label","x","y"} per chip, walk order.
    `num` travels with the label so the overlay (and a test) can pair what
    was drawn with the tag the daemon will activate."""
    return [
        {"num": tag.num, "label": tag.label, "x": chip_x, "y": chip_y}
        for tag, slot in zip(tags, chip_positions(tags), strict=True)
        if slot is not None and (chip_x := slot[0]) is not None and (chip_y := slot[1]) is not None
    ]
