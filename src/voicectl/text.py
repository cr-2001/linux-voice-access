"""text.py — the `text` executor (HS-76.3, DESIGN.md pipeline 6): put a
transcript into the focused app.

Mechanism (X11, zero privilege — AGENTS.md #4): save both selections with
`xclip -o`, hand the new text to CLIPBOARD with `xclip -i -r` (the retaining
fork outlives this call, so the app can still fetch the text when it services
the paste), synthesize one paste chord through pynput's XTEST backend, wait
restore_ms, then put the saved selections back. Save/restore is a safety
invariant: dictation must not silently eat what the user copied earlier.

The chord is per-app (HS-76.6): terminals ignore Ctrl+V (Konsole pastes with
Ctrl+Shift+V; in a shell Ctrl+V is readline quoted-insert), so the class half
of the focused window's WM_CLASS picks an override from paste_keys_by_class
— else the global paste_keys. Defaults ship built-in; `[exec]` in
voicectl.toml configures both.

Only CLIPBOARD is written, because the paste chords paste CLIPBOARD. PRIMARY
(middle-click) is only ever read and restored: an app may claim PRIMARY while
handling the paste, and the user's middle-click contents must survive that.
If CLIPBOARD held nothing before, the transcript is left in it — the user can
paste again; inventing an empty PRIMARY would be a selection that never
existed.

Headless honesty: `import voicectl.text` works without DISPLAY (pynput is
imported lazily inside the key-synthesis step), available() says exactly what
is missing, and paste_text() raises instead of pretending to paste.

Both stacks (VS-32): the clipboard WRITE is session-specific — xclip owns
selections on X11, wl-copy/wl-paste on Wayland — and the choice is made once
at daemon startup by clipboard_tool(), applied through paste_text's
clipboard argument (set_clipboard selects the backend the _read/_write
helpers dispatch on). The paste chord and the overview typing route go
through the VS-14 uinput VirtualKeyboard whenever the daemon has one, so
they need neither X nor pynput; without a keyboard the untouched X11 paths
(pynput chord, xdotool type) still run.
"""
from __future__ import annotations

import os
import re
import shutil
import string
import subprocess
import sys
import time

RESTORE_MS = 750  # chord -> selection restore; the app must fetch first
_CLIPBOARD_TIMEOUT_S = 3.0  # a wedged selection owner must not wedge us

# Paste chord (HS-76.6). Global default + built-in per-app overrides keyed by
# the WM_CLASS *class* (second field of `xprop WM_CLASS`, lower-cased). Konsole
# is seeded from the B2-acceptance diagnosis: Ctrl+V is unmapped there, so a
# dictation paste silently vanished; unknown apps keep the Ctrl+V default.
PASTE_KEYS = "ctrl+v"
PASTE_KEYS_BY_CLASS: dict[str, str] = {"konsole": "ctrl+shift+v"}

# Canonical modifier order for sending (press in this order, release reversed)
# and the names/aliases a chord spec may use for them.
_MOD_ORDER = ("ctrl", "shift", "alt", "meta")
_MOD_ALIASES = {"ctrl": "ctrl", "control": "ctrl", "shift": "shift",
                "alt": "alt", "option": "alt",
                "meta": "meta", "super": "meta", "win": "meta", "cmd": "meta"}
# pynput Key member candidates per canonical modifier (platform-safe names:
# XORG exposes Super/Meta as super_l/meta_l and cmd; ctrl/shift/alt are
# universal members).
_KEY_ALIASES = {"ctrl": ("ctrl", "ctrl_l"), "shift": ("shift", "shift_l"),
                "alt": ("alt", "alt_l"),
                "meta": ("cmd", "super_l", "meta_l")}


def parse_chord(spec: str) -> tuple[tuple[str, ...], str]:
    """`'ctrl+shift+v'` -> `(('ctrl', 'shift'), 'v')`, canonical order.

    Strict like the [ptt] table: a typo raises ValueError at startup, it is
    never silently ignored — which keys land in which app is a safety
    behaviour. The key token is one printable character or one pynput Key
    attribute name (`insert` for an xterm-class terminal). Modifiers accept
    the aliases in _MOD_ALIASES and are de-duplicated."""
    parts = [p.strip().lower() for p in spec.split("+")]
    if not spec.strip() or any(p == "" for p in parts):
        raise ValueError(f"chord {spec!r}: empty token (expected e.g. 'ctrl+shift+v')")
    *mods, key = parts
    if key in _MOD_ALIASES:
        raise ValueError(f"chord {spec!r}: only modifiers, no key to press")
    canon: list[str] = []
    for m in mods:
        c = _MOD_ALIASES.get(m)
        if c is None:
            raise ValueError(f"chord {spec!r}: unknown modifier {m!r} "
                             "(known: ctrl, shift, alt, meta/super/win)")
        if c not in canon:
            canon.append(c)
    if len(key) == 1:
        if not key.isprintable():
            raise ValueError(f"chord {spec!r}: key token not printable")
    elif not (key[0].isalpha() and key.replace("_", "").isalnum()):
        raise ValueError(f"chord {spec!r}: key token {key!r} must be one character "
                         "or one pynput Key attribute name (e.g. 'insert')")
    return tuple(m for m in _MOD_ORDER if m in canon), key


def chord_for_app(app_class: str | None,
                  paste_keys: str = PASTE_KEYS,
                  paste_keys_by_class: dict[str, str] = PASTE_KEYS_BY_CLASS) -> str:
    """The chord for the focused app: per-class override if its WM_CLASS class
    is in the table, else the global default. Matching is lower-case both
    ways; an app whose class is unknown gets the default, never a guess."""
    if app_class:
        hit = paste_keys_by_class.get(app_class.lower())
        if hit:
            return hit
    return paste_keys


_focused_warned = False  # one stderr note per process, not one per utterance


def focused_window_class() -> str | None:
    """WM_CLASS class (lower-cased) of the window that would receive the
    synthetic chord, or None when it cannot be determined. Queried live at
    every paste because focus moves between utterances; python-xlib is used
    because pynput already depends on it — no new host package.

    Tries X input focus first (exactly what XTEST feeds), then
    _NET_ACTIVE_WINDOW (the WM's answer; covers edge cases where the focus
    window is an input-only frame without WM_CLASS semantics we want). Never
    raises: a failed query degrades to the global default chord, which is
    right for the majority of apps, and says so once."""
    global _focused_warned

    def degraded(why: str) -> None:
        global _focused_warned
        if not _focused_warned:
            _focused_warned = True
            print(f"voicectl.text: cannot read the focused window class ({why}) — "
                  "using the default paste chord for every app "
                  "(logged once per run)", file=sys.stderr)

    try:
        from Xlib import X, display  # lazy: headless import purity, like pynput
    except ImportError:
        degraded("python-xlib not installed")
        return None
    try:
        d = display.Display()
    except Exception as e:
        degraded(f"no X connection: {e.__class__.__name__}")
        return None
    try:
        wm_class = None
        try:
            wm_class = d.get_input_focus().focus.get_wm_class()
        except Exception:
            pass  # PointerRoot (no focus window) or an error event from X
        if wm_class is None:
            try:
                atom = d.intern_atom("_NET_ACTIVE_WINDOW")
                prop = d.screen().root.get_full_property(atom, X.AnyPropertyType)
                if prop and len(prop.value):
                    win = d.create_resource_object("window", prop.value[0])
                    wm_class = win.get_wm_class()
            except Exception:
                pass
        if wm_class is None:
            degraded("focused window has no WM_CLASS")
            return None
        return wm_class[1].lower()
    except Exception as e:
        degraded(f"X query failed: {e.__class__.__name__}")
        return None


# Clipboard backend (VS-32): X11 owns selections through xclip, Wayland
# through wl-clipboard. The daemon decides once at startup: clipboard_tool()
# turns (XDG_SESSION_TYPE, `wl-copy --version`) into the choice, paste_text's
# clipboard argument applies it, and _read/_write_selection dispatch on the
# chosen tool. wl-copy older than this is refused for the paste route: the
# owner gate for dictation on Wayland is wl-clipboard 2.3.0, and an older
# install disables the paste route visibly instead of pasting unreliably.
_WL_MIN_VERSION = (2, 3, 0)
_WL_VERSION_RE = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?")
_CLIPBOARD_DISABLED = ("wl-copy >= 2.3.0 not found (dnf install wl-clipboard) "
                       "— dictation paste route disabled")

_CLIPBOARD = "xclip"  # the backend _read/_write_selection dispatch on


def clipboard_tool(session_type: str | None,
                   wl_version: str | None) -> tuple[str, str]:
    """(tool, note) — the clipboard backend decision from the session
    environment. Pure, so the whole table is checkable headless: no probe,
    no print. tool is "xclip" | "wl-copy" | "disabled"; note is what to log
    about the decision ("" when it is clean).

    wayland: wl-copy, but only with a parsed version >= 2.3.0 — `wl-copy
    --version` output is parsed defensively (first N.M or N.M.P number; no
    number, or a missing probe result, counts as too old) and too old
    disables the paste route with the install message. x11: xclip. Anything
    else, including unset, defaults to xclip with a warning: that is what
    the host has always run, and the warning keeps an odd session visible."""
    st = (session_type or "").strip().lower()
    if st == "wayland":
        version = None
        if wl_version:
            m = _WL_VERSION_RE.search(wl_version)
            if m:
                version = (int(m[1]), int(m[2]), int(m[3] or 0))
        if version is not None and version >= _WL_MIN_VERSION:
            return "wl-copy", ""
        return "disabled", _CLIPBOARD_DISABLED
    if st == "x11":
        return "xclip", ""
    return "xclip", (f"unknown XDG_SESSION_TYPE {session_type!r}, "
                     "defaulting to xclip")


def set_clipboard(tool: str) -> None:
    """Select the backend _read_selection/_write_selection use. The default
    stays "xclip" so every existing caller and import sees exactly the old
    X11 behavior; paste_text applies its own clipboard argument through
    here, which keeps the dispatch testable without monkey-patching."""
    global _CLIPBOARD
    _CLIPBOARD = tool


def available(clipboard: str = "xclip") -> tuple[bool, str]:
    """(ok, why_not) for the paste path on one clipboard backend.

    xclip: the xclip binary and an X display. DISPLAY is read from our own
    environment — the daemon runs inside the owner's Plasma/X11 session, so
    it inherits the same value a terminal shows (host-profile.md:
    XDG_SESSION_TYPE=x11).

    wl-copy: the wl-copy binary is the whole check — wl-clipboard talks to
    the compositor's clipboard manager, so no X display is required or
    even asked for.

    disabled: the startup gate, not a question to re-run: it says why."""
    if clipboard == "wl-copy":
        if shutil.which("wl-copy") is None:
            return False, "wl-copy binary not found (dnf install wl-clipboard)"
        return True, ""
    if clipboard == "disabled":
        return False, _CLIPBOARD_DISABLED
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
    Dispatches on the chosen clipboard backend (set_clipboard); both backends
    honour the same contract, including None for an empty or unreadable
    selection.
    `xclip -o` exits non-zero for an unowned selection (the common empty case)
    and can hang forever if the owning app died mid-handoff, so the read is
    bounded: a timeout is treated as "nothing to restore", never as a crash."""
    if _CLIPBOARD == "wl-copy":
        return _wl_read(selection)
    proc = subprocess.Popen([_xclip(), "-o", "-selection", selection],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        out, _ = proc.communicate(timeout=_CLIPBOARD_TIMEOUT_S)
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
    """Take ownership of a selection with the chosen clipboard backend
    (set_clipboard); raises RuntimeError naming the tool on failure.
    `-r` forks an xclip child that outlives the parent (and this call): the
    paste target asks for the selection text only after Ctrl+V reaches it,
    so a non-retaining write could find no owner by then."""
    if _CLIPBOARD == "wl-copy":
        _wl_write(selection, payload)
        return
    proc = subprocess.Popen([_xclip(), "-i", "-selection", selection, "-r"],
                            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    try:
        proc.communicate(input=payload, timeout=_CLIPBOARD_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.communicate()
        except subprocess.TimeoutExpired:
            pass  # unkillable child; the ownership attempt failed either way
        raise RuntimeError(f"xclip did not take {selection} (no X server?)")
    if proc.returncode != 0:
        raise RuntimeError(f"xclip -i -selection {selection} exited {proc.returncode}")


def _wl(name: str) -> str:
    binary = shutil.which(name)
    if binary is None:
        raise RuntimeError(f"{name} not found — install wl-clipboard "
                           "(dnf install wl-clipboard); the Wayland clipboard "
                           "backend needs it to save, set and restore selections")
    return binary


def _wl_argv(tool: str, selection: str) -> list[str]:
    """wl-paste/wl-copy argv: `-n` / `-t text/plain` as pinned by VS-32, plus
    `-p` for PRIMARY — wl-clipboard exposes the compositor's primary selection
    through the same tools, so paste_text's primary save/restore invariant
    survives on Wayland too. CLIPBOARD keeps the pinned argv exactly.
    Note: wl-copy with no selection flag sets BOTH clipboard and primary, so
    the dictated text lands in primary mid-paste too — harmless, because
    paste_text saves primary FIRST and restores it after the chord (and
    middle-click then offers the same text an X user would expect)."""
    argv = ([_wl("wl-paste"), "-n"] if tool == "wl-paste"
            else [_wl("wl-copy"), "-t", "text/plain"])
    if selection == "primary":
        argv.append("-p")
    return argv


def _wl_read(selection: str) -> bytes | None:
    """wl-paste -n [-p]: a non-zero exit means the selection holds nothing
    (wl-paste's own "clipboard holds no data" error), same semantics as the
    xclip read; its stderr is diagnostic noise for an empty selection, so it
    is DEVNULLed, never logged."""
    proc = subprocess.Popen(_wl_argv("wl-paste", selection),
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        out, _ = proc.communicate(timeout=_CLIPBOARD_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.communicate()
        except subprocess.TimeoutExpired:  # SIGKILL ignored: abandon the read
            pass
        print(f"voicectl.text: reading {selection} timed out — treating it as empty",
              file=sys.stderr)
        return None
    if proc.returncode != 0:
        return None
    return out or None


def _wl_write(selection: str, payload: bytes) -> None:
    """wl-copy -t text/plain [-p]: no `-r` equivalent needed — wl-copy
    backgrounds a retaining child itself by default, so the parent exits as
    soon as the offer is set up. A non-zero exit means ownership failed and
    the paste would paste nothing: raise, never continue silently."""
    proc = subprocess.Popen(_wl_argv("wl-copy", selection),
                            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    try:
        proc.communicate(input=payload, timeout=_CLIPBOARD_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.communicate()
        except subprocess.TimeoutExpired:
            pass  # unkillable child; the ownership attempt failed either way
        raise RuntimeError(f"wl-copy did not take {selection}")
    if proc.returncode != 0:
        raise RuntimeError(f"wl-copy -t text/plain exited {proc.returncode}")


def _send_chord(mods: tuple[str, ...], key: str, controller=None,
                keymod=None) -> None:
    """Synthesize one chord: press modifiers (canonical order), tap the key,
    release modifiers in reverse. pynput's XTEST backend injects real key
    events for the focused window. Passive-safe like the PTT listener — no
    grab, no key is swallowed for anyone else.

    `controller`/`keymod` are the headless test seam: with them injected, no
    pynput import happens (tests assert the exact press/tap/release event
    sequence against a recorder)."""
    if controller is None:
        try:
            from pynput import keyboard  # lazy: keeps module import headless-clean
        except ImportError as e:  # no X connection / package missing
            raise RuntimeError(f"pynput unavailable for the paste chord: {e}") from e
        controller, keymod = keyboard.Controller(), keyboard.Key
    held = []
    try:
        for m in mods:
            member = None
            for alias in _KEY_ALIASES.get(m, (m,)):
                member = getattr(keymod, alias, None) if keymod is not None else m
                if member is not None:
                    break
            if member is None:
                raise RuntimeError(
                    f"pynput has no {m!r} modifier (tried {_KEY_ALIASES.get(m, (m,))})")
            controller.press(member)
            held.append(member)
        if keymod is not None and len(key) != 1:
            member = getattr(keymod, key, None)
            if member is None:
                raise RuntimeError(f"pynput has no key {key!r} for the paste chord")
            controller.tap(member)
        else:
            controller.tap(key)
    finally:
        for member in reversed(held):
            controller.release(member)


def paste_text(text: str, restore_ms: int = RESTORE_MS,
               paste_keys: str = PASTE_KEYS,
               paste_keys_by_class: dict[str, str] = PASTE_KEYS_BY_CLASS,
               *, clipboard: str = "xclip", keyboard=None) -> None:
    """Type `text` into the focused app via clipboard + paste chord.

    Order matters: pick the chord for the focused window's class (a terminal
    like Konsole needs Ctrl+Shift+V — Ctrl+V is silently swallowed there),
    read CLIPBOARD, read PRIMARY, set CLIPBOARD, send the chord, wait
    restore_ms (the app fetches the selection during that window), restore.
    An unparseable chord raises before anything is touched — a bad
    [exec] value must not swap the clipboard on its way out.
    Raises RuntimeError naming what is missing (xclip, DISPLAY, pynput) rather
    than failing silently — a dictation that did not land must be visible.

    Both stacks (VS-32): `clipboard` is the startup clipboard_tool() decision
    — "xclip", "wl-copy" or "disabled" — applied through set_clipboard before
    any selection is touched; "disabled" raises with the gate message instead
    of pasting, visibly, on every attempt. `keyboard` (the VS-14 uinput
    VirtualKeyboard) sends the chord itself when present, so pynput is never
    imported or synthesized there; with keyboard=None the X11 pynput path runs
    exactly as before."""
    if clipboard == "disabled":
        raise RuntimeError(f"cannot paste: {_CLIPBOARD_DISABLED}")
    set_clipboard(clipboard)
    # The xclip decision reaches available() exactly as before (unchanged
    # behavior and test seam); any other tool must be judged by its own
    # checks, never by xclip's.
    ok, why = available() if clipboard == "xclip" else available(clipboard)
    if not ok:
        raise RuntimeError(f"cannot paste: {why}")
    spec = chord_for_app(focused_window_class(), paste_keys,
                         paste_keys_by_class)
    mods, key = parse_chord(spec)
    saved_clipboard = _read_selection("clipboard")
    saved_primary = _read_selection("primary")
    _write_selection("clipboard", text.encode())
    if keyboard is None:
        _send_chord(mods, key)
    else:
        keyboard.send_chord(spec)
    if restore_ms > 0:
        time.sleep(restore_ms / 1000.0)
    if saved_clipboard is not None:
        _write_selection("clipboard", saved_clipboard)
    if saved_primary is not None:  # never create a PRIMARY that did not exist
        _write_selection("primary", saved_primary)


# Overview typing route (2026-11-25). While kwin's Overview effect is open the
# paste chord never lands: the search field lives in kwin's own overlay window
# (src/plugins/overview/qml/Main.qml), where the Qt shortcut that turns Ctrl+V
# into a paste does not fire — but keystrokes do, the field is keyboard-focused
# the moment the overview opens (`focus: enabled`). So dictation while the
# overview is up is TYPED, not pasted, via `xdotool type` — XTEST, the same
# injection every working keys command uses (pynput cannot do it: XSendEvent
# for characters, and kwin drops synthetic-flagged events; see type_text).
# TYPE_DELAY_S keeps kwin's per-character filtering in step with the queue.
TYPE_DELAY_S = 0.012

# The probe: kwin registers org.kde.kwin.Effects at /Effects (the path its own
# effects KCM uses, src/kcms/common/effectsmodel.cpp), and the READ-ONLY
# activeEffects property lists the loaded effects whose isActive() is true —
# exactly "effects whose show() ran", unlike loadedEffects/listOfEffects which
# never change while the session runs (source: src/effect/effecthandler.cpp
# activeEffects()). The overview plugin reports as "overview" (one plugin
# serves both Overview and Grid View, so one token covers both). Same binary
# chain as the kde executor. NOTE: org.kde.KWin /KWin has NO effect-state API —
# the first version of this probe called a method that does not exist
# (runningEffects), degraded to False, and the field test pasted into the void.
_OVERVIEW_TOOLS = ("qdbus-qt6", "qdbus6", "qdbus")
_OVERVIEW_CALL = ("org.kde.KWin", "/Effects", "org.kde.kwin.Effects.activeEffects")

_probe_warned = False  # one stderr note per process, like _focused_warned
_probe_status = "never probed"  # last probe outcome, for the debug log


def probe_status() -> str:
    """Human-readable outcome of the last overview_active() call (or why it
    never ran) — lands in every dictation debug event so a field session can
    be diagnosed from events.jsonl alone."""
    return _probe_status


def overview_active(finder=shutil.which, runner=subprocess.run) -> bool:
    """True while kwin reports the Overview effect running. Every failure mode
    — no qdbus binary, no session bus, unknown method, timeout — degrades to
    False (the paste route, the behavior from before this existed) and is
    logged once, never per utterance: a failed probe must not block dictation.
    `finder`/`runner` are the headless test seam. Every outcome is recorded
    in probe_status() for the debug events."""
    global _probe_warned, _probe_status

    def degraded(why: str) -> bool:
        global _probe_warned, _probe_status
        _probe_status = f"probe failed: {why}"
        if not _probe_warned:
            _probe_warned = True
            print(f"voicectl.text: cannot detect the overview ({why}) — dictation "
                  "always takes the paste route (logged once per run)",
                  file=sys.stderr)
        return False

    tool = next((t for t in _OVERVIEW_TOOLS if finder(t)), None)
    if tool is None:
        return degraded("no qdbus binary found")
    try:
        proc = runner([tool, *_OVERVIEW_CALL], capture_output=True, text=True,
                      timeout=1.0)
    except Exception as e:
        return degraded(f"qdbus call failed: {e.__class__.__name__}")
    if proc.returncode != 0:
        err = " ".join((proc.stderr or "").split())[:160]
        return degraded(f"{tool} {_OVERVIEW_CALL[1]} {_OVERVIEW_CALL[2]} "
                        f"exited {proc.returncode}" + (f": {err}" if err else ""))
    active = " ".join(proc.stdout.split())[:160]
    on = "overview" in proc.stdout.lower()
    _probe_status = f"activeEffects=[{active}]" + (" -> overview OPEN" if on
                                                   else " -> overview closed")
    return on


# Kwin's overview filters by substring: "Transmission." or "firefox " typed
# into the search box matches NO window title, while the bare word matches
# immediately. Whisper-family transcripts end dictated words with sentence
# punctuation (a dictated stop reads as a period), so the tail belongs to the
# sentence, never to the name — strip it, trailing side only (an interior
# apostrophe or hyphen is part of the name).
_TRIM_TAIL = (string.punctuation + string.whitespace
              + "…‘’“”–—")  # unicode sentence marks parakeet can emit


def search_text(text: str) -> str:
    """The transcript as the overview search box should receive it: trailing
    whitespace and sentence punctuation removed. Empty result means the
    utterance was pure punctuation — the caller skips the injection."""
    return text.rstrip(_TRIM_TAIL)


def type_text(text: str, delay_s: float = TYPE_DELAY_S,
              finder=shutil.which, runner=subprocess.run,
              *, keyboard=None) -> None:
    """Type `text` into the focused window.

    With the VS-14 uinput `keyboard` (the Wayland-surviving path, VS-32):
    keyboard.type_text() sends the table-covered characters and returns
    (typed, skipped); characters outside the table — the unicode an ASR
    transcript can carry — are skipped, never approximated, so a non-zero
    skip count gets exactly one honest summary line per call. The xdotool
    probe and argv below are not reached, which is the point: under Wayland
    there is no X to type through.

    Otherwise: `xdotool type` — XTEST device
    events, the same injection the working `keys` commands use, which is what
    kwin's overview accepts.

    pynput is NOT usable here (field-proven, then source-explained): its
    Xorg backend sends characters through XSendEvent with the send_event flag
    set (keyboard/_xorg.py `_handle`: XTEST only for keys with a virtual key
    code, XSendEvent otherwise — done to work around keyboard layouts), and
    kwin ignores synthetic-flagged events, so every dictated character was
    silently discarded inside the overview while the very same utterance's
    "enter" (xdotool key, XTEST) activated the window.

    --clearmodifiers protects the chord state the way the keys executor
    trusts; --delay keeps the overview's per-character search filtering in
    step. Raises RuntimeError naming what is missing or failed — dictation
    that did not land must be visible. `finder`/`runner` are the headless
    test seam."""
    if keyboard is not None:
        typed, skipped = keyboard.type_text(text)
        if skipped > 0:
            print(f"voicectl.text: typed {typed} of {len(text)} chars on "
                  f"uinput keyboard ({skipped} unsupported chars skipped)",
                  file=sys.stderr)
        return
    if finder("xdotool") is None:
        raise RuntimeError("xdotool not found — dnf install xdotool; the "
                           "overview typing route sends it `type`")
    argv = ["xdotool", "type", "--clearmodifiers", "--delay",
            str(max(1, int(round(delay_s * 1000)))), "--", text]
    proc = runner(argv, capture_output=True, text=True, timeout=60.0)
    if proc.returncode != 0:
        err = " ".join((proc.stderr or "").split())[:200]
        raise RuntimeError(f"xdotool type exited {proc.returncode}"
                           + (f": {err}" if err else ""))
