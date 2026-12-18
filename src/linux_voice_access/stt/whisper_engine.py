"""whisper_engine.py — the faster-whisper adapter (registry row: engines.ENGINES["whisper"]).

Importing this module imports the faster_whisper stack (ctranslate2 natives,
hundreds of MB) — the registry imports it only when the whisper engine is
selected, never for availability probing (EngineSpec.missing_reason
probes the chain in a throwaway interpreter instead)."""

from __future__ import annotations

import os

import numpy as np

from .engines import Engine, Source, _reject_unsupported_sample_rate, resolve_offload

os.environ.setdefault("HF_HOME", str(resolve_offload() / "cache/hf"))

from faster_whisper import WhisperModel
# location is read by the huggingface stack at import, hence this import order.


class Whisper(Engine):
    """faster-whisper large-v3-turbo int8, CPU only (GPU is Strata's). No prompt:
    the glossary `initial_prompt` lane is off — corpus-level WER tied
    parakeet at 32x the cost, and the prompt can echo back as fake dictation
    (openai/whisper#1150)."""

    name = "whisper-turbo-int8"

    _model: WhisperModel | None = None  # built by load()

    def load(self) -> None:
        root = resolve_offload()
        if not (root / "cache/hf").is_dir():
            raise FileNotFoundError(
                f"whisper HF cache missing: {root / 'cache/hf'} — run scripts/fetch_models.sh"
            )
        self._model = WhisperModel(
            "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
            device="cpu",
            compute_type="int8",
            cpu_threads=self.profile.threads,
            local_files_only=True,
        )  # pre-staged cache; never fetch mid-run

    def transcribe(self, source: Source) -> str:
        if isinstance(source, tuple):
            sample_rate, samples = source
            _reject_unsupported_sample_rate(sample_rate, "raw pcm")
            audio = np.asarray(samples, dtype=np.float32)
        else:
            self._require_16k_wav(source)
            audio = str(source)
        assert self._model is not None  # get_engine() loads before handing out the engine
        segments, _ = self._model.transcribe(audio, vad_filter=True)
        return " ".join(segment.text for segment in segments).strip()
