"""commandgate.py — the vosk command gate: a routing decode in front of the
dictation paste (the winning config of bench/results/gate-tune-2026-11-24.md
§Recommendation: restricted grammar + difflib >= 0.7 — noisy 14/14, quiet
10/10, dictation guards 0/2).

Parakeet mishears short "page down" clips and pastes them as dictation. Vosk
decoding the segment's continuous context slice (LiveSession.GATE_CTX_S on both
sides) hears what parakeet missed, but with its own language model it also
invents words ("haystack" for "Page down."). The measured fix is a pair and
both halves are needed:

- the decoder's vocabulary is forced to the command map's phrases (+ '[unk]'),
  so an unclear clip collapses to '[unk]' instead of to a random word, and
  every decode is phrase-shaped;
- the match then accepts a phrase-shaped near-string: normalized exact
  equality OR difflib.SequenceMatcher(None, decode, phrase).ratio() >= 0.7
  against every phrase, best ratio wins. 0.7 is the sweep's floor —
  'page page down' (0.78) fires, 'pitch down' (0.63) does not.

Vosk's own dictation WER (~0.19) disqualifies it as the text engine, so this
gate decides ROUTING only, and its text never reaches a paste as heard: on a
match text() returns THE MAP PHRASE it matched (which the router executes), on
a miss the raw decode, which the caller's predicate drops and the primary
engine runs exactly as if the gate had never existed.

Which phrases are legal is the map's business, not this module's: they arrive
as strings (grammar.CommandMap.commands[].say, already normalized) and
set_phrases() reloads them on every map change, because the restricted grammar
is derived from them and must offer exactly the live map. An empty phrase list
means no map: nothing to match, so the gate decodes grammar-free and never
fires.

Imports: stdlib, the stt boundary's sample rate, and normalize from .grammar —
a pure stdlib function; this module still touches no loader, no router, no
executor. Engine libraries (vosk et al) stay inside stt/engines.py adapters, so
importing this module stays safe on a venv without the native stack. The engine
object arrives pre-built — daemon.run() constructs it through
stt.engines.get_engine, where the lazy import actually happens.
"""
from __future__ import annotations

import difflib
from collections.abc import Iterable

from .grammar import normalize
from .stt.engines import SAMPLE_RATE

# normalize() reduces the grammar's escape token '[unk]' to this bare word
# (brackets are punctuation -> space). It marks "not in my vocabulary" and is
# never speech content, so it is cut out of every comparison.
UNK = "unk"


class CommandGate:
    """One context slice in, one routing string out, through an injected engine.

    Engine contract: any object with transcribe((sr, samples)) -> str — the
    stt/engines.py boundary (a wav path is never used here). An engine that
    reports has_restricted_support is handed decode_restricted((sr, samples),
    phrases) instead: same audio, same model, a vocabulary closed to the map.

    The engine's presence is validated lazily — at the first text() call, not
    at construction — because a gate wired to nothing must not raise at the
    daemon's startup seam: it raises RuntimeError on the first decode instead,
    and the worker's "command gate disabled" path then degrades the session to
    router-only, visibly and once, instead of failing the session.
    """

    FUZZY_RATIO = 0.7  # gate-tune-2026-11-24.md: 14/14 noisy with guards 0/2

    def __init__(self, engine: object, phrases: Iterable[str] = (),
                 sample_rate: int = SAMPLE_RATE) -> None:
        self._eng = engine
        self._sr = sample_rate
        self._phrases: tuple[str, ...] = ()
        self.set_phrases(phrases)

    def set_phrases(self, phrases: Iterable[str]) -> None:
        """(Re)load the matchable phrases: the command map's `say` keys.

        Normalized here so map and decode are compared in one space. Call it on
        every map reload — the restricted grammar is derived from this list, so
        a stale list would let a retired command still fire. Map order is kept:
        it is the tie-break between two phrases of equal ratio."""
        kept: list[str] = []
        for raw in phrases:
            p = normalize(str(raw))
            if p and p not in kept:
                kept.append(p)
        self._phrases = tuple(kept)

    @property
    def phrases(self) -> tuple[str, ...]:
        """The map phrases this gate matches, normalized, in map order."""
        return self._phrases

    def text(self, slice: list[float]) -> str:
        """Decode the segment's context slice: the segment's own engine-input
        audio plus the real recorded samples around it (the daemon's
        GATE_CTX_S window on both sides, continuous capture — never zero
        padding: the tuning sweep measured silence padding as strictly weaker
        than real adjacent context, vosk 5/11 vs 10/11).

        The answer is the map phrase when the decode means one of them — so what
        the caller pastes is a reviewed phrase, never a near-string — and
        otherwise the raw decode, which exists only to be dropped by the
        caller's predicate."""
        decoded = self._decode(slice)
        return self.match(decoded) or decoded

    def match(self, decoded: str) -> str | None:
        """The map phrase this decode means, or None: not a command.

        Exact equality after normalize() is the ratio-1.0 case of the same
        comparison, so one pass over the phrases covers both rules; the best
        ratio wins and map order breaks a tie. Miss guards: no map, an empty
        decode, or a decode that is nothing but the grammar's '[unk]' escape."""
        if not self._phrases:
            return None
        key = " ".join(w for w in normalize(str(decoded)).split() if w != UNK)
        if not key:
            return None
        best: str | None = None
        best_ratio = 0.0
        for phrase in self._phrases:
            ratio = difflib.SequenceMatcher(None, key, phrase).ratio()
            if ratio >= self.FUZZY_RATIO and ratio > best_ratio:
                best, best_ratio = phrase, ratio
        return best

    def _decode(self, slice: list[float]) -> str:
        """The gate's decode: the restricted one whenever there is a map and an
        engine that can close its vocabulary, the dictation decode otherwise
        (weaker and slower, measured 7/14 noisy — it is a degradation, not a
        second opinion)."""
        eng = self._eng
        src = (self._sr, list(slice))
        if self._phrases and getattr(eng, "has_restricted_support", False):
            decode = getattr(eng, "decode_restricted", None)
            if callable(decode):
                return decode(src, self._phrases)
        if eng is None or not callable(getattr(eng, "transcribe", None)):
            raise RuntimeError("command gate: no engine wired — expected an "
                               "object with transcribe((sr, samples)) -> str "
                               "from voicectl.stt.engines.get_engine")
        return eng.transcribe(src)
