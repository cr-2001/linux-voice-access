#!/usr/bin/env python
"""tests/test_config_single_source.py — the VS-103 pins: voicectl/config.py
owns the one config search order and the shipped [ptt] default constants,
and every reader inherits them.

Pins:
(a) the drift class is dead — LiveSession's constructor defaults for the
    [ptt] segmentation knobs equal config's shipped constants (the bug was
    a hard-coded 0.25 min_speech_duration fallback while ptt ships 0.10),
    and no resolution-path module in src keeps a 0.25 default literal for
    that knob anymore (vad.py's own StreamVad default is sherpa's, always
    passed explicitly by the daemon, so it is excluded on purpose);
(b) the search-order semantics — explicit-missing raises FileNotFoundError,
    $VOICECTL_CONFIG is honored, the missing repo default is optional —
    hold through config.load_table AND engines.load_profile;
(c) importing voicectl.activation in a fresh interpreter keeps pynput out
    of sys.modules: config.py is stdlib-only, so activation reads [ptt]
    without touching the listener stack.

Run:  .venv/bin/python tests/test_config_single_source.py
(plain script, no framework — the test_gate/test_live convention).
Hermetic: temp dirs only; the real repo config is never mutated.
"""
from __future__ import annotations

import inspect
import os
import pathlib
import re
import subprocess
import sys
import tempfile

SRC = pathlib.Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
from voicectl import config, daemon  # noqa: E402
from voicectl.stt import engines as E  # noqa: E402

FAILS = []


def check(name: str, cond: bool) -> None:
    print(f"{'PASS' if cond else 'FAIL'}: {name}")
    if not cond:
        FAILS.append(name)


# --- (a) the drift class is dead ---------------------------------------------

def t_no_drift():
    params = inspect.signature(daemon.LiveSession.__init__).parameters
    check("LiveSession min_speech_duration default == config's shipped 0.10",
          params["min_speech_duration"].default
          == config.DEFAULT_MIN_SPEECH_DURATION == 0.10)
    check("LiveSession preroll_s default == config's shipped 1.0",
          params["preroll_s"].default == config.DEFAULT_PREROLL_S == 1.0)
    check("LiveSession long_after_s default == config's shipped 2.0",
          params["long_after_s"].default == config.DEFAULT_LONG_AFTER_S == 2.0)
    daemon_src = pathlib.Path(daemon.__file__).read_text(encoding="utf-8")
    check("daemon.py carries no 0.25 literal anymore", "0.25" not in daemon_src)
    # A default literal for the knob would read e.g. `min_speech_duration:
    # float = 0.25` or `getattr(args, "min_speech_duration", 0.25)`; a
    # trailing comment naming sherpa's 0.25 stays legal, hence [^#].
    pat = re.compile(r"min_speech_duration[^#]*0\.25")
    offenders = []
    for path in sorted((SRC / "voicectl").rglob("*.py")):
        if path.name == "vad.py":
            continue  # StreamVad keeps sherpa's own default; the daemon
            # always passes the resolved floor explicitly
        for no, line in enumerate(
                path.read_text(encoding="utf-8").splitlines(), 1):
            if pat.search(line):
                offenders.append(f"{path.name}:{no}: {line.strip()}")
    check("no min_speech_duration 0.25 default literal in src (vad.py excluded)",
          not offenders)
    for off in offenders:
        print(f"  {off}")


# --- (b) one search order, two surfaces --------------------------------------

def t_search_order():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="vs103-"))
    old_env = os.environ.pop("VOICECTL_CONFIG", None)
    old_root = config.REPO_ROOT
    try:
        missing = tmp / "absent.toml"
        for name, fn in (("config.load_table",
                          lambda: config.load_table("ptt", missing)),
                         ("engines.load_profile",
                          lambda: E.load_profile(missing))):
            try:
                fn()
                check(f"{name}: explicit missing raises FileNotFoundError",
                      False)
            except FileNotFoundError as e:
                check(f"{name}: explicit missing raises FileNotFoundError",
                      str(missing) in str(e))

        cfg = tmp / "env.toml"
        cfg.write_text('[stt]\nengine = "vosk"\nthreads = 2\n'
                       '[ptt]\nkey = "f13"\n', encoding="utf-8")
        os.environ["VOICECTL_CONFIG"] = str(cfg)
        check("config.load_table honors $VOICECTL_CONFIG",
              config.load_table("ptt").get("key") == "f13")
        prof = E.load_profile()
        check("load_profile honors $VOICECTL_CONFIG",
              prof.engine == "vosk" and prof.threads == 2)
        os.environ["VOICECTL_CONFIG"] = str(tmp / "nope.toml")
        try:
            E.load_profile()
            check("env-pointed missing file raises FileNotFoundError", False)
        except FileNotFoundError:
            check("env-pointed missing file raises FileNotFoundError", True)
        del os.environ["VOICECTL_CONFIG"]

        empty_repo = tmp / "emptyrepo"
        empty_repo.mkdir()
        config.REPO_ROOT = empty_repo
        check("config.load_table: missing repo default -> {}",
              config.load_table("ptt") == {})
        prof = E.load_profile()
        check("load_profile: missing repo default -> built-in profile",
              prof.engine == "parakeet" and prof.threads == 4
              and prof.cpus is None)
    finally:
        config.REPO_ROOT = old_root
        os.environ.pop("VOICECTL_CONFIG", None)
        if old_env is not None:
            os.environ["VOICECTL_CONFIG"] = old_env


# --- (c) activation stays import-pure ----------------------------------------

def t_activation_import_pure():
    code = ("import sys; import voicectl.activation; "
            "print(sorted(m for m in sys.modules "
            "if m == 'pynput' or m.startswith('pynput.')))")
    env = {k: v for k, v in os.environ.items()
           if k not in ("DISPLAY", "WAYLAND_DISPLAY",
                        "DBUS_SESSION_BUS_ADDRESS", "PYTHONPATH")}
    env["PYTHONPATH"] = str(SRC)
    proc = subprocess.run([sys.executable, "-c", code],
                          capture_output=True, text=True, timeout=60, env=env)
    ok = proc.returncode == 0 and proc.stdout.strip() == "[]"
    check("fresh interpreter: import voicectl.activation keeps pynput out "
          "of sys.modules", ok)
    if not ok:
        print(f"  rc={proc.returncode} out={proc.stdout.strip()!r} "
              f"err={proc.stderr.strip()[:300]!r}")


def main() -> int:
    for test in (t_no_drift, t_search_order, t_activation_import_pure):
        print(f"--- {test.__name__}")
        test()

    print()
    if FAILS:
        print(f"FAILED: {len(FAILS)} check(s):")
        for f in FAILS:
            print(f"  {f}")
        return 1
    print("ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
