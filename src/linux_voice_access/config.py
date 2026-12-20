"""config.py — the single home of the config-file search order, the TOML
table reader, and the shipped [ptt] default constants.

Search semantics (tests pin them): an explicit or $LINUX_VOICE_ACCESS_CONFIG-pointed
file that does not
exist is a FileNotFoundError; the repo default is optional. A machine-local
overlay — "<base>.local.toml" next to the resolved base file, gitignored by
convention — is then merged on top, table by table and key by key: the
tracked file carries the shipped defaults, the local file the settings one
machine needs and the world should not see (e.g. [stt].models_dir). The
overlay is always optional. Validation
and clamping of individual keys stay with the readers (ptt.py, daemon.py,
atspi.py, activation.py); this module only resolves, loads and names the
shipped defaults.

Stdlib-only (pathlib, tomllib, os): importing this module — and through
it linux_voice_access.activation — never pulls in pynput or any GUI stack.
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

# Repo root: src/linux_voice_access/config.py -> parents[2]; the optional default
# profile (linux-voice-access.toml) lives there. All modules resolve it from here.
REPO_ROOT = Path(__file__).resolve().parents[2]

# --- shipped [ptt] defaults and the clamp bounds their readers apply ---

DEFAULT_KEY = "pause"
# Voice detection (toggle) is the ONLY trigger mode;
# ptt_mode() rejects any other [ptt].mode value.
DEFAULT_MODE = "toggle"
DEFAULT_LIVE = True  # segment-wise live dictation is the default
DEFAULT_END_SILENCE_S = 1.5  # a segment ends after this much trailing silence
END_SILENCE_RANGE = (0.8, 3.0)  # clamp bounds, see ptt_end_silence_s
DEFAULT_VAD_THRESHOLD = 0.5  # StreamVad's own speech-probability default
VAD_THRESHOLD_RANGE = (0.1, 0.9)  # clamp bounds, see ptt_vad_threshold
DEFAULT_DYNAMIC_END_SILENCE = False  # off = the static end_silence_s path
DEFAULT_END_SILENCE_SHORT_S = 0.5  # short utterances close this after end-of-speech
END_SILENCE_SHORT_RANGE = (0.3, 1.5)  # clamp bounds, see ptt_dynamic_config
DEFAULT_END_SILENCE_LONG_S = 1.5  # long utterances keep this window (== DEFAULT_END_SILENCE_S)
END_SILENCE_LONG_RANGE = (1.0, 3.0)  # clamp bounds, see ptt_dynamic_config
DEFAULT_LONG_AFTER_S = 2.0  # speech this long counts as an utterance, not a command
LONG_AFTER_RANGE = (0.5, 5.0)  # clamp bounds, see ptt_dynamic_config
DEFAULT_PREROLL_S = 1.0  # raw audio kept before each segment onset
PREROLL_RANGE = (0.5, 2.0)  # clamp bounds, see ptt_preroll_s
DEFAULT_MIN_SPEECH_DURATION = 0.10  # speech confirmation floor (sherpa's own default is 0.25)
MIN_SPEECH_DURATION_RANGE = (0.05, 0.5)  # clamp bounds, see ptt_min_speech_duration

# --- shipped [overlay] default (the reader is daemon.overlay_command_toasts) ---

DEFAULT_COMMAND_TOASTS = False  # [overlay].command_toasts: fired commands
# paint no toast unless the owner turns the kind on (decision-41)


def config_path(path: Path | None = None) -> Path:
    """Resolve the profile file: explicit path, else $LINUX_VOICE_ACCESS_CONFIG,
    else the repo-root linux-voice-access.toml. Resolution only — existence is the
    caller-facing question in load_table."""
    if path is not None:
        return path
    env = os.environ.get("LINUX_VOICE_ACCESS_CONFIG")
    return Path(env) if env else REPO_ROOT / "linux-voice-access.toml"


def config_local_path(base: Path) -> Path:
    """The machine-local overlay belonging to a resolved base config file:
    linux-voice-access.toml -> linux-voice-access.local.toml (same
    directory). Always optional — existence is the only question here."""
    return base.with_name(base.stem + ".local.toml")


def _merge_tables(base: dict[str, object], overlay: dict[str, object]) -> dict[str, object]:
    """Key-wise recursive merge: nested tables (atspi.aliases, exec keys
    maps) merge key by key; anything else in the overlay replaces the base."""
    merged = dict(base)
    for key, value in overlay.items():
        current = merged.get(key)
        if isinstance(value, dict) and isinstance(current, dict):
            merged[key] = _merge_tables(current, value)
        else:
            merged[key] = value
    return merged


def load_table(name: str, path: Path | None = None) -> dict[str, object]:
    """One top-level TOML table (say "ptt") of the resolved profile; {}
    when the table or the optional repo-default file is absent. A missing
    explicit or $LINUX_VOICE_ACCESS_CONFIG-pointed file raises FileNotFoundError —
    the same rule load_profile has always pinned. The "<base>.local.toml"
    overlay is merged on top when present. Callers are
    startup-path, so the files are parsed per call; no caching."""
    cfg = config_path(path)
    required = path is not None or bool(os.environ.get("LINUX_VOICE_ACCESS_CONFIG"))
    merged: dict[str, object] = {}
    for cfg_file in (cfg, config_local_path(cfg)):
        if not cfg_file.is_file():
            if required and cfg_file == cfg:
                raise FileNotFoundError(f"linux-voice-access config not found: {cfg}")
            continue
        with cfg_file.open("rb") as config_file:
            table = tomllib.load(config_file).get(name, {})
        merged = _merge_tables(merged, table)
    return merged
