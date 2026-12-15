"""whisper_engine.py — the faster-whisper adapter (registry row: engines.ENGINES["whisper"]).

Importing this module imports the faster_whisper stack (ctranslate2 natives,
hundreds of MB) — the registry imports it only when the whisper engine is
selected, never for availability probing (VS-9: EngineSpec.missing_reason
probes the chain in a throwaway interpreter instead)."""
from __future__ import annotations

import os

import numpy as np

from .engines import Engine, Source, _check_rate, resolve_offload

os.environ.setdefault("HF_HOME", str(resolve_offload() / "cache/hf"))

from faster_whisper import WhisperModel  # noqa: E402  after HF_HOME: the cache
# location is read by the huggingface stack at import, hence this import order.


class Whisper(Engine):
    """faster-whisper large-v3-turbo int8, CPU only (GPU is Strata's). No prompt:
    the glossary `initial_prompt` lane was retired by decision-5 — corpus-level WER
    tied parakeet at 32x the cost, and the prompt can echo back as fake dictation
    (tests/bench/results/page-down-tuning-2026-11-23.md; openai/whisper#1150)."""
    name = "whisper-turbo-int8"

    def load(self) -> None:
        root = resolve_offload()
        if not (root / "cache/hf").is_dir():
            raise FileNotFoundError(f"whisper HF cache missing: {root / 'cache/hf'} "
                                    "— run scripts/fetch_models.sh")
        self._m = WhisperModel("mobiuslabsgmbh/faster-whisper-large-v3-turbo",
                               device="cpu", compute_type="int8",
                               cpu_threads=self.profile.threads,
                               local_files_only=True)  # pre-staged cache; never fetch mid-run

    def transcribe(self, source: Source) -> str:
        if isinstance(source, tuple):
            sr, samples = source
            _check_rate(sr, "raw pcm")
            audio = np.asarray(samples, dtype=np.float32)
        else:
            self._check_wav(source)
            audio = str(source)
        segs, _ = self._m.transcribe(audio, vad_filter=True)
        return " ".join(s.text for s in segs).strip()
