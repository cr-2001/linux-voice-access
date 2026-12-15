"""parakeet_engine.py — the sherpa-onnx adapter (registry row: engines.ENGINES["parakeet"]).

Importing this module imports sherpa_onnx (onnxruntime natives) — the registry
imports it only when the parakeet engine is selected, never for availability
probing. OMP_NUM_THREADS must already be set (engines.pin_threads) before this
first import: native thread env is read at import time."""
from __future__ import annotations

import wave

import sherpa_onnx

from .engines import (PARAKEET_DIRPAT, Engine, Source, _reject_unsupported_sample_rate, decode_pcm_int16_to_float,
                      resolve_offload)


class ParakeetEn(Engine):
    """sherpa-onnx OfflineRecognizer on NVIDIA Parakeet TDT unified-en 0.6B int8
    (English, punctuation + casing). B1 winner: WER med 0.00, RTF 0.021, ~1 s cold."""
    name = "parakeet-unified-en-0.6b"
    dirpat = PARAKEET_DIRPAT

    def load(self) -> None:
        d = next(iter(sorted(resolve_offload().glob(self.dirpat))), None)
        if d is None:
            raise FileNotFoundError(f"parakeet model dir missing "
                                    f"({resolve_offload() / self.dirpat}) — run scripts/fetch_models.sh")
        self._r = sherpa_onnx.OfflineRecognizer.from_transducer(
            str(d / "encoder.int8.onnx"), str(d / "decoder.int8.onnx"),
            str(d / "joiner.int8.onnx"), str(d / "tokens.txt"),
            num_threads=self.profile.threads, provider="cpu",
            decoding_method="greedy_search", model_type="nemo_transducer")

    def transcribe(self, source: Source) -> str:
        if isinstance(source, tuple):
            sr, samples = source
            _reject_unsupported_sample_rate(sr, "raw pcm")
        else:
            self._require_16k_wav(source)
            with wave.open(str(source), "rb") as w:
                sr, data = w.getframerate(), w.readframes(w.getnframes())
            samples = decode_pcm_int16_to_float(data)
        s = self._r.create_stream()
        s.accept_waveform(sr, samples)
        self._r.decode_stream(s)
        return s.result.text.strip()
