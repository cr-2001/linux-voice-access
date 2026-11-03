#!/usr/bin/env python3.14
"""bench_asr.py — B1 dictation benchmark: WER + RTF + RAM on the owner corpus.

Engines (adapters behind one transcribe()): vosk, faster-whisper (± glossary
prompt), sherpa-onnx Parakeet TDT v3 int8, moonshine-voice. Threads pinned to 4
by default; run under taskset to isolate from Strata's cores.

Usage (from repo/bench, venv active):
    python bench_asr.py --engines vosk,whisper,parakeet,moonshine
Outputs: results/asr.md + results/asr.json (tables ready for results.md + the
Moonshine upstream README table).

Model paths default under $VOICECTL_OFFLOAD (default /run/media/<user>/offload/voicectl):
  vosk:     models/vosk-model-small-en-us-0.15
  parakeet: models/sherpa-onnx-parakeet-tdt-0.6b-v3-int8-*  (needs the sherpa-onnx
            export: encoder/decoder/joiner/tokens — verify on the model zoo page)
  whisper:  mobiuslabsgmbh/faster-whisper-large-v3-turbo (HF auto)
  moonshine: moonshine-voice default model (HF auto)

ADAPT-NOTES: engine constructors follow the upstream APIs at authoring time; if
one fails, the adapter reports it, saves partial results, and continues — fix
the constructor against the installed version's docs (this is expected B1 work).
"""
import argparse, json, os, re, sys, time, unicodedata, wave
from pathlib import Path

ROOT = Path(os.environ.get("VOICECTL_OFFLOAD", "/run/media/<user>/offload/voicectl"))
BENCH = Path(__file__).resolve().parent
CORPUS = Path(os.environ.get("CORPUS_DIR", BENCH / "corpus"))
RESULTS = BENCH / "results"
os.environ.setdefault("OMP_NUM_THREADS", "4")
os.environ.setdefault("HF_HOME", str(ROOT / "cache" / "hf"))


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
    name = "whisper-turbo-q5"
    glossary: list[str] = []
    def load(self):
        from faster_whisper import WhisperModel
        self._m = WhisperModel("mobiuslabsgmbh/faster-whisper-large-v3-turbo",
                               device="cpu", compute_type="int8", cpu_threads=4)
    def transcribe(self, path: Path) -> str:
        segs, _ = self._m.transcribe(str(path), vad_filter=True,
                                     initial_prompt=" ".join(self.glossary) or None)
        return " ".join(s.text for s in segs).strip()


class Parakeet:
    name = "parakeet-tdt-v3-int8"
    def load(self):
        import sherpa_onnx
        d = next(iter(sorted(ROOT.glob("models/sherpa-onnx-parakeet*"))), None)
        if d is None:
            raise RuntimeError("parakeet model dir missing — run setup_env.sh")
        self._r = sherpa_onnx.OfflineRecognizer.from_transducer(
            str(d / "encoder.int8.onnx"), str(d / "decoder.int8.onnx"),
            str(d / "joiner.int8.onnx"), str(d / "tokens.txt"),
            num_threads=4, provider="cpu")
    def transcribe(self, path: Path) -> str:
        with wave.open(str(path), "rb") as w:
            sr, data = w.getframerate(), w.readframes(w.getnframes())
        s = self._r.create_stream()
        s.accept_waveform(sr, [int.from_bytes(data[i:i+2], "little", signed=True)
                               for i in range(0, len(data), 2)])
        self._r.decode_stream(s)
        return s.result.text.strip()


class Moonshine:
    name = "moonshine-streaming-small"
    def load(self):
        from moonshine_voice import MoonshineTranscriber  # ADAPT-NOTE: api name
        self._t = MoonshineTranscriber.from_pretrained("small-en")  # ADAPT-NOTE
    def transcribe(self, path: Path) -> str:
        return str(self._t(str(path))).strip()


ENGINES = {"vosk": Vosk, "whisper": Whisper, "parakeet": Parakeet, "moonshine": Moonshine}

# ---------------- run ----------------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--engines", default="vosk,whisper,parakeet,moonshine")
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
        cold_warm[eng.name] = dict(cold_s=round(cold, 2),
                                   rtf_med=round(warm_t[len(warm_t)//2], 3),
                                   rtf_p95=round(warm_t[int(len(warm_t)*0.95)-1], 3),
                                   wer_med=round(wers[len(wers)//2], 4),
                                   rss_mb=round(rss_mb(), 1))
        del eng
    (RESULTS / "asr.json").write_text(json.dumps(dict(summary=cold_warm, rows=rows), indent=1))
    md = ["# B1 ASR results\n\n| engine | cold s | RTF med | RTF p95 | WER med | RSS MB |",
          "|---|---|---|---|---|---|"]
    for name, s in cold_warm.items():
        md.append(f"| {name} | {s['cold_s']} | {s['rtf_med']} | {s['rtf_p95']} | "
                  f"{s['wer_med']} | {s['rss_mb']} |")
    (RESULTS / "asr.md").write_text("\n".join(md) + "\n")
    print(f"\nwrote {RESULTS/'asr.md'} + asr.json")


if __name__ == "__main__":
    main()
