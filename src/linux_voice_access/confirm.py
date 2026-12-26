"""confirm.py — the destructive-action confirmation lane.

One utterance of a tier-2 action does NOT fire it: the resolved action is
STORED, shown on screen with both confirmation gestures and a countdown, and
fired only by a confirmation inside the window. Three tiers decide what gets
this treatment (`atspi.name_tier` for an element name, the map's `confirm =
true` flag for a reviewed entry, the paste gate's UNKNOWN caret verdict for a
dictation paste); the never-permit catalog is refused before this module ever
sees it, and stays refused with `[exec] confirm = off`.

The gesture is VOICE, through the same deterministic exact-phrase channel as
every other command, in two accepted forms: the
whole-utterance short pair `yes` / `no`, and the verb-bearing phrase the panel
SHOWS — `confirm <label>`, e.g. `confirm close`. Both go through
`grammar.normalize` and compare whole-utterance, so there is no fuzzy match and
nothing to guess. Neither form exists in the command map: they resolve to
NOTHING while no arm is live, which is what keeps a "yes" in dictation prose.

The model is one-shot nonce + stored action + revalidation:

* `arm()` stores the RESOLVED action (the AT-SPI element the spoken name
  already picked, the command row, or the paste of that exact text) and gives
  it a nonce;
* `handle()` consumes the nonce exactly once — the arm is popped before
  anything fires — so a click+voice burst of two "yes" cannot double-fire;
* before firing, the stored AT-SPI element is REVALIDATED (its live name and
  role re-read through the stored handle): gone or changed is a loud expiry and
  nothing fires, because a confirmation never fires a substitute for the thing
  it showed;
* the window closes on a timer, not a poll: at `[exec] confirm_timeout_s` the
  arm dies, the panel comes down, and the log says so. Any other utterance
  clears the arm and is then routed normally; so does a dead surface process.

Privacy: the panel's strings are transient — they ride the pipe
to the overlay helper and are drawn, and are never written to a log file or a
debug event. What gets logged is the fixed verbs (ARMED / FIRED / CANCELLED /
EXPIRED), the label the blocklist matched (an app word), the element name and
role (app words), and character COUNTS for a paste — never the content.
"""

from __future__ import annotations

import contextlib
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import reactivex as rx
from reactivex.abc import DisposableBase
from reactivex.scheduler import EventLoopScheduler

from .grammar import normalize

YES = "yes"
NO_WORD = "no"
CONFIRM_VERB = "confirm"

FIRE = "fire"
CANCEL = "cancel"
CLEARED = "cleared"

#: `[exec] confirm_timeout_s` default and floor. The floor
#: keeps a mistyped 0 from creating a window nobody can answer inside.
DEFAULT_TIMEOUT_S = 10.0
MIN_TIMEOUT_S = 1.0


def confirm_phrase(label: str) -> str:
    """The spoken phrase the panel shows for this arm (`confirm close`)."""
    return f"{CONFIRM_VERB} {label}"


def panel_payload(label: str, action: str, target: str, seconds: float) -> dict[str, object]:
    """The surface payload: what is being done, to what, both gestures, and
    the countdown the helper paints. Transient by contract — the only copy
    that outlives the call is the arm's, and no log line carries these
    strings."""
    return {
        "title": "Confirm",
        "action": action,
        "target": target,
        "gesture": f'say YES  or  "{confirm_phrase(label)}"',
        "cancel": f"say {NO_WORD.upper()} to cancel",
        "seconds": max(1, round(seconds)),
    }


@dataclass(slots=True)
class Arm:
    """The stored action plus what the surface showed about it.

    `label` is the tier's matched word ("close", "empty trash", "paste") and
    the tail of the shown phrase; `log_line` is the privacy-safe identity of
    the action (element name/role, app + char count) and the only part of this
    record that reaches a log line. `kind`/`app`/`chars` are the structured
    half of the same facts, for the debug event (counts, app id, length —
    never the shown text)."""

    label: str
    log_line: str
    fire: Callable[[], None]
    kind: str = "click"
    app: str = ""
    chars: int | None = None
    panel: dict[str, object] = field(default_factory=dict)
    revalidate: Callable[[], str | None] | None = None
    nonce: int = 0
    deadline: float = 0.0


class ConfirmGate:
    def __init__(
        self,
        *,
        show: Callable[[dict[str, object]], bool],
        hide: Callable[[], bool],
        timeout_s: float = DEFAULT_TIMEOUT_S,
        alive: Callable[[], bool] | None = None,
        log: Callable[[str], None] | None = None,
        event: Callable[[str, Arm, str | None], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
        timer_lane: EventLoopScheduler,
    ) -> None:
        self._show = show
        self._hide = hide
        self._alive = alive
        self._event = event
        if log is None:

            def _stderr_log(msg: str) -> None:
                sys.stderr.write((msg) + "\n")

            log = _stderr_log
        self._log = log
        self._clock = clock
        self._timer_lane = timer_lane
        self.timeout_s = max(MIN_TIMEOUT_S, float(timeout_s))
        self._arm: Arm | None = None
        self._timer: DisposableBase | None = None
        self._nonce = 0

    # -- state ---------------------------------------------------------------
    @property
    def active(self) -> bool:
        return self._arm is not None

    def remaining_s(self) -> float:
        """Seconds left on the live arm, 0.0 with none (probes, tests)."""
        if self._arm is None:
            return 0.0
        return max(0.0, self._arm.deadline - self._clock())

    # -- arming --------------------------------------------------------------
    def arm(
        self,
        *,
        label: str,
        log_line: str,
        fire: Callable[[], None],
        action: str,
        target: str,
        kind: str = "click",
        app: str = "",
        chars: int | None = None,
        revalidate: Callable[[], str | None] | None = None,
    ) -> bool:
        """Store this action and show it. False — with a loud line and no arm
        left behind — when the surface cannot draw it: an action nobody was
        shown never fires (fail closed), and the utterance is still consumed
        by the caller, so nothing is pasted or re-routed either."""
        self._stop_timer()
        self._arm = None
        self._nonce += 1
        arm = Arm(
            label=label,
            log_line=log_line,
            fire=fire,
            kind=kind,
            app=app,
            chars=chars,
            revalidate=revalidate,
            nonce=self._nonce,
            deadline=self._clock() + self.timeout_s,
            panel=panel_payload(label, action, target, self.timeout_s),
        )
        problem = None
        # No _alive() veto at arm time: the show callable starts the helper,
        # so a not-yet-started surface is normal here, not a refusal.
        if not self._show(arm.panel):
            problem = "the confirmation surface could not be shown"
        if problem is not None:
            self._log(f"linux_voice_access.confirm: NOT ARMED — {problem}; {log_line} did not fire")
            self._record_arm_outcome("NOT_ARMED", arm, problem)
            return False
        self._arm = arm
        self._timer = self._start_timer(arm)
        self._log(
            f"linux_voice_access.confirm: ARMED {log_line} — say {YES.upper()} or "
            f'"{confirm_phrase(label)}" within '
            f"{self.timeout_s:g}s, or {NO_WORD.upper()} to cancel"
        )
        self._record_arm_outcome("ARMED", arm, None)
        return True

    def cancel(self, reason: str) -> bool:
        """Drop a live arm from the daemon side (screen lock, teardown).
        Returns whether there was one to drop. Off the owning lane, call
        this through the lane (the kill door schedules and waits)."""
        if self._arm is None:
            return False
        self._stop_timer()
        arm = self._arm
        self._arm = None
        self._hide_quietly()
        self._log(f"linux_voice_access.confirm: CANCELLED — {reason}; nothing fired")
        self._record_arm_outcome("CANCELLED", arm, reason)
        return True

    # -- one utterance -------------------------------------------------------
    def handle_utterance(self, text: str) -> str | None:
        """One finished utterance against the live arm. None when there is no
        arm (or it just timed out) so the caller routes normally; otherwise
        FIRE / CANCEL / CLEARED, and the arm is already gone."""
        arm = self._arm
        if arm is None:
            return None
        # No clock check here: the arm's single timeout observable is the
        # deadline. The timer's answer and this utterance run on the same
        # lane, so an utterance reaching a live arm is in the window and
        # one arriving after the answer finds no arm.
        key = normalize(text)
        # The shown phrase is what the panel DISPLAYS — `confirm Close`
        # on a click arm, where the label is the blocklist word as the
        # element spells it — while the answer arrives as transcribed
        # text. Both sides go through normalize() or a capitalised word
        # makes the panel show a phrase nobody can answer (an unnormalized
        # label 'Close' would clear every `confirm close`).
        shown = normalize(confirm_phrase(arm.label))
        decision = "fire" if key in (YES, shown) else "cancel" if key == NO_WORD else CLEARED
        # The nonce is spent here, once, whatever happens next: no second
        # utterance can reach this arm again.
        self._arm = None
        self._stop_timer()
        if decision == CLEARED:
            self._hide_quietly()
            self._log(
                f"linux_voice_access.confirm: CANCELLED — the utterance was "
                f"neither {YES.upper()} nor {NO_WORD.upper()} nor the "
                f"shown phrase; {arm.log_line} did not fire"
            )
            self._record_arm_outcome("CLEARED", arm, "another utterance")
            return CLEARED
        self._hide_quietly()
        if decision == "cancel":
            self._log(
                f"linux_voice_access.confirm: CANCELLED — said {NO_WORD.upper()}; "
                f"{arm.log_line} did not fire"
            )
            self._record_arm_outcome("CANCELLED", arm, f"said {NO_WORD.upper()}")
            return CANCEL
        if self._alive is not None and not self._alive():
            why = "the confirmation surface died"
            self._log(f"linux_voice_access.confirm: EXPIRED — {why}; {arm.log_line} did not fire")
            self._record_arm_outcome("EXPIRED", arm, why)
            return FIRE
        if arm.revalidate is not None:
            why = arm.revalidate()
            if why:
                self._log(
                    f"linux_voice_access.confirm: EXPIRED — {why}; nothing fired "
                    f"(a confirmation never fires a substitute)"
                )
                self._record_arm_outcome("EXPIRED", arm, why)
                return FIRE
        try:
            arm.fire()
        except Exception as e:
            detail = f"{e.__class__.__name__}: {e}"
            self._log(f"linux_voice_access.confirm: FIRE FAILED — {arm.log_line}: {detail}")
            self._record_arm_outcome("FAILED", arm, detail)
            return FIRE
        self._log(f"linux_voice_access.confirm: FIRED {arm.log_line}")
        self._record_arm_outcome("FIRED", arm, None)
        return FIRE

    # -- the timer -----------------------------------------------------------
    def _start_timer(self, arm: Arm) -> DisposableBase:
        # One observable timeout per arm: the timer answers once on the
        # owning lane and completes, so the subscription IS the window.
        # Disposing it — any terminal transition — is the only way the
        # window closes early, and there is then no source left to expire.
        return rx.timer(self.timeout_s, scheduler=self._timer_lane).subscribe(
            lambda _tick, nonce=arm.nonce: self._timed_out(nonce)
        )

    def _timed_out(self, nonce: int) -> None:
        # The timeout observable's answer: it runs on the owning lane, so
        # the nonce check and the expiry need no lock. The nonce names
        # which arm the window was for — a replaced arm's window answers
        # for nothing.
        if self._arm is None or self._arm.nonce != nonce:
            return
        self._expire(self._arm)

    def _expire(self, arm: Arm) -> None:
        self._arm = None
        self._stop_timer()
        self._hide_quietly()
        self._log(
            f"linux_voice_access.confirm: EXPIRED after {self.timeout_s:g}s with "
            f"no answer; {arm.log_line} did not fire"
        )
        self._record_arm_outcome("EXPIRED", arm, "no answer in time")

    def _record_arm_outcome(self, outcome: str, arm: Arm, error: str | None) -> None:
        # On the owning lane: the callback writes and must never call
        # back into the gate.
        if self._event is None:
            return
        with contextlib.suppress(Exception):
            self._event(outcome, arm, error)

    def _stop_timer(self) -> None:
        timer, self._timer = self._timer, None
        if timer is not None:
            with contextlib.suppress(Exception):
                timer.dispose()

    def _hide_quietly(self) -> None:

        try:
            if not self._hide():
                self._log(
                    "linux_voice_access.confirm: the confirmation surface did not "
                    "answer the clear — it may have died"
                )
        except Exception as e:
            self._log(
                f"linux_voice_access.confirm: the confirmation surface raised on "
                f"the clear ({e.__class__.__name__})"
            )
