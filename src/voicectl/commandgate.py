"""commandgate.py — the vosk command gate: a routing decode in front of the
dictation paste (decision of bench/results/page-down-tuning-2026-11-23.md,
simulated end-to-end in page-down-simulation-2026-11-24.md).

Parakeet mishears short "page down" clips and lets them paste as
dictation; vosk decoding the segment's CONTINUOUS ±0.35 s context slice
normalizes to the command on 10 of the owner session's 11 failures, and
never fires on the owner dictation guards. Vosk's own dictation WER
(~0.19) disqualifies it as the text engine — so this gate decides
ROUTING only. Whether the text is a command is deliberately NOT this
module's call: matching is an injected predicate owned by the caller
(daemon.run() passes a lambda over grammar.CommandMap.match). This
module never imports the router, the grammar or the executors; it turns
a slice of audio into a string, nothing else. On a match the caller
pastes exactly the matched phrase (which the router then executes); on
a miss the gate's text is dropped and the primary engine runs exactly
as if the gate had never existed.

Imports follow stt/engines.py's rule: stdlib at module top, engine
libraries (vosk et al) only ever inside adapters, so importing this
module stays safe on a venv without the native stack. The engine object
arrives pre-built — daemon.run() constructs it through
stt.engines.get_engine, where the lazy import actually happens.
"""
from __future__ import annotations

from .stt.engines import SAMPLE_RATE


class CommandGate:
    """One context slice in, one transcript out, through an injected engine.

    The engine's presence is validated lazily — at the first text() call,
    not at construction — because a gate wired to nothing must not raise
    at the daemon's startup seam: it raises RuntimeError on the first
    decode instead, and the worker's "command gate disabled" path then
    degrades the session to router-only, visibly and once, instead of
    failing the session.

    Engine contract: any object with transcribe((sr, samples)) -> str —
    the stt/engines.py boundary (a wav path is never used here).
    """

    def __init__(self, engine: object, sample_rate: int = SAMPLE_RATE) -> None:
        self._eng = engine
        self._sr = sample_rate

    def text(self, slice: list[float]) -> str:
        """Transcribe the segment's context slice: the segment's own
        engine-input audio plus the real recorded samples around it
        (±0.35 s of continuous capture — never zero padding: the tuning
        sweep measured silence padding as strictly weaker than real
        adjacent context, vosk 5/11 vs 10/11)."""
        eng = self._eng
        if eng is None or not callable(getattr(eng, "transcribe", None)):
            raise RuntimeError("command gate: no engine wired — expected an "
                               "object with transcribe((sr, samples)) -> str "
                               "from voicectl.stt.engines.get_engine")
        return eng.transcribe((self._sr, list(slice)))
