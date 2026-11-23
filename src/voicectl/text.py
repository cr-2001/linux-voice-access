"""text.py — the `text` executor (HS-76.3, DESIGN.md pipeline 6): put a
transcript into the focused app.

Mechanism (X11, zero privilege — AGENTS.md #4): save both selections with
`xclip -o`, hand the new text to CLIPBOARD with `xclip -i -r` (the retaining
fork outlives this call, so the app can still fetch the text when it services
the paste), synthesize one Ctrl+V through pynput's XTEST backend, wait
restore_ms, then put the saved selections back. Save/restore is a safety
invariant: dictation must not silently eat what the user copied earlier.

Only CLIPBOARD is written, because Ctrl+V pastes CLIPBOARD. PRIMARY
(middle-click) is only ever read and restored: an app may claim PRIMARY while
handling the paste, and the user's middle-click contents must survive that.
If CLIPBOARD held nothing before, the transcript is left in it — the user can
paste again; inventing an empty PRIMARY would be a selection that never
existed.

Headless honesty: `import voicectl.text` works without DISPLAY (pynput is
imported lazily inside the key-synthesis step), available() says exactly what
is missing, and paste_text() raises instead of pretending to paste.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time

RESTORE_MS = 750  # Ctrl+V -> selection restore; the app must fetch first
_XCLIP_TIMEOUT_S = 3.0  # a wedged selection owner must not wedge us


def available() -> tuple[bool, str]:
    """(ok, why_not) for the paste path: the xclip binary and an X display.
    DISPLAY is read from our own environment — the daemon runs inside the
    owner's Plasma/X11 session, so it inherits the same value a terminal shows
    (host-profile.md: XDG_SESSION_TYPE=x11)."""
    if shutil.which("xclip") is None:
        return False, "xclip binary not found (dnf install xclip)"
    if not os.environ.get("DISPLAY"):
        return False, "DISPLAY is not set (needs the X11 session environment)"
    return True, ""


def _xclip() -> str:
    binary = shutil.which("xclip")
    if binary is None:
        raise RuntimeError("xclip not found — install it (dnf install xclip); the "
                           "text executor needs it to save, set and restore selections")
    return binary


def _read_selection(selection: str) -> bytes | None:
    """Current bytes of a selection, None when it holds nothing we can read.
    `xclip -o` exits non-zero for an unowned selection (the common empty case)
    and can hang forever if the owning app died mid-handoff, so the read is
    bounded: a timeout is treated as "nothing to restore", never as a crash."""
    proc = subprocess.Popen([_xclip(), "-o", "-selection", selection],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        out, _ = proc.communicate(timeout=_XCLIP_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.communicate()
        except subprocess.TimeoutExpired:  # SIGKILL ignored (uninterruptible sleep):
            pass                           # abandon the read, forget the child
        print(f"voicectl.text: reading {selection} timed out — treating it as empty",
              file=sys.stderr)
        return None
    return out or None


def _write_selection(selection: str, payload: bytes) -> None:
    """Take ownership of a selection with a retaining xclip. `-r` forks a child
    that outlives the parent (and this call): the paste target asks for the
    selection text only after Ctrl+V reaches it, so a non-retaining write could
    find no owner by then."""
    proc = subprocess.Popen([_xclip(), "-i", "-selection", selection, "-r"],
                            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    try:
        proc.communicate(input=payload, timeout=_XCLIP_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.communicate()
        except subprocess.TimeoutExpired:
            pass  # unkillable child; the ownership attempt failed either way
        raise RuntimeError(f"xclip did not take {selection} (no X server?)")
    if proc.returncode != 0:
        raise RuntimeError(f"xclip -i -selection {selection} exited {proc.returncode}")


def _send_ctrl_v() -> None:
    """One synthetic Ctrl+V: pynput's XTEST backend injects a real key event for
    the focused window. Passive-safe like the PTT listener — no grab, no key is
    swallowed for anyone else."""
    try:
        from pynput import keyboard  # lazy: keeps module import headless-clean
    except ImportError as e:  # no X connection / package missing
        raise RuntimeError(f"pynput unavailable for Ctrl+V: {e}") from e
    ctrl = keyboard.Controller()
    ctrl.press(keyboard.Key.ctrl)
    try:
        ctrl.tap("v")
    finally:
        ctrl.release(keyboard.Key.ctrl)


def paste_text(text: str, restore_ms: int = RESTORE_MS) -> None:
    """Type `text` into the focused app via clipboard + Ctrl+V.

    Order matters: read CLIPBOARD, read PRIMARY, set CLIPBOARD, Ctrl+V, wait
    restore_ms (the app fetches the selection during that window), restore.
    Raises RuntimeError naming what is missing (xclip, DISPLAY, pynput) rather
    than failing silently — a dictation that did not land must be visible."""
    ok, why = available()
    if not ok:
        raise RuntimeError(f"cannot paste: {why}")
    clipboard = _read_selection("clipboard")
    primary = _read_selection("primary")
    _write_selection("clipboard", text.encode())
    _send_ctrl_v()
    if restore_ms > 0:
        time.sleep(restore_ms / 1000.0)
    if clipboard is not None:
        _write_selection("clipboard", clipboard)
    if primary is not None:  # never create a PRIMARY that did not exist
        _write_selection("primary", primary)
