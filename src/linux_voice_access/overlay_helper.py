"""overlay_helper.py — daemon-side client for the hint overlay helper.

The overlay window lives in a SEPARATE process (`scripts/overlay_qt.py`,
PySide6 + layer-shell): the daemon must never import
PySide6, and losing a compositor-side surface must cost a hint, not the
session. This client owns that process: it starts it, speaks JSON lines to it,
and reports whether it is still there. Restarting a dead helper is the
daemon's job (it already does exactly this for `atspi_host` via `AtspiHub`).

Protocol, one JSON object per line, in each direction:

    {"op":"show","chips":[{"num":1,"label":"1","x":100,"y":176}, ...]}
      -> {"ok":true}
    {"op":"hide"}          -> {"ok":true}
    {"op":"confirm","panel":{"title":"Confirm","action":"Close window",
                             "target":"Dolphin","gesture":"say YES or ...",
                             "cancel":"say NO to cancel","seconds":10}}
      -> {"ok":true}
    {"op":"confirm","panel":null}   -> {"ok":true}   (take the panel down)
    {"op":"toast","card":{"heading":"Command mode","detail":"Voice commands
                             only - dictation is off","muted":false}}
      -> {"ok":true}
    {"op":"toast","card":{"heading":"page down","detail":null,
                             "muted":false,"placement":"top"}} -> {"ok":true}
      (optional `placement`: "center" (the shipped card) or "top" (the
      command toast, primary output's top edge); see ModeToast.qml)
    {"op":"toast","card":null}      -> {"ok":true}   (take the card down)
    {"op":"pick","card":{"title":"Focus which window?","rows":
        [{"num":1,"text":"Konsole"}, ...]}} -> {"ok":true}
      (the numbered pick card: a small centered panel listing one window
      per row; rows carry an int and a string)
    {"op":"pick","card":null}       -> {"ok":true}   (take the pick card down)
    {"op":"quit"}          -> {"ok":true}   (then the helper exits)

The confirm panel is the confirmation surface: it draws beside the chips
(a hint session and an arm can be up at the same time), the helper paints the
countdown it is given and the DAEMON owns the deadline. Every field is a string
except `seconds` (an int); `panel: null` clears it.

The `toast` card is the mode-state surface: `linux_voice_access.toast.ModeToast`
owns every hold, this pipe only delivers the static card it was given (the
daemon-side gate documents the payloads). `heading` and `detail` are strings,
`muted` a bool, `detail: null` is a one-line card, and `card: null` clears it.

Every request waits for its answer, so a show is on the compositor before the
daemon tells the user to speak. A helper that stops answering (crash, hung
compositor call) is reported dead by `alive()`; the client never blocks past
`timeout` and never retries silently.

Privacy: chips carry element text (names mode) across the pipe, so logging
here is COUNTS ONLY — never labels.
"""

from __future__ import annotations

import json
import select
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

DEFAULT_SCRIPT = str(Path(__file__).resolve().parents[2] / "scripts" / "overlay_qt.py")


class OverlayHelper:
    """One helper process, one request in flight (the daemon is single-
    threaded around the hint session — same shape as AtspiHub)."""

    def __init__(
        self,
        *,
        python: str | None = None,
        script: str | None = None,
        popener=None,
        log=None,
        timeout: float = 2.0,
    ) -> None:
        self.python = python or sys.executable
        self.script = script or DEFAULT_SCRIPT
        # popener injects a fake subprocess.Popen in tests; production never
        # passes it.
        self._popener = popener or subprocess.Popen
        self._log = log or (lambda msg: None)
        self.timeout = timeout
        # Popen in production, a fake with .stdin/.stdout/.poll/.wait/.kill in
        # tests — typed Any so neither side needs a cast.
        self.proc: Any = None

    def start(self) -> bool:
        if self.alive():
            return True
        try:
            self.proc = self._popener(
                [self.python, self.script],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
        except OSError as error:
            self._log(f"overlay helper start failed: {error.__class__.__name__}")
            self.proc = None
            return False
        self._log("overlay helper started")
        return True

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def _read_answer(self, stream) -> str | None:

        deadline = time.monotonic() + self.timeout
        try:
            stream_fd = stream.fileno()
        except AttributeError, OSError, ValueError:
            stream_fd = None
        while True:
            if stream_fd is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._log("overlay helper no answer")
                    return None
                try:
                    ready, _, _ = select.select([stream_fd], [], [], remaining)
                except OSError, ValueError:
                    return None
                if not ready:
                    self._log("overlay helper no answer")
                    return None
            try:
                line = stream.readline()
            except OSError, ValueError:
                self._log("overlay helper read failed")
                return None
            if not line:
                self._log("overlay helper stopped answering")
                return None
            line = line.strip()
            if line:
                return line

    def _request(self, obj: dict[str, object]) -> bool:
        proc = self.proc
        if proc is None or proc.poll() is not None:
            return False
        try:
            proc.stdin.write(json.dumps(obj, separators=(",", ":")) + "\n")
            proc.stdin.flush()
        except OSError, ValueError:
            # pipe closed under us — the helper died between poll and write.
            self._log("overlay helper pipe closed")
            return False
        line = self._read_answer(proc.stdout)
        if line is None:
            return False
        try:
            answer = json.loads(line)
        except json.JSONDecodeError:
            self._log("overlay helper answered non-JSON")
            return False
        if not answer.get("ok"):
            # the helper names its own failure; the label never passes here.
            self._log(f"overlay helper refused: {answer.get('error', '?')}")
            return False
        return True

    def show(self, chips: list[dict[str, object]]) -> bool:
        """Draw these chips NOW (replaces any previous set). Counts-only log."""
        if not self._request({"op": "show", "chips": chips}):
            return False
        self._log(f"overlay show: {len(chips)} chips")
        return True

    def hide(self) -> bool:
        accepted = self._request({"op": "hide"})
        if accepted:
            self._log("overlay hidden")
        return accepted

    def confirm(self, panel: dict[str, object]) -> bool:
        """Draw the confirmation panel NOW. Counts-only log: the panel
        carries the shown strings (an element name, a gesture) and they are
        transient by contract — the answer says whether they reached the
        compositor, nothing here repeats them."""
        if not self._request({"op": "confirm", "panel": panel}):
            return False
        self._log("overlay confirm shown")
        return True

    def confirm_off(self) -> bool:
        """Take the confirmation panel down (chips, if any, stay up)."""
        accepted = self._request({"op": "confirm", "panel": None})
        if accepted:
            self._log("overlay confirm hidden")
        return accepted

    def show_toast(self, card: dict[str, object]) -> bool:
        """Draw the mode-state card NOW (a new card replaces the
        current one on the surface). The log names the card's heading:
        the state cards carry fixed strings from toast.py, and a command
        card carries the canonical map phrase — reviewed config text the
        command route already logs, never the utterance that was heard.
        Either way the line records WHAT reached the compositor without
        carrying a word of speech; the card's detail never echoes."""
        if not self._request({"op": "toast", "card": card}):
            return False
        self._log(f"overlay toast shown: {card.get('heading')}")
        return True

    def hide_toast(self) -> bool:
        """Take the mode-state card down (panel and chips, if any, stay
        up)."""
        accepted = self._request({"op": "toast", "card": None})
        if accepted:
            self._log("overlay toast hidden")
        return accepted

    def show_pick(self, card: dict[str, object]) -> bool:
        """Draw the numbered pick card NOW (a new card replaces the current
        one on the surface). Counts-only log: the rows carry window
        captions — the apps' own words, transient by contract like the
        confirm panel's — so the line records the ROW COUNT and names the
        fixed heading, never a caption."""
        if not self._request({"op": "pick", "card": card}):
            return False
        rows = card.get("rows")
        self._log(
            f"overlay pick shown: {len(rows) if isinstance(rows, list) else 0} rows"
        )
        return True

    def hide_pick(self) -> bool:
        """Take the pick card down (chips, panel and toast, if any, stay
        up)."""
        accepted = self._request({"op": "pick", "card": None})
        if accepted:
            self._log("overlay pick hidden")
        return accepted

    def quit(self) -> None:
        if self.alive():
            self._request({"op": "quit"})
            try:
                self.proc.wait(timeout=self.timeout)
            except Exception:
                self.proc.kill()
        self.proc = None
