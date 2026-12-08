#!/usr/bin/env python3
"""lib/guest_mouse.py — one uinput absolute-pointer CLICK inside the guest
(e2e harness only: production owns a keyboard, never a pointer).

Why this exists (VS-7 b13 triage 2026-12-08): a focus verdict stays fresh
only when its focused event is emitted AFTER the window's activation push,
so paste cells must re-anchor focus with a push-free move. Konsole answers
no keyboard chord with a focus event (measured: F10, Ctrl+Alt+Home/Right,
split chords), and a plain mouse click inside the terminal re-emits
terminal focus on X11. Wayland has no XTEST path and kdotool has no mouse,
so the harness synthesizes the click as a real evdev device: create an
ABS_X/ABS_Y pointer, move, press BTN_LEFT, release, destroy.

Usage (inside the guest, with uinput write access — ensure_runtime's ACL):
    ~/voicectl/.venv/bin/python tests/e2e/lib/guest_mouse.py click 640 400 \
        [--screen 1280x800]
Exit 0 + CLICKED on success; every setup step names the ioctl that failed.
"""
from __future__ import annotations

import argparse
import ctypes
import fcntl
import os
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]  # tests/e2e/lib/guest_mouse.py
sys.path.insert(0, str(REPO / "src"))

from voicectl.uinput import (_BUS_VIRTUAL, _SETTLE_S, _WRITE_GAP_S,  # noqa: E402
                             _InputEvent, _UinputSetup, UI_DEV_CREATE,
                             UI_DEV_DESTROY, UI_DEV_SETUP, UI_SET_EVBIT,
                             UI_SET_KEYBIT)

# linux/input-event-codes.h values for a pointer device.
_EV_SYN, _EV_KEY, _EV_ABS = 0x00, 0x01, 0x03
_ABS_X, _ABS_Y = 0x00, 0x01
_BTN_LEFT = 0x110
# linux/uinput.h (container kernel headers, 2026-12-08, cited values):
# UI_SET_ABSBIT = _IOW('U', 103, int); UI_ABS_SETUP = _IOW('U', 4,
# struct uinput_abs_setup=28B) — the struct is code + 2 implicit pad +
# input_absinfo{value, minimum, maximum, fuzz, flat, resolution} (6 int32,
# NOT the 7-field non-UAPI spelling). Getting these from memory produced
# SWBIT+LEDBIT numbers instead (EINVAL on the guest; the headers settle it).
UI_SET_ABSBIT = 0x40045567
UI_ABS_SETUP = 0x401c5504


class _UinputAbsSetup(ctypes.Structure):
    """struct uinput_abs_setup (linux/uinput.h): axis code + implicit pad
    + input_absinfo. struct uinput_setup carries no abs arrays (uinput.py
    keeps it 92-byte size-stable), so an absolute-axis device declares
    its extent through THIS payload instead."""
    _fields_ = [("code", ctypes.c_uint16),
                ("value", ctypes.c_int32),
                ("minimum", ctypes.c_int32),
                ("maximum", ctypes.c_int32),
                ("fuzz", ctypes.c_int32),
                ("flat", ctypes.c_int32),
                ("resolution", ctypes.c_int32)]


def _event(ev_type: int, code: int, value: int) -> bytes:
    ev = _InputEvent()
    ev.type, ev.code, ev.value = ev_type, code, value
    return bytes(ev)


def click(x: int, y: int, screen_w: int, screen_h: int) -> None:
    fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
    try:
        try:
            fcntl.ioctl(fd, UI_SET_EVBIT, _EV_ABS)
            fcntl.ioctl(fd, UI_SET_ABSBIT, _ABS_X)
            fcntl.ioctl(fd, UI_SET_ABSBIT, _ABS_Y)
            fcntl.ioctl(fd, UI_SET_EVBIT, _EV_KEY)
            fcntl.ioctl(fd, UI_SET_KEYBIT, _BTN_LEFT)
        except OSError as e:
            raise RuntimeError(
                f"uinput setup failed at UI_SET_EVBIT/ABSBIT/KEYBIT: {e}") from e
        for code, maximum in ((_ABS_X, screen_w - 1), (_ABS_Y, screen_h - 1)):
            axis = _UinputAbsSetup()
            axis.code = code
            axis.maximum = maximum
            axis.resolution = 1
            try:
                fcntl.ioctl(fd, UI_ABS_SETUP, axis)
            except OSError as e:
                raise RuntimeError(
                    f"UI_ABS_SETUP (axis {code}) failed: {e}") from e
        setup = _UinputSetup()
        setup.bustype = _BUS_VIRTUAL
        setup.name = b"voicectl-e2e-mouse"
        try:
            fcntl.ioctl(fd, UI_DEV_SETUP, setup)
            fcntl.ioctl(fd, UI_DEV_CREATE)
        except OSError as e:
            raise RuntimeError(f"UI_DEV_SETUP/CREATE failed: {e}") from e
        time.sleep(_SETTLE_S)  # evdev node must be visible before events
        try:
            payload = (
                _event(_EV_ABS, _ABS_X, x) + _event(_EV_ABS, _ABS_Y, y)
                + _event(_EV_SYN, 0, 0)
                + _event(_EV_KEY, _BTN_LEFT, 1) + _event(_EV_SYN, 0, 0)
                + _event(_EV_KEY, _BTN_LEFT, 0) + _event(_EV_SYN, 0, 0))
            step = ctypes.sizeof(_InputEvent)
            for i in range(0, len(payload), step):
                os.write(fd, payload[i:i + step])
                time.sleep(_WRITE_GAP_S)
        finally:
            fcntl.ioctl(fd, UI_DEV_DESTROY)
    finally:
        os.close(fd)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["click"])
    ap.add_argument("x", type=int)
    ap.add_argument("y", type=int)
    ap.add_argument("--screen", default="1280x800",
                    help="device screen extent WxH (abs axis max)")
    args = ap.parse_args()
    w, _, h = args.screen.partition("x")
    click(args.x, args.y, int(w), int(h))
    print("CLICKED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
