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

# Offload root: host path lives under agent-models/; the container bind exposes the
# same subvol as /offload/voicectl (bind omits the agent-models/ segment).
_DEF_OFFLOAD = ("/run/media/<user>/offload/agent-models/voicectl" if Path("/run/media/<user>/offload").exists()
                else "/offload/voicectl")
ROOT = Path(os.environ.get("VOICECTL_OFFLOAD", _DEF_OFFLOAD))
BENCH = Path(__file__).resolve().parent
CORPUS = BENCH.parent / "tests" / "audio" / "corpus" / "commands"
RESULTS = BENCH.parent / "tests" / "bench" / "results"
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
    run_one(files[0])  # untimed warm-up: lazy model init must not skew mean latency
    hits = lat = 0.0
    per = {}
    for f in files:
        exp = f.with_suffix(".txt").read_text().strip()
        t0 = time.time()
        got = run_one(f)
        lat += time.time() - t0
        # KWS returns the trigger phrase (underscores for spaces, subword spacing) —
        # compare fully normalized
        norm = lambda s: " ".join(s.replace("_", " ").split()).lower()
        ok = norm(got) == norm(exp)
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
    sr, data = read_wav(f)
    if sr != 16000:
        raise RuntimeError(f"{f.name}: {sr} Hz — corpus contract is 16 kHz; vosk cannot resample")
    rec = KaldiRecognizer(model, 16000)
    # "[unk]" is vosk's documented rejection token: without it Kaldi force-decodes
    # ANY speech to the closest grammar phrase, so prose would always "trigger".
    # Any text containing [unk] counts as a refusal (conservative: a false miss
    # beats a false trigger in a control plane).
    rec.SetGrammar(json.dumps(["[unk]"] + phrases))
    for i in range(0, len(data), 8000):
        rec.AcceptWaveform(data[i:i + 8000])
    text = json.loads(rec.FinalResult())["text"]
    return "" if "[unk]" in text else text


def kws_one(f: Path) -> str:
    import array
    import sherpa_onnx, shutil, subprocess, sys
    if "kws" not in _cache:
        d = next(iter(sorted(ROOT.glob("models/sherpa-onnx-kws-zipformer-*"))), None)
        if d is None:
            raise RuntimeError("KWS model dir missing — run fetch_models.sh")
        RESULTS.mkdir(exist_ok=True)
        # keyword lines must be subword-tokenized for this model's BPE vocab
        # ("▁G RI D ▁VI E W @grid_view"); sherpa-onnx-cli (installed with the pip
        # package) does it. @trigger takes ONE word — underscores for spaces.
        raw, kwfile = RESULTS / "keywords-raw.txt", RESULTS / "keywords.txt"
        raw.write_text("\n".join(f"{p.upper()} @{p.replace(' ', '_')}" for p in phrases) + "\n")
        cli = Path(sys.executable).parent / "sherpa-onnx-cli"  # venv bin, PATH-independent
        cmd = [str(cli) if cli.exists() else shutil.which("sherpa-onnx-cli"),
               "text2token", str(raw), str(kwfile),
               "--tokens", str(d / "tokens.txt"), "--tokens-type", "bpe",
               "--bpe-model", str(d / "bpe.model")]
        if cmd[0] is None:
            raise RuntimeError("sherpa-onnx-cli not found — run setup_env.sh (it ships with sherpa-onnx)")
        subprocess.run(cmd, check=True)
        _cache["kws"] = sherpa_onnx.KeywordSpotter(
            encoder=str(d / "encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx"),
            decoder=str(d / "decoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx"),
            joiner=str(d / "joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx"),
            tokens=str(d / "tokens.txt"), keywords_file=str(kwfile),
            num_threads=4,
            num_trailing_blanks=8)  # docs: raise when keywords share tokens (ours do)
    spotter = _cache["kws"]
    sr, data = read_wav(f)
    samples = [x / 32768.0 for x in array.array("h", data)]
    s = spotter.create_stream()
    # Poll get_result INSIDE the decode loop: the engine auto-resets the stream
    # after ~1.5 s of silence, wiping a latched keyword that a read-after-audio
    # would never see. get_result() returns a plain str in sherpa-onnx 2.x.
    def drain() -> str:
        while spotter.is_ready(s):
            spotter.decode_stream(s)
            r = spotter.get_result(s)            # plain str in 2.x; object in older
            hit = str(getattr(r, "keyword", r)).strip()
            if hit:
                return hit
        return ""
    for i in range(0, len(samples), 1600):
        s.accept_waveform(sr, samples[i:i + 1600])
        hit = drain()
        if hit:
            return hit
    # tail padding + input_finished, else the final sub-chunk (~0.66 s) is never
    # decoded and a command ending near the PTT release loses its last phonemes
    s.accept_waveform(sr, [0.0] * int(sr * 0.66))
    s.input_finished()
    return drain()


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
