"""hints.py — the hint-label core (VS-8): rows in, chips out. Pure functions only.

No daemon imports, no I/O: `build_tags` turns the `interactive` walk rows that
`voicectl.atspi_host` answers (with `with_rect: true`) into placed, numbered
`Tag`s; `OverlayHelper` renders their `chips()` payload; `spoken_number` decodes
what the user said back into the number on a chip. Keeping the whole decision
surface here means the numbering, the spoken-number folding and the chip
placement all get tested without a display (tests/test_hints.py) — the daemon
just wires them up.

Decision-22 rulings this encodes:
  - digit hints, never letter codes; both `show numbers` and `show names`;
  - the spoken number accepts digit transcriptions, folds "a"/"an" -> one and
    drops "and", and refuses anything else rather than guessing;
  - a count cap is a walk budget, not a legibility ceiling — the cap that
    lands here truncates the walk order, nothing more.
"""
from __future__ import annotations

from dataclasses import dataclass

#: Chip box the overlay draws; the anchor and the de-overlap chain both use it.
CHIP_W = 36
CHIP_H = 24

#: The largest hint number the spoken-number table knows. A walk cap above
#: this only means some numbers were never tagged — it never breaks decoding.
MAX_NUMBER = 999


# ---------------------------------------------------------------------------
# spoken numbers (decision-22)


def number_words(n: int) -> str:
    """Canonical words for 1..999: "one hundred two" — no commas, no "and",
    a single space between words. The words_to_number table is the exact
    inverse of this, so the two cannot drift apart."""
    if not 1 <= n <= 999:
        raise ValueError(f"number_words: {n} outside 1..999")
    ones = ("one two three four five six seven eight nine ten eleven twelve "
            "thirteen fourteen fifteen sixteen seventeen eighteen nineteen").split()
    tens = ("twenty thirty forty fifty sixty seventy eighty ninety").split()
    if n < 20:
        return ones[n - 1]
    if n < 100:
        t, r = divmod(n, 10)
        return tens[t - 2] + ("" if r == 0 else " " + ones[r - 1])
    h, r = divmod(n, 100)
    return ones[h - 1] + " hundred" + ("" if r == 0 else " " + number_words(r))


#: "twenty one" -> 21 for every 1..999; built from number_words so the table
#: and the canonical spelling are one source.
def _number_table() -> dict[str, int]:
    table = {}
    for n in range(1, MAX_NUMBER + 1):
        table.setdefault(number_words(n), n)
    return table


WORDS_TO_NUMBER: dict[str, int] = _number_table()


def spoken_number(arg: str) -> int | None:
    """Decode the words after `click` into a hint number, or None to refuse.

    - bare digits ("42", the STT sometimes transcribing digits) are accepted;
    - "a" / "an" fold to one (decision-22: "click a" is "click one");
    - a stray "and" ("one hundred and two") is dropped;
    - anything else — an unknown word, an out-of-range number, mixed digits
      and words — answers None. Guessing is forbidden: a wrong click on a
      destructive button is worse than a no-op."""
    words = str(arg).strip().lower().split()
    if not words:
        return None
    joined = " ".join(words)
    if joined.isdigit():
        n = int(joined)
        return n if 1 <= n <= MAX_NUMBER else None
    if all(w.isdigit() for w in words):
        # "two two" style digit-by-digit transcriptions are not folded —
        # "two two" is ambiguous between 22 and two separate numbers.
        return None
    words = ["one" if w in ("a", "an") else w for w in words]
    words = [w for w in words if w != "and"]
    if not words:
        return None
    return WORDS_TO_NUMBER.get(" ".join(words))


# ---------------------------------------------------------------------------
# rows -> tags


@dataclass(frozen=True)
class Tag:
    """One hint: `label` is what the chip shows (the number in numbers mode,
    the accessible name in names mode), `x/y/w/h` the element's rect the chip
    anchors to, `node_id` the atspi_host handle to activate on a hit,
    `bottom` the visible-box floor the chip's de-overlap descent may not
    leave (None = unbounded, a tag built without a box)."""
    label: str
    num: int | None
    x: int
    y: int
    w: int
    h: int
    node_id: int
    bottom: int | None = None


def _contains(a: tuple, b: tuple) -> bool:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return (ax <= bx and ay <= by
            and ax + aw >= bx + bw and ay + ah >= by + bh)


def _free_slot(placed: list[tuple[int, int]], x: int, y: int,
               bottom: int | None) -> tuple[int, int] | None:
    """The greedy chip slot (VS-78 owner design): the chip sits at the
    top-left INSIDE the element's rect — the number belongs on the thing —
    and steps down one chip height at a time until it clears every already
    placed chip. With a `bottom` (the visible box floor) a slot must fit
    inside it: no room returns None, and the caller drops the row instead
    of painting a number the speaker cannot see (the kwin_wayland capture:
    phantom rows pushed the descent — and with it the real tab chips —
    past the bottom of the screen)."""
    cx, cy = x, y
    while any(abs(cx - px) < CHIP_W and abs(cy - py) < CHIP_H
              for px, py in placed):
        cy += CHIP_H
        if bottom is not None and cy + CHIP_H > bottom:
            return None
    return cx, cy


def build_tags(rows: list[dict], *, mode: str = "numbers", cap: int = 40,
               visible_box: tuple[int, int, int, int] | None = None) -> list[Tag]:
    """Turn walk rows (with `rect`) into numbered, placed tags.

    In walk order: skip a row with no usable rect; skip a menu bar row whose y
    is the window's top — screen y 0, or the `visible_box` top when a
    translated walk moved the window origin (VS-8) — because Firefox's hidden
    GTK menubar tags there (VS-8.2 finding) and would
    eat tag one; clamp a row's rect to `visible_box` and drop it when less
    than 8 px of it survive (a clipped sliver is not clickable-adjacent);
    drop a row whose rect is contained in an earlier kept row's rect — the
    actionable ancestor keeps the number, so a button inside its own frame
    does not split one visual element across two numbers; drop a row whose
    chip finds no slot inside the box (_free_slot, VS-78). Then number what
    is left 1..N (walk order), cut at `cap`, and anchor each chip per
    _free_slot."""
    kept: list[tuple[int, int, int, int]] = []
    placed: list[tuple[int, int]] = []
    tags: list[Tag] = []
    # The menu skip follows the WINDOW origin, not the screen's y=0: the
    # hidden GTK menubar ghosts anchor at the frame's rect origin (VS-8.2),
    # and a translated walk puts that origin wherever KWin placed the window
    # (visible_box top). Without a box the old screen-top rule stands.
    menu_top = visible_box[1] if visible_box is not None else 0
    floor = (visible_box[1] + visible_box[3]
             if visible_box is not None else None)
    for row in rows:
        rect = row.get("rect")
        if not rect or len(rect) != 4:
            continue
        x, y, w, h = rect
        if w <= 0 or h <= 0:
            continue
        if row.get("role") == "menu" and y == menu_top:
            continue
        if visible_box is not None:
            vx, vy, vw, vh = visible_box
            nx = max(x, vx)
            ny = max(y, vy)
            nw = min(x + w, vx + vw) - nx
            nh = min(y + h, vy + vh) - ny
            if nw < 8 or nh < 8:
                continue
            x, y, w, h = nx, ny, nw, nh
        if any(_contains(k, (x, y, w, h)) for k in kept):
            continue
        slot = _free_slot(placed, x, y, floor)
        if slot is None:
            continue
        kept.append((x, y, w, h))
        placed.append(slot)
        num = len(kept)
        if num > cap:
            break
        if mode == "names":
            label = str(row.get("name") or row.get("id", ""))[:48]
        else:
            label = str(num)
        tags.append(Tag(label=label, num=num, x=x, y=y, w=w, h=h,
                        node_id=int(row.get("id", 0)), bottom=floor))
    return tags


def chip_positions(tags: list[Tag]) -> list[tuple[int, int] | None]:
    """Final chip (x, y) per tag, walk order, with the greedy de-overlap
    of _free_slot: top-left inside the rect, stepping down while the slot
    stays above the tag's box floor (a tag built without a box descends
    unbounded). A tag whose floor leaves no room gets None — build_tags
    drops those rows before numbering, so None only appears when loose
    tags are handed in directly."""
    placed: list[tuple[int, int]] = []
    out: list[tuple[int, int] | None] = []
    for t in tags:
        slot = _free_slot(placed, t.x, t.y, t.bottom)
        if slot is not None:
            placed.append(slot)
        out.append(slot)
    return out


def chips(tags: list[Tag]) -> list[dict]:
    """The overlay payload: {"num","label","x","y"} per chip, walk order.
    `num` travels with the label so the overlay (and a test) can pair what
    was drawn with the tag the daemon will activate."""
    return [{"num": t.num, "label": t.label, "x": cx, "y": cy}
            for t, slot in zip(tags, chip_positions(tags))
            if slot is not None and (cx := slot[0]) is not None
            and (cy := slot[1]) is not None]
