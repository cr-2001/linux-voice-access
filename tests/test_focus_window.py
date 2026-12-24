#!/usr/bin/env python
"""tests/test_focus_window.py — the `switch to <name>` verb (VS-23): KWin's
`/WindowsRunner` answers the name, this file owns the ladder over that
answer — exactly one window raises, two or more number the pick card (or
refuse by caption on X11), none (or a bus that will not answer) refuse —
plus the current-desktop-and-activity filter, the placement probe it
needs, the pick card's spoken-number dialogue, and the `0_`-only id rule
that keeps the runner's other actions out of this lane.

Run:  <venv>/bin/python tests/test_focus_window.py   (plain script, no framework)

The DBus boundary is the runner/finder seam of `executors.run` — a fake
bus answers the exact qdbus-qt6 `--literal` shapes the 2026-12-23
kwin_wayland guest showed; no window manager, no real bus, no VM. The
overlay is a recorder installed with `executors.set_overlay`; no PySide6,
no display.
"""

from __future__ import annotations

import contextlib
import io
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import linux_voice_access.executors as ex  # noqa: E402
from linux_voice_access import decide, grammar  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
SHIPPED_MAP = REPO / "grammar" / "commands.toml"

DESKTOP = "c90f124b-a705-4f55-b309-a2aaf0672a03"
OTHER_DESKTOP = "b0000000-0000-0000-0000-000000000002"
ACTIVITY = "9efc328a-548f-42cc-82ca-50430670c144"
OTHER_ACTIVITY = "a0000000-0000-0000-0000-000000000001"


def raises_msg(exc_type: type, raiser, *call_args, **call_kwargs) -> str | None:
    """Message of the expected exception, or None when it did not raise."""
    try:
        raiser(*call_args, **call_kwargs)
    except exc_type as error:
        return str(error)
    return None


def reset() -> None:
    """Module state back to a fresh daemon: no card, Wayland gate open."""
    ex.set_overlay(None)
    ex.set_overlay_allowed(True)
    ex.set_app_aliases([])
    ex.dismiss_focus_pick("test reset")


class Cmd:
    """Duck-typed routed command, exactly the shape grammar.py hands
    executors.run."""

    def __init__(self, action: str, target: str = ""):
        self.action = action
        self.target = target
        self.in_: dict[str, str] = {}


# --- the fake bus: canned qdbus-qt6 --literal replies -------------------------


def match_entry(window_id: str, caption: str) -> str:
    """One Match entry, byte-shaped like the guest's qdbus-qt6 output."""
    return (
        f'[Argument: (sssida{{sv}}) "{window_id}", "{caption}", "icon", 30, 0.7, '
        '[Argument: a{sv} {"subtext" = [Variant(QString): "Activate running window '
        'on Desktop 1"]}]]'
    )


def match_reply(*entries: str) -> str:
    if not entries:
        return "[Argument: a(sssida{sv}) {}]"
    return "[Argument: a(sssida{sv}) {" + ", ".join(entries) + "}]"


def info_reply(desktops: tuple[str, ...] | None = None, activities: tuple[str, ...] | None = None):
    """A getWindowInfo variant map; `None` omits the key entirely, `()`
    answers the empty list (which for desktops means sticky)."""
    parts: list[str] = []
    if desktops is not None:
        listed = ", ".join(f'"{desk}"' for desk in desktops)
        parts.append(f'"desktops" = [Variant(QStringList): {{{listed}}}]')
    if activities is not None:
        listed = ", ".join(f'"{act}"' for act in activities)
        parts.append(f'"activities" = [Variant(QStringList): {{{listed}}}]')
    if not parts:
        return "[Argument: a{sv} {}]"
    return "[Argument: a{sv} {" + ", ".join(parts) + "}]"


class Bus:
    """The runner seam: answers each qdbus argv with the canned reply for
    its method and records every call. `windows` maps a window uuid
    (braced, as Match ids carry it) to the placement map reply; `entries`
    is the Match reply's entry list for any term."""

    def __init__(
        self,
        entries: tuple[str, ...] = (),
        windows: dict[str, str] | None = None,
        desktop: str = DESKTOP,
        activity: str | None = ACTIVITY,
        match_rc: int = 0,
        match_stdout: str | None = None,
        desktop_rc: int = 0,
        entries_by_term: dict[str, tuple[str, ...]] | None = None,
    ):
        self.entries = entries
        self.entries_by_term = entries_by_term or {}
        self.windows = windows or {}
        self.desktop = desktop
        self.activity = activity
        self.match_rc = match_rc
        self.match_stdout = match_stdout
        self.desktop_rc = desktop_rc
        self.match_terms: list[str] = []
        self.activated: list[str] = []
        self.runs: list[list[str]] = []
        self.calls: list[list[str]] = []

    def __call__(self, argv, **_kwargs):
        self.calls.append(list(argv))
        joined = " ".join(argv)
        if "org.kde.krunner1.Match" in joined:
            self.match_terms.append(argv[-1])
            term_entries = self.entries_by_term.get(argv[-1], self.entries)
            stdout = (
                self.match_stdout if self.match_stdout is not None else match_reply(*term_entries)
            )
            return _proc(self.match_rc, stdout)
        if "org.kde.krunner1.Run" in joined:
            self.runs.append(list(argv))
            self.activated.append(argv[-2])
            return _proc(0, "")
        if "org.kde.KWin.getWindowInfo" in joined:
            if "--literal" not in argv:
                # qdbus' compact form: the same answer, no `a{sv}` marker —
                # and the lane refuses it, exactly like the owner's real
                # bus did on 2026-12-23 until the lane asked for --literal.
                return _proc(0, "{activities = [QStringList{}], caption = [QString compact]}")
            return _proc(0, self.windows.get(argv[-1], "[Argument: a{sv} {}]"))
        if "VirtualDesktopManager" in joined:
            return _proc(self.desktop_rc, self.desktop + "\n")
        if "CurrentActivity" in joined:
            if self.activity is None:
                return _proc(1, "")
            return _proc(0, self.activity + "\n")
        raise AssertionError(f"unexpected call: {argv}")


def _proc(code: int, stdout: str):
    return type("P", (), {"returncode": code, "stdout": stdout, "stderr": ""})()


def finder_of(present: tuple[str, ...] = ("qdbus-qt6",)):
    def finder(name: str):
        return f"/usr/bin/{name}" if name in present else None

    return finder


class Overlay:
    """The overlay seam: records the pick cards it was told to draw."""

    def __init__(self, start_ok: bool = True, show_ok: bool = True):
        self.cards: list[dict] = []
        self.hides = 0
        self.start_ok = start_ok
        self.show_ok = show_ok

    def start(self) -> bool:
        return self.start_ok

    def show_pick(self, card: dict) -> bool:
        if self.show_ok:
            self.cards.append(card)
        return self.show_ok

    def hide_pick(self) -> bool:
        self.hides += 1
        return True


def focus_run(arg, bus, *, overlay=None, finder=None):
    """run() one focus_window command through the fake seams."""
    ex.set_overlay(overlay if overlay is not None else Overlay())
    return ex.run(Cmd("focus_window"), None, runner=bus, finder=finder or finder_of(), arg=arg)


def placed(window_id: str, caption: str, desktop=DESKTOP, activities=(ACTIVITY,)):
    """A Match entry plus the getWindowInfo placement that keeps it on this
    desktop — the pair every happy-path test needs."""
    return match_entry(window_id, caption), (
        window_id.removeprefix("0_"),
        info_reply(desktops=(desktop,), activities=activities),
    )


def windows_of(*pairs) -> tuple:
    """Build (entries, windows) from placed() pairs."""
    built = [pair for _entry, pair in pairs]
    return tuple(entry for entry, _ in pairs), dict(built)


# --- the ladder ----------------------------------------------------------------


def test_the_only_matching_window_is_raised_over_the_bus():
    reset()
    entries, windows = windows_of(placed("0_{konsole-uuid}", "Konsole"))
    bus = Bus(entries=entries, windows=windows)
    focus_run("konsole", bus)
    assert bus.activated == ["0_{konsole-uuid}"], "the lone match is raised"
    argv = bus.runs[0]
    assert argv[0] == "qdbus-qt6" and argv[-1] == "", (
        "Run carries BOTH string arguments — the guest proved a one-argument "
        "Run dies with 'Invalid number of parameters'"
    )


def test_the_match_call_carries_the_term_and_asks_qdbus_for_literal_output():
    reset()
    entries, windows = windows_of(placed("0_{a}", "Konsole"))
    bus = Bus(entries=entries, windows=windows)
    focus_run("firefox browser ", bus)
    assert bus.match_terms == ["firefox browser"], "the term is the argument, stripped"
    match_call = next(call for call in bus.calls if "Match" in " ".join(call))
    assert match_call[0] == "qdbus-qt6" and "--literal" in match_call, (
        "qdbus prints this reply type only with --literal"
    )
    assert "org.kde.KWin" in match_call and "/WindowsRunner" in match_call, (
        "the runner KRunner itself queries, on the same service as `kde`"
    )


def test_app_name_match_survives_our_filter_even_though_the_reply_has_no_app_name():
    reset()
    # The runner matched "konsole" against the app NAME; the reply carries
    # only the caption, which does not contain the word. It stays a
    # candidate (rank 2) — dropping it would make `switch to konsole` useless.
    entries, windows = windows_of(placed("0_{t}", "~ : bash — Konsole"))
    bus = Bus(entries=entries, windows=windows)
    focus_run("konsole", bus)
    assert bus.activated == ["0_{t}"], "a caption-less app-name hit still raises"


def test_a_unique_prefix_raises_its_window():
    reset()
    entries, windows = windows_of(placed("0_{f}", "Firefox Web Browser"))
    bus = Bus(entries=entries, windows=windows)
    focus_run("firefo", bus)
    assert bus.activated == ["0_{f}"]


def test_two_windows_answer_the_numbered_card_and_nothing_fires():
    reset()
    entries, windows = windows_of(placed("0_{a}", "Konsole"), placed("0_{b}", "Konsole — ~/src"))
    bus = Bus(entries=entries, windows=windows)
    overlay = Overlay()
    focus_run("konsole", bus, overlay=overlay)
    assert bus.activated == [], "ambiguity fires nothing"
    assert len(overlay.cards) == 1 and len(overlay.cards[0]["rows"]) == 2, (
        "one numbered card over both candidates"
    )
    assert [row["num"] for row in overlay.cards[0]["rows"]] == [1, 2]
    assert [row["text"] for row in overlay.cards[0]["rows"]] == ["Konsole", "Konsole — ~/src"]
    session = ex.focus_pick_session()
    assert session is not None and len(session.candidates) == 2, "the pick is armed"


def test_zero_candidates_refuse_by_name_and_never_run():
    reset()
    bus = Bus()  # empty array reply
    msg = raises_msg(RuntimeError, focus_run, "gimp", bus)
    assert msg is not None and "no open window matches 'gimp'" in msg
    assert bus.runs == [], "a refusal runs nothing"


def test_malformed_empty_and_non_array_replies_refuse_without_running():
    reset()
    for raw in ("", "not a dbus reply at all", "[Argument: a(qq) {}]"):
        bus = Bus(match_stdout=raw)
        msg = raises_msg(RuntimeError, focus_run, "konsole", bus)
        assert msg is not None and "no window was changed" in msg, raw
        assert bus.runs == [], raw


def test_a_bus_that_errors_refuses_without_running():
    reset()
    bus = Bus(match_rc=1)
    msg = raises_msg(RuntimeError, focus_run, "konsole", bus)
    assert msg is not None and "did not answer" in msg
    assert bus.runs == []


def test_focus_without_a_name_refuses_before_any_bus_call():
    reset()
    bus = Bus()
    msg = raises_msg(RuntimeError, focus_run, "  ", bus)
    assert msg is not None and "switch to needs a name" in msg
    assert bus.match_terms == [] and bus.runs == []


def test_only_activate_ids_survive_close_desktop_and_broken_ids():
    reset()
    entries = (
        match_entry("1_{dead}", "Konsole"),  # CloseAction — never fired here
        match_entry("8_{whatever}", "Desktop 2"),  # a desktop match
        match_entry("nodash", "Konsole-ish"),  # not even an action id
        match_entry("0_", "Konsole-empty"),  # no window id behind it
    )
    bus = Bus(entries=entries, windows={})
    msg = raises_msg(RuntimeError, focus_run, "konsole", bus)
    assert msg is not None and "no open window matches" in msg
    assert bus.runs == [], "a destructive or desktop id never reaches Run"


def test_one_window_listed_twice_arms_no_card():
    reset()
    entries, windows = windows_of(placed("0_{dup}", "Konsole"))
    # The guest showed the same window once per Match loop that hits it —
    # deduplicated, that is one candidate, not an ambiguity.
    duplicated = entries + entries
    bus = Bus(entries=duplicated, windows=windows)
    focus_run("konsole", bus)
    assert bus.activated == ["0_{dup}"], "a duplicate listing still activates"


# --- the deterministic order ----------------------------------------------------


def test_the_order_is_exact_then_prefix_then_caption_then_window_id():
    reset()
    entries = (
        match_entry("0_{z}", "Zeta"),
        match_entry("0_{m}", "Konsole Settings"),
        match_entry("0_{c}", "konsole"),
        match_entry("0_{a}", "Konsole"),
        match_entry("0_{b}", "Terminal — konsole log"),
        match_entry("0_{d}", "Konsole"),
    )
    windows = {
        f"{{{name}}}": info_reply(desktops=(DESKTOP,), activities=(ACTIVITY,))
        for name in ("z", "m", "c", "a", "b", "d")
    }
    bus = Bus(entries=entries, windows=windows)
    overlay = Overlay()
    focus_run("konsole", bus, overlay=overlay)
    rows = overlay.cards[0]["rows"]
    assert [row["text"] for row in rows] == [
        "Konsole",
        "konsole",
        "Konsole",
        "Konsole Settings",
        "Terminal — konsole log",
        "Zeta",
    ], (
        "the two exacts first (window id settles their tie), then the "
        "prefix, then the rest by caption — our order, never the runner's "
        "ranking"
    )
    ids = [candidate.window_id for candidate in ex.focus_pick_session().candidates]
    assert ids[:3] == ["0_{a}", "0_{c}", "0_{d}"], "tied exacts fall to the window id"


def test_normalized_matching_never_drops_a_word():
    reset()
    # "Firefox Web Browser" answers "firefox web browser" (exact) and
    # "firefo" (prefix); normalization removes punctuation and case, not
    # words — with two Konsole windows up, the card keeps every word of
    # both captions and the exact one leads.
    entries, windows = windows_of(
        placed("0_{fb}", "Firefox Web Browser"), placed("0_{fm}", "Firefox — ~/mail")
    )
    bus = Bus(entries=entries, windows=windows)
    overlay = Overlay()
    focus_run("firefox web browser", bus, overlay=overlay)
    rows = overlay.cards[0]["rows"]
    assert rows[0]["text"] == "Firefox Web Browser", "the full name is the exact hit"
    assert rows[1]["text"] == "Firefox — ~/mail", (
        "the other window is still a candidate — no word of a caption removes it from the list"
    )
    assert rows[0]["text"].lower().startswith("firefox"), "both stay firefox"


# --- the pick dialogue ----------------------------------------------------------


def armed_bus():
    return windows_of(
        placed("0_{one}", "Konsole"),
        placed("0_{two}", "Konsole Settings"),
        placed("0_{three}", "Terminal — konsole log"),
    )


def test_a_number_word_activates_exactly_the_window_the_card_numbered():
    reset()
    entries, windows = armed_bus()
    bus = Bus(entries=entries, windows=windows)
    overlay = Overlay()
    focus_run("konsole", bus, overlay=overlay)
    focus_run("three", bus, overlay=overlay)
    assert bus.activated == ["0_{three}"], "three addresses the third row"
    assert ex.focus_pick_session() is None, "the card came down on activation"
    assert overlay.hides == 1, "and the screen lost it"


def test_a_spoken_number_beyond_the_candidates_is_a_query_not_a_fall():
    reset()
    entries, windows = armed_bus()
    bus = Bus(entries=entries, windows=windows)
    overlay = Overlay()
    focus_run("konsole", bus, overlay=overlay)
    focus_run("seven", bus, overlay=overlay)
    assert bus.activated == [], "the seventh row does not exist; nothing fires"
    assert bus.match_terms.count("seven") == 1, "the number fell through as a fresh query"


def test_an_unanswered_card_expires_on_its_own(monkeypatch):
    reset()
    monkeypatch.setattr(ex, "FOCUS_PICK_TIMEOUT_S", 0.05)
    entries, windows = armed_bus()
    bus = Bus(entries=entries, windows=windows)
    overlay = Overlay()
    focus_run("konsole", bus, overlay=overlay)
    assert ex.focus_pick_session() is not None, "the card went up"
    deadline = time.monotonic() + 2.0
    while ex.focus_pick_session() is not None and time.monotonic() < deadline:
        time.sleep(0.02)
    assert ex.focus_pick_session() is None, "an unanswered card times out"
    assert overlay.hides == 1, "and the screen lost it"
    assert bus.activated == [], "expiring fires nothing"


def test_an_expired_card_answers_no_number(monkeypatch):
    reset()
    monkeypatch.setattr(ex, "FOCUS_PICK_TIMEOUT_S", 0.05)
    entries, windows = armed_bus()
    bus = Bus(entries=entries, windows=windows)
    overlay = Overlay()
    focus_run("konsole", bus, overlay=overlay)
    deadline = time.monotonic() + 2.0
    while ex.focus_pick_session() is not None and time.monotonic() < deadline:
        time.sleep(0.02)
    focus_run("three", bus, overlay=overlay)
    assert bus.match_terms.count("three") == 1, "the number went out as a fresh query"
    assert bus.activated == [], "the expired card answered nothing"


def test_twelve_candidates_show_the_ten_the_spoken_number_table_reaches():
    reset()
    pairs = tuple(placed(f"0_{{n{index}}}", f"Konsole {index}") for index in range(1, 13))
    entries, windows = windows_of(*pairs)
    bus = Bus(entries=entries, windows=windows)
    overlay = Overlay()
    focus_run("konsole", bus, overlay=overlay)
    rows = overlay.cards[0]["rows"]
    session = ex.focus_pick_session()
    assert [row["num"] for row in rows] == list(range(1, 11)) and len(session.candidates) == 10, (
        "the card caps at the same ten the element dialogue caps at"
    )
    listed = {candidate.window_id for candidate in session.candidates}
    assert len({f"0_{{n{number}}}" for number in range(1, 13)} - listed) == 2, (
        "two windows stay unnumbered — and unraiseable until named"
    )
    tenth = session.candidates[9].window_id
    focus_run("ten", bus, overlay=overlay)
    assert bus.activated == [tenth], "the tenth row is addressable"


def test_dismissing_the_pick_takes_the_card_down_once_and_only_once():
    reset()
    entries, windows = armed_bus()
    bus = Bus(entries=entries, windows=windows)
    overlay = Overlay()
    focus_run("konsole", bus, overlay=overlay)
    assert ex.dismiss_focus_pick("focus change") is True
    assert ex.dismiss_focus_pick("focus change") is False, "a second dismiss is a no-op"
    assert overlay.hides == 1
    focus_run("two", bus, overlay=overlay)
    assert bus.activated == [], "after the dismissal a number is a fresh query again"
    assert bus.match_terms.count("two") == 1


def test_a_card_that_will_not_draw_leaves_the_refusal_and_no_state():
    reset()
    entries, windows = armed_bus()
    bus = Bus(entries=entries, windows=windows)
    msg = raises_msg(RuntimeError, focus_run, "konsole", bus, overlay=Overlay(show_ok=False))
    assert msg is not None and "refused to draw" in msg
    assert ex.focus_pick_session() is None, "nothing is armed on a surface that refused"
    assert bus.activated == []


# --- the desktop-and-activity filter (owner ruling 2026-12-23) -------------------


def test_the_ladder_runs_on_the_filtered_set_one_here_two_elsewhere_is_no_card():
    reset()
    entries, windows = windows_of(
        placed("0_{here}", "Konsole"),
        placed("0_{there}", "Konsole — ~/src", desktop=OTHER_DESKTOP),
        placed("0_{also}", "Konsole — ~/mail", desktop=OTHER_DESKTOP),
    )
    bus = Bus(entries=entries, windows=windows)
    overlay = Overlay()
    focus_run("konsole", bus, overlay=overlay)
    assert bus.activated == ["0_{here}"], (
        "one window here and two on another desktop focuses instantly — "
        "the other desktops never reach the card"
    )
    assert overlay.cards == []


def test_a_sticky_window_stays_eligible():
    reset()
    # Sticky is KWin's EMPTY desktop set (setOnAllDesktops -> setDesktops(
    # {})): it lives on this desktop too, so it focuses.
    entries, windows = windows_of(placed("0_{sticky}", "Plasma Panel"))
    windows["{sticky}"] = info_reply(desktops=(), activities=())
    bus = Bus(entries=entries, windows=windows)
    focus_run("panel", bus)
    assert bus.activated == ["0_{sticky}"]


def test_a_minimized_window_on_this_desktop_stays_eligible():
    reset()
    # The runner lists minimized windows and placement says this one is
    # HERE; KWin's activation restores it. Nothing in the filter reads the
    # minimized flag — the point of the test is that it does not exclude.
    entries, windows = windows_of(placed("0_{min}", "Konsole"))
    bus = Bus(entries=entries, windows=windows)
    focus_run("konsole", bus)
    assert bus.activated == ["0_{min}"]


def test_a_window_restricted_to_another_activity_is_excluded():
    reset()
    entries, windows = windows_of(
        placed("0_{elsewhere}", "Konsole", activities=(OTHER_ACTIVITY,)),
        placed("0_{here}", "Konsole Settings"),
    )
    bus = Bus(entries=entries, windows=windows)
    overlay = Overlay()
    focus_run("konsole", bus, overlay=overlay)
    assert bus.activated == ["0_{here}"], "the activity-restricted window never reaches the card"
    assert overlay.cards == []


def test_an_empty_activity_list_means_every_activity_and_stays():
    reset()
    entries, windows = windows_of(placed("0_{any}", "Konsole", activities=()))
    bus = Bus(entries=entries, windows=windows)
    focus_run("konsole", bus)
    assert bus.activated == ["0_{any}"]


def test_a_window_the_activities_build_never_tagged_stays_when_current_activity_is_silent():
    reset()
    entries, windows = windows_of(placed("0_{untagged}", "Konsole", activities=()))
    bus = Bus(entries=entries, windows=windows, activity=None)
    focus_run("konsole", bus)
    assert bus.activated == ["0_{untagged}"], (
        "no ActivityManager answer only costs the windows some activity "
        "restricts — unrestricted windows still focus"
    )


def test_a_restricted_window_is_dropped_when_no_current_activity_can_be_learned():
    reset()
    entries, windows = windows_of(placed("0_{restricted}", "Konsole", activities=(ACTIVITY,)))
    bus = Bus(entries=entries, windows=windows, activity=None)
    msg = raises_msg(RuntimeError, focus_run, "konsole", bus)
    assert msg is not None and "no window on this desktop" in msg
    assert bus.runs == [], "unknown activity is never a guess to place by"


def test_filtering_everything_out_says_not_on_this_desktop_not_no_such_window():
    reset()
    entries, windows = windows_of(placed("0_{gone}", "Konsole", desktop=OTHER_DESKTOP))
    bus = Bus(entries=entries, windows=windows)
    msg = raises_msg(RuntimeError, focus_run, "konsole", bus)
    assert msg is not None and "no window on this desktop" in msg, (
        "the name matched somewhere — the refusal says WHERE it did not"
    )
    assert bus.runs == []


def test_a_vanished_window_is_not_placed_anywhere():
    reset()
    entry, _ = placed("0_{ghost}", "Konsole")
    bus = Bus(entries=(entry,), windows={})  # getWindowInfo answers the empty map
    msg = raises_msg(RuntimeError, focus_run, "konsole", bus)
    assert msg is not None and "no window on this desktop" in msg
    assert bus.runs == []


def test_a_bus_that_cannot_name_the_current_desktop_refuses_systemically():
    reset()
    entries, windows = windows_of(placed("0_{x}", "Konsole"))
    bus = Bus(entries=entries, windows=windows, desktop_rc=1)
    msg = raises_msg(RuntimeError, focus_run, "konsole", bus)
    assert msg is not None and "could not confirm which windows are on this desktop" in msg
    assert bus.runs == [], "no placement, no placement decision, no window changed"


# --- the X11 branch --------------------------------------------------------------


def test_on_x11_an_ambiguous_name_refuses_naming_three_captions_at_most():
    reset()
    ex.set_overlay_allowed(False)
    pairs = tuple(placed(f"0_{{c{number}}}", f"Konsole {number}") for number in range(1, 6))
    entries, windows = windows_of(*pairs)
    bus = Bus(entries=entries, windows=windows)
    overlay = Overlay()
    msg = raises_msg(RuntimeError, focus_run, "konsole", bus, overlay=overlay)
    assert msg is not None and "Konsole 1, Konsole 2, Konsole 3 and 2 more" in msg
    assert "Konsole 4" not in msg, "three captions at most"
    assert bus.activated == [] and overlay.cards == [], "X11 refuses: no run, no card"
    assert ex.focus_pick_session() is None


def test_on_x11_a_single_match_still_focuses():
    reset()
    ex.set_overlay_allowed(False)
    entries, windows = windows_of(placed("0_{s}", "Konsole"))
    bus = Bus(entries=entries, windows=windows)
    focus_run("konsole", bus, overlay=Overlay())
    assert bus.activated == ["0_{s}"], "single-match focus works on both stacks"


# --- routing ---------------------------------------------------------------------


def load_silenced(path: Path) -> grammar.CommandMap:
    with contextlib.redirect_stderr(io.StringIO()):
        return grammar.load_map(path)


def write_map(tmp: Path, rows: str) -> Path:
    """Synthetic map (always named commands.toml, the SUMS entry name) +
    a matching SHA256SUMS, loaded with the provenance line silenced."""
    import hashlib

    tmp.mkdir(parents=True, exist_ok=True)
    (tmp / "commands.toml").write_text(rows, encoding="utf-8")
    digest = hashlib.sha256(rows.encode("utf-8")).hexdigest()
    (tmp / "SHA256SUMS").write_text(f"{digest}  commands.toml\n", encoding="utf-8")
    return tmp / "commands.toml"


def test_an_exact_map_row_beats_the_focus_verb(tmp_path):
    cmap = load_silenced(
        write_map(
            tmp_path,
            'version = 1\n\n[[command]]\nsay = "switch to firefox"\naction = "launch"\n'
            'target = "firefox"\n\n'
            '[[command]]\nsay = "switch to"\naction = "focus_window"\nargs = true\n',
        )
    )
    fired = decide.utterance_route("switch to firefox", cmap, None)
    assert fired.command is not None and fired.command.action == "launch"
    captured = decide.utterance_route("switch to konsole", cmap, None)
    assert captured.command.action == "focus_window" and captured.arg == "konsole"


def test_the_shipped_map_keeps_switch_window_and_hands_focus_to_the_verb():
    shipped = load_silenced(SHIPPED_MAP)
    switch = decide.utterance_route("switch window", shipped, None)
    assert (switch.command.action, switch.command.target) == ("keys", "Alt+Tab"), (
        "the Alt+Tab row is untouched by the new verb"
    )
    focus_on = decide.utterance_route("focus on url bar", shipped, None)
    assert (focus_on.command.action, focus_on.command.target) == ("atspi", "focus"), (
        "the verb phrase `focus on` still routes typing, not window switching"
    )
    focus = decide.utterance_route("switch to konsole", shipped, None)
    assert focus.command.action == "focus_window" and focus.arg == "konsole"


def test_a_number_answers_the_armed_card_through_the_focus_verb_row():
    shipped = load_silenced(SHIPPED_MAP)
    routed = decide.utterance_route("three", shipped, None, focus_pick_size=lambda: 3)
    assert routed.kind == "command" and routed.command.action == "focus_window"
    assert routed.arg == "3", "the number word folds through the same table as `click`"
    assert not (routed.focus_pick_cancel or routed.focus_pick_ignore), (
        "answering the card is not a dialogue event"
    )


def test_a_number_beyond_the_shown_range_is_swallowed_and_the_card_stays():
    shipped = load_silenced(SHIPPED_MAP)
    routed = decide.utterance_route("five", shipped, None, focus_pick_size=lambda: 3)
    assert routed.kind == "focus_pick" and routed.focus_pick_ignore, (
        "no card row answers 'five' of three — swallow, do not guess, do not route"
    )
    assert routed.command is None


def test_cancel_and_escape_retire_the_card_and_fire_nothing():
    shipped = load_silenced(SHIPPED_MAP)
    for word in ("cancel", "escape", "Cancel."):
        routed = decide.utterance_route(word, shipped, None, focus_pick_size=lambda: 3)
        assert routed.kind == "focus_pick" and routed.focus_pick_cancel, word
        assert routed.command is None, "cancel never reaches a command row"


def test_any_other_utterance_under_an_armed_card_is_swallowed_not_routed():
    shipped = load_silenced(SHIPPED_MAP)
    for word in ("page down", "switch to dolphin", "hello there"):
        routed = decide.utterance_route(word, shipped, None, focus_pick_size=lambda: 3)
        assert routed.kind == "focus_pick" and routed.focus_pick_ignore, (
            f"{word!r}: while the card waits for its number nothing routes and the card stays"
        )
        assert routed.command is None


def test_a_number_without_a_focus_verb_row_is_swallowed(tmp_path):
    cmap = load_silenced(
        write_map(
            tmp_path,
            'version = 1\n\n[[command]]\nsay = "ok"\naction = "keys"\ntarget = "Return"\n',
        )
    )
    routed = decide.utterance_route("three", cmap, None, focus_pick_size=lambda: 3)
    assert routed.kind == "focus_pick" and routed.focus_pick_ignore and routed.command is None


# --- the lane's readiness and the map contract ------------------------------------


def test_available_names_the_same_tools_as_the_kde_lane():
    assert ex.available("focus_window", finder_of()) == (True, "")
    allowed, why = ex.available("focus_window", finder_of(present=()))
    assert not allowed and "qdbus" in why


def test_a_target_on_the_focus_row_is_rejected_at_load(tmp_path):
    rows = (
        'version = 1\n\n[[command]]\nsay = "switch to"\naction = "focus_window"\n'
        'target = "anything"\nargs = true\n'
    )
    message = raises_msg(ValueError, load_silenced, write_map(tmp_path, rows))
    assert message is not None and "no target" in message, "focus_window resolves at fire time"


# --- the loud line -----------------------------------------------------------------


def test_the_raised_window_is_logged_by_caption_and_id():
    reset()
    entries, windows = windows_of(placed("0_{k}", "Konsole — ~/src"))
    bus = Bus(entries=entries, windows=windows)
    captured = io.StringIO()
    with contextlib.redirect_stderr(captured):
        focus_run("konsole", bus)
    assert "focused window 'Konsole — ~/src' (id 0_{k})" in captured.getvalue(), (
        "the card's rule: the log names the raised window"
    )


def test_every_bus_call_carries_the_qdbus_tool_as_its_command():
    """Owner regression 2026-12-23: the placement call once passed the bus
    SERVICE name as argv[0], so the real subprocess died in FileNotFoundError
    for a binary named `org.kde.KWin` — and the error reporter then died
    too, hiding the cause. A kernel-honest runner that rejects any argv[0]
    the finder does not know is the stub shape that catches this class."""
    reset()
    entries, windows = windows_of(placed("0_{k}", "Konsole — ~/src"))
    bus = Bus(entries=entries, windows=windows)

    def kernel_honest_runner(argv, **kwargs):
        if argv[0] not in ex._KDE_TOOLS:
            raise FileNotFoundError(2, "No such file or directory", argv[0])
        return bus(argv, **kwargs)

    with contextlib.redirect_stderr(io.StringIO()):
        focus_run("konsole", kernel_honest_runner)
    assert bus.activated == ["0_{k}"], "the full ladder ran on kernel-honest argv"
    for call in bus.calls:
        assert call[0] in ex._KDE_TOOLS, f"argv[0] must be the qdbus binary, got {call[0]!r}"


# --- the query ladder: as-said, then joined, then the owner's alias -----------


class Row:
    """Duck-typed map row for the alias-table builder."""

    def __init__(self, say, action, target="", aliases=()):
        self.say = say
        self.action = action
        self.target = target
        self.aliases = aliases


def test_a_spaced_name_retries_joined_when_nothing_answers_as_said():
    # The owner's LibreWolf case: the runner matches literal substrings,
    # so "libre wolf" must be retried as "librewolf".
    reset()
    entries, windows = windows_of(placed("0_{lw}", "LibreWolf — Nightly"))
    bus = Bus(entries=(), entries_by_term={"librewolf": entries}, windows=windows)
    focus_run("libre wolf", bus)
    assert bus.match_terms == ["libre wolf", "librewolf"], "as-said first, joined only after a miss"
    assert bus.activated == ["0_{lw}"]


def test_a_hit_as_said_never_spends_the_joined_round():
    reset()
    entries, windows = windows_of(placed("0_{k}", "Konsole — ~/src"))
    bus = Bus(entries=entries, windows=windows)
    focus_run("kon sole", bus)  # joined "konsol" — round 1 answers, so no retry
    assert bus.match_terms == ["kon sole"]


def test_map_rows_and_config_merge_into_one_alias_table():
    # Both sources feed one table: `open <words>` launch rows (aliases
    # included) and the config's [apps].aliases on top. Verb and
    # non-launch rows carry no alias.
    reset()
    ex.set_app_aliases(
        [
            Row("open browser", "launch", "/usr/bin/firefox", aliases=("open the web",)),
            Row("switch to", "focus_window"),
            Row("open pad", "keys", "Ctrl+V"),
        ],
        {"term": "konsole"},
    )
    assert ex.app_aliases() == {
        "browser": "firefox",
        "theweb": "firefox",
        "term": "konsole",
    }


def test_the_app_alias_reaches_the_focus_lane():
    reset()
    ex.set_app_aliases([Row("open browser", "launch", "/usr/bin/firefox")])
    entries, windows = windows_of(placed("0_{k}", "New Tab — Firefox"))
    bus = Bus(entries=(), entries_by_term={"browser": (), "firefox": entries}, windows=windows)
    focus_run("browser", bus)
    assert bus.match_terms == ["browser", "firefox"], "as said, then the alias's app name"
    assert bus.activated == ["0_{k}"]


def test_a_real_window_match_beats_the_alias_round():
    reset()
    ex.set_app_aliases([Row("open browser", "launch", "firefox")])
    entries, windows = windows_of(placed("0_{b}", "Browser Settings"))
    bus = Bus(entries=entries, windows=windows)  # every term answers
    focus_run("browser", bus)
    assert bus.match_terms == ["browser"], "the alias never runs once a window answers"
    assert bus.activated == ["0_{b}"]
