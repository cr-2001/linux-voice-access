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

import voicectl.text as text
from voicectl.daemon import exec_paste_keys

from _support import check, summary  # noqa: E402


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
    check("ctrl+v canonical", text.parse_chord("ctrl+v") == (("ctrl",), "v"))
    check("case/whitespace tolerated",
          text.parse_chord(" Ctrl + Shift + V ") == (("ctrl", "shift"), "v"))
    check("canonical mod order",
          text.parse_chord("shift+ctrl+v") == (("ctrl", "shift"), "v"))
    check("duplicate mods folded",
          text.parse_chord("ctrl+ctrl+v") == (("ctrl",), "v"))
    check("named key token", text.parse_chord("shift+insert") == (("shift",), "insert"))
    check("win folds into meta", text.parse_chord("win+v") == (("meta",), "v"))
    check("zero mods allowed", text.parse_chord("v") == ((), "v"))
    check("empty raises", raises(text.parse_chord, ""))
    check("empty token raises", raises(text.parse_chord, "ctrl++v"))
    check("trailing + raises", raises(text.parse_chord, "ctrl+"))
    check("modifier-only raises", raises(text.parse_chord, "ctrl+shift"))
    check("unknown modifier raises", raises(text.parse_chord, "hyper+v"))
    check("two keys raise", raises(text.parse_chord, "ctrl+v+x"))
    check("garbage key raises", raises(text.parse_chord, "ctrl+va-l"))


# --- 2. chord_for_app -------------------------------------------------------

def test_chord_for_app_returns_the_per_class_override_and_keeps_the_global_default_for_unknown_classes():
    check("built-in konsole override",
          text.chord_for_app("konsole") == "ctrl+shift+v")
    check("class matched case-insensitively",
          text.chord_for_app("Konsole") == "ctrl+shift+v")
    check("known-default app keeps global", text.chord_for_app("kate") == "ctrl+v")
    check("unknown app keeps global", text.chord_for_app("gimp") == "ctrl+v")
    check("no class keeps global", text.chord_for_app(None) == "ctrl+v")
    check("custom table respected",
          text.chord_for_app("kitty", "ctrl+v", {"kitty": "ctrl+shift+v"})
          == "ctrl+shift+v")
    check("custom global default used",
          text.chord_for_app("gimp", "ctrl+y", {}) == "ctrl+y")


# --- 3. _send_chord sequence ------------------------------------------------

def test_send_chord_presses_modifiers_taps_the_key_and_releases_modifiers_even_when_the_tap_fails():
    f = FakeController()
    text._send_chord(*text.parse_chord("ctrl+shift+v"), controller=f)
    check("full sequence", f.events == ["press ctrl", "press shift",
                                        "tap v", "release shift", "release ctrl"])
    f = FakeController()
    text._send_chord(*text.parse_chord("ctrl+v"), controller=f)
    check("single mod sequence", f.events == ["press ctrl", "tap v", "release ctrl"])
    f = FakeController()
    text._send_chord(*text.parse_chord("shift+insert"), controller=f)
    check("named key tapped", f.events == ["press shift", "tap insert",
                                           "release shift"])
    f = FakeController(tap_raises=True)
    try:
        text._send_chord(*text.parse_chord("ctrl+shift+v"), controller=f)
        landed = False
    except RuntimeError:
        landed = True
    check("tap failure propagates", landed)
    check("modifiers released even after a failed tap",
          f.events == ["press ctrl", "press shift", "tap v",
                       "release shift", "release ctrl"])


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
    check("no X -> None, never raises", first is None and second is None)
    note = err.getvalue()
    check("one latched note, not one per call",
          note.count("voicectl.text:") == 1 and "default paste chord" in note)


# --- 5. paste_text wiring ----------------------------------------------------

def test_paste_text_sends_the_per_app_chord_and_restores_the_saved_clipboard_and_primary_selection():
    sent: list[tuple] = []
    writes: list[tuple[str, bytes]] = []
    saved = {}
    for name in ("clipboard_backend_available", "_read_selection", "_write_selection",
                 "_send_chord", "focused_window_class", "time"):
        saved[name] = getattr(text, name)
    try:
        text.clipboard_backend_available = lambda: (True, "")
        text._read_selection = lambda sel: b"OLD-" + sel.encode()
        text._write_selection = lambda sel, payload: writes.append((sel, payload))
        text._send_chord = lambda mods, key: sent.append((mods, key))
        text.focused_window_class = lambda: "konsole"
        text.time = types.SimpleNamespace(sleep=lambda s: None)

        text.paste_text("hello world", restore_ms=10)
        check("konsole paste sends ctrl+shift+v", sent == [(("ctrl", "shift"), "v")])
        check("clipboard set then restored, primary restored",
              writes == [("clipboard", b"hello world"),
                         ("clipboard", b"OLD-clipboard"),
                         ("primary", b"OLD-primary")])

        sent.clear(); writes.clear()
        text.focused_window_class = lambda: "kate"
        text.paste_text("x", restore_ms=0)
        check("Kate keeps the ctrl+v default", sent == [(("ctrl",), "v")])
        check("save/restore rule identical on the second paste",
              writes == [("clipboard", b"x"), ("clipboard", b"OLD-clipboard"),
                         ("primary", b"OLD-primary")])

        sent.clear(); writes.clear()
        broke = raises(text.paste_text, "y", 10, "ctrl+")
        check("broken chord raises before touching the clipboard",
              broke and not writes and not sent)
    finally:
        for name, fn in saved.items():
            setattr(text, name, fn)


# --- 6. [exec] config loader --------------------------------------------------

def test_exec_paste_keys_merges_user_overrides_into_the_built_in_table_and_raises_on_invalid_chords():
    d = Path(tempfile.mkdtemp())
    empty = d / "empty.toml"
    empty.write_text("", encoding="utf-8")
    check("empty config -> built-ins",
          exec_paste_keys(empty) == (text.PASTE_KEYS, dict(text.PASTE_KEYS_BY_CLASS)))
    # single search-order semantics: an explicit-but-missing file
    # raises instead of silently falling back (test_config_single_source.py).
    try:
        exec_paste_keys(d / "absent.toml")
        check("missing explicit config raises FileNotFoundError", False)
    except FileNotFoundError:
        check("missing explicit config raises FileNotFoundError", True)

    good = d / "good.toml"
    good.write_text('[exec]\npaste_keys = "super+v"\n'
                    '[exec.paste_keys_by_class]\nkitty = "ctrl+shift+v"\n'
                    'XChat = "ctrl+k"\nkonsole = "ctrl+v"\n', encoding="utf-8")
    chord, table = exec_paste_keys(good)
    check("global override read", chord == "super+v")
    check("user keys lower-cased", "xchat" in table and table["xchat"] == "ctrl+k")
    check("user entry neutralizes the built-in konsole seed",
          table["konsole"] == "ctrl+v")
    check("merged table is exactly built-ins + user keys",
          set(table) == {"konsole", "kitty", "xchat"} and table["kitty"] == "ctrl+shift+v")

    bad = d / "bad.toml"
    bad.write_text('[exec]\npaste_keys = "hyper+v"\n', encoding="utf-8")
    check("bad global chord -> ValueError naming the key",
          raises(exec_paste_keys, bad))
    bad2 = d / "bad2.toml"
    bad2.write_text('[exec]\n[exec.paste_keys_by_class]\nkonsole = "ctrl+"\n',
                    encoding="utf-8")
    check("bad per-app chord -> ValueError", raises(exec_paste_keys, bad2))
    bad3 = d / "bad3.toml"
    bad3.write_text('[exec]\npaste_keys_by_class = "ctrl+v"\n', encoding="utf-8")
    check("non-table paste_keys_by_class -> ValueError", raises(exec_paste_keys, bad3))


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
        Popen=fake, PIPE="PIPE", DEVNULL="DEVNULL",
        TimeoutExpired=subprocess.TimeoutExpired)


# --- 7. clipboard_tool decision table ---------------------------------

def test_clipboard_tool_selects_wl_copy_only_for_wl_clipboard_2_2_0_or_later_and_xclip_for_x11_sessions():
    check("x11 -> xclip, clean note",
          text.clipboard_tool("x11", None) == ("xclip", ""))
    check("wayland + 2.3.0 -> wl-copy",
          text.clipboard_tool("wayland", "wl-copy 2.3.0") == ("wl-copy", ""))
    check("wayland + 2.10.0 accepted (numeric compare, not lexical)",
          text.clipboard_tool("wayland", "wl-copy 2.10.0") == ("wl-copy", ""))
    check("wayland + 3.0.0 accepted",
          text.clipboard_tool("wayland", "3.0.0") == ("wl-copy", ""))
    check("wayland + '2.3' (no patch digit) accepted",
          text.clipboard_tool("wayland", "2.3") == ("wl-copy", ""))
    check("wayland + 2.2.0 (the floor) -> wl-copy",
          text.clipboard_tool("wayland", "wl-copy 2.2.0") == ("wl-copy", ""))
    check("wayland + '2.2' (no patch digit) accepted",
          text.clipboard_tool("wayland", "2.2") == ("wl-copy", ""))
    # Fedora 44's wl-copy --version prints a 2.2.1 base with a git
    # snapshot suffix; the version check must accept that shape.
    check("wayland + Fedora 44 snapshot string accepted",
          text.clipboard_tool(
              "wayland",
              "wl-clipboard v2.2.1 (+git.20251124.e808203)")
          == ("wl-copy", ""))
    check("wayland + 2.1.9 rejected -> disabled",
          text.clipboard_tool("wayland", "wl-copy 2.1.9")[0] == "disabled")
    check("wayland + '2.1' rejected -> disabled",
          text.clipboard_tool("wayland", "2.1")[0] == "disabled")
    check("wayland + None version -> disabled",
          text.clipboard_tool("wayland", None)[0] == "disabled")
    check("wayland + unparseable version -> disabled",
          text.clipboard_tool("wayland", "wl-copy development (n/a)")[0]
          == "disabled")
    note = text.clipboard_tool("wayland", None)[1]
    check("disabled note names the package and the consequence",
          "wl-copy >= 2.2.0 not found (dnf install wl-clipboard)" in note
          and "dictation paste route disabled" in note)
    for unknown in (None, "", "tty", "banana"):
        tool, why = text.clipboard_tool(unknown, None)
        check(f"unknown session type {unknown!r} -> xclip + warning",
              tool == "xclip" and "unknown XDG_SESSION_TYPE" in why
              and "defaulting to xclip" in why)
    check("session type case tolerated, distro version suffix parsed",
          text.clipboard_tool("X11", None)[0] == "xclip"
          and text.clipboard_tool("Wayland", "wl-copy 2.4.0-1.fc43")
          == ("wl-copy", ""))


# --- 8. available() per backend -------------------------------------------------

def test_clipboard_backend_availability_requires_only_the_wl_copy_binary_but_still_needs_a_display_for_xclip():
    saved = {"shutil": text.shutil}
    saved_display = os.environ.pop("DISPLAY", None)
    try:
        text.shutil = types.SimpleNamespace(
            which=lambda n: {"wl-copy": "/usr/bin/wl-copy"}.get(n))
        check("wl-copy branch needs the binary but no DISPLAY",
              text.clipboard_backend_available("wl-copy") == (True, ""))
        text.shutil = types.SimpleNamespace(which=lambda n: None)
        ok, why = text.clipboard_backend_available("wl-copy")
        check("missing wl-copy names the package",
              not ok and "wl-clipboard" in why)
        ok, why = text.clipboard_backend_available("disabled")
        check("disabled is its own honest answer",
              not ok and "2.2.0" in why
              and "dictation paste route disabled" in why)
        text.shutil = types.SimpleNamespace(which=lambda n: "/usr/bin/xclip")
        ok, why = text.clipboard_backend_available()
        check("xclip branch unchanged: DISPLAY still required",
              not ok and "DISPLAY" in why)
        os.environ["DISPLAY"] = ":0"
        check("xclip branch complete when DISPLAY is set",
              text.clipboard_backend_available() == (True, ""))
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
        check("wl-paste -n exits 1 -> None (empty selection), exact argv",
              text._read_selection("clipboard") is None
              and fake.calls == [(("wl-paste", "-n"), None)])

        fake = FakeWlPopen(returncodes=[1])
        install_popen(fake)
        text._read_selection("primary")
        check("primary read gets -p",
              fake.calls == [(("wl-paste", "-n", "-p"), None)])

        fake = FakeWlPopen(returncodes=[0], stdout=b"OLD")
        install_popen(fake)
        check("wl-paste read returns the payload",
              text._read_selection("clipboard") == b"OLD")

        fake = FakeWlPopen(returncodes=[0])
        install_popen(fake)
        text._write_selection("clipboard", b"dictated")
        check("write argv exactly ['wl-copy', '-t', 'text/plain'] with the "
              "payload on stdin",
              fake.calls == [(("wl-copy", "-t", "text/plain"), b"dictated")])

        fake = FakeWlPopen(returncodes=[0])
        install_popen(fake)
        text._write_selection("primary", b"p")
        check("primary write gets -p",
              fake.calls == [(("wl-copy", "-t", "text/plain", "-p"), b"p")])

        fake = FakeWlPopen(returncodes=[1])
        install_popen(fake)
        try:
            text._write_selection("clipboard", b"x")
            msg = None
        except RuntimeError as e:
            msg = str(e)
        check("a failing wl-copy write raises naming wl-copy",
              msg is not None and "wl-copy" in msg)
    finally:
        for name, obj in saved.items():
            setattr(text, name, obj)
        text.set_clipboard("xclip")


# --- 10. paste_text dispatch: xclip argv unchanged, wl argv, gate, keyboard -----

def test_paste_text_drives_each_backend_with_exact_argv_and_raises_before_touching_a_disabled_backend():
    saved = {name: getattr(text, name) for name in
             ("subprocess", "shutil", "clipboard_backend_available", "focused_window_class",
              "_send_chord", "time")}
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
        check("default-arg paste_text: xclip argv byte-identical",
              fake.calls[:3] == [(("xclip", "-o", "-selection", "clipboard"), None),
                                 (("xclip", "-o", "-selection", "primary"), None),
                                 (("xclip", "-i", "-selection", "clipboard", "-r"),
                                  b"hi")])
        check("default paste reaches available() exactly as before (no args)",
              avail_calls[0] == ((), {}))

        text.paste_text("hi", restore_ms=0, clipboard="wl-copy")
        check("clipboard='wl-copy': pinned wl argv, same save/set order",
              fake.calls[3:6] == [(("wl-paste", "-n"), None),
                                  (("wl-paste", "-n", "-p"), None),
                                  (("wl-copy", "-t", "text/plain"), b"hi")])
        check("the wl decision is judged by its own availability check",
              avail_calls[1] == (("wl-copy",), {}))

        n_before = len(fake.calls)
        try:
            text.paste_text("hi", restore_ms=0, clipboard="disabled")
            msg = None
        except RuntimeError as e:
            msg = str(e)
        check("disabled clipboard raises naming wl-copy + 2.2.0, before "
              "touching any clipboard",
              msg is not None and "wl-copy" in msg and "2.2.0" in msg
              and "dictation paste route disabled" in msg
              and len(fake.calls) == n_before)

        chords: list[str] = []
        kb = types.SimpleNamespace(send_paste_chord=chords.append)
        text._send_chord = lambda *a, **kw: (_ for _ in ()).throw(
            AssertionError("_send_chord must not run when a keyboard exists"))
        text.paste_text("hi", restore_ms=0, keyboard=kb)
        check("keyboard present: the app chord goes to send_paste_chord, the "
              "pynput path never runs",
              chords == ["ctrl+v"] and fake.calls[6:9] == fake.calls[:3])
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
    check("skip summary printed once per call",
          err.getvalue().count("voicectl.text: typed 3 of 5 chars on uinput "
                               "keyboard (2 unsupported chars skipped)") == 1)


def test_type_text_logs_nothing_when_the_keyboard_typed_every_character():
    keyboard = keyboard_that_types_every_char()
    quiet = io.StringIO()
    with contextlib.redirect_stderr(quiet):
        text.type_text("plain", keyboard=keyboard)
    check("nothing logged when nothing was skipped", quiet.getvalue() == "")


def test_type_text_on_the_keyboard_never_probes_or_needs_xdotool():
    keyboard = keyboard_that_types_every_char()
    raised = False
    try:
        # No xdotool on the finder: the keyboard path must not need it.
        text.type_text("x", finder=lambda name: None, keyboard=keyboard)
    except RuntimeError:
        raised = True
    check("keyboard path never probes or needs xdotool", not raised)


for test in (
        test_parse_chord_folds_modifiers_to_canonical_form_and_raises_on_malformed_chords,
        test_chord_for_app_returns_the_per_class_override_and_keeps_the_global_default_for_unknown_classes,
        test_send_chord_presses_modifiers_taps_the_key_and_releases_modifiers_even_when_the_tap_fails,
        test_focused_window_query_without_an_x_server_returns_none_and_notes_the_default_chord_once,
        test_paste_text_sends_the_per_app_chord_and_restores_the_saved_clipboard_and_primary_selection,
        test_exec_paste_keys_merges_user_overrides_into_the_built_in_table_and_raises_on_invalid_chords,
        test_clipboard_tool_selects_wl_copy_only_for_wl_clipboard_2_2_0_or_later_and_xclip_for_x11_sessions,
        test_clipboard_backend_availability_requires_only_the_wl_copy_binary_but_still_needs_a_display_for_xclip,
        test_wl_clipboard_reads_and_writes_selections_with_exact_argv_and_raises_on_a_failing_write,
        test_paste_text_drives_each_backend_with_exact_argv_and_raises_before_touching_a_disabled_backend,
        test_type_text_logs_one_skip_summary_naming_the_typed_and_skipped_char_counts,
        test_type_text_logs_nothing_when_the_keyboard_typed_every_character,
        test_type_text_on_the_keyboard_never_probes_or_needs_xdotool):
    print(f"--- {test.__name__}")
    test()

print()
summary()
