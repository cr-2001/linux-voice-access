"""commandgate.py — the vosk command gate: a routing decode in front of the
dictation paste. The configuration is the sweep's winner: restricted grammar
+ difflib >= 0.7 — noisy 14/14, quiet 10/10, dictation guards 0/2.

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
match routing_text() returns THE MAP PHRASE it matched (which the router executes), on
a miss the raw decode, which the caller's predicate drops and the primary
engine runs exactly as if the gate had never existed.

Which phrases are legal is the map's business, not this module's: they arrive
as strings (grammar.CommandMap.phrases() — every `say` and every `also` alias,
already normalized) and set_phrases() reloads them on every map change, because
the restricted grammar is derived from them and must offer exactly the live
map. An empty phrase list means no map: nothing to match, so the gate decodes
grammar-free and never fires.

Imports: stdlib, the stt boundary's sample rate, and normalize from .grammar —
a pure stdlib function; this module still touches no loader, no router, no
executor. Engine libraries (vosk et al) stay inside stt/engines.py adapters, so
importing this module stays safe on a venv without the native stack. The engine
object arrives pre-built — daemon.run() constructs it through
stt.engines.get_engine, where the lazy import actually happens.
"""

from __future__ import annotations

import difflib
import sys
from collections.abc import Callable, Iterable
from typing import cast

from .grammar import normalize
from .stt.engines import SAMPLE_RATE, Engine

# normalize() reduces the grammar's escape token '[unk]' to this bare word
# (brackets are punctuation -> space). It marks "not in my vocabulary" and is
# never speech content, so it is cut out of every comparison.
UNK = "unk"


def _every_word_related(words: list[str], phrase_words: list[str]) -> bool:
    """True when each decode word resembles some phrase word (best pairwise
    difflib ratio at CommandGate.FUZZY_TOKEN_FLOOR or above). One unrelated
    word means the decode carries content the phrase does not have - a
    verb+argument utterance, not a garbled phrase."""
    return all(
        any(
            difflib.SequenceMatcher(None, word, phrase_word).ratio()
            >= CommandGate.FUZZY_TOKEN_FLOOR
            for phrase_word in phrase_words
        )
        for word in words
    )


class CommandGate:
    """One context slice in, one routing string out, through an injected engine.

    Engine contract: any object with transcribe((sr, samples)) -> str — the
    stt/engines.py boundary (a wav path is never used here). An engine that
    reports has_restricted_support is handed decode_restricted((sr, samples),
    phrases) instead: same audio, same model, a vocabulary closed to the map.

    The engine's presence is validated lazily — at the first routing_text() call, not
    at construction — because a gate wired to nothing must not raise at the
    daemon's startup seam: it raises RuntimeError on the first decode instead,
    and the worker's "command gate disabled" path then degrades the session to
    router-only, visibly and once, instead of failing the session.
    """

    FUZZY_RATIO = 0.7  # sweep: 14/14 noisy with guards 0/2
    # Fuzzy rescue is for GARBLED RENDERINGS of the phrase's own words, so
    # every decode word must be related to SOME phrase word (best pairwise
    # difflib ratio >= this floor). Without it the whole-string ratio
    # swallows verb+argument utterances: the owner's field session decoded
    # "focus console" cleanly and the lane substituted the phrase "focus on"
    # (ratio 0.762) - the argument never reached the router. "console"
    # relates to no word of "focus on" (best 0.44); a stuttered "page page
    # down" keeps every word related (1.0) and stays rescued. 0.55 sits
    # between the measured hijack pairs (<=0.5: "ok" against "on") and
    # genuine renderings (>=0.67: "volum" against "volume").
    FUZZY_TOKEN_FLOOR = 0.55
    # Single-word phrases ("down", the alias of "page down") are grammar
    # attractors: a full sentence containing an audible /daʊn/ decodes to the
    # word through the closed vocabulary (ten utterances, ten hijacks in one
    # field session). A word phrase therefore matches only when
    # (a) the WHOLE normalized decode is exactly that word — [unk] tokens
    # around it mean off-grammar speech, the sentence still audible behind
    # the attractor, and fuzzy slack on one word is slack for anything —
    # and (b) the speech that produced the decode is at most this long:
    # measured real words run to ~0.8 s, so 1.3 s rejects sentences while
    # any genuine word arriving under it still fires. Multi-word phrases
    # keep the tuned 0.7 semantics untouched. Strictness is a property of the
    # PHRASE, never of the command it belongs to: an alias is judged by its
    # own word count ("down" strict, a hypothetical "go back" fuzzy).
    WORD_SPEECH_MAX_S = 1.3

    def __init__(
        self, engine: Engine | None, phrases: Iterable[str] = (), sample_rate: int = SAMPLE_RATE
    ) -> None:
        self._eng = engine
        self._sr = sample_rate
        self._phrases: tuple[str, ...] = ()
        self.set_phrases(phrases)

    def set_phrases(self, phrases: Iterable[str]) -> None:
        """(Re)load the matchable phrases: the command map's whole match
        space, `say` plus every `also` alias.

        Normalized here so map and decode are compared in one space. Call it on
        every map reload — the restricted grammar is derived from this list, so
        a stale list would let a retired command still fire. Map order is kept:
        it is the tie-break between two phrases of equal ratio."""
        kept: list[str] = []
        for raw in phrases:
            normalized_phrase = normalize(str(raw))
            if normalized_phrase and normalized_phrase not in kept:
                kept.append(normalized_phrase)
        self._phrases = tuple(kept)

    @property
    def phrases(self) -> tuple[str, ...]:
        """The map phrases this gate matches, normalized, in map order."""
        return self._phrases

    def routing_text(self, slice: list[float], speech_s: float | None = None) -> str:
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
        phrase = self.matched_map_phrase(decoded, speech_s)
        if phrase is not None:
            if UNK in normalize(str(decoded)).split():
                # The speaker said MORE than the matched phrase — the extra
                # words are real but unreachable for the closed grammar (rare
                # app names like "chromium" decode to [unk]). Re-decode with
                # the open vocabulary and route it when it still starts with
                # the phrase; the router's own ladder handles the sloppier
                # spelling of what follows.
                open_text = normalize(
                    self._eng.transcribe((self._sr, list(slice))) if self._eng else str(decoded)
                )
                if open_text.startswith(phrase + " "):
                    sys.stderr.write(
                        f"linux_voice_access.commandgate: {str(decoded)!r} carries an "
                        f"unspellable argument — open-vocab decode {open_text!r}\n"
                    )
                    return open_text
            elif normalize(str(decoded)) != phrase:
                # A fuzzy substitution replaced the decode with a map phrase:
                # loud enough for the debug log to diagnose a misroute, since
                # the router only ever sees the phrase after this point.
                sys.stderr.write(
                    f"linux_voice_access.commandgate: decoded {str(decoded)!r} -> phrase {phrase!r}\n"
                )
        return phrase or decoded

    def matched_map_phrase(self, decoded: str, speech_s: float | None = None) -> str | None:
        """The map phrase this decode means, or None: not a command.

        Multi-word phrases: exact equality after normalize() is the
        ratio-1.0 case of the fuzzy comparison, so one pass covers both
        rules; the best ratio wins and map order breaks a tie. Single-word
        phrases take neither rule — see WORD_SPEECH_MAX_S for why: they
        match only a decode that is exactly that word alone, produced by
        speech at most WORD_SPEECH_MAX_S long (speech_s=None means the
        caller has no duration evidence and the length guard cannot run).
        Miss guards: no map, an empty decode, or a decode that is nothing
        but the grammar's '[unk]' escape."""
        if not self._phrases:
            return None
        tokens = normalize(str(decoded)).split()
        key = " ".join(word for word in tokens if word != UNK)
        if not key:
            return None
        # A decode whose [unk]-stripped key is ITSELF a single-word phrase
        # (e.g. '[unk] back [unk]' -> 'back') is judged by that word's strict
        # rule only. Without this, the word's own multi-word alias fuzzy-
        # matches it ('back' vs 'go back' = 0.727 >= 0.7, no word-cap in the
        # fuzzy lane) and hands the attractor back the fuzzy slack the strict
        # rule just denied it — the sentence-hijack class.
        # Nothing else moves: on the pre-alias map no single-word key ever
        # reached 0.7 against a multi-word phrase ('down' vs 'page down' is
        # 0.615), so the tuned semantics of every multi-word decode stand.
        word_key = " " not in key and key in self._phrases
        best: str | None = None
        best_ratio = 0.0
        for phrase in self._phrases:
            if " " not in phrase:  # single word: strict (WORD_SPEECH_MAX_S)
                # load_map stores every phrase (say and aliases) normalized
                # and rejects duplicate normalized phrases, so comparing
                # tokens verbatim is sound.
                if tokens != [phrase]:
                    continue
                if speech_s is not None and speech_s > self.WORD_SPEECH_MAX_S:
                    continue
                ratio = 1.0
            elif word_key:
                continue
            else:
                ratio = difflib.SequenceMatcher(None, key, phrase).ratio()
                if not _every_word_related(key.split(), phrase.split()):
                    continue
            if ratio >= self.FUZZY_RATIO and ratio > best_ratio:
                best, best_ratio = phrase, ratio
        return best

    def _decode(self, slice: list[float]) -> str:

        eng = self._eng
        src = (self._sr, list(slice))
        if self._phrases and getattr(eng, "has_restricted_support", False):
            decode = getattr(eng, "decode_restricted", None)
            if callable(decode):
                # The getattr lane keeps duck-typed engines working; for one
                # that advertises has_restricted_support the contract is
                # exactly this signature (stt/engines.py Engine.decode_restricted).
                restricted = cast(Callable[[tuple[int, list[float]], tuple[str, ...]], str], decode)
                return restricted(src, self._phrases)
        if eng is None or not callable(getattr(eng, "transcribe", None)):
            raise RuntimeError(
                "command gate: no engine wired — expected an "
                "object with transcribe((sr, samples)) -> str "
                "from linux_voice_access.stt.engines.get_engine"
            )
        return eng.transcribe(src)
