#!/usr/bin/env python
"""tests/test_overlay_helper.py — the daemon client of the hint overlay
helper process (VS-8).

Run:  <venv>/bin/python tests/test_overlay_helper.py   (plain script, no
framework)

`voicectl.overlay_helper.OverlayHelper` starts `scripts/overlay_qt.py` and
speaks JSON lines to it. No PySide6 and no display here: a fake process
records what was written and answers with canned lines, exactly like the fake
Popen in tests/test_atspi_host.py. These checks cover the pipe contract the
Qt side must honor (show/hide/quit, {"ok":true}), the death paths (died
between polls, closed pipe, silent helper, non-JSON answer), and the privacy
rule: logs carry chip COUNTS, never labels.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voicectl.overlay_helper import OverlayHelper  # noqa: E402

FAILS: list[str] = []


def check(name: str, cond: bool) -> None:
    if not cond:
        FAILS.append(name)
    print(f"  {'ok' if cond else 'FAIL'}  {name}")


class FakeProc:
    """Records stdin lines; answers each request with one canned response.
    No fileno() — _read_answer takes the instant-readline path, like a
    helper that always answers."""

    def __init__(self, responder=None):
        self.requests: list[dict] = []
        # canned answers for the next request (responder=None path)
        self.responses: list[str] = ["{\"ok\":true}\n"]
        self.dead = False
        self.waited = False
        self.killed = False
        self._out: list[str] = []
        self._responder = responder
        self.stdin: Any = None   # replaced by _Stdin/_Stdout in make()
        self.stdout: Any = None

    def poll(self):
        return 0 if self.dead else None

    def wait(self, timeout=None):
        self.waited = True
        return 0

    def kill(self):
        self.killed = True


class _Stdin:
    def __init__(self, owner: FakeProc):
        self.owner = owner

    def write(self, s: str) -> None:
        for line in s.splitlines():
            if not line.strip():
                continue
            req = json.loads(line)
            self.owner.requests.append(req)
            if self.owner._responder:
                self.owner._out.append(self.owner._responder(req))
            else:
                # drain the canned queue — a test may stage blank lines
                # before the real answer; an empty queue answers ok.
                if not self.owner.responses:
                    self.owner.responses.append("{\"ok\":true}\n")
                while self.owner.responses:
                    self.owner._out.append(self.owner.responses.pop(0))

    def flush(self) -> None:
        pass


class _Stdout:
    def __init__(self, owner: FakeProc):
        self.owner = owner

    def readline(self):
        return self.owner._out.pop(0) if self.owner._out else ""


def make(**kw) -> tuple[OverlayHelper, FakeProc, list[str]]:
    logs: list[str] = []
    responder = kw.pop("responder", None)
    proc = FakeProc(responder=responder)
    helper = OverlayHelper(python="py", script="s.py",
                           popener=lambda argv, **k: proc,
                           log=logs.append, timeout=0.2, **kw)
    helper.start()
    proc.stdin = _Stdin(proc)
    proc.stdout = _Stdout(proc)
    return helper, proc, logs


CHIPS = [{"num": 1, "label": "Save", "x": 10, "y": 20}]


def t_show_hide_quit_round_trip():
    h, p, logs = make()
    check("show answers ok", h.show(CHIPS) is True)
    check("show op+chips on the wire",
          p.requests[0] == {"op": "show", "chips": CHIPS})
    check("hide answers ok", h.hide() is True)
    check("hide op on the wire", p.requests[1] == {"op": "hide"})
    check("alive before quit", h.alive() is True)
    h.quit()
    check("quit op on the wire", p.requests[2] == {"op": "quit"})
    check("quit waited for exit", p.waited)
    check("not alive after quit", h.alive() is False)


def t_confirm_panel_round_trip():
    """VS-68: the daemon's gate calls confirm(panel) / confirm_off(). The wire
    carries the panel dict unchanged; the log keeps a fixed word only."""
    panel = {"title": "Confirm", "action": "Click 'Empty Trash' (push button)",
             "target": "org.kde.dolphin", "gesture": 'say YES  or  say "empty trash"',
             "cancel": 'or any other words cancel it', "seconds": 10}
    h, p, logs = make()
    check("confirm answers ok", h.confirm(panel) is True)
    check("confirm op+panel on the wire",
          p.requests[0] == {"op": "confirm", "panel": panel})
    check("confirm_off sends a null panel", h.confirm_off() is True)
    check("the down request is on the wire",
          p.requests[1] == {"op": "confirm", "panel": None})
    joined = " | ".join(logs)
    check("the panel's strings never reach the log",
          "Trash" not in joined and "YES" not in joined)
    check("the confirm log lines are fixed words",
          any("overlay confirm shown" in m for m in logs)
          and any("overlay confirm hidden" in m for m in logs))
    dead = make(responder=lambda req: "{\"ok\":false,\"error\":\"no screen\"}\n")
    h2, _p2, logs2 = dead
    check("a refused panel is False", h2.confirm(panel) is False)
    check("the refusal is named", any("no screen" in m for m in logs2))
    check("a refused panel logs no shown line",
          not any("overlay confirm shown" in m for m in logs2))


def t_toast_card_round_trip():
    """VS-88: the daemon's gate calls show_toast(card) / hide_toast(). The
    wire carries the card dict unchanged; a null card takes the card down;
    the log keeps fixed words only."""
    card = {"heading": "Command mode",
            "detail": "Voice commands only - dictation is off",
            "muted": False}
    h, p, logs = make()
    check("show_toast answers ok", h.show_toast(card) is True)
    check("toast op+card on the wire",
          p.requests[0] == {"op": "toast", "card": card})
    check("hide_toast sends a null card", h.hide_toast() is True)
    check("the down request is on the wire",
          p.requests[1] == {"op": "toast", "card": None})
    one_line = {"heading": "Microphone off", "detail": None, "muted": True}
    check("a null-detail card answers ok", h.show_toast(one_line) is True)
    check("the null detail survives the wire",
          p.requests[2]["card"]["detail"] is None)
    joined = " | ".join(logs)
    check("the shown line names the card heading (static strings only)",
          any("overlay toast shown: Command mode" in m for m in logs))
    check("the card body stays off the log (heading names the card, "
          "the detail never echoes)",
          not any("Voice commands only" in m for m in logs))
    check("the toast log lines are fixed words",
          any("overlay toast hidden" in m for m in logs))
    dead = make(responder=lambda req: "{\"ok\":false,\"error\":\"no screen\"}\n")
    h2, _p2, logs2 = dead
    check("a refused card is False", h2.show_toast(card) is False)
    check("the refusal is named", any("no screen" in m for m in logs2))
    check("a refused card logs no shown line",
          not any("overlay toast shown" in m for m in logs2))
    h3, p3, logs3 = make(responder=lambda req: "")  # a hung helper
    check("a silent helper times the toast out to False",
          h3.show_toast(card) is False)
    check("the timeout names itself",
          any("stopped answering" in m for m in logs3))
    h4, p4, _logs4 = make()
    p4.dead = True
    check("a dead helper answers False with no request",
          h4.show_toast(card) is False and p4.requests == [])


def t_privacy_counts_only():
    h, p, logs = make()
    h.show(CHIPS)
    text = " | ".join(logs)
    check("label never logged", "Save" not in text)
    check("count logged", "1 chips" in text)


def t_ok_false_named():
    h, p, logs = make(responder=lambda req: "{\"ok\":false,\"error\":\"no screen\"}\n")
    check("refusal is False", h.show(CHIPS) is False)
    check("refusal names itself", any("no screen" in m for m in logs))


def t_dead_between_poll_and_write():
    h, p, logs = make()
    p.dead = True
    check("dead helper: show False", h.show(CHIPS) is False)
    check("dead helper logged nothing fake", p.requests == [])


def t_closed_pipe_mid_request():
    h, p, logs = make()

    class Closed(_Stdin):
        def write(self, s):
            raise ValueError("I/O operation on closed file")

    p.stdin = Closed(p)
    check("closed pipe is False", h.show(CHIPS) is False)
    check("closed pipe logged", any("pipe closed" in m for m in logs))


def t_silent_helper_times_out():
    h, p, logs = make(responder=lambda req: "")  # answers nothing
    check("silence times out to False", h.show(CHIPS) is False)
    check("silence names itself", any("stopped answering" in m for m in logs))


def t_non_json_answer():
    h, p, logs = make(responder=lambda req: "hello\n")
    check("non-JSON is False", h.show(CHIPS) is False)
    check("non-JSON names itself", any("non-JSON" in m for m in logs))


def t_blank_line_before_answer():
    h, p, logs = make()
    p.responses = ["\n", "{\"ok\":true}\n"]
    check("blank line skipped, answer kept", h.show(CHIPS) is True)


def t_start_failure_reported():
    logs: list[str] = []

    def boom(argv, **k):
        raise OSError("no such python")

    h = OverlayHelper(python="py", script="s.py", popener=boom,
                      log=logs.append)
    check("start False on spawn failure", h.start() is False)
    check("failure names OSError", any("OSError" in m for m in logs))
    check("show on never-started is False", h.show(CHIPS) is False)


def t_default_script_path():
    h = OverlayHelper()
    check("default helper is scripts/overlay_qt.py",
          h.script.endswith("scripts/overlay_qt.py")
          and Path(h.script).name == "overlay_qt.py")


def test_all():
    """pytest entry point: runs the whole script suite (import-time execution
    would make `pytest -x -q` report "no tests ran" and exit 5)."""
    for _test in (t_show_hide_quit_round_trip, t_confirm_panel_round_trip,
                  t_toast_card_round_trip, t_privacy_counts_only,
                  t_ok_false_named, t_dead_between_poll_and_write,
                  t_closed_pipe_mid_request, t_silent_helper_times_out,
                  t_non_json_answer, t_blank_line_before_answer,
                  t_start_failure_reported, t_default_script_path):
        print(f"--- {_test.__name__}")
        _test()
    if FAILS:
        print(f"\n{len(FAILS)} CHECK(S) FAILED:")
        for name in FAILS:
            print(f"  - {name}")
        raise SystemExit(1)
    print("\nALL CHECKS PASSED")


if __name__ == "__main__":
    test_all()
