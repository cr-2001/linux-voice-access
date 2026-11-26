"""lockgate.py — the screen-lock guard (VS-13): nothing reaches the keyboard
while KDE's lock screen owns it.

The failure this closes: a live dictation session keeps running across a screen
lock (screen blanked, PTT still held), and the next transcript lands in the lock
screen's password field. Two independent readings say whether the screen is
locked, and neither is trusted alone:

  1. ``loginctl show-session auto -p LockedHint --value`` — logind's own answer,
     read ONCE PER SECOND on a background thread so the delivery path never
     waits on a subprocess (the cached value is what everything else reads);
  2. the focused window's app identity (``text.focused_window_class()``,
     VS-36: pushed by the voicectl-identity KWin script) — when the locker
     itself has focus, ``kscreenlocker_greet``, no injection may be sent.

The two can disagree: the locker is up while logind still says unlocked (the
lock lands a moment later), or logind says locked while focus is on a normal
window (a stale hint). A disagreement is a refusal, and both readings are
logged — the owner's only forensic trace of a blocked or vanished utterance.

Failure shape: if logind stops answering (loginctl gone, session bus wedged, the
2 s timeout hit) the LAST confirmed value keeps deciding, so a flaky probe never
silently opens the gate. Once the last confirmation is older than
``unknown_after_s`` the state becomes unknown (None): unknown refuses everything
except a concrete, non-locker focused window class, which is positive proof of
an unlocked desktop.

Headless purity, like the rest of the package: importing and constructing costs
nothing — no subprocess, no thread until ``start()``. Tests inject the probe and
drive ``poll_once()`` directly; only ``start()`` spawns the poller.
"""
from __future__ import annotations

import subprocess
import sys
import threading
import time
from typing import Callable

from . import identity

# KScreen's lock window. Compared through identity.short_name (VS-36), so any
# form KWin forwards matches: the X11 WM_CLASS class ("kscreenlocker_greet"),
# or a Wayland-style id whose short name is the same
# ("org.kde.kscreenlocker_greet(.desktop)"). An exact compare here would
# classify an unrecognized locker as a "concrete other window" — the ONE
# identity miss that must never open the gate.
LOCKER_WM_CLASS = "kscreenlocker_greet"


def _is_locker(wm_class: str | None) -> bool:
    """False for None (identity unknown) — unknown is never locker-proof."""
    return (wm_class is not None
            and identity.short_name(wm_class) == LOCKER_WM_CLASS)

# One poll per second: the guard has to notice a lock well inside a held-press
# dictation session, and a loginctl query is cheap enough not to matter there —
# it never runs on the audio or delivery path.
DEFAULT_POLL_S = 1.0
# A poll failure keeps the last confirmed value; after this long without any
# confirmation the value is dropped to unknown (None). Long enough that a
# transient loginctl hiccup never flips a locked desktop to "unknown" (which
# would let an utterance through on a focused normal window), short enough that
# a permanently dead probe reports itself as unknown instead of pretending.
DEFAULT_UNKNOWN_AFTER_S = 300.0
# loginctl talks to logind over D-Bus; a hung session bus must never wedge the
# poller, so the subprocess is bounded.
DEFAULT_PROBE_TIMEOUT_S = 2.0

_ARGV = ("loginctl", "show-session", "auto", "-p", "LockedHint", "--value")

# The refusal tokens (events.jsonl's `reason` field, VS-13).
REASONS = ("locked-poll", "locked-window", "locked-unknown", "locked-disagree")


def poll_locked_hint(timeout_s: float = DEFAULT_PROBE_TIMEOUT_S) -> bool | None:
    """One logind read: True locked, False unlocked, None = this poll told us
    nothing (missing loginctl, a timeout, a non-zero exit, or output that is
    neither yes nor no). Never raises."""
    try:
        proc = subprocess.run(list(_ARGV), capture_output=True, text=True,
                              timeout=timeout_s)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    out = (proc.stdout or "").strip().lower()
    if out == "yes":
        return True
    if out == "no":
        return False
    return None


class LockGate:
    """Cached screen-lock state + the one-thread poller behind it.

    ``is_locked()`` answers True / False / None (None = unknown) from a cached
    value under a lock: microsecond-cheap, so the reader thread can consult it
    per audio frame and every delivery route can consult it per utterance
    without a subprocess on the path. ``start()``/``stop()`` own the poller
    thread; ``poll_once()`` is public so tests step the state machine without
    sleeping.

    ``on_unlock`` (VS-13 auto-resume, owner ruling 2026-11-26) is the daemon's
    seam for the one transition the guard otherwise only reports: a CONFIRMED
    locked→unlocked edge — the last confirmed answer True, this poll False. A
    confirmation after the value went stale-expired counts (staleness clears
    the cached answer, never the memory of what was last confirmed);
    unknown→False after a confirmed False does not, and neither does the
    first-ever False. It runs on the poll thread OUTSIDE the state lock, once
    per transition — if the daemon's press is refused again (a blip, or a
    positive-locker window), nothing re-fires until the NEXT confirmed edge;
    the handler must not block the poll for long, and a raise is logged and
    swallowed like a raising probe: the poller never dies.

    probe/log/poll_interval_s/unknown_after_s/timeout_s are the test seams: a
    fake probe (or a failing one) plus short intervals exercises the
    keep-last-and-expire rule in milliseconds.
    """

    def __init__(self,
                 probe: Callable[[], bool | None] | None = None,
                 log: Callable[[str], None] | None = None,
                 poll_interval_s: float = DEFAULT_POLL_S,
                 unknown_after_s: float = DEFAULT_UNKNOWN_AFTER_S,
                 timeout_s: float = DEFAULT_PROBE_TIMEOUT_S,
                 on_unlock: Callable[[], None] | None = None) -> None:
        self._probe = probe or (lambda: poll_locked_hint(timeout_s))
        # Public: delivery_allowed() reports a poll/window disagreement through
        # the same logger the owner sees, so both readings land in one stream.
        self.log = log or (lambda msg: print(f"voicectl.lockgate: {msg}",
                                             file=sys.stderr))
        self._poll_interval_s = float(poll_interval_s)
        self._unknown_after_s = float(unknown_after_s)
        self._lock = threading.Lock()
        self._value: bool | None = None
        # Read only while _value is not None: a never-confirmed gate is already
        # unknown, so the age only matters for a value that has to expire.
        self._confirmed_at = time.monotonic()
        # The last answer the probe CONFIRMED — survives the staleness flip of
        # _value, because the auto-resume edge is defined on confirmations:
        # an unlock confirmed after an unknown window following a LOCK counts.
        self._last_confirmed: bool | None = None
        self._on_unlock = on_unlock
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------------ state

    def is_locked(self) -> bool | None:
        """Cached screen-lock state: True locked, False unlocked, None when no
        confirmation is younger than unknown_after_s. Never blocks."""
        with self._lock:
            return self._value

    def is_unknown(self) -> bool:
        """True while the gate cannot say (the conservative state: refuse)."""
        with self._lock:
            return self._value is None

    # ----------------------------------------------------------------- poller

    def poll_once(self) -> bool | None:
        """Run one probe and fold the answer into the cache: a fresh
        True/False replaces the value and resets the expiry clock, a failure
        (None) keeps the last confirmed value until it is older than
        unknown_after_s, then becomes unknown. Returns the new cached value.

        A CONFIRMED locked→unlocked edge (last confirmed True, this poll
        False) additionally fires on_unlock — outside the state lock, after
        the value is already visible as unlocked, and wrapped so a raising
        handler can never kill the poll thread (same rule as the probe)."""
        try:
            value = self._probe()
        except BaseException as e:  # the poll thread must never raise out
            self.log(f"lock poll raised {e.__class__.__name__}: {e}")
            value = None
        unlocked = False
        expired: bool | None = None  # set only on the flip-to-unknown path
        with self._lock:
            if value is not None:
                # The edge is decided on confirmations, not on the cached
                # value: _last_confirmed survives the expiry, so True ->
                # (stale) unknown -> False counts, while a never-locked gate
                # (None -> False) and unknown-after-False do not.
                unlocked = self._last_confirmed is True and bool(value) is False
                self._last_confirmed = self._value = bool(value)
                self._confirmed_at = time.monotonic()
            elif self._value is not None:
                if (time.monotonic() - self._confirmed_at
                        > self._unknown_after_s):
                    expired, self._value = self._value, None
            new_value = self._value
        if unlocked and self._on_unlock is not None:
            # Outside the lock: is_locked() already answers unlocked (the
            # handler's press goes through the guard normally), and a handler
            # that raises is the handler's story, never the poller's death.
            try:
                self._on_unlock()
            except BaseException as e:
                self.log(f"unlock transition handler raised "
                         f"{e.__class__.__name__}: {e}")
        if expired is not None:
            # Outside the lock: the injected logger must never run under the state
            # lock, and this is the only poll path that has anything to say.
            self.log(f"lock state unknown: no loginctl confirmation for "
                     f"{self._unknown_after_s:.0f} s (last answer said "
                     f"{'locked' if expired else 'unlocked'}) — dictation "
                     "refused unless the focused window is a known app")
        return new_value

    def start(self) -> None:
        """Arm the poller: one daemon thread, one poll per poll_interval_s, the
        first immediately so the daemon knows the state before the first press."""
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run,
                                        name="voicectl-lockgate", daemon=True)
        self._thread.start()

    def stop(self, join_timeout_s: float = 2.0) -> None:
        """Stop the poller and join it (the cached value survives; the gate is
        still readable, which is what a stopped daemon leaves behind)."""
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(join_timeout_s)

    def _run(self) -> None:
        while True:
            try:
                self.poll_once()
            except BaseException:  # poll_once guards itself; belt-and-braces
                pass
            if self._stop.wait(self._poll_interval_s):
                return


def delivery_allowed(gate: LockGate,
                     wm_class: str | None) -> tuple[bool, str]:
    """(allowed, reason) for one delivery against the screen-lock state.

    Locked is either reading; unlocked needs the poll's word:
      * poll True + focused class is a concrete non-locker window → the two
        disagree: refuse as 'locked-disagree' and log both readings (a stale
        'yes' must not be believed over a normal window, and a locker with
        focus must not be believed over a stale 'no' — same rule, both ways).
      * poll True → 'locked-poll' (the focused window is the locker or unknown).
      * focused window is the locker → 'locked-window'.
      * poll unknown and no usable window proof → 'locked-unknown'.
      * poll False, or unknown with a concrete non-locker class (positive
        unlock) → allowed, reason "".

    ``wm_class`` is the caller's single focused_window_class() reading (None =
    could not be determined); this helper makes no queries of its own, so the
    delivery path pays at most one X round-trip per utterance."""
    poll = gate.is_locked()
    concrete_other = (wm_class is not None and not _is_locker(wm_class))
    if poll is True and concrete_other:
        gate.log(f"lock guard disagrees: loginctl says locked, focused window "
                 f"class is {wm_class!r} — refusing (poll=True, "
                 f"wm_class={wm_class!r})")
        return False, "locked-disagree"
    if poll is False and _is_locker(wm_class):
        gate.log(f"lock guard disagrees: loginctl says unlocked, focused window "
                 f"class is {LOCKER_WM_CLASS!r} (the locker) — refusing "
                 "(poll=False, "
                 f"wm_class={LOCKER_WM_CLASS!r})")
        return False, "locked-disagree"
    if poll is True:
        return False, "locked-poll"
    if _is_locker(wm_class):
        return False, "locked-window"
    if concrete_other:
        # A concrete, non-locker window: unlocked per the poll, or positive
        # proof of an unlocked desktop while the poll is unknown.
        return True, ""
    if poll is None:
        return False, "locked-unknown"
    return True, ""
