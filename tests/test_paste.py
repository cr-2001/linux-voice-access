#!/usr/bin/env python
"""tests/test_paste.py — HS-76.6 paste chord, headless proof.

Run:  <venv>/bin/python tests/test_paste.py   (plain script, no framework,
matching tests/test_live.py style — works on a container venv with no X,
no xclip, and no pynput import)

The container has no X server and no xclip. What is exercised is the real
production code — parse_chord, chord_for_app, _send_chord's event sequence,
focused_window_class's honesty, paste_text's class->chord wiring, and the
daemon's [exec] config loader — with fakes where XTEST or xclip would be.
The real XTEST delivery and selection semantics are the owner's Konsole
AND Kate acceptance test on the host.

Proven:
  1. parse_chord: canonical tuples, alias folding, case/whitespace
     tolerance, de-duplication; empty tokens, modifier-only chords, unknown
     modifiers and malformed key tokens raise — never silently ignored,
  2. chord_for_app: built-in konsole -> ctrl+shift+v; unknown or missing
     class -> the global default; matching case-insensitive both ways,
  3. _send_chord: presses in canonical modifier order, one tap, releases
     in reverse, releases still happen when the tap itself fails,
  4. focused_window_class with no X: returns None with one latched stderr
     note and never raises — a dead query degrades to the default chord,
  5. paste_text wiring: focused konsole sends ctrl+shift+v, kate sends
     ctrl+v; clipboard saved before the write and restored after the send;
     a broken chord raises BEFORE any clipboard is touched,
  6. exec_paste_keys: defaults, documented merge over the built-ins with
     lower-cased keys, non-table and bad chords raise ValueError naming
     the key — a startup failure, not a silent default.

VS-32 additions (everything above the divider stays untouched):

  7. clipboard_tool: the full session-type/version decision table, the
     disabled gate's message wording, the unknown-session warning,
  8. available() per backend: wl-copy needs the binary but no DISPLAY,
     missing wl-copy names the package, 'disabled' answers for itself,
  9. the wl backend's exact argv and exit-code semantics through the same
     fake-Popen seam style (read exits 1 -> None; write argv exactly
     ['wl-copy', '-t', 'text/plain'] with the payload on stdin; a failing
     wl-copy write raises naming wl-copy; PRIMARY gets -p),
 10. default-arg paste_text still produces byte-identical xclip argv and
     reaches available() with no arguments, while clipboard="wl-copy"
     switches the argv, clipboard="disabled" raises before touching the
     clipboard, and a keyboard takes the chord via send_chord without the
     pynput path ever running,
 11. type_text's keyboard path: the once-per-call skip summary, and no
     xdotool probe at all when a keyboard is present.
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

FAILS: list[str] = []


def check(name: str, cond: bool) -> None:
    print(f"{'PASS' if cond else 'FAIL'}: {name}")
    if not cond:
        FAILS.append(name)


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

def t_parse_chord():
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

def t_chord_for_app():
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

def t_send_chord():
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

def t_focused_headless():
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

def t_paste_text_wiring():
    sent: list[tuple] = []
    writes: list[tuple[str, bytes]] = []
    saved = {}
    for name in ("available", "_read_selection", "_write_selection",
                 "_send_chord", "focused_window_class", "time"):
        saved[name] = getattr(text, name)
    try:
        text.available = lambda: (True, "")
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

def t_exec_paste_keys():
    d = Path(tempfile.mkdtemp())
    empty = d / "empty.toml"
    empty.write_text("", encoding="utf-8")
    check("empty config -> built-ins",
          exec_paste_keys(empty) == (text.PASTE_KEYS, dict(text.PASTE_KEYS_BY_CLASS)))
    # VS-103 single search-order semantics: an explicit-but-missing file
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


# --- fake Popen seam for the clipboard backends (VS-32) -----------------------

class FakeWlPopen:
    """subprocess.Popen seam for the clipboard backends: records
    (argv, stdin payload) per call and hands communicate() a canned
    per-call exit code. Same seam style as the existing controller fakes —
    one fake covers both backends, because what is on trial is the argv."""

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


# --- 7. clipboard_tool decision table (VS-32) ---------------------------------

def t_clipboard_tool():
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
    # VS-60: the exact shape of Fedora 44's wl-copy --version (2.2.1 base,
    # git snapshot suffix) — the old 2.3.0 floor rejected it and disabled
    # dictation on the owner's live Wayland session despite a working install.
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

def t_available_backends():
    saved = {"shutil": text.shutil}
    saved_display = os.environ.pop("DISPLAY", None)
    try:
        text.shutil = types.SimpleNamespace(
            which=lambda n: {"wl-copy": "/usr/bin/wl-copy"}.get(n))
        check("wl-copy branch needs the binary but no DISPLAY",
              text.available("wl-copy") == (True, ""))
        text.shutil = types.SimpleNamespace(which=lambda n: None)
        ok, why = text.available("wl-copy")
        check("missing wl-copy names the package",
              not ok and "wl-clipboard" in why)
        ok, why = text.available("disabled")
        check("disabled is its own honest answer",
              not ok and "2.2.0" in why
              and "dictation paste route disabled" in why)
        text.shutil = types.SimpleNamespace(which=lambda n: "/usr/bin/xclip")
        ok, why = text.available()
        check("xclip branch unchanged: DISPLAY still required",
              not ok and "DISPLAY" in why)
        os.environ["DISPLAY"] = ":0"
        check("xclip branch complete when DISPLAY is set",
              text.available() == (True, ""))
    finally:
        for name, obj in saved.items():
            setattr(text, name, obj)
        os.environ.pop("DISPLAY", None)
        if saved_display is not None:
            os.environ["DISPLAY"] = saved_display


# --- 9. wl backend argv + exit codes (fake Popen) --------------------------------

def t_wl_clipboard():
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

def t_backends_via_paste_text():
    saved = {name: getattr(text, name) for name in
             ("subprocess", "shutil", "available", "focused_window_class",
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

        text.available = fake_available
        fake = FakeWlPopen(returncodes=[1, 1, 0, 1, 1, 0, 1, 1, 0])
        install_popen(fake)

        text.paste_text("hi", restore_ms=0)  # all defaults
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
        kb = types.SimpleNamespace(send_chord=chords.append)
        text._send_chord = lambda *a, **kw: (_ for _ in ()).throw(
            AssertionError("_send_chord must not run when a keyboard exists"))
        text.paste_text("hi", restore_ms=0, keyboard=kb)
        check("keyboard present: the app chord goes to send_chord, the "
              "pynput path never runs",
              chords == ["ctrl+v"] and fake.calls[6:9] == fake.calls[:3])
    finally:
        for name, obj in saved.items():
            setattr(text, name, obj)
        text.set_clipboard("xclip")


# --- 11. type_text keyboard path: honest skip summary, no xdotool ---------------

def t_type_text_keyboard():
    kb = types.SimpleNamespace(type_text=lambda t: (3, 2))
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        text.type_text("abcxy", keyboard=kb)
    check("skip summary printed once per call",
          err.getvalue().count("voicectl.text: typed 3 of 5 chars on uinput "
                               "keyboard (2 unsupported chars skipped)") == 1)
    kb_all = types.SimpleNamespace(type_text=lambda t: (len(t), 0))
    quiet = io.StringIO()
    with contextlib.redirect_stderr(quiet):
        text.type_text("plain", keyboard=kb_all)
    check("nothing logged when nothing was skipped", quiet.getvalue() == "")
    raised = False
    try:
        # finder says NO xdotool: the keyboard path must not care (Wayland)
        text.type_text("x", finder=lambda n: None, keyboard=kb_all)
    except RuntimeError:
        raised = True
    check("keyboard path never probes or needs xdotool", not raised)


for test in (t_parse_chord, t_chord_for_app, t_send_chord,
             t_focused_headless, t_paste_text_wiring, t_exec_paste_keys,
             t_clipboard_tool, t_available_backends, t_wl_clipboard,
             t_backends_via_paste_text, t_type_text_keyboard):
    print(f"--- {test.__name__}")
    test()

print()
if FAILS:
    print(f"FAILED: {len(FAILS)} check(s):")
    for name in FAILS:
        print(f"  - {name}")
    raise SystemExit(1)
print("ALL CHECKS PASSED")
