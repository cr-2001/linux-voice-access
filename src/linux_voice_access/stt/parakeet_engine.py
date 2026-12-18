"""parakeet_engine.py — the sherpa-onnx adapter (registry row: engines.ENGINES["parakeet"]).

Importing this module imports sherpa_onnx (onnxruntime natives) — the registry
imports it only when the parakeet engine is selected, never for availability
probing. OMP_NUM_THREADS must already be set (engines.pin_threads) before this
first import: native thread env is read at import time."""

from __future__ import annotations

import wave

import sherpa_onnx

from .engines import (
    PARAKEET_DIRPAT,
    Engine,
    Source,
    _reject_unsupported_sample_rate,
    decode_pcm_int16_to_float,
    resolve_offload,
)


class ParakeetEn(Engine):
    """sherpa-onnx OfflineRecognizer on NVIDIA Parakeet TDT unified-en 0.6B int8
    (English, punctuation + casing). B1 winner: WER med 0.00, RTF 0.021, ~1 s cold."""

    name = "parakeet-unified-en-0.6b"
    dirpat = PARAKEET_DIRPAT

    _recognizer: sherpa_onnx.OfflineRecognizer | None = None  # built by load()

    def load(self) -> None:
        model_dir = next(iter(sorted(resolve_offload().glob(self.dirpat))), None)
        if model_dir is None:
            raise FileNotFoundError(
                f"parakeet model dir missing "
                f"({resolve_offload() / self.dirpat}) — run scripts/fetch_models.sh"
            )
        self._recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(
            str(model_dir / "encoder.int8.onnx"),
            str(model_dir / "decoder.int8.onnx"),
            str(model_dir / "joiner.int8.onnx"),
            str(model_dir / "tokens.txt"),
            num_threads=self.profile.threads,
            provider="cpu",
            decoding_method="greedy_search",
            model_type="nemo_transducer",
        )

    def transcribe(self, source: Source) -> str:
        if isinstance(source, tuple):
            sample_rate, samples = source
            _reject_unsupported_sample_rate(sample_rate, "raw pcm")
        else:
            self._require_16k_wav(source)
            with wave.open(str(source), "rb") as wav_reader:
                sample_rate, data = (
                    wav_reader.getframerate(),
                    wav_reader.readframes(wav_reader.getnframes()),
                )
            samples = decode_pcm_int16_to_float(data)
        assert self._recognizer is not None  # get_engine() loads before handing out the engine
        stream = self._recognizer.create_stream()
        stream.accept_waveform(sample_rate, samples)
        self._recognizer.decode_stream(stream)
        return stream.result.text.strip()
