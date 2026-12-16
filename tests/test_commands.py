#!/usr/bin/env python
"""deliver(), the seam every finished utterance crosses: miss, hit, failure.

Run: python tests/test_commands.py (seams record every production call).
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

def test_an_utterance_that_matches_no_command_pastes_the_transcript_verbatim_and_runs_no_executor():
    with Seams() as s:
        log = call_deliver(MAP, "write a haiku about rivers")
    assert (s.pastes == [("write a haiku about rivers",
                        {"restore_ms": 750, "paste_keys": "ctrl+v",
                         "paste_keys_by_class": {"konsole": "ctrl+shift+v"}})]), ("miss pastes the transcript verbatim")
    assert (not s.runs), ("miss runs no executor")
    assert (s.focus_calls == 1), ("miss queries focus once for the debug event")
    assert ("pasted 26 chars" in log and "750 ms" in log), ("miss logs the paste line")

# --- 2. hit = action, not paste ------------------------------------------------

def test_an_utterance_that_matches_a_command_runs_the_action_and_never_pastes():
    with Seams(app="konsole") as s:
        log = call_deliver(MAP, "Page down!")
    assert (s.runs == [(CMD, "konsole")] and not s.pastes), ("normalized hit resolves the app class and runs it")
    assert ("command 'page down' -> keys Shift+Next (app konsole)" in log), ("hit logs command + action + per-app target")
    with Seams(app="firefox") as s:
        log = call_deliver(MAP, "page down")
    assert (s.runs == [(CMD, "firefox")] and "keys Next" in log
          and "(app firefox)" in log), ("no override for this app -> base target, app still named")

# --- 3. failed command: loud, consumed, never pasted ---------------------------

def test_a_command_whose_executor_fails_is_logged_loudly_and_is_never_pasted_instead():
    boom = RuntimeError("xdotool exited 1")
    with Seams(run_raises=boom) as s:
        log = call_deliver(MAP, "page down")
    assert (True), ("executor failure does not escape deliver")  # call above returned
    assert (not s.pastes), ("failed command is not pasted instead")
    assert ("FAILED" in log and "xdotool exited 1" in log and "'page down'" in log), ("failure is loud and names the command + cause")

# --- 4. empty map = yesterday's daemon ------------------------------------------

def test_an_empty_command_map_pastes_every_utterance_including_mapped_phrases():
    with Seams() as s:
        call_deliver(EMPTY, "page down")   # the mapped phrase, with no map
    assert (bool(s.pastes) and not s.runs), ("empty map pastes even a phrase the sample map would match")

# --- 5. the shipped map through the real matcher ----------------------------------

def test_the_shipped_commands_map_loads_audited_and_its_pause_phrase_fires_the_media_toggle():
    # the repo root lives in config.py, re-exported by daemon
    shipped = daemon.REPO_ROOT / "grammar" / "commands.toml"
    cmap = load_map(shipped)
    assert (len(cmap.commands) >= 4
          and len(cmap.sha256) == 64), ("shipped map loads audited with commands")
    with Seams(app="plasma") as s:
        log = call_deliver(cmap, "PAUSE!!")
    assert (bool(s.runs) and s.runs[0][0].target == "XF86AudioPlay" and not s.pastes), ("shipped 'pause' fires the play/pause toggle through deliver")
    with Seams() as s:
        call_deliver(cmap, "okay then pause the meeting notes please")
    assert (bool(s.pastes) and not s.runs), ("a sentence containing the phrase stays dictation")

# --- 5b. shipped navigation map end-to-end (..) ---------------

def test_the_shipped_navigation_phrases_route_the_history_and_tab_chords_and_stay_dictation_inside_sentences():
    shipped = daemon.REPO_ROOT / "grammar" / "commands.toml"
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
        cmd = cmap.match_command(phrase)
        assert (cmd is not None and cmd.action == "keys"
              and cmd.target == target), (f"shipped phrase {phrase!r} routes {target}")
    assert (cmap.match_command("go back") is cmap.match_command("back")
          and "go back" not in {c.say for c in cmap.commands}), ("'go back' is the 'back' entry's alias, not a second entry")
    with Seams(app="firefox") as s:
        log = call_deliver(cmap, "Go back!")
    assert (s.runs == [(cmap.match_command("back"), "firefox")] and not s.pastes
          and "command 'back' -> keys Alt+Left" in log
          and "(app" not in log), ("alias utterance fires the history chord, no paste")  # no [command.in] override: base target
    for sentence in ("take me home", "go back to the beginning",
                     "the end of the paragraph",
                     "press escape in case of emergency cancel the dialog"):
        with Seams() as s:
            call_deliver(cmap, sentence)
        assert (bool(s.pastes) and not s.runs), (f"sentence {sentence!r} stays dictation")

# --- 5c. shipped page-reload entry end-to-end (reload/refresh) ----------------

def test_reload_routes_ctrl_r_everywhere_except_konsole_and_dolphin_which_get_f5():
    """`reload` (alias `refresh`) is Ctrl+r everywhere a web page lives, but
    konsole and dolphin resolve the entry to F5 through [command.in]: Ctrl+r
    is readline reverse-search in a terminal and a bound action in the file
    manager, so the base target would wrong-fire there."""
    shipped = daemon.REPO_ROOT / "grammar" / "commands.toml"
    cmap = load_map(shipped)
    for phrase in ("reload", "refresh"):
        cmd = cmap.match_command(phrase)
        assert (cmd is not None and cmd.action == "keys"
              and cmd.target == "Ctrl+r"), (f"shipped phrase {phrase!r} routes Ctrl+r")
    assert (cmap.match_command("refresh") is cmap.match_command("reload")
          and "refresh" not in {c.say for c in cmap.commands}), ("'refresh' is the 'reload' entry's alias, not a second entry")
    for app in ("konsole", "dolphin"):
        with Seams(app=app) as s:
            log = call_deliver(cmap, "reload")
        assert (s.runs == [(cmap.match_command("reload"), app)] and not s.pastes
              and f"command 'reload' -> keys F5 (app {app})" in log), (f"{app} override routes reload to F5, no paste")
    with Seams(app="firefox") as s:
        log = call_deliver(cmap, "Refresh!")
    assert (s.runs == [(cmap.match_command("refresh"), "firefox")] and not s.pastes
          and "command 'reload' -> keys Ctrl+r (app firefox)" in log
          and "F5" not in log), ("a browser gets the base Ctrl+r, alias utterance normalized")
    with Seams() as s:
        call_deliver(cmap, "reload the page later")
    assert (bool(s.pastes) and not s.runs), ("sentence 'reload the page later' stays dictation")

# --- 6. startup contract: tampered map -> rc 2, absent map -> empty ------

def tampered_map_config_dir() -> Path:
    """A throwaway config tree whose command map contradicts its own
    SHA256SUMS entry, with a voicectl.toml pointing at that map."""
    d = Path(tempfile.mkdtemp())
    (d / "commands.toml").write_text('version = 1\n\n[[command]]\nsay = "x"\n'
                                     'action = "keys"\ntarget = "v"\n', encoding="utf-8")
    (d / "SHA256SUMS").write_text("0" * 64 + "  commands.toml\n", encoding="utf-8")
    (d / "voicectl.toml").write_text(
        f'[exec]\ncommand_map = "{d / "commands.toml"}"\n', encoding="utf-8")
    return d

def test_the_daemon_refuses_to_start_when_the_command_map_hash_does_not_match():
    d = tampered_map_config_dir()
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        rc = daemon.main(["--config", str(d / "voicectl.toml")])
    out = err.getvalue()
    assert (rc == 2 and ("re-audit" in out.lower() or "SHA256SUMS" in out)), ("tampered map refuses to start (rc 2, audit named)")

def test_a_command_map_path_that_does_not_exist_loads_as_the_empty_map():
    d = tampered_map_config_dir()
    bad_cfg = d / "bad.toml"  # command_map pointing nowhere -> empty map, NOT an error
    bad_cfg.write_text(f'[exec]\ncommand_map = "{d / "gone" / "m.toml"}"\n', encoding="utf-8")
    p = daemon.exec_command_map_path(bad_cfg)
    assert (p == d / "gone" / "m.toml" and not load_map(p).commands), ("absent command_map resolves + yields the empty map")

# --- 7. router modes: three names, reserved from every mode -----------

def _switch(name: str) -> Command:
    return Command(say=f"{name} mode", raw=f"{name} mode", action="mode",
                   target=name, aliases=(f"switch to {name} mode",))

MODE_MAP = CommandMap(path=Path("/test/modes.toml"), sha256="x",
                      commands=(CMD, _switch("command"), _switch("default"),
                                _switch("dictation")))
CLICK = Command(say="click", raw="click", action="atspi", target="click",
                args=True)

def call_mode(cmap: CommandMap, start: str, text: str, **kw):
    """One utterance through deliver with a router-mode holder wired;
    returns (mode after, on_mode names seen, stderr log)."""
    rm = daemon.RouterMode(start)
    seen: list[str] = []
    deliver = daemon.make_deliver(cmap, 750, "ctrl+v", {},
                                  router_mode=rm, on_mode=seen.append, **kw)
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        deliver(text)
    return rm.value, seen, err.getvalue()

def test_saying_a_switch_phrase_sets_the_router_mode_and_names_it_in_the_log():
    with Seams() as s:
        mode, seen, log = call_mode(MODE_MAP, "default", "command mode")
    assert (mode == "command" and seen == ["command"] and not s.pastes
          and not s.runs and "router mode -> command" in log), ("saying 'command mode' sets it, names it, pastes nothing")
    with Seams() as s:
        mode, _, _ = call_mode(MODE_MAP, "default", "Switch to dictation mode!")
    assert (mode == "dictation" and not s.pastes), ("the 'switch to' alias normalizes to dictation")
    assert (daemon.RouterMode().value == "default"), ("a fresh holder starts at default (startup contract)")

def test_command_mode_pastes_nothing_for_a_miss_but_still_fires_command_hits():
    with Seams() as s:
        _, _, log = call_mode(MODE_MAP, "command",
                              "write a haiku about rivers")
    assert (not s.pastes and not s.runs), ("command mode miss pastes nothing and runs nothing")
    assert ("NOT dictated" in log and "command mode" in log
          and "haiku" not in log), ("refusal is loud and names the mode, never the words")
    with Seams() as s:
        call_mode(MODE_MAP, "command", "page down")
    assert (bool(s.runs) and not s.pastes), ("command mode hits still fire")

def test_dictation_mode_types_mapped_phrases_as_words_and_still_recognizes_switch_phrases():
    cmap = CommandMap(path=Path("/test/modes2.toml"), sha256="x",
                      commands=MODE_MAP.commands + (CLICK,))
    with Seams() as s:
        call_mode(cmap, "dictation", "page down")
    assert (bool(s.pastes) and s.pastes[0][0] == "page down" and not s.runs), ("dictation mode: a mapped phrase pastes literally, no executor")
    with Seams() as s:
        call_mode(cmap, "dictation", "click save as")
    assert (bool(s.pastes) and s.pastes[0][0] == "click save as" and not s.runs), ("dictation mode: the verb-argument route stays off too")
    with Seams() as s:
        mode, seen, _ = call_mode(cmap, "dictation", "command mode")
    assert (mode == "command" and seen == ["command"] and not s.pastes), ("the switch phrase is recognized even with the router off")

def test_a_switch_phrase_works_from_every_starting_mode():
    for start, phrase, want in (("command", "dictation mode", "dictation"),
                                ("dictation", "default mode", "default"),
                                ("dictation", "command mode", "command"),
                                ("command", "default mode", "default")):
        with Seams() as s:
            mode, _, _ = call_mode(MODE_MAP, start, phrase)
        assert (mode == want and not s.pastes and not s.runs), (f"'{phrase}' switches from {start} mode, never text")

def test_a_command_with_an_unknown_mode_target_fails_loud_and_leaves_the_mode_unchanged():
    bad = Command(say="turbo mode", raw="turbo mode", action="mode",
                  target="turbo")
    cmap = CommandMap(path=Path("/test/modes3.toml"), sha256="x",
                      commands=(CMD, bad))
    with Seams() as s:
        mode, seen, log = call_mode(cmap, "default", "turbo mode")
    assert (mode == "default" and not seen and not s.pastes and not s.runs
          and "FAILED" in log), ("an out-of-contract mode target fails loud and keeps the mode")

def test_a_mode_switch_cancels_a_live_confirmation_arm():
    class FakeGate:
        def __init__(self):
            self.cancelled: list[str] = []

        def handle_utterance(self, text):
            return None

        def cancel(self, why):
            self.cancelled.append(why)

    gate = FakeGate()
    with Seams():
        call_mode(MODE_MAP, "default", "command mode", confirm_gate=gate)
    assert (gate.cancelled == ["router mode switch"]), ("a mode switch takes a live confirmation arm down")

def test_the_gate_matcher_in_dictation_mode_routes_switch_phrases_only():
    rm = daemon.RouterMode("dictation")
    gm = daemon.make_gate_match(MODE_MAP, rm)
    assert (gm("command mode") and not gm("page down") and not gm("hello")), ("dictation mode: the live gate routes the switch phrase only")
    rm.value = "command"
    assert (gm("page down") and gm("default mode")), ("command mode: the live gate routes hits as always")
    assert (daemon.make_gate_match(MODE_MAP)("page down")), ("no holder keeps today's gate behavior")

def test_the_shipped_map_reserves_the_three_mode_switch_phrases():
    shipped = daemon.REPO_ROOT / "grammar" / "commands.toml"
    cmap = load_map(shipped)
    for phrase, target in (("command mode", "command"),
                           ("default mode", "default"),
                           ("dictation mode", "dictation"),
                           ("switch to command mode", "command"),
                           ("switch to default mode", "default"),
                           ("switch to dictation mode", "dictation")):
        c = cmap.match_command(phrase)
        assert (c is not None and c.action == "mode" and c.target == target), (f"shipped map: {phrase!r} is the reserved switch to {target}")
