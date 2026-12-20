#!/usr/bin/env python
"""Pins: linux-voice-access.toml documents every config key the daemon reads.

The CONFIG_KEYS map mirrors the table readers (config.py, ptt.py, daemon.py,
atspi.py, stt/engines.py): adding or renaming a config key fails this test
until linux-voice-access.toml documents it — active or commented-out. The
comment hygiene test keeps board references and host facts out of the
user-facing config files.

Run: python tests/test_config_documented.py (no host state, no temp dirs).
"""

from __future__ import annotations

import pathlib
import re
import tomllib

ROOT = pathlib.Path(__file__).resolve().parents[1]
CONFIG_FILE = ROOT / "linux-voice-access.toml"
USER_FACING_TOMLS = [CONFIG_FILE, ROOT / "grammar" / "commands.toml"]

# [ptt].live stays an internal switch: batch (non-live) capture is retired.
CONFIG_KEYS: dict[str, set[str]] = {
    "stt": {"engine", "models_dir", "threads", "cpus"},
    "ptt": {
        "key", "mode", "source", "end_silence_s", "vad_threshold", "preroll_s",
        "min_speech_duration", "dynamic_end_silence", "end_silence_short_s",
        "end_silence_long_s", "long_after_s",
    },
    "exec": {
        "restore_ms", "paste_keys", "paste_keys_by_class", "paste_gate",
        "paste_gate_allow", "confirm", "confirm_timeout_s", "command_map",
    },
    "delivery": {"backend"},
    "overlay": {"command_toasts"},
    "atspi": {"enabled", "extra_destructive", "aliases"},
    "commands": {"energy_rescue", "rescue_min_snr_db", "rescue_offer_delay_s"},
    "debug": {"enabled", "chunk_s"},
    "denoise": {"enabled", "agc_target_dbfs"},
}

TABLE_RE = re.compile(r"^\s*#*\s*\[([a-z_.]+)\]\s*$")
KEY_RE = re.compile(r"^#*\s*([a-z_]+)\s*=")


def _documented_pairs(text: str) -> set[tuple[str, str]]:
    """Every (table, key) the file text mentions — active or commented.

    A commented nested header ("# [exec.paste_keys_by_class]") documents the
    nested table but does not take over scope: keys below it stay recorded
    under the live parent table.
    """
    pairs: set[tuple[str, str]] = set()
    table = ""
    for line in text.splitlines():
        header = TABLE_RE.match(line)
        if header:
            name = header.group(1)
            if "." in name:
                parent, _, nested = name.rpartition(".")
                pairs.add((parent, nested))
            else:
                table = name
            continue
        key = KEY_RE.match(line)
        if key and table:
            pairs.add((table, key.group(1)))
    return pairs


def test_every_config_key_is_documented_in_the_shipped_file():
    pairs = _documented_pairs(CONFIG_FILE.read_text(encoding="utf-8"))
    missing = sorted(
        f"[{table}].{key}"
        for table, keys in CONFIG_KEYS.items()
        for key in keys
        if (table, key) not in pairs
    )
    assert not missing, f"undocumented config keys in linux-voice-access.toml: {missing}"


def test_shipped_config_parses_and_sets_only_known_keys():
    with CONFIG_FILE.open("rb") as handle:
        loaded = tomllib.load(handle)
    for table, values in loaded.items():
        assert table in CONFIG_KEYS, f"[{table}] is not a known config table"
        for key in values:
            assert key in CONFIG_KEYS[table], f"[{table}].{key} is not a known config key"


def test_user_facing_toml_comments_carry_no_board_or_host_history():
    pattern = re.compile(
        r"\b(?:VS|HS)-[0-9]|\bdecision-[0-9]|\bowner\b|\bStrata\b|\bprobe\b|\bAGENTS\.md\b"
    )
    offenders = []
    for path in USER_FACING_TOMLS:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if line.lstrip().startswith("#") and pattern.search(line):
                offenders.append(f"{path.name}:{number}: {line.strip()}")
    assert not offenders, "history/host references in config comments:\n" + "\n".join(offenders)
