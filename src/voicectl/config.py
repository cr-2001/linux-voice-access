"""config.py — the single home of the config-file search order, the TOML
table reader, and the shipped [ptt] default constants (VS-103).

Before this module, the same "explicit path, else $VOICECTL_CONFIG, else
repo-root voicectl.toml" resolution existed in five readers, and the
copies had already drifted: ptt shipped a 0.10 min_speech_duration floor
while the daemon's config-less fallbacks hard-coded 0.25. One
implementation here, imported by every reader, makes the drift class
impossible.

Search semantics are the ones engines.load_profile always pinned (tests
pin them): an explicit or $VOICECTL_CONFIG-pointed file that does not
exist is a FileNotFoundError; the repo default is optional. Validation
and clamping of individual keys stay with the readers (ptt.py, daemon.py,
atspi.py, activation.py); this module only resolves, loads and names the
shipped defaults.

Stdlib-only (pathlib, tomllib, os): importing this module — and through
it voicectl.activation — never pulls in pynput or any GUI stack.
"""
from __future__ import annotations

import os
import tomllib
from pathlib import Path

# Repo root: src/voicectl/config.py -> parents[2]; the optional default
# profile (voicectl.toml) lives there. All modules resolve it from here.
REPO_ROOT = Path(__file__).resolve().parents[2]

# --- shipped [ptt] defaults and the clamp bounds their readers apply ---

DEFAULT_KEY = "pause"
# Voice detection (toggle) is the ONLY trigger mode (decision-7, 2026-11-26:
# push-to-talk retired). ptt_mode() rejects any other [ptt].mode value.
DEFAULT_MODE = "toggle"
DEFAULT_LIVE = True         # HS-76.5: segment-wise live dictation is the default
DEFAULT_END_SILENCE_S = 1.5  # a segment ends after this much trailing silence
END_SILENCE_RANGE = (0.8, 3.0)  # clamp bounds, see ptt_end_silence_s
DEFAULT_VAD_THRESHOLD = 0.5     # StreamVad's own speech-probability default
VAD_THRESHOLD_RANGE = (0.1, 0.9)  # clamp bounds, see ptt_vad_threshold
DEFAULT_DYNAMIC_END_SILENCE = False  # HS-76.16: off = the static end_silence_s path
DEFAULT_END_SILENCE_SHORT_S = 0.5    # short utterances close this after end-of-speech
END_SILENCE_SHORT_RANGE = (0.3, 1.5)  # clamp bounds, see ptt_dynamic_config
DEFAULT_END_SILENCE_LONG_S = 1.5     # long utterances keep this window (== DEFAULT_END_SILENCE_S)
END_SILENCE_LONG_RANGE = (1.0, 3.0)   # clamp bounds, see ptt_dynamic_config
DEFAULT_LONG_AFTER_S = 2.0            # speech this long counts as an utterance, not a command
LONG_AFTER_RANGE = (0.5, 5.0)         # clamp bounds, see ptt_dynamic_config
DEFAULT_PREROLL_S = 1.0               # HS-76.7: raw audio kept before each segment onset
PREROLL_RANGE = (0.5, 2.0)            # clamp bounds, see ptt_preroll_s
DEFAULT_MIN_SPEECH_DURATION = 0.10    # speech confirmation floor (sherpa's own default is 0.25)
MIN_SPEECH_DURATION_RANGE = (0.05, 0.5)  # clamp bounds, see ptt_min_speech_duration


def config_path(path: Path | None = None) -> Path:
    """Resolve the profile file: explicit path, else $VOICECTL_CONFIG,
    else the repo-root voicectl.toml. Resolution only — existence is the
    caller-facing question in load_table."""
    if path is not None:
        return path
    env = os.environ.get("VOICECTL_CONFIG")
    return Path(env) if env else REPO_ROOT / "voicectl.toml"


def load_table(name: str, path: Path | None = None) -> dict:
    """One top-level TOML table (say "ptt") of the resolved profile; {}
    when the table or the optional repo-default file is absent. A missing
    explicit or $VOICECTL_CONFIG-pointed file raises FileNotFoundError —
    the same rule load_profile has always pinned. Callers are
    startup-path, so the file is parsed per call; no caching."""
    cfg = config_path(path)
    required = path is not None or bool(os.environ.get("VOICECTL_CONFIG"))
    if not cfg.is_file():
        if required:
            raise FileNotFoundError(f"voicectl config not found: {cfg}")
        return {}
    with cfg.open("rb") as fh:
        return tomllib.load(fh).get(name, {})
