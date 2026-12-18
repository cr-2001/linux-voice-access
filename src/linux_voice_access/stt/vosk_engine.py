"""vosk_engine.py — the vosk adapter (registry row: engines.ENGINES["vosk"]).

Importing this module imports vosk (native Kaldi) — the registry imports it
only when the vosk engine is selected, never for availability probing.
OMP_NUM_THREADS must already be set (engines.pin_threads) before this first
import: native thread env is read at import time."""

from __future__ import annotations

import json
import wave
from collections.abc import Iterable

import vosk

from .engines import (
    SAMPLE_RATE,
    Engine,
    Source,
    _reject_unsupported_sample_rate,
    encode_float_to_pcm_int16,
    restricted_grammar_json,
    resolve_offload,
)


class Vosk(Engine):
    """vosk-model-small-en-us-0.15: lightweight, offline, no threads knob of its own
    (threading comes from process env — pin_threads sets OMP_NUM_THREADS before load)."""

    name = "vosk-small"

    # set by load(); the recognizer cache key is the (sample rate, grammar)
    # pair of _recognizer()
    _recognizer_class: type[vosk.KaldiRecognizer] | None = None
    _model: vosk.Model | None = None
    _recs: dict[tuple[int, str | None], vosk.KaldiRecognizer] | None = None

    def load(self) -> None:
        mdir = resolve_offload() / "models/vosk-model-small-en-us-0.15"
        if not mdir.is_dir():
            raise FileNotFoundError(f"vosk model missing: {mdir} — run scripts/fetch_models.sh")
        vosk.SetLogLevel(-1)
        self._recognizer_class = vosk.KaldiRecognizer
        self._model = vosk.Model(str(mdir))
        self._recs = {}  # (sample rate, grammar json) -> KaldiRecognizer

    def transcribe(self, source: Source) -> str:
        """Grammar-free dictation decode (vosk's own language model): open
        vocabulary, the slow path (~11x the restricted one on the gate's
        windows). The command gate prefers decode_restricted and reaches this
        only with no command map to build a grammar from."""
        return self._decode(source, None)

    def decode_restricted(self, source: Source, grammar_phrases: Iterable[str]) -> str:
        """Same model, same audio, closed vocabulary: the recognizer may only
        emit one of grammar_phrases (normalized map phrases) or '[unk]'.

        Vosk compiles the grammar into its own FST inside the recognizer, and
        every construction logs `Ignoring word missing in vocabulary: 'x'` to
        stderr for each map word the model has never seen (proper nouns, app
        names). Building
        a fresh recognizer per decode therefore printed a warning per decoded
        segment. The grammar is compiled once per distinct grammar string
        instead; a reloaded command map yields a different string, so a decode
        can still never run on a stale grammar."""
        return self._decode(source, restricted_grammar_json(grammar_phrases))

    def _recognizer(self, sample_rate: int, grammar: str | None):
        # The grammar FST is expensive: one recognizer is cached per distinct
        # (sample rate, grammar) pair and Reset() between decodes. The
        # dictation decode (grammar None) and restricted decodes never share
        # an object, so a grammar cannot reach the dictation path.
        assert (
            self._recognizer_class is not None
            and self._model is not None
            and self._recs is not None
        )  # load() built all three before any decode runs
        key = (sample_rate, grammar)
        rec = self._recs.get(key)
        if rec is None:
            rec = (
                self._recognizer_class(self._model, sample_rate)
                if grammar is None
                else self._recognizer_class(self._model, sample_rate, grammar)
            )
            self._recs[key] = rec
        else:
            rec.Reset()
        return rec

    def _decode(self, source: Source, grammar: str | None) -> str:

        if isinstance(source, tuple):
            sample_rate, samples = source
            _reject_unsupported_sample_rate(sample_rate, "raw pcm")
            rec = self._recognizer(sample_rate, grammar)
            rec.AcceptWaveform(encode_float_to_pcm_int16(samples))
        else:
            self._require_16k_wav(source)
            rec = self._recognizer(SAMPLE_RATE, grammar)
            with wave.open(str(source), "rb") as wav_reader:
                while chunk := wav_reader.readframes(4000):
                    rec.AcceptWaveform(chunk)
        return json.loads(rec.FinalResult())["text"]
