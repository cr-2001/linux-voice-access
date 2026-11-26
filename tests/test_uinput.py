#!/usr/bin/env python
"""tests/test_uinput.py — the uinput virtual keyboard (VS-14), headless proof.

Nothing here needs /dev/uinput: the byte stream is proven by handing
VirtualKeyboard.for_fd() a real pipe fd and decoding every struct
input_event, and the open-failure paths are proven by patching the open /
ioctl seams. The vocabulary check runs against the LIVE grammar map, so a
new chord in commands.toml fails here until its keysym lands in KEYCODES.
"""
from __future__ import annotations

import ctypes
import errno
import os
import string
import struct
import sys
import tomllib
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import voicectl.uinput as ui

FAILS: list[str] = []


def check(name: str, cond: bool) -> None:
    print(f"{'PASS' if cond else 'FAIL'}: {name}")
    if not cond:
        FAILS.append(name)


def raises_msg(exc: type, fn, *a, **kw) -> str | None:
    """Message of the expected exception, or None when it did not raise."""
    try:
        fn(*a, **kw)
    except exc as e:
        return str(e)
    return None


RECORD = ctypes.sizeof(ui._InputEvent)   # struct input_event, padded


def decode(data: bytes) -> list[tuple[int, int, int]]:
    """(type, code, value) of every record: the trailing Hhi payload of
    each fixed-size event, skipping the kernel-stamped timeval."""
    return [struct.unpack_from("<Hhi", data, i + RECORD - 8)
            for i in range(0, len(data), RECORD)]


def pipe_roundtrip(target: str) -> list[tuple[int, int, int]]:
    """send() through a pipe-backed keyboard and decode exactly the bytes
    a real /dev/uinput would have received."""
    rfd, wfd = os.pipe()
    try:
        kb = ui.VirtualKeyboard.for_fd(wfd)
        kb.send(target)
        kb.close()  # close the writer so the read below terminates at EOF
        data = b""
        while True:
            chunk = os.read(rfd, 65536)
            if not chunk:
                return decode(data)
            data += chunk
    finally:
        os.close(rfd)


# --- 1. vocabulary against the live map ---------------------------------------

def t_coverage():
    toml = Path(__file__).resolve().parents[1] / "grammar" / "commands.toml"
    with toml.open("rb") as fh:
        cmap = tomllib.load(fh)
    chords: list[str] = []
    for cmd in cmap["command"]:
        if cmd["action"] == "keys":
            chords.append(cmd["target"])
            chords += list(cmd.get("in", {}).values())
    missing = sorted({tok for chord in chords for tok in chord.split("+")
                      if tok not in ui.KEYCODES})
    check(f"every keysym of every live keys chord (targets + in overrides, "
          f"{len(chords)} chords) maps in KEYCODES", not missing)
    if missing:
        print(f"      unmapped tokens: {missing}")
    targets = {cmd["target"] for cmd in cmap["command"]
               if cmd["action"] == "keys"}
    check(f"map carries the expected {25} keys targets", len(targets) == 25)


# --- 2. exact codes (linux/input-event-codes.h) --------------------------------

def t_codes():
    kc = ui.KEYCODES
    for name, code in (("Next", 109), ("Prior", 104), ("Page_Down", 109),
                       ("Page_Up", 104), ("Return", 28), ("Escape", 1),
                       ("Tab", 15), ("Home", 102), ("End", 107),
                       ("Left", 105), ("Right", 106), ("Up", 103),
                       ("Down", 108), ("F5", 63),
                       ("XF86AudioPlay", 164), ("XF86AudioStop", 168),
                       ("XF86AudioNext", 163), ("XF86AudioPrev", 165),
                       ("XF86AudioMute", 113),
                       ("XF86AudioRaiseVolume", 115),
                       ("XF86AudioLowerVolume", 114)):
        check(f"{name} = {code}", kc.get(name) == code)
    for spell, code in (("ctrl", 29), ("Ctrl", 29), ("shift", 42),
                        ("Shift", 42), ("alt", 56), ("Alt", 56),
                        ("super", 125), ("Super", 125)):
        check(f"modifier {spell!r} = LEFT variant {code}", kc.get(spell) == code)
    check("key_syms resolves a chord to codes, modifiers first",
          ui.key_syms("Ctrl+Shift+Tab") == [29, 42, 15])
    check("input_event is the expected 24-byte record (x86_64)",
          RECORD == 24)
    check("uinput_setup is the expected 92-byte record (size-stable)",
          ctypes.sizeof(ui._UinputSetup) == 92)
    print(f"      KEYCODES size: {len(kc)}")


# --- 3. unknown / empty keysyms --------------------------------------------------

def t_key_syms_errors():
    msg = raises_msg(ValueError, ui.key_syms, "Hyper+Left")
    check("unknown keysym -> ValueError naming the token and KEYCODES",
          msg is not None and "Hyper" in msg and "KEYCODES" in msg)
    msg = raises_msg(ValueError, ui.key_syms, "Alt+Hyper")
    check("unknown final key is caught too", msg is not None and "Hyper" in msg)
    for bad in ("", "Ctrl+", "Alt++Left"):
        msg = raises_msg(ValueError, ui.key_syms, bad)
        check(f"empty token in {bad!r} -> ValueError", msg is not None)
    msg = raises_msg(ValueError, ui.key_syms, None)
    check("None target -> ValueError", msg is not None)


# --- 3b. the exact ioctl sequence a real create would send -------------------

def t_ioctl_sequence():
    """Record the syscalls VirtualKeyboard.__init__ issues and pin them to
    the header-derived numbers: wrong or legacy ioctl numbers (0xAE01!) look
    IDENTICAL to a refused setup from the outside — EINVAL — and cost a host
    debugging round. Fake open hands /dev/null; fake ioctl records only."""
    fd = os.open(os.devnull, os.O_WRONLY)
    calls: list[tuple[int, object]] = []
    real_open, real_ioctl = os.open, ui.fcntl.ioctl
    try:
        def fake_open(path, flags, *a):
            check("open targets /dev/uinput", path == "/dev/uinput")
            return fd

        def fake_ioctl(f, cmd, arg=None, *a):
            calls.append((cmd, arg))
            return 0

        os.open = fake_open
        ui.fcntl.ioctl = fake_ioctl
        kb = ui.VirtualKeyboard()
    finally:
        os.open, ui.fcntl.ioctl = real_open, real_ioctl
        kb._fd = -1  # /dev/null is closed by us, not close()'s ioctl path
        os.close(fd)
    cmds = [c for c, _ in calls]
    nbits = len(set(ui.KEYCODES.values()))
    check("EV_KEY evbit first, then one KEYBIT per keycode, then SETUP, "
          "then CREATE — in exactly that order",
          cmds == [ui.UI_SET_EVBIT] * 1 + [ui.UI_SET_KEYBIT] * nbits
          + [ui.UI_DEV_SETUP, ui.UI_DEV_CREATE]
          and calls[0][1] == 1 and calls[-2][1].__class__.__name__
          == "_UinputSetup")
    check("ioctl numbers are the header's 'U' base (CREATE 0x5501, "
          "DESTROY 0x5502, SETUP 0x405C5503) — never the pre-2.6.23 0xAE01",
          ui.UI_DEV_CREATE == 0x5501 and ui.UI_DEV_DESTROY == 0x5502
          and ui.UI_DEV_SETUP == 0x405C5503
          and ui.UI_SET_EVBIT == 0x40045564
          and ui.UI_SET_KEYBIT == 0x40045565)


# --- 4. the exact event stream over a pipe fd ------------------------------------

def t_pipe_events():
    check("Alt+Left: mods down, key down, SYN, key up, mod up, SYN",
          pipe_roundtrip("Alt+Left")
          == [(1, 56, 1), (1, 105, 1), (0, 0, 0),
              (1, 105, 0), (1, 56, 0), (0, 0, 0)])
    check("Ctrl+Shift+Tab: modifiers released in REVERSE order",
          pipe_roundtrip("Ctrl+Shift+Tab")
          == [(1, 29, 1), (1, 42, 1), (1, 15, 1), (0, 0, 0),
              (1, 15, 0), (1, 42, 0), (1, 29, 0), (0, 0, 0)])
    check("a bare key gets one batch per direction (no stray events)",
          pipe_roundtrip("XF86AudioPlay")
          == [(1, 164, 1), (0, 0, 0), (1, 164, 0), (0, 0, 0)])


# --- 5. close paths -----------------------------------------------------------------

def t_close_paths():
    rfd, wfd = os.pipe()
    with ui.VirtualKeyboard.for_fd(wfd) as kb:  # context manager closes
        kb.send("Space")
    msg = raises_msg(RuntimeError, kb.send, "Space")
    check("send after close -> RuntimeError naming the closed device",
          msg is not None and "closed" in msg)
    ok = True
    try:
        kb.close()  # teardown + interpreter exit may both reach it
    except Exception:
        ok = False
    check("close() is idempotent", ok)
    data = b""
    while True:
        chunk = os.read(rfd, 65536)
        if not chunk:
            break
        data += chunk
    os.close(rfd)
    check("the fd written by for_fd really is closed by close()",
          decode(data) == [(1, 57, 1), (0, 0, 0), (1, 57, 0), (0, 0, 0)])


# --- 6. open / setup failures name the installer --------------------------------------

def t_open_errors():
    real_open = os.open
    real_fcntl = ui.fcntl
    try:
        os.open = lambda *a, **kw: (_ for _ in ()).throw(
            FileNotFoundError(errno.ENOENT, "No such file or directory"))
        msg = raises_msg(RuntimeError, ui.VirtualKeyboard)
        check("missing /dev/uinput -> RuntimeError naming modprobe + installer",
              msg is not None and "modprobe uinput" in msg
              and "install-uinput-rule.sh" in msg)

        os.open = lambda *a, **kw: (_ for _ in ()).throw(
            PermissionError(errno.EACCES, "Permission denied"))
        msg = raises_msg(RuntimeError, ui.VirtualKeyboard)
        check("unwritable /dev/uinput -> RuntimeError naming the installer "
              "(uaccess)", msg is not None and "install-uinput-rule.sh" in msg
              and "uaccess" in msg)

        fd = real_open(os.devnull, os.O_WRONLY)  # a real fd: close() on the
        os.open = lambda *a, **kw: fd            # failure path must work
        ui.fcntl = types.SimpleNamespace(
            ioctl=lambda *a, **kw: (_ for _ in ()).throw(
                OSError(errno.EINVAL, "Invalid argument")))
        msg = raises_msg(RuntimeError, ui.VirtualKeyboard)
        check("ioctl EINVAL during setup -> RuntimeError naming the step "
              "and the installer", msg is not None
              and "install-uinput-rule.sh" in msg and "KEYBIT" in msg)
    finally:
        os.open = real_open
        ui.fcntl = real_fcntl


# --- 7. paste-chord syntax -> send_chord (VS-32) --------------------------------

def pipe_send_chord(spec: str) -> list[tuple[int, int, int]]:
    """send_chord() through a pipe-backed keyboard: the paste-chord spec,
    decoded as the exact event bytes the kernel would have seen."""
    rfd, wfd = os.pipe()
    try:
        kb = ui.VirtualKeyboard.for_fd(wfd)
        kb.send_chord(spec)
        kb.close()
        data = b""
        while True:
            chunk = os.read(rfd, 65536)
            if not chunk:
                return decode(data)
            data += chunk
    finally:
        os.close(rfd)


def t_send_chord():
    check("chord_tokens maps the named key tokens to KEYCODES spellings",
          ui.chord_tokens("shift+insert") == "shift+Insert"
          and ui.chord_tokens("page_up") == "Page_Up"
          and ui.chord_tokens("enter") == "Return"
          and ui.chord_tokens("ctrl+shift+v") == "ctrl+shift+v")
    check("meta folds into super, aliases and repeats fold like text.parse_chord",
          ui.chord_tokens("meta+v") == "super+v"
          and ui.chord_tokens("win+v") == "super+v"
          and ui.chord_tokens(" Ctrl + Control + V ") == "ctrl+v")
    msg = raises_msg(ValueError, ui.chord_tokens, "hyper+v")
    check("unknown modifier -> ValueError", msg is not None)
    msg = raises_msg(ValueError, ui.chord_tokens, "ctrl+")
    check("empty token -> ValueError", msg is not None)
    msg = raises_msg(ValueError, ui.chord_tokens, "ctrl+shift")
    check("modifier-only -> ValueError", msg is not None)
    check("ctrl+v stream: ctrl down, v (47) down, SYN, v up, ctrl up, SYN",
          pipe_send_chord("ctrl+v") == [(1, 29, 1), (1, 47, 1), (0, 0, 0),
                                        (1, 47, 0), (1, 29, 0), (0, 0, 0)])
    check("meta+v injects super (125)",
          pipe_send_chord("meta+v") == [(1, 125, 1), (1, 47, 1), (0, 0, 0),
                                        (1, 47, 0), (1, 125, 0), (0, 0, 0)])
    check("shift+insert injects Insert 110",
          pipe_send_chord("shift+insert")
          == [(1, 42, 1), (1, 110, 1), (0, 0, 0),
              (1, 110, 0), (1, 42, 0), (0, 0, 0)])
    rfd, wfd = os.pipe()
    try:
        kb = ui.VirtualKeyboard.for_fd(wfd)
        msg = raises_msg(ValueError, kb.send_chord, "ctrl+hyper")
        check("unknown key token -> the key_syms ValueError naming it",
              msg is not None and "hyper" in msg)
        kb.close()
    finally:
        os.close(rfd)


# --- 8. type_text: the char table, the stream, the counts (VS-32) ---------------

def pipe_type(chars: str) -> tuple[tuple[int, int], list[tuple[int, int, int]]]:
    """type_text() through a pipe-backed keyboard: the (typed, skipped)
    return plus the decoded event bytes."""
    rfd, wfd = os.pipe()
    try:
        kb = ui.VirtualKeyboard.for_fd(wfd)
        ret = kb.type_text(chars)
        kb.close()
        data = b""
        while True:
            chunk = os.read(rfd, 65536)
            if not chunk:
                return ret, decode(data)
            data += chunk
    finally:
        os.close(rfd)


def t_type_text():
    ret, ev = pipe_type("A b1\n")
    check("return contract: (typed, skipped) for five covered chars",
          ret == (5, 0))
    check("'A' = shift down, a down, SYN, a up, shift up, SYN; then space, "
          "b, 1 and \\n as Return",
          ev == [(1, 42, 1), (1, 30, 1), (0, 0, 0), (1, 30, 0), (1, 42, 0), (0, 0, 0),
                 (1, 57, 1), (0, 0, 0), (1, 57, 0), (0, 0, 0),
                 (1, 48, 1), (0, 0, 0), (1, 48, 0), (0, 0, 0),
                 (1, 2, 1), (0, 0, 0), (1, 2, 0), (0, 0, 0),
                 (1, 28, 1), (0, 0, 0), (1, 28, 0), (0, 0, 0)])
    ret, ev = pipe_type("!")
    check("shifted symbol: '!' = shift + 1",
          ret == (1, 0)
          and ev == [(1, 42, 1), (1, 2, 1), (0, 0, 0),
                     (1, 2, 0), (1, 42, 0), (0, 0, 0)])
    ret, ev = pipe_type("café — x")
    check("unicode is skipped and counted exactly, never approximated",
          ret == (6, 2))
    check("skipped chars emit no bytes: the six typed chars, four events each",
          len(ev) == 6 * 4)
    ret, ev = pipe_type("é")
    check("skipped-only text writes nothing at all", ret == (0, 1) and ev == [])
    check("every printable US-ASCII char types except the whitespace the "
          "table has no key for",
          [c for c in string.printable if c not in ui._TYPE_CHARS]
          == ["\r", "\v", "\f"])
    check("the full US shift layer is in the table",
          all(c in ui._TYPE_CHARS for c in
              "!@#$%^&*()_+{}|:\"<>?~ABCDEFGHIJKLMNOPQRSTUVWXYZ"))
    rfd, wfd = os.pipe()
    kb = ui.VirtualKeyboard.for_fd(wfd)
    kb.close()
    msg = raises_msg(RuntimeError, kb.type_text, "x")
    check("type_text after close -> RuntimeError naming the closed device",
          msg is not None and "closed" in msg)
    os.close(rfd)


for test in (t_coverage, t_codes, t_key_syms_errors, t_ioctl_sequence,
             t_pipe_events, t_close_paths, t_open_errors,
             t_send_chord, t_type_text):
    print(f"--- {test.__name__}")
    test()

print()
if FAILS:
    print(f"FAILED: {len(FAILS)} check(s):")
    for name in FAILS:
        print(f"  - {name}")
    raise SystemExit(1)
print("ALL CHECKS PASSED")
