"""uinput.py — a kernel virtual keyboard on /dev/uinput, stdlib-only
(VS-14): the `keys` executor's Wayland-surviving backend.

Why uinput: xdotool injects through XTEST, which is a call into the X
server — under Wayland there is no X server owning input, so every X-based
injector is dead there. uinput is compositor-agnostic: the kernel creates
a device of its own and every event written to it enters the input stack
exactly like a real hardware keystroke, so KWin, Wayland-native apps and
XWayland clients all see the same key events.

Permission model: /dev/uinput is root-owned by default, and the daemon
runs unprivileged (AGENTS.md #4). scripts/install-uinput-rule.sh (run
once by the owner, sudo) installs a udev rule tagging the device uaccess
— logind then ACLs /dev/uinput read|write to whoever owns the active
local seat — plus a modules-load.d entry so the module is there at boot.
No group membership, no setuid; SSH sessions get nothing.

Stdlib-only (AGENTS.md #4): this is ctypes + os + fcntl. python-evdev
would add a compiled dependency we cannot verify on the host for four
ioctls and one struct write.

Values cite linux/input-event-codes.h (KEY_*, EV_*, BUS_VIRTUAL) and
linux/uinput.h (uinput_setup, UI_* ioctl numbers). Keysym names are
xdotool-compatible, so one grammar target string resolves to the same key
on either backend.
"""
from __future__ import annotations

import ctypes
import fcntl
import os
import time

# linux/input-event-codes.h EV_* bits and the uinput ioctl numbers, derived
# per include/uapi/linux/uinput.h: UINPUT_IOCTL_BASE is 'U' (0x55), so
# UI_DEV_CREATE = _IO('U',1) = 0x5501, UI_DEV_DESTROY = _IO('U',2) = 0x5502,
# UI_SET_EVBIT = _IOW('U',100,int) = 0x40045564, UI_SET_KEYBIT = 0x40045565,
# UI_DEV_SETUP = _IOW('U',3,struct uinput_setup=92B) = 0x405C5503.
# The 0xAE01/0xAE02 numbers that float around userspace examples predate
# 2.6.23's base change to 'U'; the current handler answers any 0xAE command
# with -EINVAL (no compat shim). Device description goes through
# UI_DEV_SETUP, never the legacy write(struct uinput_user_dev): the kernel
# rejects any such write whose length is not its CURRENT sizeof, and that
# struct grew with ABS_CNT.
_EV_SYN, _EV_KEY = 0x00, 0x01
_SYN_REPORT = 0x00
_BUS_VIRTUAL = 0x06           # BUS_VIRTUAL
UI_SET_EVBIT = 0x40045564
UI_SET_KEYBIT = 0x40045565
UI_DEV_SETUP = 0x405C5503
UI_DEV_CREATE = 0x00005501
UI_DEV_DESTROY = 0x00005502
_NAME_MAX = 80                # UINPUT_MAX_NAME_SIZE

_SETTLE_S = 0.15              # UI_DEV_CREATE -> evdev node visible to readers
_WRITE_GAP_S = 0.001          # pacing between events, like `xdotool key`

# Key event codes, linux/input-event-codes.h values. Names are the
# xdotool keysyms the grammar uses: capitalized navigation names, the
# lowercase (and capitalized, as the map's chord prefixes spell them)
# modifiers, and the XF86 consumer names. Letters are physical layout
# order (QWERTY scan order), so a chord sends what the user's finger
# location means, independent of the active keyboard layout.
KEYCODES: dict[str, int] = {
    # Modifiers — LEFT variants only: applications read the left keys for
    # chords (KEY_LEFTCTRL 29, LEFTSHIFT 42, LEFTALT 56, LEFTMETA 125).
    "ctrl": 29, "Ctrl": 29,
    "shift": 42, "Shift": 42,
    "alt": 56, "Alt": 56,
    "super": 125, "Super": 125,
    # Navigation — xdotool's Next/Prior are the page keys.
    "Escape": 1, "Return": 28, "Tab": 15, "Space": 57,
    "BackSpace": 14, "Delete": 111, "Insert": 110,
    "Home": 102, "End": 107, "Prior": 104, "Next": 109,
    "Page_Up": 104, "Page_Down": 109,
    "Left": 105, "Right": 106, "Up": 103, "Down": 108,
    # Letters (KEY_A 30 .. KEY_M 50 scan order) and the top-row digits.
    "a": 30, "b": 48, "c": 46, "d": 32, "e": 18, "f": 33, "g": 34,
    "h": 35, "i": 23, "j": 36, "k": 37, "l": 38, "m": 50, "n": 49,
    "o": 24, "p": 25, "q": 16, "r": 19, "s": 31, "t": 20, "u": 22,
    "v": 47, "w": 17, "x": 45, "y": 21, "z": 44,
    "1": 2, "2": 3, "3": 4, "4": 5, "5": 6, "6": 7, "7": 8, "8": 9,
    "9": 10, "0": 11,
    # Function keys: F1..F10 = 59..68, F11/F12 = 87/88 (KEY_F11, KEY_F12).
    "F1": 59, "F2": 60, "F3": 61, "F4": 62, "F5": 63, "F6": 64,
    "F7": 65, "F8": 66, "F9": 67, "F10": 68, "F11": 87, "F12": 88,
    # Printable punctuation (US layout positions).
    "minus": 12, "equal": 13, "bracketleft": 26, "bracketright": 27,
    "backslash": 43, "semicolon": 39, "apostrophe": 40, "grave": 41,
    "comma": 51, "period": 52, "slash": 53,
    # Consumer/AC keys — same xdotool names as the map's media targets.
    "XF86AudioPlay": 164,       # KEY_PLAYPAUSE
    "XF86AudioStop": 168,       # KEY_STOP
    "XF86AudioNext": 163,       # KEY_NEXTSONG
    "XF86AudioPrev": 165,       # KEY_PREVIOUSSONG
    "XF86AudioMute": 113,       # KEY_MUTE
    "XF86AudioRaiseVolume": 115,  # KEY_VOLUMEUP
    "XF86AudioLowerVolume": 114,  # KEY_VOLUMEDOWN
}


def key_syms(target: str) -> list[int]:
    """Resolve a chord 'Mod+Mod+Key' to event codes: modifiers first, the
    key last. Unknown or empty tokens raise a ValueError naming the token:
    guessing a code for a name we do not ship is how a chord silently
    delivers the wrong keystroke."""
    if not target:
        raise ValueError(f"empty keys target {target!r} — expected 'Key' "
                         "or 'Mod+Key'")
    codes: list[int] = []
    for token in str(target).split("+"):
        if not token:
            raise ValueError(f"empty keysym token in {target!r} — expected "
                             "'Key' or 'Mod+Key'")
        try:
            codes.append(KEYCODES[token])
        except KeyError:
            raise ValueError(
                f"unknown keysym {token!r} in {target!r} — not in "
                "uinput.KEYCODES (add its exact xdotool-compatible name "
                "there)") from None
    return codes


# Paste-chord tokens (VS-32). The paste route hands send_chord the same
# [exec] chord syntax text.parse_chord validates, and parse_chord runs in
# main() at startup too — but uinput stays dependency-free (AGENTS.md #4)
# and tokenizes on its own; the two parsers accept the same vocabulary.
# The modifier aliases match text._MOD_ALIASES; meta means the super key
# (KEY_LEFTMETA 125), because that is the uinput spelling of the same key.
_CHORD_MODS = {"ctrl": "ctrl", "control": "ctrl", "shift": "shift",
               "alt": "alt", "option": "alt",
               "meta": "super", "super": "super", "win": "super",
               "cmd": "super"}
# Named key tokens in lower-case chord spelling -> KEYCODES names. Single
# characters pass through: KEYCODES already spells digits and lowercase
# letters as themselves, and an unknown token stays key_syms' ValueError —
# neither parser guesses a keystroke it does not ship.
_CHORD_KEYS = {"insert": "Insert", "delete": "Delete", "home": "Home",
               "end": "End", "page_up": "Page_Up", "page_down": "Page_Down",
               "down": "Down", "left": "Left", "right": "Right", "up": "Up",
               "tab": "Tab", "escape": "Escape", "return": "Return",
               "enter": "Return"}


def chord_tokens(spec: str) -> str:
    """A paste-chord spec ('ctrl+shift+v', 'shift+insert', 'v') as a
    key_syms target ('ctrl+shift+v', 'shift+Insert', 'v'). Pure and
    unit-checkable; send_chord just feeds the result to send(). Case- and
    whitespace-tolerant like text.parse_chord, with repeated modifiers
    folded; a modifier-only or empty chord raises ValueError."""
    parts = [p.strip().lower() for p in spec.split("+")]
    if not spec.strip() or any(p == "" for p in parts):
        raise ValueError(f"chord {spec!r}: empty token (expected e.g. "
                         "'ctrl+shift+v')")
    *mods, key = parts
    tokens: list[str] = []
    for m in mods:
        c = _CHORD_MODS.get(m)
        if c is None:
            raise ValueError(f"chord {spec!r}: unknown modifier {m!r} "
                             "(known: ctrl, shift, alt, meta/super/win)")
        if c not in tokens:
            tokens.append(c)
    if key in _CHORD_MODS:
        raise ValueError(f"chord {spec!r}: only modifiers, no key to press")
    tokens.append(_CHORD_KEYS.get(key, key))
    return "+".join(tokens)


# The type_text character table (VS-32): char -> (shift, base key name).
# It covers the printable US-ASCII set at US-layout positions; every code
# comes from the KEYCODES map above, which cites linux/input-event-codes.h
# (KEY_A 30.., KEY_SPACE 57, KEY_RETURN 28, KEY_TAB 15, KEY_MINUS 12 ..
# KEY_SLASH 53, and the shifted layer is those same keys with KEY_LEFTSHIFT
# 42 held). Characters NOT in this table — the unicode an ASR transcript
# can carry — are skipped and counted, never approximated: a transliterated
# accent dictates the wrong word, worse than a dropped character that shows
# up honestly in the skip count.
_TYPE_CHARS: dict[str, tuple[bool, str]] = {}
for _c in "abcdefghijklmnopqrstuvwxyz0123456789":
    _TYPE_CHARS[_c] = (False, _c)
_TYPE_CHARS.update({
    " ": (False, "Space"), "\n": (False, "Return"), "\t": (False, "Tab"),
    "-": (False, "minus"), "=": (False, "equal"), "[": (False, "bracketleft"),
    "]": (False, "bracketright"), "\\": (False, "backslash"),
    ";": (False, "semicolon"), "'": (False, "apostrophe"), "`": (False, "grave"),
    ",": (False, "comma"), ".": (False, "period"), "/": (False, "slash"),
    # Shift layer, US layout: shifted char -> the key held with Shift.
    "A": (True, "a"), "B": (True, "b"), "C": (True, "c"), "D": (True, "d"),
    "E": (True, "e"), "F": (True, "f"), "G": (True, "g"), "H": (True, "h"),
    "I": (True, "i"), "J": (True, "j"), "K": (True, "k"), "L": (True, "l"),
    "M": (True, "m"), "N": (True, "n"), "O": (True, "o"), "P": (True, "p"),
    "Q": (True, "q"), "R": (True, "r"), "S": (True, "s"), "T": (True, "t"),
    "U": (True, "u"), "V": (True, "v"), "W": (True, "w"), "X": (True, "x"),
    "Y": (True, "y"), "Z": (True, "z"),
    "!": (True, "1"), "@": (True, "2"), "#": (True, "3"), "$": (True, "4"),
    "%": (True, "5"), "^": (True, "6"), "&": (True, "7"), "*": (True, "8"),
    "(": (True, "9"), ")": (True, "0"), "_": (True, "minus"),
    "+": (True, "equal"), "{": (True, "bracketleft"), "}": (True, "bracketright"),
    "|": (True, "backslash"), ":": (True, "semicolon"), '"': (True, "apostrophe"),
    "<": (True, "comma"), ">": (True, "period"), "?": (True, "slash"),
    "~": (True, "grave"),
})
del _c


class _InputEvent(ctypes.Structure):
    """struct input_event (linux/input-event-codes.h): the kernel stamps
    the real timeval itself, so callers write zeros; ctypes computes the
    natural alignment (24 bytes on x86_64)."""
    _fields_ = [("tv_sec", ctypes.c_long), ("tv_usec", ctypes.c_long),
                ("type", ctypes.c_uint16), ("code", ctypes.c_uint16),
                ("value", ctypes.c_int32)]


class _UinputSetup(ctypes.Structure):
    """struct uinput_setup (linux/uinput.h), the payload of UI_DEV_SETUP:
    id + name + ff_effects_max only — no abs arrays, so the record is
    size-stable (92 bytes) across kernel releases. For a pure-keyboard
    device only name and bustype carry meaning."""
    _fields_ = [("bustype", ctypes.c_uint16), ("vendor", ctypes.c_uint16),
                ("product", ctypes.c_uint16), ("version", ctypes.c_uint16),
                ("name", ctypes.c_char * 80),
                ("ff_effects_max", ctypes.c_uint32)]


class VirtualKeyboard:
    """One uinput virtual keyboard, held open for the process lifetime:
    the device registers as a real evdev keyboard and every written event
    is a keystroke from hardware's point of view. The daemon constructs
    it once at startup as the startup probe; the deliver closure is the
    only sender (daemon.py serializes deliveries), so no locking."""

    def __init__(self, name: str = "voicectl-virtual-keyboard",
                 dev_path: str = "/dev/uinput"):
        self.name = name
        try:
            self._fd = os.open(dev_path, os.O_WRONLY | os.O_NONBLOCK)
        except FileNotFoundError:
            raise RuntimeError(
                f"cannot open {dev_path} — the uinput module is not loaded: "
                "run 'sudo modprobe uinput', or scripts/install-uinput-rule.sh "
                "once, which loads it and installs the uaccess rule") from None
        except PermissionError:
            raise RuntimeError(
                f"{dev_path} is not writable — run scripts/install-uinput-rule.sh "
                "once (owner, sudo): its uaccess tag grants the active local "
                "session write access") from None
        # One phase per step: the kernel answers both an unrecognized ioctl
        # and a refused setup with the same EINVAL, so the message must say
        # WHICH command failed and with what errno — an ambiguous one
        # stranded a real host debugging session (VS-14, 2026-11-26).
        try:
            self._register()
        except OSError as e:
            self._fail(dev_path,
                       f"UI_SET_EVBIT/UI_SET_KEYBIT (0x{UI_SET_EVBIT:08x}/"
                       f"0x{UI_SET_KEYBIT:08x})", e)
        try:
            self._setup()
        except OSError as e:
            self._fail(dev_path, f"UI_DEV_SETUP (0x{UI_DEV_SETUP:08x})", e)
        try:
            self._create()
        except OSError as e:
            self._fail(dev_path, f"UI_DEV_CREATE (0x{UI_DEV_CREATE:08x})", e)
        # The kernel needs a moment to publish the evdev node; a write
        # before that races device registration and can drop the chord.
        time.sleep(_SETTLE_S)

    def _fail(self, dev_path: str, step: str, e: OSError) -> None:
        """Single failure funnel: close the fd, then raise with the phase,
        the kernel's own errno text, and what to do about it."""
        os.close(self._fd)
        self._fd = -1
        raise RuntimeError(
            f"uinput setup on {dev_path} failed at {step}: "
            f"[Errno {e.errno}] {e.strerror}. If /dev/uinput is missing or "
            "unwritable, run scripts/install-uinput-rule.sh once (sudo); "
            "otherwise this kernel rejected a documented uinput command "
            "(file a report: the ioctl numbers are cited in uinput.py)")

    @classmethod
    def for_fd(cls, fd: int,
               name: str = "voicectl-virtual-keyboard") -> VirtualKeyboard:
        """Adopt an already-open writable fd (tests hand a pipe; a log file
        works) and skip the uinput setup entirely: send() then writes
        exactly the event bytes it would write to the kernel, which is
        what proves the byte stream headless, with no /dev/uinput."""
        kb = cls.__new__(cls)
        kb.name = name
        kb._fd = fd
        return kb

    def _register(self) -> None:
        # EV_SYN needs no registration: the kernel stamps SYN_REPORT itself.
        fcntl.ioctl(self._fd, UI_SET_EVBIT, _EV_KEY)
        for code in sorted(set(KEYCODES.values())):
            fcntl.ioctl(self._fd, UI_SET_KEYBIT, code)

    def _setup(self) -> None:
        setup = _UinputSetup()
        setup.bustype = _BUS_VIRTUAL
        setup.name = self.name.encode("utf-8")[:_NAME_MAX - 1]
        fcntl.ioctl(self._fd, UI_DEV_SETUP, setup)

    def _create(self) -> None:
        fcntl.ioctl(self._fd, UI_DEV_CREATE)

    def send(self, target: str) -> None:
        """Deliver one chord: modifiers down, key down, SYN; then key up
        and modifiers up in REVERSE order (so no intermediate state is
        ever 'the wrong chord'), SYN again. Every event is followed by
        nothing here except the SYN that closes each batch — the kernel
        dispatches on SYN_REPORT."""
        codes = key_syms(target)
        if self._fd < 0:
            raise RuntimeError(f"uinput keyboard closed — cannot send "
                               f"{target!r}: the device was destroyed")
        mods, key = codes[:-1], codes[-1]
        for code in mods:
            self._write_key(code, 1)
        self._write_key(key, 1)
        self._syn()
        self._write_key(key, 0)
        for code in reversed(mods):
            self._write_key(code, 0)
        self._syn()

    def send_chord(self, spec: str) -> None:
        """Inject one paste chord written in the [exec] paste-keys syntax
        ('ctrl+shift+v', 'shift+insert', a single char): the tokens are
        mapped by chord_tokens and the result reuses send()'s batching.
        This is the uinput paste path (VS-32) — pynput is never needed:
        it speaks XTEST, and there is no X under Wayland."""
        self.send(chord_tokens(spec))

    def type_text(self, text: str) -> tuple[int, int]:
        """Type `text` one character at a time through the _TYPE_CHARS
        table, with the same per-batch batching as send() — one batch per
        character: Shift (when needed) and the key go down, SYN, key and
        Shift come up, SYN — so no reader ever sees a half-written
        character. Characters the table does not cover (unicode from an
        ASR transcript) are skipped and counted, never approximated.
        Returns (typed, skipped); the caller turns a non-zero skip count
        into one honest log line (text.type_text does exactly that)."""
        if self._fd < 0:
            raise RuntimeError("uinput keyboard closed — cannot type: the "
                               "device was destroyed")
        shift_code = KEYCODES["shift"]
        typed = skipped = 0
        for ch in text:
            entry = _TYPE_CHARS.get(ch)
            if entry is None:
                skipped += 1
                continue
            use_shift, keysym = entry
            code = KEYCODES.get(keysym)
            if code is None:  # table/map drift is a bug, and it must name the char
                raise RuntimeError(f"uinput type_text: table maps {ch!r} to "
                                   f"unknown keysym {keysym!r}")
            if use_shift:
                self._write_key(shift_code, 1)
            self._write_key(code, 1)
            self._syn()
            self._write_key(code, 0)
            if use_shift:
                self._write_key(shift_code, 0)
            self._syn()
            typed += 1
        return typed, skipped

    def _write_key(self, code: int, value: int) -> None:
        self._event(_EV_KEY, code, value)

    def _syn(self) -> None:
        self._event(_EV_SYN, _SYN_REPORT, 0)

    def _event(self, etype: int, code: int, value: int) -> None:
        try:
            os.write(self._fd, bytes(_InputEvent(0, 0, etype, code, value)))
        except OSError as e:
            # ENODEV: UI_DEV_DESTROY already ran (close()); EBADF: the fd
            # is gone. Either way the keyboard is dead — say so honestly.
            raise RuntimeError(
                f"uinput write failed ({e.__class__.__name__}: {e}) — the "
                "virtual keyboard is gone; restart the daemon to rebuild it") from e
        time.sleep(_WRITE_GAP_S)

    def close(self) -> None:
        """Destroy the device and release the fd. Idempotent: the daemon
        teardown and any probe path may both reach it, and closing the
        last fd destroys the device even if the ioctl step failed."""
        fd, self._fd = self._fd, -1
        if fd < 0:
            return
        try:
            fcntl.ioctl(fd, UI_DEV_DESTROY)
        except OSError:
            pass  # module gone / already destroyed: os.close still frees it
        os.close(fd)

    def __enter__(self) -> VirtualKeyboard:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
