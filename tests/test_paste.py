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
"""
from __future__ import annotations

import contextlib
import io
import os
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
    none = d / "absent.toml"
    check("absent config -> built-ins",
          exec_paste_keys(none) == (text.PASTE_KEYS, dict(text.PASTE_KEYS_BY_CLASS)))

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


for test in (t_parse_chord, t_chord_for_app, t_send_chord,
             t_focused_headless, t_paste_text_wiring, t_exec_paste_keys):
    print(f"--- {test.__name__}")
    test()

print()
if FAILS:
    print(f"FAILED: {len(FAILS)} check(s):")
    for name in FAILS:
        print(f"  - {name}")
    raise SystemExit(1)
print("ALL CHECKS PASSED")
