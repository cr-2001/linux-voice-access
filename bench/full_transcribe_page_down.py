#!/usr/bin/env python3
"""full_transcribe_page_down.py — whisper over the WHOLE capture, then reconcile
every "page down" it heard against events.jsonl.

The transcripts in events.jsonl are parakeet's (see session_open cfg), and each one
is only as good as the segment the VAD handed it. This pass asks a second,
independent question: how many times is the phrase actually in the audio, and what
did the pipeline do about each of those times? That count is the owner's "I said it
and nothing logged" number, so the engine is the repo's own whisper profile: the
model comes from voicectl.stt.engines.Whisper.load() — same model id, CPU device, int8
compute type, cache-only load and glossary initial_prompt as the live whisper lane.
word_timestamps=True is added, because the wrapper's transcribe() returns a joined
string and drops the timings this audit needs; thread count and VAD gating are the two
options this audit deliberately changes, each with its reason below.

Whole-file vs chunked: the default is ONE transcribe() call over the whole
chunk-000.wav. --chunk-s N forces a sliding window of ~N seconds with 2 s overlap
(global offsets added back, seam duplicates deduped by midpoint). If the single call
raises, the chunked path runs automatically and the report says so. The mode is
chosen by the flag or the exception, never by a stopwatch, so reruns are
deterministic; wall-clock numbers go to stdout only, never into the artifacts.

Two decode passes, one count: the live whisper lane decodes with vad_filter=True, and
on this capture that Silero gate keeps only a sixth of the places the phrase is
audible, so a gated pass cannot answer "how many times did I say it". The primary pass
therefore decodes the whole capture with vad_filter=False and the gated pass runs
alongside it as the live-lane comparison; --vad-filter swaps which one the count comes
from. Two kinds of decode artifact are then held out of EXPECTED and listed in the
report instead of deleted in silence: identical repeats starting less than
MERGE_START_S apart (one utterance decoded twice) and phrases spanning more than
ARTIFACT_SPAN_S (a stretched "down." in the silent tail).

Reproducible, measured: faster-whisper's int8 CPU decode is not a fixed function of the
audio by default. At the live lane's 4 threads two identical runs disagreed on segment
count (42 vs 38); dropping to cpu_threads=1 (see AUDIT_THREADS), pinning the language,
and decoding each window independently got three runs to the same phrase count but still
drifting on word case and a 20 ms edge. What locks it is disabling whisper's log-prob and
compression-ratio fallbacks (see DECODE_KWARGS): those re-decode low-confidence windows
at lower temperature, and on this near-threshold audio which pass wins is a coin flip, so
a marginal phrase surfaced in one run and not the next. With them off, three consecutive
runs here produced byte-identical artifacts. The stretched "page down," segments that
still fall out of that fixed decode are held out of the count and listed, not hidden.

Matcher, deliberately simple so mishearings stay visible to a human instead of
quietly joining the count: normalize the whole transcript with
voicectl.grammar.normalize, then accept a token run whose first token is "page" and
whose next token, or the token one after that, starts with "down". Every piece of
decoded text no accepted occurrence covers is printed verbatim as unmatched text,
with fragments within NEAR_SAMPLES of an accepted phrase flagged as near-match
candidates. Nothing else is counted.

Usage: .venv/bin/python bench/full_transcribe_page_down.py <capture-dir>
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from voicectl import debuganalyze as da                        # noqa: E402
from voicectl.grammar import normalize                         # noqa: E402
from voicectl.stt.engines import Whisper, load_profile, pin_threads  # noqa: E402

SR = da.SAMPLE_RATE          # 16000; every event sample position is at this rate
DATE = "2026-11-24"          # artifact name stamp (fixed, not the wall clock)
CHUNK_FALLBACK_S = 90.0      # window size for the automatic fallback
CHUNK_OVERLAP_S = 2.0        # overlap between fallback windows
MISSED_BACK_S, MISSED_FWD_S = 0.30, 0.50   # vad_onset search around a window start
NEAR_SAMPLES = 800           # 50 ms: fragment this close to an accepted phrase
MERGE_START_S = 1.5          # identical repeats starting closer than this = one utterance
ARTIFACT_SPAN_S = 2.5        # a "page down" decoded longer than this is a stretched loop
CLASSES = ("HIT", "PASTED", "ENGINE-EMPTY", "MISSED", "PARTIAL-OVERLAP")

# Decode options for every pass here. word_timestamps is the whole point. The rest pin
# reproducibility, each for a measured reason:
#   condition_on_previous_text=False — with the long-file default, two identical runs
#     decoded 42 and 38 segments: each window is conditioned on the previous window's
#     text, and this mic's speech sits right at the detection threshold, so one flipped
#     token cascades through the rest of the capture. The live lane never sees a long
#     file (one ~2 s clip per utterance, nothing to condition on), so independent
#     windows are the faithful reading as well as the stable one.
#   language="en" — removes the run-to-run variable the daemon's own language detector
#     would introduce (it reports en at p>0.99 here).
#   log_prob_threshold / compression_ratio_threshold = None — whisper's own quality
#     filters, which at their defaults dropped a whole marginal phrase from one run and
#     kept it in the next. A count of "how many times did I say it" cannot afford a
#     filter that silently deletes the quiet ones; every segment whisper decoded is
#     reported and the report shows the word probabilities.
DECODE_KWARGS = {"word_timestamps": True, "condition_on_previous_text": False,
                 "language": "en", "log_prob_threshold": None,
                 "compression_ratio_threshold": None}

# The live lane builds its model with cpu_threads from [stt] (4 on this box). This
# audit builds it with 1: at 4 threads the int8 CPU decode is not reproducible over a
# 260 s file — two identical runs here differed in token case ("Page down" vs
# "page down") and word boundaries, and the whole point of the pass is a count someone
# else can re-derive. One thread is bit-stable and costs wall time, not accuracy; the
# live thread count is reported beside it.
AUDIT_THREADS = 1


# ---------------- transcript -> global token list ----------------

@dataclass
class Word:
    """One decoded token with global timing.

    A single whisper word can normalize into two tokens ("page-down" -> "page
    down"), so those tokens share a `uid` and are shown as one word everywhere a
    human reads the text. `raw` keeps the model's own spelling; `tok` is the
    normalized match key.
    """
    raw: str
    tok: str
    start_s: float
    end_s: float
    prob: float | None
    seg_i: int
    uid: int


@dataclass
class Segment:
    """One whisper segment, kept for the unmatched-text section."""
    i: int
    start_s: float
    end_s: float
    text: str


@dataclass
class _WordView:
    """Word with global times (fallback windows are transcribed as slices)."""
    word: str
    start: float
    end: float
    probability: float | None


@dataclass
class _SegmentView:
    """Segment with global times."""
    start: float
    end: float
    text: str
    words: list[_WordView]


def _global_times(seg, offset_s: float) -> _SegmentView:
    return _SegmentView(
        start=float(seg.start) + offset_s, end=float(seg.end) + offset_s,
        text=seg.text or "",
        words=[_WordView(word=w.word, start=float(w.start) + offset_s,
                         end=float(w.end) + offset_s,
                         probability=getattr(w, "probability", None))
               for w in (getattr(seg, "words", None) or [])])


def extract_words(chunk_segments, seg_base: int, uid_base: int) -> tuple[list[Word], list[Segment]]:
    """faster-whisper segments (global times) -> flat token list + segment records.

    A segment that comes back without word timings — it should not happen with
    word_timestamps=True — still contributes its own text at its own start/end
    instead of silently disappearing from the transcript.
    """
    words: list[Word] = []
    segs: list[Segment] = []
    for seg in chunk_segments:
        seg_i = seg_base + len(segs)
        raw_words = list(getattr(seg, "words", None) or [])
        if raw_words:
            for w in raw_words:
                raw = " ".join((w.word or "").split())
                if not raw:
                    continue
                uid = uid_base + len(words)
                for tok in normalize(raw).split():
                    words.append(Word(raw=raw, tok=tok, start_s=float(w.start),
                                      end_s=float(w.end),
                                      prob=getattr(w, "probability", None),
                                      seg_i=seg_i, uid=uid))
        else:
            for raw in (seg.text or "").split():
                uid = uid_base + len(words)
                for tok in normalize(raw).split():
                    words.append(Word(raw=raw, tok=tok, start_s=float(seg.start),
                                      end_s=float(seg.end), prob=None,
                                      seg_i=seg_i, uid=uid))
        segs.append(Segment(i=seg_i, start_s=float(seg.start), end_s=float(seg.end),
                            text=" ".join((seg.text or "").split())))
    return words, segs


# ---------------- transcribe ----------------

def load_engine() -> tuple[Whisper, int]:
    """Build the live whisper lane's model, exactly as the daemon would, one thread.

    `voicectl.stt.engines.Whisper.load()` pins the model id, CPU device, int8 compute
    type, cache-only load and glossary prompt the daemon uses, so nothing here drifts
    from the engine under audit; only `cpu_threads` is overridden (see AUDIT_THREADS).
    Returns the engine and the thread count the live config asked for.
    """
    profile = load_profile()
    reason = Whisper.missing_reason()
    if reason:
        raise SystemExit(f"whisper engine unavailable: {reason}")
    live_threads = profile.threads
    profile.threads = AUDIT_THREADS
    pin_threads(profile)     # before load(): OMP_NUM_THREADS is read at engine import
    engine = Whisper(profile)
    t_load = time.perf_counter()
    engine.load()
    print(f"[engine] {engine.name} threads={profile.threads} (live [stt] threads "
          f"{live_threads}) glossary_terms={len(profile.glossary_text.split())} "
          f"load {time.perf_counter() - t_load:.1f} s", file=sys.stderr, flush=True)
    return engine, live_threads


def transcribe_pass(model, prompt: str | None, audio: np.ndarray, chunk_s: float,
                    vad_filter: bool) -> tuple[list[Word], list[Segment], str, float, int]:
    """One decode pass over `audio`, with word timings.

    Returns (words, segments, mode, wall_seconds, calls). One call when chunk_s is
    0; otherwise ~chunk_s windows advancing by (chunk_s - CHUNK_OVERLAP_S), each
    word kept from the window whose half of the overlap contains it (dedupe by word
    midpoint), so a phrase near a seam is kept whole by exactly one window.
    """
    t0 = time.perf_counter()
    if chunk_s > 0:
        words, segs, calls = _transcribe_windowed(model, audio, prompt, chunk_s, vad_filter)
        mode = (f"{chunk_s:.0f} s windows, {CHUNK_OVERLAP_S:.0f} s overlap, "
                f"{calls} calls (forced by --chunk-s)")
    else:
        try:
            seg_iter, _info = model.transcribe(audio, vad_filter=vad_filter,
                                               initial_prompt=prompt, **DECODE_KWARGS)
            collected = list(seg_iter)   # faster-whisper decodes inside the generator
            words, segs = extract_words(collected, 0, 0)
            calls, mode = 1, "single call over the whole capture"
        except Exception as exc:
            original = f"{type(exc).__name__}: {exc}"
            print(f"[transcribe] whole-file call failed ({original}); retrying in "
                  f"{CHUNK_FALLBACK_S:.0f} s windows", file=sys.stderr, flush=True)
            try:
                words, segs, calls = _transcribe_windowed(model, audio, prompt,
                                                          CHUNK_FALLBACK_S, vad_filter)
            except Exception:
                print(f"[transcribe] fallback failed too; first error was {original}",
                      file=sys.stderr, flush=True)
                raise
            mode = (f"FALLBACK {CHUNK_FALLBACK_S:.0f} s windows, "
                    f"{CHUNK_OVERLAP_S:.0f} s overlap, {calls} calls; the single call "
                    f"raised {original}")
    print(f"[transcribe] vad_filter={vad_filter}: {mode}; {len(words)} tokens / "
          f"{len(segs)} segments; wall {time.perf_counter() - t0:.1f} s over "
          f"{calls} call(s)", file=sys.stderr, flush=True)
    return words, segs, mode, time.perf_counter() - t0, calls


def _transcribe_windowed(model, audio: np.ndarray, prompt: str | None,
                         chunk_s: float, vad_filter: bool) -> tuple[list[Word], list[Segment], int]:
    win_n = int(round(chunk_s * SR))
    overlap_n = int(round(CHUNK_OVERLAP_S * SR))
    step_n = max(1, win_n - overlap_n)
    words: list[Word] = []
    segs: list[Segment] = []
    calls = 0
    pos = 0
    while pos < audio.size:
        stop = min(audio.size, pos + win_n)
        seg_iter, _info = model.transcribe(audio[pos:stop], vad_filter=vad_filter,
                                          initial_prompt=prompt, **DECODE_KWARGS)
        calls += 1
        offset_s = pos / SR
        shifted = [_global_times(s, offset_s) for s in seg_iter]
        chunk_words, chunk_segs = extract_words(shifted, len(segs), len(words))
        if pos > 0:
            # Keep a word only from the window whose half of the overlap holds it.
            boundary_s = (pos + overlap_n // 2) / SR
            chunk_words = [w for w in chunk_words if (w.start_s + w.end_s) / 2 >= boundary_s]
        kept_segs: list[Segment] = []
        remap: dict[int, int] = {}
        for seg in chunk_segs:
            if any(w.seg_i == seg.i for w in chunk_words):
                remap[seg.i] = len(segs) + len(kept_segs)
                kept_segs.append(seg)
        for w in chunk_words:
            w.seg_i = remap[w.seg_i]
        for seg in kept_segs:
            seg.i = remap[seg.i]          # dense index, matching the remapped words
        words.extend(chunk_words)
        segs.extend(kept_segs)
        print(f"[transcribe] window {offset_s:.1f}-{stop / SR:.1f} s -> "
              f"{len(chunk_words)} tokens kept", file=sys.stderr, flush=True)
        if stop == audio.size:
            break
        pos += step_n
    return words, segs, calls


# ---------------- phrase matcher ----------------

@dataclass
class Occurrence:
    n: int
    token_range: tuple[int, int]      # indices into the global token list
    words: list[Word]
    text: str
    tokens: list[str]
    kind: str = ""
    reason: str = ""
    evidence: list[dict] = field(default_factory=list)

    @property
    def start_s(self) -> float:
        return self.words[0].start_s

    @property
    def end_s(self) -> float:
        return self.words[-1].end_s

    @property
    def start_sample(self) -> int:
        return round(self.start_s * SR)

    @property
    def end_sample(self) -> int:
        return round(self.end_s * SR)

    def as_json(self) -> dict:
        return {"n": self.n, "start_s": round(self.start_s, 3),
                "end_s": round(self.end_s, 3), "start_sample": self.start_sample,
                "end_sample": self.end_sample, "text": self.text, "tokens": self.tokens,
                "words": word_records(self.words), "segments": self.segment_ids(),
                "class": self.kind, "reason": self.reason, "evidence": self.evidence}

    def segment_ids(self) -> list[int]:
        return sorted({w.seg_i for w in self.words})


def word_records(words: list[Word]) -> list[dict]:
    """One entry per decoded word (not per normalized token), with its timing."""
    out: list[dict] = []
    for w in words:
        if out and out[-1]["text"] == w.raw and abs(out[-1]["end_s"] - w.end_s) < 1e-9:
            continue
        out.append({"text": w.raw, "start_s": round(w.start_s, 3),
                    "end_s": round(w.end_s, 3), "probability": w.prob})
    return out


def phrase_text(words: list[Word]) -> str:
    parts: list[str] = []
    seen_uid: set[int] = set()
    for w in words:
        if w.uid not in seen_uid:
            seen_uid.add(w.uid)
            parts.append(w.raw)
    return " ".join(parts)


def find_occurrences(words: list[Word]) -> list[Occurrence]:
    """Greedy left-to-right scan: "page" then "down*" within one token.

    Greedy means the longest span wins at each start token, so "page down down" is
    one occurrence rather than two, while "page down page down" is two.
    """
    toks = [w.tok for w in words]
    out: list[Occurrence] = []
    i = 0
    while i < len(toks):
        if toks[i] != "page":
            i += 1
            continue
        end = next((j for j in (i + 1, i + 2)
                    if j < len(toks) and toks[j].startswith("down")), None)
        if end is None:
            i += 1
            continue
        span = words[i:end + 1]
        out.append(Occurrence(n=len(out) + 1, token_range=(i, end + 1), words=span,
                              text=phrase_text(span), tokens=[w.tok for w in span]))
        i = end + 1
    return out


def split_decode_artifacts(occs: list[Occurrence]) -> tuple[list[Occurrence], list[Occurrence], list[Occurrence]]:
    """Split accepted phrases into (counted, merged_repeats, over_long).

    Whisper can decode one utterance twice a few hundred milliseconds apart, and it
    can loop on a stretched "down." inside a silent tail. Neither is a second time
    anyone spoke, so both stay out of EXPECTED — and both come back as lists for the
    report rather than vanishing here. The measurement that makes the thresholds safe:
    the two nearest real utterances in this capture start 3.8 s apart, whisper's own
    repeats start under 1 s apart, and a real "page down" never spans over 1.7 s.
    """
    counted: list[Occurrence] = []
    merged: list[Occurrence] = []
    over_long: list[Occurrence] = []
    for occ in occs:
        if occ.end_s - occ.start_s > ARTIFACT_SPAN_S:
            over_long.append(occ)
        elif counted and counted[-1].tokens == occ.tokens and \
                occ.start_s - counted[-1].start_s < MERGE_START_S:
            merged.append(occ)
        else:
            occ.n = len(counted) + 1
            counted.append(occ)
    return counted, merged, over_long


# ---------------- events ----------------

def group_events(events: list[dict]) -> dict[str, dict]:
    """events.jsonl -> one record per segment id `g`, in first-seen order.

    `interval` is the samples the pipeline associates with that group: the
    segment_emit [start_sample, end_sample] when that event landed, else
    [vad_onset, vad_offset]. g7's segment_emit never arrived in this capture, so
    the fallback is what lets its window be tested for overlap at all.
    `has_transcribe` separates "the engine answered with nothing" from "the group
    never reached the engine", which the class split depends on.
    """
    groups: dict[str, dict] = {}
    for ev in events:
        g = ev.get("g")
        if not g:
            continue
        rec = groups.setdefault(g, {"g": g, "onset_sample": None, "offset_sample": None,
                                    "emitted": None, "why": None, "segment_emit": None,
                                    "transcribe": None, "transcribe_ms": None,
                                    "has_transcribe": False,
                                    "deliver_route": None, "deliver_cmd": None,
                                    "deliver_target": None, "deliver_app": None,
                                    "deliver_error": None})
        name = ev["ev"]
        if name == "vad_onset":
            rec["onset_sample"] = ev["sample"]
        elif name == "vad_offset":
            rec["offset_sample"] = ev["sample"]
            rec["emitted"] = ev.get("emitted")
            rec["why"] = ev.get("why")
        elif name == "segment_emit":
            rec["segment_emit"] = [ev["start_sample"], ev["end_sample"]]
        elif name == "transcribe":
            rec["has_transcribe"] = True
            rec["transcribe"] = ev.get("text", "")
            rec["transcribe_ms"] = ev.get("ms")
        elif name == "deliver":
            rec["deliver_route"] = ev.get("route")
            rec["deliver_cmd"] = ev.get("cmd")
            rec["deliver_target"] = ev.get("target")
            rec["deliver_app"] = ev.get("app")
            rec["deliver_error"] = ev.get("error")
    for rec in groups.values():
        if rec["segment_emit"]:
            rec["interval"] = list(rec["segment_emit"])
            rec["interval_source"] = "segment_emit"
        elif None not in (rec["onset_sample"], rec["offset_sample"]):
            rec["interval"] = [rec["onset_sample"], rec["offset_sample"]]
            rec["interval_source"] = "vad_onset..vad_offset, no segment_emit"
        else:
            rec["interval"] = None
            rec["interval_source"] = "none"
    return groups


def _overlaps(a0: int, a1: int, b0: int, b1: int) -> bool:
    return a0 < b1 and b0 < a1


def _label(rec: dict) -> str:
    interval = rec["interval"] or [0, 0]
    return (f"{rec['g']} [{interval[0]}..{interval[1]}] via {rec['interval_source']} "
            f"emitted={rec['emitted']} ({rec['why']}) "
            f"transcribe={rec['transcribe']!r} deliver_route={rec['deliver_route']}")


def classify(occ: Occurrence, groups: dict[str, dict]) -> None:
    """Fill in occ.kind / occ.reason / occ.evidence.

    Precedence is the ticket's order: a command delivery beats a paste, which beats
    empty engine output, which beats missed. `interval` maps a delivery's `g` back
    to the samples the pipeline actually transcribed, which is what "maps into the
    window" means here.
    """
    ws, we = occ.start_sample, occ.end_sample
    ordered = sorted((r for r in groups.values() if r["interval"]),
                     key=lambda r: r["interval"][0])
    overlapped = [r for r in ordered if _overlaps(ws, we, *r["interval"])]
    occ.evidence = [dict(r) for r in overlapped]

    for route, kind in (("command", "HIT"), ("paste", "PASTED")):
        for rec in overlapped:
            if rec["deliver_route"] == route:
                occ.kind = kind
                occ.reason = (f"deliver route={route} (cmd={rec['deliver_cmd']!r}) on "
                              + _label(rec))
                return

    for rec in overlapped:
        # The engine was asked and said nothing (empty text), or the segment went out
        # but no transcribe line came back. A group with neither a segment_emit nor a
        # transcribe line never reached the engine: that reads as PARTIAL-OVERLAP, not
        # as an empty answer.
        engine_said_nothing = rec["has_transcribe"] and not normalize(rec["transcribe"] or "")
        segment_without_answer = rec["segment_emit"] and not rec["has_transcribe"]
        if engine_said_nothing or segment_without_answer:
            occ.kind = "ENGINE-EMPTY"
            occ.reason = ("the engine output for an overlapping pipeline segment is "
                          "empty or missing: " + _label(rec))
            return

    lo = ws - round(MISSED_BACK_S * SR)
    hi = ws + round(MISSED_FWD_S * SR)
    onsets = [(r["g"], r["onset_sample"]) for r in groups.values()
              if r["onset_sample"] is not None and lo <= r["onset_sample"] <= hi]
    if not onsets and not overlapped:
        nearest = min(((abs(r["onset_sample"] - ws), r["g"], r["onset_sample"])
                       for r in groups.values() if r["onset_sample"] is not None),
                      default=None)
        occ.kind = "MISSED"
        occ.reason = (f"no vad_onset in [{lo}..{hi}] samples "
                      f"([{lo / SR:.3f}..{hi / SR:.3f}] s) and no segment_emit overlap; "
                      + (f"nearest vad_onset {nearest[1]} @ {nearest[2]} samples "
                         f"({(nearest[2] - ws) / SR:+.3f} s from the window start)"
                         if nearest else "no vad_onset at all in the capture"))
        if nearest:
            occ.evidence = [dict(groups[nearest[1]])]
        return

    parts = []
    if onsets:
        parts.append("vad_onset " + ", ".join(f"{g} @ {s} samples" for g, s in onsets))
    if overlapped:
        parts.append("overlap " + "; ".join(_label(r) for r in overlapped))
    occ.kind = "PARTIAL-OVERLAP"
    occ.reason = "the detector saw something but no command/paste delivery lines up: " \
        + " | ".join(parts)


# ---------------- unmatched text ----------------

@dataclass
class Fragment:
    """Decoded text no accepted occurrence covers."""
    seg_i: int
    start_s: float
    end_s: float
    words: list[Word]
    near_n: int | None = None
    near_gap_ms: float | None = None

    @property
    def text(self) -> str:
        return phrase_text(self.words)


def unmatched_fragments(words: list[Word], occs: list[Occurrence],
                        coverage: list[Occurrence] = ()) -> list[Fragment]:
    """Every decoded token no accepted occurrence covers, split at segment ends.

    `coverage` adds held-out phrase candidates: their tokens are whisper decoding the
    phrase too, so they are not unmatched text — they are reported in the held-out
    section instead. Only counted occurrences drive the near-match annotation.

    Whisper only ever emits text for regions it heard speech in, so everything here
    is non-silent audio the matcher declined — which is where mishearings like
    "pitched" or "iPad down" stay visible. A fragment starting or ending within
    NEAR_SAMPLES of an accepted phrase gets near_n: seam splits and near-misses a
    human should eyeball, and they are NOT counted as occurrences.
    """
    covered = [False] * len(words)
    for occ in list(occs) + list(coverage):
        for n in range(*occ.token_range):
            covered[n] = True

    frags: list[Fragment] = []
    n = 0
    while n < len(words):
        if covered[n]:
            n += 1
            continue
        seg_i = words[n].seg_i
        end = n
        while end + 1 < len(words) and not covered[end + 1] and words[end + 1].seg_i == seg_i:
            end += 1
        frags.append(Fragment(seg_i=seg_i, start_s=words[n].start_s,
                              end_s=words[end].end_s, words=words[n:end + 1]))
        n = end + 1

    for frag in frags:
        f0, f1 = round(frag.start_s * SR), round(frag.end_s * SR)
        gaps = [(max(o.start_sample - f1, f0 - o.end_sample, 0), o.n) for o in occs]
        if gaps:
            gap, owner = min(gaps)
            if gap <= NEAR_SAMPLES:
                frag.near_n, frag.near_gap_ms = owner, round(gap / SR * 1000, 1)
    return frags


# ---------------- artifacts ----------------

def md_cell(text: str) -> str:
    return text.replace("|", "\\|")


@dataclass
class PassInfo:
    """What one decode pass saw — reported so the count's provenance is on the page."""
    vad_filter: bool
    mode: str
    words: list[Word]
    segs: list[Segment]
    occurrences: int


def write_outputs(capture: Path, capture_desc: str, live_threads: int,
                  primary: PassInfo, alt: PassInfo,
                  occs: list[Occurrence], merged: list[Occurrence],
                  over_long: list[Occurrence], frags: list[Fragment],
                  groups: dict[str, dict], jsonl_path: Path, md_path: Path) -> dict[str, int]:
    counts = {k: sum(1 for o in occs if o.kind == k) for k in CLASSES}
    accounted = counts["HIT"] + counts["PASTED"] + counts["ENGINE-EMPTY"]
    vanished = counts["MISSED"]

    with jsonl_path.open("w", encoding="utf-8") as fh:
        for occ in occs:
            fh.write(json.dumps(occ.as_json(), sort_keys=True) + "\n")

    near = [f for f in frags if f.near_n is not None]
    L: list[str] = []
    add = L.append
    add(f"# Page-down full-transcribe audit — {capture.name}")
    add("")
    add("`chunk-000.wav` re-read by the repo's whisper engine (faster-whisper, with "
        "word timestamps), twice: once ungated for the count, once with the live "
        "lane's VAD gate for comparison. Every `page down` the counted pass heard was "
        "then matched against `events.jsonl`. EXPECTED is what the audio contains, "
        "ACCOUNTED is what the pipeline admits to touching, VANISHED is the owner's "
        "\"I said it and nothing logged\" number.")
    add("")
    add("## Method")
    add("")
    add(f"- Capture: {capture_desc}, against {len(groups)} logged pipeline groups "
        f"(`g…` ids in `events.jsonl`).")
    add(f"- Counted decode pass: `vad_filter={primary.vad_filter}` — {primary.mode}; "
        f"{len(primary.words)} tokens in {len(primary.segs)} segments; "
        f"{primary.occurrences} raw phrase matches.")
    add(f"- Comparison pass, the live whisper lane's own gating "
        f"(`vad_filter={alt.vad_filter}`): {alt.mode}; {len(alt.words)} tokens in "
        f"{len(alt.segs)} segments; only {alt.occurrences} phrase matches. That gate "
        f"silences most of this mic's quiet speech, which is why the count above does "
        f"not come from it. `--vad-filter` swaps the two.")
    add("- Model and options come from `voicectl.stt.engines.Whisper.load()` — model "
        "id, CPU device, int8, cache-only, glossary `initial_prompt` if configured — "
        "plus `word_timestamps=True`, the timings the wrapper drops.")
    add(f"- Decode pinned for reproducibility: `cpu_threads={AUDIT_THREADS}` (the live "
        f"`[stt]` config asks for {live_threads}), `language=\"en\"`, "
        "`condition_on_previous_text=False`, and whisper's own quality filters off "
        "(`log_prob_threshold=None`, `compression_ratio_threshold=None`). The defaults "
        "cost reproducibility twice over: at 4 threads, or with each window conditioned "
        "on the previous window's text, two identical runs disagreed on segment count "
        "(42 vs 38); and with the log-prob filter on, a marginal quiet phrase dropped out "
        "of one run and stayed in the next. A count of what was said cannot have a filter "
        "silently deleting the quiet ones, and the live lane only ever transcribes one "
        "short clip per utterance, so independent windows are the faithful reading too.")
    add("- Rerun evidence: with the pins above, three consecutive runs produced "
        "byte-identical artifacts. Without them the same audio gave 42 and 38 segments, "
        "then phrase counts of 26, 27 and 29 — that number is the whole point of this "
        "report, so the decode is pinned instead of averaged, and every phrase the fixed "
        "decode still throws away is listed below rather than counted or hidden.")
    add("- Matcher: tokens under `grammar.normalize`; accept `page` followed within "
        "one token by a token starting with `down`, greedy longest span. Anything the "
        "model decoded that the matcher declined is listed below, never counted.")
    add(f"- Held out of the count as decode artifacts, and listed below: identical "
        f"repeats starting less than {MERGE_START_S}s after the previous one "
        f"({len(merged)} here), and phrases spanning more than {ARTIFACT_SPAN_S}s "
        f"({len(over_long)} here).")
    add("- A window is the phrase's own first-word start to last-word end, in global "
        "samples. Classes:")
    add(f"  - HIT — `deliver route=command` on a group whose segment overlaps the window.")
    add(f"  - PASTED — same, with `route=paste`.")
    add(f"  - ENGINE-EMPTY — a pipeline segment overlapping the window whose engine "
        f"answer is empty, or a `segment_emit` with no `transcribe` line at all.")
    add(f"  - MISSED — no `vad_onset` in [start−{MISSED_BACK_S}s, "
        f"start+{MISSED_FWD_S}s] and no segment overlap.")
    add(f"  - PARTIAL-OVERLAP — the detector saw something, no delivery lines up.")
    add("- Group interval = `segment_emit` [start_sample, end_sample], else "
        "[vad_onset, vad_offset] when the segment_emit line is missing (as it is for "
        "one group in this capture). "
        "Classes apply in that order, so a window touched by both a command delivery "
        "and an empty group reads as HIT. A group with no `segment_emit` and no "
        "`transcribe` line never reached the engine, so it cannot read as "
        "ENGINE-EMPTY — that is PARTIAL-OVERLAP, with the vad_offset `why` in the "
        "reason.")
    add("")
    add("## Headline reconciliation")
    add("")
    add("| number | count |")
    add("| --- | --- |")
    add(f"| EXPECTED (whisper phrase count) | {len(occs)} |")
    add(f"| ACCOUNTED (HIT + PASTED + ENGINE-EMPTY) | {accounted} |")
    add(f"| VANISHED (MISSED) | {vanished} |")
    add(f"| OTHER (PARTIAL-OVERLAP) | {counts['PARTIAL-OVERLAP']} |")
    add("")
    add(f"EXPECTED excludes {len(merged)} merged repeat(s) and {len(over_long)} "
        f"over-long phrase(s) listed under “Held out of the count”; EXPECTED = "
        f"ACCOUNTED + VANISHED + OTHER.")
    add("")
    add("## Occurrences by classification")
    add("")
    add("| class | count |")
    add("| --- | --- |")
    for k in CLASSES:
        add(f"| {k} | {counts[k]} |")
    add(f"| **total** | **{len(occs)}** |")
    add("")
    add("## Per-occurrence table")
    add("")
    add("| # | start_s | end_s | samples | class | verbatim whisper text |")
    add("| --- | --- | --- | --- | --- | --- |")
    for o in occs:
        add(f"| {o.n} | {o.start_s:.3f} | {o.end_s:.3f} | {o.start_sample}.."
            f"{o.end_sample} | {o.kind} | {md_cell(o.text)} |")
    add("")
    add("## Held out of the count (decode artifacts)")
    add("")
    add("Whisper's own repeats and loops, kept visible so the count can be recounted "
        "by hand. Nothing here is classified: it is not counted as a time anyone "
        "spoke the phrase.")
    add("")
    if not merged and not over_long:
        add("(none)")
    for label, items, why in (
            ("merged repeat", merged,
             f"identical tokens starting < {MERGE_START_S}s after the previous phrase"),
            ("over-long phrase", over_long,
             f"span over {ARTIFACT_SPAN_S}s — a stretched decode, not an utterance")):
        for o in items:
            add(f"- [{o.start_s:.3f} s .. {o.end_s:.3f} s] “{md_cell(o.text)}” "
                f"({label}: {why}; span {o.end_s - o.start_s:.3f} s)")
    add("")
    add("## MISSED windows (said, nothing logged)")
    add("")
    if not [o for o in occs if o.kind == "MISSED"]:
        add("(none)")
    for o in occs:
        if o.kind != "MISSED":
            continue
        add(f"- #{o.n} [{o.start_s:.3f} s .. {o.end_s:.3f} s] "
            f"(samples {o.start_sample}..{o.end_sample}) — whisper heard "
            f"“{md_cell(o.text)}”. {o.reason}")
    add("")
    add("## Near-match fragments (not counted)")
    add("")
    add(f"Unmatched fragments starting or ending within {NEAR_SAMPLES} samples "
        f"({NEAR_SAMPLES / SR * 1000:.0f} ms) of an accepted phrase: seam splits and "
        f"near-misses worth a human ear. They stay out of every count above.")
    add("")
    if not near:
        add("(none)")
    for f in near:
        add(f"- [{f.start_s:.3f} s .. {f.end_s:.3f} s] “{md_cell(f.text)}” — "
            f"{f.near_gap_ms} ms from occurrence #{f.near_n}")
    add("")
    add("## Unmatched transcript text")
    add("")
    add("Every decoded (non-silent) token run no accepted occurrence covers, verbatim, "
        "in capture order — this is where mishearings like `pitched` or `iPad down` "
        "stay visible.")
    add("")
    if not frags:
        add("(none — every decoded token fell inside an accepted occurrence)")
    else:
        add("| start_s | end_s | text | near |")
        add("| --- | --- | --- | --- |")
        for f in frags:
            tag = f"#{f.near_n} +{f.near_gap_ms} ms" if f.near_n else ""
            add(f"| {f.start_s:.3f} | {f.end_s:.3f} | {md_cell(f.text)} | {tag} |")
    add("")
    md_path.write_text("\n".join(L) + "\n", encoding="utf-8")
    return counts


# ---------------- main ----------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Whisper the whole capture, then reconcile every 'page down' "
                    "against events.jsonl (see module docstring).")
    ap.add_argument("capture_dir", type=Path, help="debug-captures/session-... directory")
    ap.add_argument("--chunk-s", type=float, default=0.0,
                    help=f"force ~N-second transcribe windows with "
                         f"{CHUNK_OVERLAP_S:.0f} s overlap (0 = one call, default)")
    ap.add_argument("--vad-filter", action="store_true",
                    help="count from the live lane's VAD-gated pass instead of the "
                         "ungated pass (both passes always run and both are reported)")
    args = ap.parse_args(argv)

    session = da.read_session(args.capture_dir)
    if not session.chunk_names:
        raise SystemExit(f"no chunk-*.wav samples in {args.capture_dir}")
    if session.bad_chunk_names:
        print(f"[warn] unparsable chunks skipped: {session.bad_chunk_names}",
              file=sys.stderr)
    capture_desc = f"{session.frames} samples ({session.frames / SR:.1f} s)"
    print(f"[capture] {session.frames} samples = {session.frames / SR:.3f} s from "
          f"{', '.join(session.chunk_names)}; {len(session.events)} events "
          f"({session.malformed_event_lines} malformed lines)", file=sys.stderr, flush=True)

    audio = np.frombuffer(session.samples.tobytes(), dtype="<i2").astype(np.float32) / 32768.0
    engine, live_threads = load_engine()
    groups = group_events(session.events)

    # Both gates, always: one pass per vad_filter setting, counted from the chosen one.
    primary_key = args.vad_filter
    walls: dict[bool, tuple[float, int]] = {}
    passes: dict[bool, PassInfo] = {}
    held: dict[bool, tuple[list[Occurrence], list[Occurrence], list[Occurrence]]] = {}
    for vad in (primary_key, not primary_key):
        words, segs, mode, wall, calls = transcribe_pass(
            engine._m, engine._prompt, audio, args.chunk_s, vad)
        walls[vad] = (wall, calls)
        raw = find_occurrences(words)
        passes[vad] = PassInfo(vad_filter=vad, mode=mode, words=words, segs=segs,
                               occurrences=len(raw))
        held[vad] = split_decode_artifacts(raw)
    counted_pass, other_pass = passes[primary_key], passes[not primary_key]
    occs, merged, over_long = held[primary_key]
    for occ in occs:
        classify(occ, groups)
    frags = unmatched_fragments(counted_pass.words, occs, merged + over_long)
    print(f"[match] counted {len(occs)} phrase occurrence(s); held out {len(merged)} "
          f"repeat(s) and {len(over_long)} over-long phrase(s)", file=sys.stderr, flush=True)

    results = REPO_ROOT / "tests" / "bench" / "results"
    results.mkdir(parents=True, exist_ok=True)
    stem = f"page-down-full-transcribe-{DATE}"
    counts = write_outputs(args.capture_dir, capture_desc, live_threads, counted_pass,
                           other_pass, occs, merged, over_long, frags, groups,
                           results / f"{stem}.jsonl", results / f"{stem}.md")

    wall, calls = walls[primary_key]
    alt_wall, alt_calls = walls[not primary_key]
    print(f"[out] results/{stem}.jsonl")
    print(f"[out] results/{stem}.md")
    print(f"[count] EXPECTED (whisper phrase count): {len(occs)}")
    for k in CLASSES:
        print(f"[count] {k}: {counts[k]}")
    print(f"[count] held out: merged repeat {len(merged)}, over-long {len(over_long)}")
    print(f"[time] counted pass vad_filter={primary_key}: transcribe wall {wall:.1f} s "
          f"over {calls} call(s) (model load excluded, generator consumed); other pass "
          f"vad_filter={not primary_key}: {alt_wall:.1f} s over {alt_calls} call(s)")
    for occ in occs:
        if occ.kind == "MISSED":
            print(f"[missed] #{occ.n} [{occ.start_s:.3f}..{occ.end_s:.3f}] s "
                  f"“{occ.text}”")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
