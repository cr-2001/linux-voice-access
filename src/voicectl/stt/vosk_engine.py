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

from .engines import (SAMPLE_RATE, Engine, Source, _check_rate, pcm_int16,
                      restricted_grammar, resolve_offload)


class Vosk(Engine):
    """vosk-model-small-en-us-0.15: lightweight, offline, no threads knob of its own
    (threading comes from process env — pin_threads sets OMP_NUM_THREADS before load)."""
    name = "vosk-small"

    def load(self) -> None:
        mdir = resolve_offload() / "models/vosk-model-small-en-us-0.15"
        if not mdir.is_dir():
            raise FileNotFoundError(f"vosk model missing: {mdir} — run scripts/fetch_models.sh")
        vosk.SetLogLevel(-1)
        self._K = vosk.KaldiRecognizer
        self._m = vosk.Model(str(mdir))
        self._recs: dict = {}   # (sample rate, grammar json) -> KaldiRecognizer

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
        names — tests/bench/check_map_vocab.py lists them for a given map). Building
        a fresh recognizer per decode therefore printed a warning per decoded
        segment. The grammar is compiled once per distinct grammar string
        instead; a reloaded command map yields a different string, so a decode
        can still never run on a stale grammar."""
        return self._decode(source, restricted_grammar(grammar_phrases))

    def _recognizer(self, sr: int, grammar: str | None):
        """Recognizer for this decode: the grammar FST is expensive and is the
        only state that has to be rebuilt, so one recognizer is kept per
        distinct (sample rate, grammar) pair and Reset() between decodes. The
        dictation decode (grammar None) and every restricted decode get their
        own objects — a grammar can never reach the dictation path, because
        that path only ever asks for the None key."""
        key = (sr, grammar)
        rec = self._recs.get(key)
        if rec is None:
            rec = self._K(self._m, sr) if grammar is None else self._K(self._m, sr, grammar)
            self._recs[key] = rec
        else:
            rec.Reset()
        return rec

    def _decode(self, source: Source, grammar: str | None) -> str:
        """One decode through the cached recognizer for (rate, grammar):
        grammar None = vosk's default language model, else the grammar json
        from restricted_grammar. The two paths differ in that one argument and
        nowhere else, so a grammar can never leak into the dictation decode."""
        if isinstance(source, tuple):
            sr, samples = source
            _check_rate(sr, "raw pcm")
            rec = self._recognizer(sr, grammar)
            rec.AcceptWaveform(pcm_int16(samples))
        else:
            self._check_wav(source)
            rec = self._recognizer(SAMPLE_RATE, grammar)
            with wave.open(str(source), "rb") as w:
                while chunk := w.readframes(4000):
                    rec.AcceptWaveform(chunk)
        return json.loads(rec.FinalResult())["text"]
