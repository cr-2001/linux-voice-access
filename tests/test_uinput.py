#!/usr/bin/env python
"""The uinput virtual keyboard, headless: the byte stream is proven over a pipe.

Run: python tests/test_uinput.py (nothing touches /dev/uinput).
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

import linux_voice_access.uinput as ui


def raises_msg(exc: type, fn, *a, **kw) -> str | None:
    """Message of the expected exception, or None when it did not raise."""
    try:
        fn(*a, **kw)
    except exc as e:
        return str(e)
    return None


RECORD = ctypes.sizeof(ui._InputEvent)  # struct input_event, padded


def decode(data: bytes) -> list[tuple[int, int, int]]:
    """(type, code, value) of every record: the trailing Hhi payload of
    each fixed-size event, skipping the kernel-stamped timeval."""
    return [struct.unpack_from("<Hhi", data, i + RECORD - 8) for i in range(0, len(data), RECORD)]


def pipe_roundtrip(target: str) -> list[tuple[int, int, int]]:
    """send_chord() through a pipe-backed keyboard and decode exactly the bytes
    a real /dev/uinput would have received."""
    rfd, wfd = os.pipe()
    try:
        kb = ui.VirtualKeyboard.for_fd(wfd)
        kb.send_chord(target)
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


def test_every_keysym_of_every_keys_chord_in_the_shipped_command_map_has_a_keycode():
    toml = Path(__file__).resolve().parents[1] / "grammar" / "commands.toml"
    with toml.open("rb") as fh:
        cmap = tomllib.load(fh)
    chords: list[str] = []
    for cmd in cmap["command"]:
        if cmd["action"] == "keys":
            # A space-separated target is a sequence (e.g. "Return Return"):
            # the executor sends one chord per token, so each token must map.
            chords += cmd["target"].split()
            for override in cmd.get("in", {}).values():
                chords += override.split()
    missing = sorted(
        {tok for chord in chords for tok in chord.split("+") if tok not in ui.KEYCODES}
    )
    assert not missing, (
        f"every keysym of every live keys chord (targets + in overrides, "
        f"{len(chords)} chords) maps in KEYCODES"
    )
    if missing:
        print(f"      unmapped tokens: {missing}")
    targets = {cmd["target"] for cmd in cmap["command"] if cmd["action"] == "keys"}
    assert len(targets) == 43, "map carries the expected 43 keys targets"


# --- 2. exact codes (linux/input-event-codes.h) --------------------------------


def test_keycode_values_match_linux_input_event_codes_and_chords_resolve_modifiers_first():
    kc = ui.KEYCODES
    for name, code in (
        ("Next", 109),
        ("Prior", 104),
        ("Page_Down", 109),
        ("Page_Up", 104),
        ("Return", 28),
        ("Escape", 1),
        ("Tab", 15),
        ("Home", 102),
        ("End", 107),
        ("Left", 105),
        ("Right", 106),
        ("Up", 103),
        ("Down", 108),
        ("F5", 63),
        ("XF86AudioPlay", 164),
        ("XF86AudioStop", 168),
        ("XF86AudioNext", 163),
        ("XF86AudioPrev", 165),
        ("XF86AudioMute", 113),
        ("XF86AudioRaiseVolume", 115),
        ("XF86AudioLowerVolume", 114),
    ):
        assert kc.get(name) == code, f"{name} = {code}"
    for spell, code in (
        ("ctrl", 29),
        ("Ctrl", 29),
        ("shift", 42),
        ("Shift", 42),
        ("alt", 56),
        ("Alt", 56),
        ("super", 125),
        ("Super", 125),
    ):
        assert kc.get(spell) == code, f"modifier {spell!r} = LEFT variant {code}"
    assert ui.event_codes_for_chord("Ctrl+Shift+Tab") == [29, 42, 15], (
        "event_codes_for_chord resolves a chord to codes, modifiers first"
    )
    assert RECORD == 24, "input_event is the expected 24-byte record (x86_64)"
    assert ctypes.sizeof(ui._UinputSetup) == 92, (
        "uinput_setup is the expected 92-byte record (size-stable)"
    )
    print(f"      KEYCODES size: {len(kc)}")


# --- 3. unknown / empty keysyms --------------------------------------------------


def test_an_unmappable_chord_raises_value_error_naming_the_offending_token():
    msg = raises_msg(ValueError, ui.event_codes_for_chord, "Hyper+Left")
    assert msg is not None and "Hyper" in msg and "KEYCODES" in msg, (
        "unknown keysym -> ValueError naming the token and KEYCODES"
    )
    msg = raises_msg(ValueError, ui.event_codes_for_chord, "Alt+Hyper")
    assert msg is not None and "Hyper" in msg, "unknown final key is caught too"
    for bad in ("", "Ctrl+", "Alt++Left"):
        msg = raises_msg(ValueError, ui.event_codes_for_chord, bad)
        assert msg is not None, f"empty token in {bad!r} -> ValueError"
    msg = raises_msg(ValueError, ui.event_codes_for_chord, None)
    assert msg is not None, "None target -> ValueError"


# --- 3b. the exact ioctl sequence a real create would send -------------------


def test_keyboard_setup_sends_evbit_then_one_keybit_per_key_then_setup_then_create_with_the_header_u_base_ioctl_numbers():
    """Record the syscalls VirtualKeyboard.__init__ issues and pin the ioctl
    numbers: a wrong number looks identical to a refused setup (EINVAL).
    Fake open hands /dev/null; fake ioctl records only."""
    fd = os.open(os.devnull, os.O_WRONLY)
    calls: list[tuple[int, object]] = []
    real_open, real_ioctl = os.open, ui.fcntl.ioctl
    try:

        def fake_open(path, flags, *a):
            assert path == "/dev/uinput", "open targets /dev/uinput"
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
    nbits = len(set(ui.KEYCODES.values())) + len(set(ui.BUTTONS.values()))
    assert (
        cmds
        == [ui.UI_SET_EVBIT]
        + [ui.UI_SET_KEYBIT] * nbits
        + [ui.UI_SET_EVBIT]
        + [ui.UI_SET_RELBIT] * 2
        + [ui.UI_DEV_SETUP, ui.UI_DEV_CREATE]
        and calls[0][1] == 1
        and calls[nbits + 1][1] == 2
        and [a for c, a in calls[nbits + 2 : nbits + 4]] == [0, 1]
        and (ui.UI_SET_KEYBIT, ui.BUTTONS["left"]) in calls
        and (ui.UI_SET_KEYBIT, ui.BUTTONS["right"]) in calls
        and (ui.UI_SET_KEYBIT, ui.BUTTONS["middle"]) in calls
        and calls[-2][1].__class__.__name__ == "_UinputSetup"
    ), (
        "EV_KEY evbit, then one KEYBIT per keycode AND per button (BTN_LEFT, "
        "BTN_RIGHT, BTN_MIDDLE included — one device, VS-131 + VS-127), then "
        "the EV_REL evbit, REL_X and REL_Y relbits, then SETUP, then CREATE — "
        "in exactly that order"
    )
    assert (
        ui.UI_DEV_CREATE == 0x5501
        and ui.UI_DEV_DESTROY == 0x5502
        and ui.UI_DEV_SETUP == 0x405C5503
        and ui.UI_SET_EVBIT == 0x40045564
        and ui.UI_SET_KEYBIT == 0x40045565
        and ui.UI_SET_RELBIT == 0x40045566
    ), (
        "ioctl numbers are the header's 'U' base (CREATE 0x5501, "
        "DESTROY 0x5502, SETUP 0x405C5503, RELBIT 0x40045566) — never the "
        "pre-2.6.23 0xAE01"
    )


# --- 4. the exact event stream over a pipe fd ------------------------------------


def test_a_sent_chord_presses_modifiers_then_key_and_releases_in_reverse_order_with_a_syn_after_each_batch():
    assert pipe_roundtrip("Alt+Left") == [
        (1, 56, 1),
        (1, 105, 1),
        (0, 0, 0),
        (1, 105, 0),
        (1, 56, 0),
        (0, 0, 0),
    ], "Alt+Left: mods down, key down, SYN, key up, mod up, SYN"
    assert pipe_roundtrip("Ctrl+Shift+Tab") == [
        (1, 29, 1),
        (1, 42, 1),
        (1, 15, 1),
        (0, 0, 0),
        (1, 15, 0),
        (1, 42, 0),
        (1, 29, 0),
        (0, 0, 0),
    ], "Ctrl+Shift+Tab: modifiers released in REVERSE order"
    assert pipe_roundtrip("XF86AudioPlay") == [(1, 164, 1), (0, 0, 0), (1, 164, 0), (0, 0, 0)], (
        "a bare key gets one batch per direction (no stray events)"
    )


# --- 5. close paths -----------------------------------------------------------------


def test_sending_after_close_raises_naming_the_closed_device_and_close_is_idempotent_and_really_closes_the_fd():
    rfd, wfd = os.pipe()
    with ui.VirtualKeyboard.for_fd(wfd) as kb:  # context manager closes
        kb.send_chord("Space")
    msg = raises_msg(RuntimeError, kb.send_chord, "Space")
    assert msg is not None and "closed" in msg, (
        "send after close -> RuntimeError naming the closed device"
    )
    ok = True
    try:
        kb.close()  # teardown + interpreter exit may both reach it
    except Exception:
        ok = False
    assert ok, "close() is idempotent"
    data = b""
    while True:
        chunk = os.read(rfd, 65536)
        if not chunk:
            break
        data += chunk
    os.close(rfd)
    assert decode(data) == [(1, 57, 1), (0, 0, 0), (1, 57, 0), (0, 0, 0)], (
        "the fd written by for_fd really is closed by close()"
    )


# --- 6. open / setup failures name the installer --------------------------------------


def test_every_keyboard_setup_failure_raises_naming_the_remedy_in_the_error_message():
    real_open = os.open
    real_fcntl = ui.fcntl
    try:
        os.open = lambda *a, **kw: (_ for _ in ()).throw(
            FileNotFoundError(errno.ENOENT, "No such file or directory")
        )
        msg = raises_msg(RuntimeError, ui.VirtualKeyboard)
        assert msg is not None and "modprobe uinput" in msg and "install-uinput-rule.sh" in msg, (
            "missing /dev/uinput -> RuntimeError naming modprobe + installer"
        )

        os.open = lambda *a, **kw: (_ for _ in ()).throw(
            PermissionError(errno.EACCES, "Permission denied")
        )
        msg = raises_msg(RuntimeError, ui.VirtualKeyboard)
        assert msg is not None and "install-uinput-rule.sh" in msg and "uaccess" in msg, (
            "unwritable /dev/uinput -> RuntimeError naming the installer (uaccess)"
        )

        fd = real_open(os.devnull, os.O_WRONLY)  # a real fd: close() on the
        os.open = lambda *a, **kw: fd  # failure path must work
        ui.fcntl = types.SimpleNamespace(
            ioctl=lambda *a, **kw: (_ for _ in ()).throw(OSError(errno.EINVAL, "Invalid argument"))
        )
        msg = raises_msg(RuntimeError, ui.VirtualKeyboard)
        assert msg is not None and "install-uinput-rule.sh" in msg and "KEYBIT" in msg, (
            "ioctl EINVAL during setup -> RuntimeError naming the step and the installer"
        )
    finally:
        os.open = real_open
        ui.fcntl = real_fcntl


# --- 7. paste-chord syntax -> send_paste_chord --------------------------------


def pipe_send_chord(spec: str) -> list[tuple[int, int, int]]:
    """send_paste_chord() through a pipe-backed keyboard: the paste-chord spec,
    decoded as the exact event bytes the kernel would have seen."""
    rfd, wfd = os.pipe()
    try:
        kb = ui.VirtualKeyboard.for_fd(wfd)
        kb.send_paste_chord(spec)
        kb.close()
        data = b""
        while True:
            chunk = os.read(rfd, 65536)
            if not chunk:
                return decode(data)
            data += chunk
    finally:
        os.close(rfd)


def test_a_paste_chord_spec_folds_aliases_to_keycode_spellings_and_injects_the_exactly_ordered_event_stream():
    assert (
        ui.chord_tokens("shift+insert") == "shift+Insert"
        and ui.chord_tokens("page_up") == "Page_Up"
        and ui.chord_tokens("enter") == "Return"
        and ui.chord_tokens("ctrl+shift+v") == "ctrl+shift+v"
    ), "chord_tokens maps the named key tokens to KEYCODES spellings"
    assert (
        ui.chord_tokens("meta+v") == "super+v"
        and ui.chord_tokens("win+v") == "super+v"
        and ui.chord_tokens(" Ctrl + Control + V ") == "ctrl+v"
    ), "meta folds into super, aliases and repeats fold like text.parse_chord"
    msg = raises_msg(ValueError, ui.chord_tokens, "hyper+v")
    assert msg is not None, "unknown modifier -> ValueError"
    msg = raises_msg(ValueError, ui.chord_tokens, "ctrl+")
    assert msg is not None, "empty token -> ValueError"
    msg = raises_msg(ValueError, ui.chord_tokens, "ctrl+shift")
    assert msg is not None, "modifier-only -> ValueError"
    assert pipe_send_chord("ctrl+v") == [
        (1, 29, 1),
        (1, 47, 1),
        (0, 0, 0),
        (1, 47, 0),
        (1, 29, 0),
        (0, 0, 0),
    ], "ctrl+v stream: ctrl down, v (47) down, SYN, v up, ctrl up, SYN"
    assert pipe_send_chord("meta+v") == [
        (1, 125, 1),
        (1, 47, 1),
        (0, 0, 0),
        (1, 47, 0),
        (1, 125, 0),
        (0, 0, 0),
    ], "meta+v injects super (125)"
    assert pipe_send_chord("shift+insert") == [
        (1, 42, 1),
        (1, 110, 1),
        (0, 0, 0),
        (1, 110, 0),
        (1, 42, 0),
        (0, 0, 0),
    ], "shift+insert injects Insert 110"
    rfd, wfd = os.pipe()
    try:
        kb = ui.VirtualKeyboard.for_fd(wfd)
        msg = raises_msg(ValueError, kb.send_paste_chord, "ctrl+hyper")
        assert msg is not None and "hyper" in msg, (
            "unknown key token -> the event_codes_for_chord ValueError naming it"
        )
        kb.close()
    finally:
        os.close(rfd)


# --- 8. type_text: the char table, the stream, the counts ---------------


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


def test_type_text_types_us_ascii_chars_with_shift_pairs_and_skips_unicode_counting_it_exactly():
    ret, ev = pipe_type("A b1\n")
    assert ret == (5, 0), "return contract: (typed, skipped) for five covered chars"
    assert ev == [
        (1, 42, 1),
        (1, 30, 1),
        (0, 0, 0),
        (1, 30, 0),
        (1, 42, 0),
        (0, 0, 0),
        (1, 57, 1),
        (0, 0, 0),
        (1, 57, 0),
        (0, 0, 0),
        (1, 48, 1),
        (0, 0, 0),
        (1, 48, 0),
        (0, 0, 0),
        (1, 2, 1),
        (0, 0, 0),
        (1, 2, 0),
        (0, 0, 0),
        (1, 28, 1),
        (0, 0, 0),
        (1, 28, 0),
        (0, 0, 0),
    ], "'A' = shift down, a down, SYN, a up, shift up, SYN; then space, b, 1 and \\n as Return"
    ret, ev = pipe_type("!")
    assert ret == (1, 0) and ev == [
        (1, 42, 1),
        (1, 2, 1),
        (0, 0, 0),
        (1, 2, 0),
        (1, 42, 0),
        (0, 0, 0),
    ], "shifted symbol: '!' = shift + 1"
    ret, ev = pipe_type("café — x")
    assert ret == (6, 2), "unicode is skipped and counted exactly, never approximated"
    assert len(ev) == 6 * 4, "skipped chars emit no bytes: the six typed chars, four events each"
    ret, ev = pipe_type("é")
    assert ret == (0, 1) and ev == [], "skipped-only text writes nothing at all"
    assert [c for c in string.printable if c not in ui._TYPE_CHARS] == ["\r", "\v", "\f"], (
        "every printable US-ASCII char types except the whitespace the table has no key for"
    )
    assert all(c in ui._TYPE_CHARS for c in '!@#$%^&*()_+{}|:"<>?~ABCDEFGHIJKLMNOPQRSTUVWXYZ'), (
        "the full US shift layer is in the table"
    )
    rfd, wfd = os.pipe()
    kb = ui.VirtualKeyboard.for_fd(wfd)
    kb.close()
    msg = raises_msg(RuntimeError, kb.type_text, "x")
    assert msg is not None and "closed" in msg, (
        "type_text after close -> RuntimeError naming the closed device"
    )
    os.close(rfd)


# --- 8. the pointer half of the device (VS-131 voice-mouse grid) ----------------


def pipe_roundtrip_calls(action) -> list[tuple[int, int, int]]:
    """Run action(kb) through a pipe-backed device and decode the bytes:
    the same proof shape as pipe_roundtrip, for any sender."""
    rfd, wfd = os.pipe()
    try:
        kb = ui.VirtualKeyboard.for_fd(wfd)
        action(kb)
        kb.close()
        data = b""
        while True:
            chunk = os.read(rfd, 65536)
            if not chunk:
                return decode(data)
            data += chunk
    finally:
        os.close(rfd)


def test_move_events_compose_rel_axes_and_a_closing_syn_skipping_zero_axes():
    assert ui.move_events(120, -40) == [(2, 0, 120), (2, 1, -40), (0, 0, 0)], (
        "REL_X, REL_Y, SYN — linux/input-event-codes.h EV_REL=2, REL_X=0, REL_Y=1"
    )
    assert ui.move_events(0, 7) == [(2, 1, 7), (0, 0, 0)], "a zero axis writes no event"
    assert ui.move_events(0, 0) == [(0, 0, 0)], "a zero step is its SYN alone"
    msg = raises_msg(ValueError, ui.move_events, 1.5, 0)
    assert msg is not None and "integer" in msg, "a fractional step names itself"


def test_click_events_press_and_release_each_registered_button_around_syn_batches():
    assert ui.click_events("left") == [
        (1, 272, 1),
        (0, 0, 0),
        (1, 272, 0),
        (0, 0, 0),
    ], "BTN_LEFT 272 (0x110) down, SYN, up, SYN — the bare-key batch shape"
    assert ui.click_events("right") == [
        (1, 273, 1),
        (0, 0, 0),
        (1, 273, 0),
        (0, 0, 0),
    ], "BTN_RIGHT 273 (0x111) — linux/input-event-codes.h"
    assert ui.click_events("middle") == [
        (1, 274, 1),
        (0, 0, 0),
        (1, 274, 0),
        (0, 0, 0),
    ], "BTN_MIDDLE 274 (0x112) — the batch shape is the button's, not the name's"
    msg = raises_msg(ValueError, ui.click_events, "thumb")
    assert msg is not None and "thumb" in msg and "BUTTONS" in msg, (
        "an unregistered button raises naming itself and the table to fix"
    )


def test_send_move_and_send_click_write_exactly_the_composed_events_and_name_a_closed_device():
    assert pipe_roundtrip_calls(lambda kb: kb.send_move(-640, 400)) == [
        (2, 0, -640),
        (2, 1, 400),
        (0, 0, 0),
    ], "send_move writes exactly move_events"
    for button, code in (("left", 272), ("right", 273), ("middle", 274)):
        assert pipe_roundtrip_calls(lambda kb, btn=button: kb.send_click(btn)) == [
            (1, code, 1),
            (0, 0, 0),
            (1, code, 0),
            (0, 0, 0),
        ], f"send_click({button!r}) writes exactly click_events"
    rfd2, wfd2 = os.pipe()
    kb2 = ui.VirtualKeyboard.for_fd(wfd2)
    msg = raises_msg(ValueError, kb2.send_click, "thumb")
    assert msg is not None and "thumb" in msg, (
        "send_click validates the button through click_events before any write"
    )
    kb2.close()
    os.close(rfd2)
    rfd, wfd = os.pipe()
    kb = ui.VirtualKeyboard.for_fd(wfd)
    kb.close()
    msg = raises_msg(RuntimeError, kb.send_move, 1, 0)
    assert msg is not None and "closed" in msg, (
        "send_move after close -> RuntimeError naming the closed device"
    )
    os.close(rfd)
