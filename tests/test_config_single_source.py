#!/usr/bin/env python
"""Pins: one config search order and shipped [segmentation] defaults in all readers.

Run: python tests/test_config_single_source.py (temp dirs only).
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
from linux_voice_access import config, daemon, session  # noqa: E402
from linux_voice_access.stt import engines  # noqa: E402


def test_live_session_parameter_defaults_equal_the_config_shipped_defaults():
    params = inspect.signature(session.LiveSession.__init__).parameters
    assert params["min_speech_duration"].default == config.DEFAULT_MIN_SPEECH_DURATION == 0.10, (
        "LiveSession min_speech_duration default == config's shipped 0.10"
    )
    assert params["preroll_s"].default == config.DEFAULT_PREROLL_S == 1.0, (
        "LiveSession preroll_s default == config's shipped 1.0"
    )
    assert params["long_after_s"].default == config.DEFAULT_LONG_AFTER_S == 2.0, (
        "LiveSession long_after_s default == config's shipped 2.0"
    )
    module_src = "".join(
        pathlib.Path(mod.__file__).read_text(encoding="utf-8") for mod in (daemon, session)
    )
    assert "0.25" not in module_src, "daemon.py and session.py carry no 0.25 literal anymore"
    # The [^#] lets a trailing comment name sherpa's 0.25 while still
    # catching default literals like `min_speech_duration: float = 0.25`.
    pat = re.compile(r"min_speech_duration[^#]*0\.25")
    offenders = []
    for path in sorted((SRC / "linux_voice_access").rglob("*.py")):
        # StreamVad keeps sherpa's own default; the daemon passes the
        # resolved floor explicitly.
        if path.name == "vad.py":
            continue
        for no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if pat.search(line):
                offenders.append(f"{path.name}:{no}: {line.strip()}")
    assert not offenders, "no min_speech_duration 0.25 default literal in src (vad.py excluded)"
    for off in offenders:
        print(f"  {off}")


def test_config_resolution_raises_naming_the_path_for_missing_explicit_or_env_files_and_falls_back_for_the_repo_default():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="vs103-"))
    old_env = os.environ.pop("LINUX_VOICE_ACCESS_CONFIG", None)
    old_root = config.REPO_ROOT
    try:
        missing = tmp / "absent.toml"
        for name, fn in (
            ("config.load_table", lambda: config.load_table("segmentation", missing)),
            ("engines.load_profile", lambda: engines.load_profile(missing)),
        ):
            try:
                fn()
                raise AssertionError(f"{name}: explicit missing raises FileNotFoundError")
            except FileNotFoundError as e:
                assert str(missing) in str(e), f"{name}: explicit missing raises FileNotFoundError"

        cfg = tmp / "env.toml"
        cfg.write_text(
            '[stt]\nengine = "vosk"\nthreads = 2\n[segmentation]\nvad_threshold = 0.3\n',
            encoding="utf-8",
        )
        os.environ["LINUX_VOICE_ACCESS_CONFIG"] = str(cfg)
        assert config.load_table("segmentation").get("vad_threshold") == 0.3, (
            "config.load_table honors $LINUX_VOICE_ACCESS_CONFIG"
        )
        prof = engines.load_profile()
        assert prof.engine == "vosk" and prof.threads == 2, (
            "load_profile honors $LINUX_VOICE_ACCESS_CONFIG"
        )
        os.environ["LINUX_VOICE_ACCESS_CONFIG"] = str(tmp / "nope.toml")
        try:
            engines.load_profile()
            raise AssertionError("env-pointed missing file raises FileNotFoundError")
        except FileNotFoundError:
            assert True, "env-pointed missing file raises FileNotFoundError"
        del os.environ["LINUX_VOICE_ACCESS_CONFIG"]

        empty_repo = tmp / "emptyrepo"
        empty_repo.mkdir()
        config.REPO_ROOT = empty_repo
        assert config.load_table("segmentation") == {}, (
            "config.load_table: missing repo default -> {}"
        )
        prof = engines.load_profile()
        assert prof.engine == "parakeet" and prof.threads == 4 and prof.cpus is None, (
            "load_profile: missing repo default -> built-in profile"
        )
    finally:
        config.REPO_ROOT = old_root
        os.environ.pop("LINUX_VOICE_ACCESS_CONFIG", None)
        if old_env is not None:
            os.environ["LINUX_VOICE_ACCESS_CONFIG"] = old_env


def test_local_overlay_merges_over_the_base_file_table_by_table(tmp_path, monkeypatch):
    """linux-voice-access.local.toml next to the resolved base wins per key,
    nested tables merge key-wise, and an absent overlay changes nothing."""
    base = tmp_path / "linux-voice-access.toml"
    local = tmp_path / "linux-voice-access.local.toml"
    monkeypatch.setattr(engines, "CONTAINER_MODELS_DIR", tmp_path / "no-container-copy")
    monkeypatch.setattr(engines, "REPO_MODELS_DIR", tmp_path / "no-repo-models")
    old_env = os.environ.pop("LINUX_VOICE_ACCESS_CONFIG", None)
    old_models = os.environ.pop("LINUX_VOICE_ACCESS_MODELS", None)
    try:
        os.environ["LINUX_VOICE_ACCESS_CONFIG"] = str(base)
        base.write_text(
            '[stt]\nengine = "parakeet"\nthreads = 4\n'
            "[atspi]\nenabled = true\n"
            "[atspi.aliases]\n'url bar' = 'location entry'\n",
            encoding="utf-8",
        )
        assert config.load_table("stt") == {"engine": "parakeet", "threads": 4}, (
            "absent overlay: base passes through unchanged"
        )

        local.write_text(
            '[stt]\nthreads = 8\nmodels_dir = "/vol/asr"\n'
            "[atspi.aliases]\nhamburger = 'application menu'\n",
            encoding="utf-8",
        )
        stt = config.load_table("stt")
        assert stt == {"engine": "parakeet", "threads": 8, "models_dir": "/vol/asr"}, (
            "overlay overrides per key, keeps untouched base keys"
        )
        aliases = config.load_table("atspi")["aliases"]
        assert aliases == {"url bar": "location entry", "hamburger": "application menu"}, (
            "nested tables merge key-wise instead of replacing"
        )

        prof = engines.load_profile()
        assert prof.engine == "parakeet" and prof.threads == 8, "load_profile sees the merged [stt]"
        assert engines.models_dir() == pathlib.Path("/vol/asr"), (
            "models_dir resolves through the overlay"
        )
    finally:
        os.environ.pop("LINUX_VOICE_ACCESS_CONFIG", None)
        if old_env is not None:
            os.environ["LINUX_VOICE_ACCESS_CONFIG"] = old_env
        if old_models is not None:
            os.environ["LINUX_VOICE_ACCESS_MODELS"] = old_models


def test_importing_linux_voice_access_activation_in_a_fresh_interpreter_keeps_pynput_out_of_sys_modules():
    code = (
        "import sys; import linux_voice_access.activation; "
        "print(sorted(m for m in sys.modules "
        "if m == 'pynput' or m.startswith('pynput.')))"
    )
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("DISPLAY", "WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS", "PYTHONPATH")
    }
    env["PYTHONPATH"] = str(SRC)
    proc = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=60, env=env
    )
    ok = proc.returncode == 0 and proc.stdout.strip() == "[]"
    assert ok, (
        "fresh interpreter: import linux_voice_access.activation keeps pynput out of sys.modules"
    )
    if not ok:
        print(
            f"  rc={proc.returncode} out={proc.stdout.strip()!r} err={proc.stderr.strip()[:300]!r}"
        )
