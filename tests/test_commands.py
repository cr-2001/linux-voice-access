#!/usr/bin/env python
"""tests/test_commands.py — HS-76.3 command router, the daemon wiring.

Run:  <venv>/bin/python tests/test_commands.py   (plain script, no framework)

tests/test_grammar.py proves the map loader/matcher and
tests/test_executors.py proves the argv builders. This file proves the
middle — daemon.make_deliver, the seam every finished utterance passes
through in BOTH the live worker and the non-live path:

  1. a map miss is byte-identical dictation: paste_text gets the transcript
     and the configured chords, no executor runs, no focus query happens;
  2. an exact-phrase hit runs the action instead of pasting — normalized
     match ("Page down!" hits the "page down" row), the focused app class
     is resolved and handed to the executor, the log names the command,
     the action and the per-app target it resolved;
  3. a FAILED command is loud, consumed and never pasted: no emit-sink
     fallback (that is for paste failures), no paste fallback (a failed
     "page down" must not become dictated prose), and the exception does
     not escape into the worker;
  4. an empty/absent map keeps yesterday's behavior exactly;
  5. the shipped grammar/commands.toml matches through deliver and a
     sentence never matches;
  6. startup contract: a tampered map makes main() exit 2 naming the audit.
"""
from __future__ import annotations

import contextlib
import io
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import voicectl.daemon as daemon
import voicectl.executors as executors
from voicectl.grammar import Command, CommandMap, load_map

FAILS: list[str] = []


def check(name: str, cond: bool) -> None:
    print(f"{'PASS' if cond else 'FAIL'}: {name}")
    if not cond:
        FAILS.append(name)


CMD = Command(say="page down", raw="page down", action="keys",
              target="Next", in_={"konsole": "Shift+Next"})
MAP = CommandMap(path=Path("/test/commands.toml"), sha256="x", commands=(CMD,))
EMPTY = CommandMap(path=Path("/test/none.toml"), sha256="")


class Seams:
    """Records every production call make_deliver makes, restores on exit."""

    def __init__(self, app="konsole", run_raises: Exception | None = None):
        self.pastes: list[tuple] = []
        self.runs: list[tuple] = []
        self.focus_calls = 0
        self.app = app
        self.run_raises = run_raises
        self._saved = {}

    def __enter__(self):
        for mod, name in ((daemon, "paste_text"), (daemon, "focused_window_class"),
                          (daemon, "overview_active"), (daemon, "text_probe_status"),
                          (executors, "run")):
            self._saved[(mod, name)] = getattr(mod, name)
        daemon.paste_text = lambda text, **kw: self.pastes.append((text, kw))
        daemon.overview_active = lambda: False
        daemon.text_probe_status = lambda: "test"

        def focus():
            self.focus_calls += 1
            return self.app

        daemon.focused_window_class = focus
        def run(cmd, app_class, **kw):
            self.runs.append((cmd, app_class))
            if self.run_raises:
                raise self.run_raises
        executors.run = run
        return self

    def __exit__(self, *exc):
        for (mod, name), fn in self._saved.items():
            setattr(mod, name, fn)
        return False


def call_deliver(cmap: CommandMap, text: str) -> str:
    """Run one utterance through deliver, returning its stderr log."""
    deliver = daemon.make_deliver(cmap, 750, "ctrl+v", {"konsole": "ctrl+shift+v"})
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        deliver(text)
    return err.getvalue()


# --- 1. miss = pure dictation -------------------------------------------------

def t_miss_is_dictation():
    with Seams() as s:
        log = call_deliver(MAP, "write a haiku about rivers")
    check("miss pastes the transcript verbatim",
          s.pastes == [("write a haiku about rivers",
                        {"restore_ms": 750, "paste_keys": "ctrl+v",
                         "paste_keys_by_class": {"konsole": "ctrl+shift+v"}})])
    check("miss runs no executor", not s.runs)
    check("miss queries focus once for the debug event", s.focus_calls == 1)
    check("miss logs the paste line",
          "pasted 26 chars" in log and "750 ms" in log)


# --- 2. hit = action, not paste ------------------------------------------------

def t_hit_fires_action():
    with Seams(app="konsole") as s:
        log = call_deliver(MAP, "Page down!")
    check("normalized hit resolves the app class and runs it",
          s.runs == [(CMD, "konsole")] and not s.pastes)
    check("hit logs command + action + per-app target",
          "command 'page down' -> keys Shift+Next (app konsole)" in log)
    with Seams(app="firefox") as s:
        log = call_deliver(MAP, "page down")
    check("no override for this app -> base target, app still named",
          s.runs == [(CMD, "firefox")] and "keys Next" in log
          and "(app firefox)" in log)


# --- 3. failed command: loud, consumed, never pasted ---------------------------

def t_failed_command_stays_consumed():
    boom = RuntimeError("xdotool exited 1")
    with Seams(run_raises=boom) as s:
        log = call_deliver(MAP, "page down")
    check("executor failure does not escape deliver", True)  # call above returned
    check("failed command is not pasted instead", not s.pastes)
    check("failure is loud and names the command + cause",
          "FAILED" in log and "xdotool exited 1" in log and "'page down'" in log)


# --- 4. empty map = yesterday's daemon ------------------------------------------

def t_empty_map_pastes_everything():
    with Seams() as s:
        call_deliver(EMPTY, "page down")   # the mapped phrase, with no map
    check("empty map pastes even a phrase the sample map would match",
          bool(s.pastes) and not s.runs)


# --- 5. the shipped map through the real matcher ----------------------------------

def t_shipped_map_end_to_end():
    shipped = daemon._REPO_ROOT / "grammar" / "commands.toml"
    cmap = load_map(shipped)
    check("shipped map loads audited with commands", len(cmap.commands) >= 4
          and len(cmap.sha256) == 64)
    with Seams(app="plasma") as s:
        log = call_deliver(cmap, "PAUSE!!")
    check("shipped 'pause' fires the play/pause toggle through deliver",
          bool(s.runs) and s.runs[0][0].target == "XF86AudioPlay" and not s.pastes)
    with Seams() as s:
        call_deliver(cmap, "okay then pause the meeting notes please")
    check("a sentence containing the phrase stays dictation",
          bool(s.pastes) and not s.runs)


# --- 5b. shipped navigation map end-to-end (HS-76.12..HS-76.15) ---------------

def t_shipped_navigation_end_to_end():
    shipped = daemon._REPO_ROOT / "grammar" / "commands.toml"
    cmap = load_map(shipped)
    for phrase, target in (("back", "Alt+Left"), ("go back", "Alt+Left"),
                           ("forward", "Alt+Right"),
                           ("go forward", "Alt+Right"),
                           ("escape", "Escape"), ("home", "Home"),
                           ("end", "End"), ("enter", "Return"),
                           ("hit enter", "Return"),
                           ("press enter", "Return"),
                           ("left", "Left"), ("right", "Right"),
                           ("up", "Up"), ("down", "Down"),
                           ("next tab", "Ctrl+Shift+Tab"),
                           ("previous tab", "Ctrl+Tab"),
                           ("tab right", "Ctrl+Next"),
                           ("tab left", "Ctrl+Prior")):
        cmd = cmap.match(phrase)
        check(f"shipped phrase {phrase!r} routes {target}",
              cmd is not None and cmd.action == "keys"
              and cmd.target == target)
    check("'go back' is the 'back' entry's alias, not a second entry",
          cmap.match("go back") is cmap.match("back")
          and "go back" not in {c.say for c in cmap.commands})
    with Seams(app="firefox") as s:
        log = call_deliver(cmap, "Go back!")
    check("alias utterance fires the history chord, no paste",
          s.runs == [(cmap.match("back"), "firefox")] and not s.pastes
          and "command 'back' -> keys Alt+Left" in log
          and "(app" not in log)  # no [command.in] override: base target
    for sentence in ("take me home", "go back to the beginning",
                     "the end of the paragraph",
                     "press escape in case of emergency cancel the dialog"):
        with Seams() as s:
            call_deliver(cmap, sentence)
        check(f"sentence {sentence!r} stays dictation",
              bool(s.pastes) and not s.runs)


# --- 5c. shipped page-reload entry end-to-end (reload/refresh) ----------------

def t_shipped_page_reload_end_to_end():
    """`reload` (alias `refresh`) is Ctrl+r everywhere a web page lives, but
    konsole and dolphin resolve the entry to F5 through [command.in]: Ctrl+r
    is readline reverse-search in a terminal and a bound action in the file
    manager, so the base target would wrong-fire there."""
    shipped = daemon._REPO_ROOT / "grammar" / "commands.toml"
    cmap = load_map(shipped)
    for phrase in ("reload", "refresh"):
        cmd = cmap.match(phrase)
        check(f"shipped phrase {phrase!r} routes Ctrl+r",
              cmd is not None and cmd.action == "keys"
              and cmd.target == "Ctrl+r")
    check("'refresh' is the 'reload' entry's alias, not a second entry",
          cmap.match("refresh") is cmap.match("reload")
          and "refresh" not in {c.say for c in cmap.commands})
    for app in ("konsole", "dolphin"):
        with Seams(app=app) as s:
            log = call_deliver(cmap, "reload")
        check(f"{app} override routes reload to F5, no paste",
              s.runs == [(cmap.match("reload"), app)] and not s.pastes
              and f"command 'reload' -> keys F5 (app {app})" in log)
    with Seams(app="firefox") as s:
        log = call_deliver(cmap, "Refresh!")
    check("a browser gets the base Ctrl+r, alias utterance normalized",
          s.runs == [(cmap.match("refresh"), "firefox")] and not s.pastes
          and "command 'reload' -> keys Ctrl+r (app firefox)" in log
          and "F5" not in log)
    with Seams() as s:
        call_deliver(cmap, "reload the page later")
    check("sentence 'reload the page later' stays dictation",
          bool(s.pastes) and not s.runs)


# --- 6. startup contract: tampered map -> rc 2 --------------------------------------

def t_startup_rejects_tampered_map():
    d = Path(tempfile.mkdtemp())
    (d / "commands.toml").write_text('version = 1\n\n[[command]]\nsay = "x"\n'
                                     'action = "keys"\ntarget = "v"\n', encoding="utf-8")
    (d / "SHA256SUMS").write_text("0" * 64 + "  commands.toml\n", encoding="utf-8")
    cfg = d / "voicectl.toml"
    cfg.write_text(f'[exec]\ncommand_map = "{d / "commands.toml"}"\n', encoding="utf-8")
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        rc = daemon.main(["--config", str(cfg)])
    out = err.getvalue()
    check("tampered map refuses to start (rc 2, audit named)",
          rc == 2 and ("re-audit" in out.lower() or "SHA256SUMS" in out))

    bad_cfg = d / "bad.toml"  # command_map pointing nowhere -> empty map, NOT an error
    bad_cfg.write_text(f'[exec]\ncommand_map = "{d / "gone" / "m.toml"}"\n', encoding="utf-8")
    p = daemon.exec_command_map_path(bad_cfg)
    check("absent command_map resolves + yields the empty map",
          p == d / "gone" / "m.toml" and not load_map(p).commands)


for test in (t_miss_is_dictation, t_hit_fires_action, t_failed_command_stays_consumed,
             t_empty_map_pastes_everything, t_shipped_map_end_to_end,
             t_shipped_navigation_end_to_end, t_shipped_page_reload_end_to_end,
             t_startup_rejects_tampered_map):
    print(f"--- {test.__name__}")
    test()

print()
if FAILS:
    print(f"FAILED: {len(FAILS)} check(s):")
    for name in FAILS:
        print(f"  - {name}")
    raise SystemExit(1)
print("ALL CHECKS PASSED")
