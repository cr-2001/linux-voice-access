#!/usr/bin/env python
"""The paste chord path: parse, per-app chords, event order, clipboards.

Run: python tests/test_paste.py (fakes stand in for XTEST, xclip, wl-copy).
"""

from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linux_voice_access import text
from linux_voice_access.daemon import exec_paste_keys


class FakeController:
    """Records the event sequence _send_chord produces (keymod=None sends
    the canonical modifier names as plain strings — that is the seam)."""

    def __init__(self, tap_raises: bool = False) -> None:
        self.events: list[str] = []
        self.tap_raises = tap_raises

    def press(self, key) -> None:
        self.events.append(f"press {key}")

    def tap(self, key) -> None:
        self.events.append(f"tap {key}")
        if self.tap_raises:
            raise RuntimeError("tap failed")

    def release(self, key) -> None:
        self.events.append(f"release {key}")


def raises(fn, *a, **kw) -> bool:
    try:
        fn(*a, **kw)
        return False
    except ValueError:
        return True


# --- 1. parse_chord ---------------------------------------------------------


def test_parse_chord_folds_modifiers_to_canonical_form_and_raises_on_malformed_chords():
    assert text.parse_chord("ctrl+v") == (("ctrl",), "v"), "ctrl+v canonical"
    assert text.parse_chord(" Ctrl + Shift + V ") == (("ctrl", "shift"), "v"), (
        "case/whitespace tolerated"
    )
    assert text.parse_chord("shift+ctrl+v") == (("ctrl", "shift"), "v"), "canonical mod order"
    assert text.parse_chord("ctrl+ctrl+v") == (("ctrl",), "v"), "duplicate mods folded"
    assert text.parse_chord("shift+insert") == (("shift",), "insert"), "named key token"
    assert text.parse_chord("win+v") == (("meta",), "v"), "win folds into meta"
    assert text.parse_chord("v") == ((), "v"), "zero mods allowed"
    assert raises(text.parse_chord, ""), "empty raises"
    assert raises(text.parse_chord, "ctrl++v"), "empty token raises"
    assert raises(text.parse_chord, "ctrl+"), "trailing + raises"
    assert raises(text.parse_chord, "ctrl+shift"), "modifier-only raises"
    assert raises(text.parse_chord, "hyper+v"), "unknown modifier raises"
    assert raises(text.parse_chord, "ctrl+v+x"), "two keys raise"
    assert raises(text.parse_chord, "ctrl+va-l"), "garbage key raises"


# --- 2. chord_for_app -------------------------------------------------------


def test_chord_for_app_returns_the_per_class_override_and_keeps_the_global_default_for_unknown_classes():
    assert text.chord_for_app("konsole") == "ctrl+shift+v", "built-in konsole override"
    assert text.chord_for_app("Konsole") == "ctrl+shift+v", "class matched case-insensitively"
    assert text.chord_for_app("kate") == "ctrl+v", "known-default app keeps global"
    assert text.chord_for_app("gimp") == "ctrl+v", "unknown app keeps global"
    assert text.chord_for_app(None) == "ctrl+v", "no class keeps global"
    assert text.chord_for_app("kitty", "ctrl+v", {"kitty": "ctrl+shift+v"}) == "ctrl+shift+v", (
        "custom table respected"
    )
    assert text.chord_for_app("gimp", "ctrl+y", {}) == "ctrl+y", "custom global default used"


# --- 3. _send_chord sequence ------------------------------------------------


def test_send_chord_presses_modifiers_taps_the_key_and_releases_modifiers_even_when_the_tap_fails():
    f = FakeController()
    text._send_chord(*text.parse_chord("ctrl+shift+v"), controller=f)
    assert f.events == ["press ctrl", "press shift", "tap v", "release shift", "release ctrl"], (
        "full sequence"
    )
    f = FakeController()
    text._send_chord(*text.parse_chord("ctrl+v"), controller=f)
    assert f.events == ["press ctrl", "tap v", "release ctrl"], "single mod sequence"
    f = FakeController()
    text._send_chord(*text.parse_chord("shift+insert"), controller=f)
    assert f.events == ["press shift", "tap insert", "release shift"], "named key tapped"
    f = FakeController(tap_raises=True)
    try:
        text._send_chord(*text.parse_chord("ctrl+shift+v"), controller=f)
        landed = False
    except RuntimeError:
        landed = True
    assert landed, "tap failure propagates"
    assert f.events == ["press ctrl", "press shift", "tap v", "release shift", "release ctrl"], (
        "modifiers released even after a failed tap"
    )


# --- 4. focused_window_class honesty without X -------------------------------


def test_focused_window_query_without_an_x_server_returns_none_and_notes_the_default_chord_once():
    saved = os.environ.pop("DISPLAY", None)
    text._focused_warned = False
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err):
            first = text.focused_window_class()
            second = text.focused_window_class()
    finally:
        if saved is not None:
            os.environ["DISPLAY"] = saved
        text._focused_warned = False
    assert first is None and second is None, "no X -> None, never raises"
    note = err.getvalue()
    assert note.count("linux_voice_access.text:") == 1 and "default paste chord" in note, (
        "one latched note, not one per call"
    )


# --- 5. paste_text wiring ----------------------------------------------------


def test_paste_text_sends_the_per_app_chord_and_restores_the_saved_clipboard_and_primary_selection():
    sent: list[tuple] = []
    writes: list[tuple[str, bytes]] = []
    saved = {}
    for name in (
        "clipboard_backend_available",
        "_read_selection",
        "_write_selection",
        "_send_chord",
        "focused_window_class",
        "time",
    ):
        saved[name] = getattr(text, name)
    try:
        text.clipboard_backend_available = lambda: (True, "")
        text._read_selection = lambda sel: b"OLD-" + sel.encode()
        text._write_selection = lambda sel, payload: writes.append((sel, payload))
        text._send_chord = lambda mods, key: sent.append((mods, key))
        text.focused_window_class = lambda: "konsole"
        text.time = types.SimpleNamespace(sleep=lambda s: None)

        text.paste_text("hello world", restore_ms=10)
        assert sent == [(("ctrl", "shift"), "v")], "konsole paste sends ctrl+shift+v"
        assert writes == [
            ("clipboard", b"hello world"),
            ("clipboard", b"OLD-clipboard"),
            ("primary", b"OLD-primary"),
        ], "clipboard set then restored, primary restored"

        sent.clear()
        writes.clear()
        text.focused_window_class = lambda: "kate"
        text.paste_text("x", restore_ms=0)
        assert sent == [(("ctrl",), "v")], "Kate keeps the ctrl+v default"
        assert writes == [
            ("clipboard", b"x"),
            ("clipboard", b"OLD-clipboard"),
            ("primary", b"OLD-primary"),
        ], "save/restore rule identical on the second paste"

        sent.clear()
        writes.clear()
        broke = raises(text.paste_text, "y", 10, "ctrl+")
        assert broke and not writes and not sent, (
            "broken chord raises before touching the clipboard"
        )
    finally:
        for name, fn in saved.items():
            setattr(text, name, fn)


# --- 6. [exec] config loader --------------------------------------------------


def test_exec_paste_keys_merges_user_overrides_into_the_built_in_table_and_raises_on_invalid_chords():
    d = Path(tempfile.mkdtemp())
    empty = d / "empty.toml"
    empty.write_text("", encoding="utf-8")
    assert exec_paste_keys(empty) == (text.PASTE_KEYS, dict(text.PASTE_KEYS_BY_CLASS)), (
        "empty config -> built-ins"
    )
    # single search-order semantics: an explicit-but-missing file
    # raises instead of silently falling back (test_config_single_source.py).
    try:
        exec_paste_keys(d / "absent.toml")
        raise AssertionError("missing explicit config raises FileNotFoundError")
    except FileNotFoundError:
        assert True, "missing explicit config raises FileNotFoundError"

    good = d / "good.toml"
    good.write_text(
        '[exec]\npaste_keys = "super+v"\n'
        '[exec.paste_keys_by_class]\nkitty = "ctrl+shift+v"\n'
        'XChat = "ctrl+k"\nkonsole = "ctrl+v"\n',
        encoding="utf-8",
    )
    chord, table = exec_paste_keys(good)
    assert chord == "super+v", "global override read"
    assert "xchat" in table and table["xchat"] == "ctrl+k", "user keys lower-cased"
    assert table["konsole"] == "ctrl+v", "user entry neutralizes the built-in konsole seed"
    assert set(table) == {"konsole", "kitty", "xchat"} and table["kitty"] == "ctrl+shift+v", (
        "merged table is exactly built-ins + user keys"
    )

    bad = d / "bad.toml"
    bad.write_text('[exec]\npaste_keys = "hyper+v"\n', encoding="utf-8")
    assert raises(exec_paste_keys, bad), "bad global chord -> ValueError naming the key"
    bad2 = d / "bad2.toml"
    bad2.write_text('[exec]\n[exec.paste_keys_by_class]\nkonsole = "ctrl+"\n', encoding="utf-8")
    assert raises(exec_paste_keys, bad2), "bad per-app chord -> ValueError"
    bad3 = d / "bad3.toml"
    bad3.write_text('[exec]\npaste_keys_by_class = "ctrl+v"\n', encoding="utf-8")
    assert raises(exec_paste_keys, bad3), "non-table paste_keys_by_class -> ValueError"


# --- fake Popen seam for the clipboard backends -----------------------


class FakeWlPopen:
    """subprocess.Popen seam for the clipboard backends: records
    (argv, stdin payload) per call and hands communicate() a canned
    per-call exit code. One fake covers both backends because what is
    under test is the argv."""

    def __init__(self, returncodes=(0,), stdout=b""):
        self.returncodes = list(returncodes)
        self.stdout = stdout
        self.calls: list[tuple[tuple[str, ...], bytes | None]] = []

    def __call__(self, argv, **kw):
        owner = self

        class _Proc:
            returncode = 0

            def communicate(self, input=None, timeout=None):
                self.returncode = owner.returncodes.pop(0)
                owner.calls.append((tuple(argv), input))
                return (owner.stdout, None) if input is None else (None, None)

            def kill(self):
                pass

        return _Proc()


def install_popen(fake) -> None:
    """Swap text.subprocess for the fake-Popen namespace (restored by the
    test that installed it, like every other module-attribute seam here)."""
    text.subprocess = types.SimpleNamespace(
        Popen=fake, PIPE="PIPE", DEVNULL="DEVNULL", TimeoutExpired=subprocess.TimeoutExpired
    )


# --- 7. clipboard_tool decision table ---------------------------------


def test_clipboard_tool_selects_wl_copy_only_for_wl_clipboard_2_2_0_or_later_and_xclip_for_x11_sessions():
    assert text.clipboard_tool("x11", None) == ("xclip", ""), "x11 -> xclip, clean note"
    assert text.clipboard_tool("wayland", "wl-copy 2.3.0") == ("wl-copy", ""), (
        "wayland + 2.3.0 -> wl-copy"
    )
    assert text.clipboard_tool("wayland", "wl-copy 2.10.0") == ("wl-copy", ""), (
        "wayland + 2.10.0 accepted (numeric compare, not lexical)"
    )
    assert text.clipboard_tool("wayland", "3.0.0") == ("wl-copy", ""), "wayland + 3.0.0 accepted"
    assert text.clipboard_tool("wayland", "2.3") == ("wl-copy", ""), (
        "wayland + '2.3' (no patch digit) accepted"
    )
    assert text.clipboard_tool("wayland", "wl-copy 2.2.0") == ("wl-copy", ""), (
        "wayland + 2.2.0 (the floor) -> wl-copy"
    )
    assert text.clipboard_tool("wayland", "2.2") == ("wl-copy", ""), (
        "wayland + '2.2' (no patch digit) accepted"
    )
    # Fedora 44's wl-copy --version prints a 2.2.1 base with a git
    # snapshot suffix; the version check must accept that shape.
    assert text.clipboard_tool("wayland", "wl-clipboard v2.2.1 (+git.20251124.e808203)") == (
        "wl-copy",
        "",
    ), "wayland + Fedora 44 snapshot string accepted"
    assert text.clipboard_tool("wayland", "wl-copy 2.1.9")[0] == "disabled", (
        "wayland + 2.1.9 rejected -> disabled"
    )
    assert text.clipboard_tool("wayland", "2.1")[0] == "disabled", (
        "wayland + '2.1' rejected -> disabled"
    )
    assert text.clipboard_tool("wayland", None)[0] == "disabled", (
        "wayland + None version -> disabled"
    )
    assert text.clipboard_tool("wayland", "wl-copy development (n/a)")[0] == "disabled", (
        "wayland + unparseable version -> disabled"
    )
    note = text.clipboard_tool("wayland", None)[1]
    assert (
        "wl-copy >= 2.2.0 not found (dnf install wl-clipboard)" in note
        and "dictation paste route disabled" in note
    ), "disabled note names the package and the consequence"
    for unknown in (None, "", "tty", "banana"):
        tool, why = text.clipboard_tool(unknown, None)
        assert (
            tool == "xclip" and "unknown XDG_SESSION_TYPE" in why and "defaulting to xclip" in why
        ), f"unknown session type {unknown!r} -> xclip + warning"
    assert text.clipboard_tool("X11", None)[0] == "xclip" and text.clipboard_tool(
        "Wayland", "wl-copy 2.4.0-1.fc43"
    ) == ("wl-copy", ""), "session type case tolerated, distro version suffix parsed"


# --- 8. available() per backend -------------------------------------------------


def test_clipboard_backend_availability_requires_only_the_wl_copy_binary_but_still_needs_a_display_for_xclip():
    saved = {"shutil": text.shutil}
    saved_display = os.environ.pop("DISPLAY", None)
    try:
        text.shutil = types.SimpleNamespace(which=lambda n: {"wl-copy": "/usr/bin/wl-copy"}.get(n))
        assert text.clipboard_backend_available("wl-copy") == (True, ""), (
            "wl-copy branch needs the binary but no DISPLAY"
        )
        text.shutil = types.SimpleNamespace(which=lambda n: None)
        ok, why = text.clipboard_backend_available("wl-copy")
        assert not ok and "wl-clipboard" in why, "missing wl-copy names the package"
        ok, why = text.clipboard_backend_available("disabled")
        assert not ok and "2.2.0" in why and "dictation paste route disabled" in why, (
            "disabled is its own honest answer"
        )
        text.shutil = types.SimpleNamespace(which=lambda n: "/usr/bin/xclip")
        ok, why = text.clipboard_backend_available()
        assert not ok and "DISPLAY" in why, "xclip branch unchanged: DISPLAY still required"
        os.environ["DISPLAY"] = ":0"
        assert text.clipboard_backend_available() == (True, ""), (
            "xclip branch complete when DISPLAY is set"
        )
    finally:
        for name, obj in saved.items():
            setattr(text, name, obj)
        os.environ.pop("DISPLAY", None)
        if saved_display is not None:
            os.environ["DISPLAY"] = saved_display


# --- 9. wl backend argv + exit codes (fake Popen) --------------------------------


def test_wl_clipboard_reads_and_writes_selections_with_exact_argv_and_raises_on_a_failing_write():
    saved = {name: getattr(text, name) for name in ("subprocess", "shutil")}
    try:
        text.shutil = types.SimpleNamespace(which=lambda n: n)
        text.set_clipboard("wl-copy")

        fake = FakeWlPopen(returncodes=[1])
        install_popen(fake)
        assert text._read_selection("clipboard") is None and fake.calls == [
            (("wl-paste", "-n"), None)
        ], "wl-paste -n exits 1 -> None (empty selection), exact argv"

        fake = FakeWlPopen(returncodes=[1])
        install_popen(fake)
        text._read_selection("primary")
        assert fake.calls == [(("wl-paste", "-n", "-p"), None)], "primary read gets -p"

        fake = FakeWlPopen(returncodes=[0], stdout=b"OLD")
        install_popen(fake)
        assert text._read_selection("clipboard") == b"OLD", "wl-paste read returns the payload"

        fake = FakeWlPopen(returncodes=[0])
        install_popen(fake)
        text._write_selection("clipboard", b"dictated")
        assert fake.calls == [(("wl-copy", "-t", "text/plain"), b"dictated")], (
            "write argv exactly ['wl-copy', '-t', 'text/plain'] with the payload on stdin"
        )

        fake = FakeWlPopen(returncodes=[0])
        install_popen(fake)
        text._write_selection("primary", b"p")
        assert fake.calls == [(("wl-copy", "-t", "text/plain", "-p"), b"p")], (
            "primary write gets -p"
        )

        fake = FakeWlPopen(returncodes=[1])
        install_popen(fake)
        try:
            text._write_selection("clipboard", b"x")
            msg = None
        except RuntimeError as e:
            msg = str(e)
        assert msg is not None and "wl-copy" in msg, "a failing wl-copy write raises naming wl-copy"
    finally:
        for name, obj in saved.items():
            setattr(text, name, obj)
        text.set_clipboard("xclip")


# --- 10. paste_text dispatch: xclip argv unchanged, wl argv, gate, keyboard -----


def test_paste_text_drives_each_backend_with_exact_argv_and_raises_before_touching_a_disabled_backend():
    saved = {
        name: getattr(text, name)
        for name in (
            "subprocess",
            "shutil",
            "clipboard_backend_available",
            "focused_window_class",
            "_send_chord",
            "time",
        )
    }
    try:
        text.shutil = types.SimpleNamespace(which=lambda n: n)
        text.focused_window_class = lambda: "kate"
        text._send_chord = lambda mods, key: None
        text.time = types.SimpleNamespace(sleep=lambda s: None)
        avail_calls: list[tuple] = []

        def fake_available(*a, **kw):
            avail_calls.append((a, kw))
            return True, ""

        text.clipboard_backend_available = fake_available
        fake = FakeWlPopen(returncodes=[1, 1, 0, 1, 1, 0, 1, 1, 0])
        install_popen(fake)

        text.paste_text("hi", restore_ms=0)
        assert fake.calls[:3] == [
            (("xclip", "-o", "-selection", "clipboard"), None),
            (("xclip", "-o", "-selection", "primary"), None),
            (("xclip", "-i", "-selection", "clipboard", "-r"), b"hi"),
        ], "default-arg paste_text: xclip argv byte-identical"
        assert avail_calls[0] == ((), {}), (
            "default paste reaches available() exactly as before (no args)"
        )

        text.paste_text("hi", restore_ms=0, clipboard="wl-copy")
        assert fake.calls[3:6] == [
            (("wl-paste", "-n"), None),
            (("wl-paste", "-n", "-p"), None),
            (("wl-copy", "-t", "text/plain"), b"hi"),
        ], "clipboard='wl-copy': pinned wl argv, same save/set order"
        assert avail_calls[1] == (("wl-copy",), {}), (
            "the wl decision is judged by its own availability check"
        )

        n_before = len(fake.calls)
        try:
            text.paste_text("hi", restore_ms=0, clipboard="disabled")
            msg = None
        except RuntimeError as e:
            msg = str(e)
        assert (
            msg is not None
            and "wl-copy" in msg
            and "2.2.0" in msg
            and "dictation paste route disabled" in msg
            and len(fake.calls) == n_before
        ), "disabled clipboard raises naming wl-copy + 2.2.0, before touching any clipboard"

        chords: list[str] = []
        kb = types.SimpleNamespace(send_paste_chord=chords.append)
        text._send_chord = lambda *a, **kw: (_ for _ in ()).throw(
            AssertionError("_send_chord must not run when a keyboard exists")
        )
        text.paste_text("hi", restore_ms=0, keyboard=kb)
        assert chords == ["ctrl+v"] and fake.calls[6:9] == fake.calls[:3], (
            "keyboard present: the app chord goes to send_paste_chord, the pynput path never runs"
        )
    finally:
        for name, obj in saved.items():
            setattr(text, name, obj)
        text.set_clipboard("xclip")


# --- 11. type_text keyboard path: honest skip summary, no xdotool ---------------


def keyboard_that_skips_two_chars():
    """Stand-in uinput keyboard: type_text reports 3 of 5 chars typed."""
    return types.SimpleNamespace(type_text=lambda typed: (3, 2))


def keyboard_that_types_every_char():
    """Stand-in uinput keyboard: type_text reports every char typed."""
    return types.SimpleNamespace(type_text=lambda typed: (len(typed), 0))


def test_type_text_logs_one_skip_summary_naming_the_typed_and_skipped_char_counts():
    keyboard = keyboard_that_skips_two_chars()
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        text.type_text("abcxy", keyboard=keyboard)
    assert (
        err.getvalue().count(
            "linux_voice_access.text: typed 3 of 5 chars on uinput keyboard (2 unsupported chars skipped)"
        )
        == 1
    ), "skip summary printed once per call"


def test_type_text_logs_nothing_when_the_keyboard_typed_every_character():
    keyboard = keyboard_that_types_every_char()
    quiet = io.StringIO()
    with contextlib.redirect_stderr(quiet):
        text.type_text("plain", keyboard=keyboard)
    assert quiet.getvalue() == "", "nothing logged when nothing was skipped"


def test_type_text_on_the_keyboard_never_probes_or_needs_xdotool():
    keyboard = keyboard_that_types_every_char()
    raised = False
    try:
        # No xdotool on the finder: the keyboard path must not need it.
        text.type_text("x", finder=lambda name: None, keyboard=keyboard)
    except RuntimeError:
        raised = True
    assert not raised, "keyboard path never probes or needs xdotool"
