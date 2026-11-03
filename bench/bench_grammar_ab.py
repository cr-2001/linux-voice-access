#!/usr/bin/env python3.14
"""bench_grammar_ab.py — command-lane A/B: Vosk dynamic vocabulary vs sherpa-onnx KWS.

Input: corpus/commands/cmd_NN_RR.wav + .txt (expected phrase), commands.toml phrases.
Vosk:  SetGrammar([phrases]) — closed grammar per utterance, exact-match scoring.
KWS:   KeywordSpotter (zipformer wenetsmall) with keywords file built from the map;
       streaming over the wav; spotter keyword == expected = hit.
Output: results/grammar-ab.md — per-phrase accuracy, false-trigger count (grammar
path on NON-command audio: prose wavs must produce NO match), latency.

Run from repo/bench inside the venv. ADAPT-NOTE: sherpa KeywordSpotter constructor
follows upstream docs at authoring time; fix against installed version if needed.
"""
import json, os, time, wave
from pathlib import Path

ROOT = Path(os.environ.get("VOICECTL_OFFLOAD", "/run/media/<user>/offload/voicectl"))
BENCH = Path(__file__).resolve().parent
CORPUS = BENCH / "corpus" / "commands"
RESULTS = BENCH / "results"
os.environ.setdefault("OMP_NUM_THREADS", "4")

import tomllib
phrases = [row["phrase"] for row in
           tomllib.loads((BENCH / "commands.toml").read_text())["commands"]]


def read_wav(p: Path):
    with wave.open(str(p), "rb") as w:
        sr, data = w.getframerate(), w.readframes(w.getnframes())
    return sr, data


def score(name, run_one):
    files = sorted(CORPUS.glob("cmd_*.wav"))
    if not files:
        return f"{name}: no command wavs (run record_corpus.sh)"
    hits = lat = 0.0
    per = {}
    for f in files:
        exp = f.with_suffix(".txt").read_text().strip()
        t0 = time.time()
        got = run_one(f)
        lat += time.time() - t0
        ok = got.strip().lower() == exp.lower()
        hits += ok
        per.setdefault(exp, [0, 0])
        per[exp][0] += 1; per[exp][1] += ok
    # false triggers: grammar path on prose wavs must return nothing/no match
    false_n = 0
    for f in sorted((CORPUS.parent).glob("u*.wav"))[:5]:
        if run_one(f).strip():
            false_n += 1
    lines = [f"## {name}", f"- accuracy: {hits}/{len(files)}",
             f"- mean latency: {lat/len(files):.3f} s",
             f"- false-triggers on prose: {false_n}/5", "- per phrase:"]
    for p, (n, h) in per.items():
        lines.append(f"  - {p}: {h}/{n}")
    return "\n".join(lines)


_cache: dict = {}


def vosk_one(f: Path) -> str:
    from vosk import Model, KaldiRecognizer, SetLogLevel
    if "vosk" not in _cache:
        SetLogLevel(-1)
        _cache["vosk"] = Model(str(ROOT / "models/vosk-model-small-en-us-0.15"))
    model = _cache["vosk"]
    rec = KaldiRecognizer(model, 16000)
    rec.SetGrammar(json.dumps(phrases))
    _, data = read_wav(f)
    for i in range(0, len(data), 8000):
        rec.AcceptWaveform(data[i:i + 8000])
    return json.loads(rec.FinalResult())["text"]


def kws_one(f: Path) -> str:
    import sherpa_onnx
    if "kws" not in _cache:
        d = next(iter(sorted(ROOT.glob("models/sherpa-onnx-kws-zipformer-*"))), None)
        if d is None:
            raise RuntimeError("KWS model dir missing — run setup_env.sh")
        RESULTS.mkdir(exist_ok=True)
        kwfile = RESULTS / "keywords.txt"
        kwfile.write_text("\n".join(p.upper() for p in phrases) + "\n")
        _cache["kws"] = sherpa_onnx.KeywordSpotter.from_wenet_zipformer(
            str(d / "encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx"),
            str(d / "decoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx"),
            str(d / "joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx"),
            tokens=str(d / "tokens.txt"), num_threads=4, keywords_file=str(kwfile))
    spotter = _cache["kws"]
    sr, data = read_wav(f)
    s = spotter.create_stream()
    samples = [int.from_bytes(data[i:i+2], "little", signed=True) for i in range(0, len(data), 2)]
    for i in range(0, len(samples), 1600):
        s.accept_waveform(sr, samples[i:i + 1600])
        while spotter.is_ready(s):
            spotter.decode_stream(s)
    r = spotter.get_result(s)
    return r.keyword if r else ""


def main():
    RESULTS.mkdir(exist_ok=True)
    out = ["# B1 command-lane A/B\n"]
    for name, fn in (("Vosk small (dynamic vocabulary)", vosk_one),
                     ("sherpa-onnx KWS (zipformer)", kws_one)):
        try:
            out.append(score(name, fn))
        except Exception as e:
            out.append(f"## {name}\n- FAILED: {e.__class__.__name__}: {e}")
        print(out[-1])
    (RESULTS / "grammar-ab.md").write_text("\n".join(out) + "\n")


if __name__ == "__main__":
    main()
