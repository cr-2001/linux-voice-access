#!/usr/bin/env python3
"""check_map_vocab.py — which command-map phrases vosk can never fire.

Vosk compiles a restricted grammar into an FST and silently drops any word
that is not in the model's vocabulary (it logs
`Ignoring word missing in vocabulary: 'x'` once per grammar build). A phrase
with a dropped word decodes to '[unk]' forever: the gate stays armed but that
ONE command can never fire. This probe builds one grammar per map phrase with
stderr captured and reports exactly which words each model drops.

Usage: .venv/bin/python bench/check_map_vocab.py [grammar/commands.toml]
Exit 0 always (informational): the map is audited config, the fix decision —
rephrase (say a word the model knows) or accept the dead command — is the
owner's. Run after every map change.
"""
import json
import os
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from voicectl.grammar import load_map  # noqa: E402
from voicectl.stt.engines import resolve_offload  # noqa: E402

MODEL = resolve_offload() / "models/vosk-model-small-en-us-0.15"
OOV = re.compile(r"Ignoring word missing in vocabulary: '([^']+)'")


def build_capturing_kaldi_errors(builder):
    """Run builder() with fd 2 pointed at a temp file; return (result, text).
    vosk's warnings come from C++ on the real stderr, so os-level redirection
    is the only capture that sees them."""
    with tempfile.TemporaryFile(mode="w+b") as tf:
        saved = os.dup(2)
        os.dup2(tf.fileno(), 2)
        try:
            out = builder()
        finally:
            sys.stderr.flush()
            os.dup2(saved, 2)
            os.close(saved)
        tf.seek(0)
        return out, tf.read().decode("utf-8", "replace")


def main() -> int:
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "grammar/commands.toml")
    cmap = load_map(path)
    from vosk import KaldiRecognizer, Model  # bench may import the library
    model = Model(str(MODEL))
    dead = 0
    phrases = cmap.phrases()
    for phrase in phrases:
        grammar = json.dumps([phrase, "[unk]"])
        _, err = build_capturing_kaldi_errors(
            lambda g=grammar: KaldiRecognizer(model, 16000, g))
        oov = sorted(set(OOV.findall(err)))
        if oov:
            dead += 1
            print(f"DEAD  {phrase!r}: vosk drops {oov} — this phrase "
                  "cannot fire through the gate")
        else:
            print(f"ok    {phrase!r}")
    print(f"\n{len(phrases) - dead}/{len(phrases)} phrases fully "
          f"in vocabulary (model: {MODEL.name}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
