#!/usr/bin/env python3.14
"""bench_asr.py — B1 dictation benchmark: WER + RTF + RAM on the owner corpus.

Engines (adapters behind one transcribe()): vosk, faster-whisper (± glossary
prompt), sherpa-onnx Parakeet TDT v3 int8, moonshine-voice. Threads pinned to 4
by default; run under taskset to isolate from Strata's cores.

Usage (from repo/bench, venv active):
    python bench_asr.py --engines vosk,whisper,parakeet,moonshine
Outputs: results/asr.md + results/asr.json (tables ready for results.md + the
Moonshine upstream README table).

Model paths default under $VOICECTL_OFFLOAD (host: /run/media/<user>/offload/agent-models/
voicectl; container sees the same dir as /offload/voicectl):
  vosk:       models/vosk-model-small-en-us-0.15
  parakeet:   models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8   (25 European langs)
              models/sherpa-onnx-nemo-parakeet-unified-en-0.6b... (English) — both
              loaded via from_transducer(..., model_type="nemo_transducer")
  whisper:    mobiuslabsgmbh/faster-whisper-large-v3-turbo (pre-staged HF cache,
              local_files_only — run fetch_models.sh if absent)
  moonshine:  cache/moonshine_voice (staged by fetch_models.sh, small + medium)

Verified working 2026-11-22 (container, sherpa-onnx 2.0.3 / moonshine-voice 0.1.6 /
faster-whisper 1.2.1): all six adapters decode a real wav from the staged cache.
"""
import argparse, json, os, re, sys, time, unicodedata, wave
from pathlib import Path

# Offload root: host path lives under agent-models/; the container bind exposes the
# same subvol as /offload/voicectl (bind omits the agent-models/ segment).
_DEF_OFFLOAD = ("/run/media/<user>/offload/agent-models/voicectl" if Path("/run/media/<user>/offload").exists()
                else "/offload/voicectl")
ROOT = Path(os.environ.get("VOICECTL_OFFLOAD", _DEF_OFFLOAD))
BENCH = Path(__file__).resolve().parent
CORPUS = Path(os.environ.get("CORPUS_DIR", BENCH.parent / "tests" / "audio" / "corpus"))
RESULTS = BENCH.parent / "tests" / "bench" / "results"
os.environ.setdefault("OMP_NUM_THREADS", "4")
os.environ.setdefault("HF_HOME", str(ROOT / "cache" / "hf"))
os.environ.setdefault("XDG_CACHE_HOME", str(ROOT / "cache"))  # moonshine-voice cache


def pcm_float(raw: bytes) -> list[float]:
    """int16 PCM bytes -> normalized float list (what every engine API wants)."""
    import array
    return [x / 32768.0 for x in array.array("h", raw)]


def words(text: str):
    text = unicodedata.normalize("NFKD", text).lower()
    return re.findall(r"[a-z0-9']+", text)


def wer(ref: str, hyp: str) -> float:
    r, h = words(ref), words(hyp)
    if not r:
        return 0.0 if not h else 1.0
    prev = list(range(len(h) + 1))
    for i, rc in enumerate(r, 1):
        cur = [i]
        for j, hc in enumerate(h, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (rc != hc)))
        prev = cur
    return prev[-1] / len(r)


def wav_dur(p: Path) -> float:
    with wave.open(str(p), "rb") as w:
        return w.getnframes() / w.getframerate()


def rss_mb() -> float:
    import resource
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


# ---------------- adapters ----------------

class Vosk:
    name = "vosk-small"
    def load(self):
        from vosk import Model, SetLogLevel
        SetLogLevel(-1)
        self._K = __import__("vosk").KaldiRecognizer
        self._m = Model(str(ROOT / "models/vosk-model-small-en-us-0.15"))
    def transcribe(self, path: Path) -> str:
        rec = self._K(self._m, 16000)
        with wave.open(str(path), "rb") as w:
            while chunk := w.readframes(4000):
                rec.AcceptWaveform(chunk)
        return json.loads(rec.FinalResult())["text"]


class Whisper:
    name = "whisper-turbo-int8"
    glossary: list[str] = []
    prompt_note = ""
    def load(self):
        from faster_whisper import WhisperModel
        self._m = WhisperModel("mobiuslabsgmbh/faster-whisper-large-v3-turbo",
                               device="cpu", compute_type="int8", cpu_threads=4,
                               local_files_only=True)  # pre-staged cache; never fetch mid-bench
        prompt = " ".join(self.glossary) or None
        # faster-whisper silently keeps only the LAST 223 BPE tokens of a prompt
        # (docs: prior tokens silently ignored) — measure and log, never silently.
        # Tokenizer handle mirrors transcribe.py's own construction; failure here
        # must never take the lane down.
        if prompt:
            try:
                from faster_whisper.tokenizer import Tokenizer
                tok = Tokenizer(self._m.hf_tokenizer,
                                self._m.model.is_multilingual,
                                task="transcribe", language="en")
                n = len(tok.encode(prompt))
                self.prompt_note = f"glossary prompt = {n} BPE tokens"
                if n > 223:
                    self.prompt_note += (f" — OVER CAP: faster-whisper keeps only the last 223, "
                                         f"the first ~{n-223} tokens of the glossary are ignored")
            except Exception as e:
                self.prompt_note = f"prompt token count unavailable ({e.__class__.__name__}: {e})"
        self._prompt = prompt
    def transcribe(self, path: Path) -> str:
        segs, _ = self._m.transcribe(str(path), vad_filter=True,
                                     initial_prompt=self._prompt)
        return " ".join(s.text for s in segs).strip()


class Parakeet:
    name = "parakeet-tdt-v3-int8"
    dirpat = "models/sherpa-onnx-nemo-parakeet-tdt*"  # 25-European-languages export
    def load(self):
        import sherpa_onnx
        d = next(iter(sorted(ROOT.glob(self.dirpat))), None)
        if d is None:
            raise RuntimeError(f"parakeet dir missing ({self.dirpat}) — run fetch_models.sh")
        self._r = sherpa_onnx.OfflineRecognizer.from_transducer(
            str(d / "encoder.int8.onnx"), str(d / "decoder.int8.onnx"),
            str(d / "joiner.int8.onnx"), str(d / "tokens.txt"),
            num_threads=4, provider="cpu", decoding_method="greedy_search",
            model_type="nemo_transducer")
    def transcribe(self, path: Path) -> str:
        with wave.open(str(path), "rb") as w:
            sr, data = w.getframerate(), w.readframes(w.getnframes())
        s = self._r.create_stream()
        s.accept_waveform(sr, pcm_float(data))
        self._r.decode_stream(s)
        return s.result.text.strip()


class ParakeetEn(Parakeet):
    name = "parakeet-unified-en-0.6b"
    dirpat = "models/sherpa-onnx-nemo-parakeet-unified-en*"  # English, punct+case


class Parakeet11B(Parakeet):
    name = "parakeet-ctc-1.1b-int8"   # 1.1B English FastConformer-CTC (RunAnywhere export)
    dirpat = "models/sherpa-onnx-nemo-parakeet-ctc-1.1b*"
    def load(self):
        import sherpa_onnx
        d = next(iter(sorted(ROOT.glob(self.dirpat))), None)
        if d is None:
            raise RuntimeError("parakeet-ctc-1.1b missing — run fetch_models.sh")
        self._r = sherpa_onnx.OfflineRecognizer.from_nemo_ctc(
            str(d / "model.int8.onnx"), str(d / "tokens.txt"),
            num_threads=4, provider="cpu")


class Moonshine:
    name = "moonshine-streaming-small"
    arch = "SMALL_STREAMING"
    def load(self):
        from moonshine_voice import Transcriber, get_model_for_language, ModelArch
        mp, a = get_model_for_language("en", ModelArch[self.arch],
                                       cache_root=ROOT / "cache" / "moonshine_voice")
        self._t = Transcriber(mp, a)
    def transcribe(self, path: Path) -> str:
        with wave.open(str(path), "rb") as w:
            sr, data = w.getframerate(), w.readframes(w.getnframes())
        out = self._t.transcribe_without_streaming(pcm_float(data), sr)
        return " ".join(line.text for line in out.lines).strip()


class MoonshineMedium(Moonshine):
    name = "moonshine-streaming-medium"
    arch = "MEDIUM_STREAMING"


ENGINES = {"vosk": Vosk, "whisper": Whisper, "parakeet": Parakeet,
           "parakeet-en": ParakeetEn, "parakeet-11b": Parakeet11B,
           "moonshine": Moonshine, "moonshine-medium": MoonshineMedium}

# ---------------- run ----------------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--engines", default="vosk,whisper,parakeet,parakeet-en,moonshine,moonshine-medium")
    args = ap.parse_args()
    glossary = [l.strip() for l in (BENCH / "glossary.txt").read_text().splitlines()
                if l.strip() and not l.startswith("#")]
    utts = sorted(p for p in CORPUS.glob("u*.wav"))
    if not utts:
        sys.exit(f"no corpus wavs in {CORPUS} — run record_corpus.sh first")
    RESULTS.mkdir(exist_ok=True)
    rows, cold_warm = [], {}
    for key in args.engines.split(","):
        eng = ENGINES[key.strip()]()
        eng.glossary = glossary  # consumed by Whisper only
        t0 = time.time()
        try:
            eng.load()
        except Exception as e:
            print(f"[skip] {eng.name}: {e.__class__.__name__}: {e}")
            continue
        cold = time.time() - t0
        eng.transcribe(utts[0])  # untimed warm-up: first-decode ORT/kernel init is not throughput
        warm_t, wers = [], []
        for wav in utts:
            ref = (wav.with_suffix("").with_suffix(".txt")).read_text()
            t1 = time.time()
            hyp = eng.transcribe(wav)
            warm_t.append(time.time() - t1)
            wers.append(wer(ref, hyp))
            rows.append(dict(engine=eng.name, utt=wav.name, secs=round(wav_dur(wav), 2),
                             t=round(warm_t[-1], 3), rtf=round(warm_t[-1] / wav_dur(wav), 4),
                             wer=round(wers[-1], 4), ref=ref.strip(), hyp=hyp))
            print(f"  {eng.name} {wav.name} rtf={warm_t[-1]/wav_dur(wav):.3f} wer={wers[-1]:.3f}")
        warm_t.sort(); wers.sort()
        # honest stats: percentiles of TRUE per-file RTF (rows), not of wall seconds
        row_rtfs = sorted(r["rtf"] for r in rows if r["engine"] == eng.name)
        n = len(row_rtfs)
        cold_warm[eng.name] = dict(cold_s=round(cold, 2),
                                   rtf_med=round(row_rtfs[n // 2], 4),
                                   rtf_p95=round(row_rtfs[max(int(n * 0.95) - 1, 0)], 4),
                                   secs_med=round(warm_t[len(warm_t) // 2], 3),
                                   wer_med=round(wers[len(wers) // 2], 4),
                                   rss_mb=round(rss_mb(), 1),
                                   note=getattr(eng, "prompt_note", ""))
        del eng
    (RESULTS / "asr.json").write_text(json.dumps(dict(summary=cold_warm, rows=rows), indent=1))
    md = ["# B1 ASR results\n\n| engine | cold s | RTF med | RTF p95 | WER med | RSS MB* |",
          "|---|---|---|---|---|---|"]
    for name, s in cold_warm.items():
        md.append(f"| {name} | {s['cold_s']} | {s['rtf_med']} | {s['rtf_p95']} | "
                  f"{s['wer_med']} | {s['rss_mb']} |")
    md += ["",
           "* RSS = whole-process peak (ru_maxrss), cumulative across engines — only",
           "  the first row is a clean per-engine value. Per-utterance rows in asr.json.",
           "  RTF med/p95 = percentiles of true per-file RTF.",
           "- Whisper lane ran vad_filter=True (silence trimmed before decode); all other",
           "  engines decode full audio — divide accordingly when comparing.",
           "- Moonshine RTF is its one-shot convenience path; the library self-documents",
           "  as not bulk-optimized (streaming is its tuned mode)."]
    notes = {k: v["note"] for k, v in cold_warm.items() if v.get("note")}
    md += ["", *(f"- **{k}**: {v}" for k, v in notes.items())] if notes else []
    (RESULTS / "asr.md").write_text("\n".join(md) + "\n")
    print(f"\nwrote {RESULTS/'asr.md'} + asr.json")


if __name__ == "__main__":
    main()
