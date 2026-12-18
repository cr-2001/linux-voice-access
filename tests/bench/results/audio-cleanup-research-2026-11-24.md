# Audio-cleanup research — noise removal + speech boost before VAD (HS-76.11)

Date: 2026-11-24. Research record for the measurement phase; acceptance corpus is
`debug-captures/session-20261124T035131/` (noisy commands), `session-20261124T035709/`
(noisy dictation), `session-20261123T233329/` (quiet control). Target stage: between
`rec.frame()` (160 ms frames, 16 kHz mono s16le) and `vad.feed()` in `LiveSession._read`
(board card HS-76.11). Added per-frame cost must stay far below 160 ms on a shared
4-thread CPU budget (AGENTS.md #5).

## 0. Shortlist (ranked, measurement order)

| # | Candidate | New install (pinned) | Streaming? | Expected ms / 160 ms frame, 1 core | Model weight | Top failure modes |
|---|-----------|----------------------|-----------|------------------------------------|--------------|-----------------|
| 1 | sherpa-onnx `OnlineSpeechDenoiser` + GTCRN (`gtcrn_simple.onnx`) | none (runtime already installed); `wget` model | yes — online streaming API | ~5–12 ms (RTF 0.07 published ⇒ ~11 ms/frame) | 523 KiB | over-suppression of non-speech/babble → "processed" timbre; possible ASR artifact on fricatives |
| 2 | DSP floor: numpy-only HP + min-statistics spectral gate + ratio-preserving AGC (§4) | none (numpy 2.5.4 in venv) | yes, frame-native | < 2 ms | 0 | musical noise; gate chatter / pre-echo on weak onsets; must obey soft-mask floor |
| 3 | `webrtc-noise-gain==1.3.0` (WebRTC APM NS + AGC) | `pip install --no-deps webrtc-noise-gain==1.3.0` (cp39-abi3 manylinux_2_28 x86_64 wheel) | yes — 10 ms blocks, 16 kHz mono s16le **exactly** | ~1–3 ms [INFERENCE, O(10 ms)-block real-time on Raspberry-Pi-era CPUs] | 0 | weakest NS of the four; "boiling" artifacts; bundled AGC pumps → must test with `auto_gain_dbfs=0` first |
| 4 | sherpa-onnx `OnlineSpeechDenoiser` + DPDFNet (`dpdfnet_baseline.onnx`, 16 kHz) | none for inference (same runtime); `wget` model | yes — online streaming API | ~15–35 ms [INFERENCE: 0.36 GMAC/s ≈ 11× GTCRN cost, RTF scales accordingly] | 8.3 MB | strongest suppression ⇒ highest over-suppression risk; use `baseline` only, `dpdfnet2/4/8` are for offline scoring passes |

Rejected-but-recorded: `noisereduce==3.0.3` (whole-file batch API only + scipy/matplotlib
pull-ins — §3.2), `pyrnnoise==0.4.6` (RNNoise core is 48 kHz-only and weakest published
quality — §3.3), DeepFilterNet (install-blocked on py3.14 + ASR-WER risk — §3.4),
ReNO / "Peel" (not found on PyPI/GitHub — §3.5).

Scoring guidance: run 2 → 1 → 3 → 4 on the three sessions with the
`bench/find_missed_utterances.py` replay method (AC#3), then listen (AC#2).
The quiet control must stay within ±1 segment window (AC#4), so every candidate runs
gain-limited (§4.3) in the first pass.

## 1. Probe of the installed runtime (zero-new-dependency check)

Static probe (this research ran read-only; no interpreter was launched — evidence is
the venv contents themselves, paths under `/project/linux_voice_access/.venv/lib/python3.14/site-packages/`):

```text
# installed dist-info (exact):
sherpa_onnx-2.0.1.dist-info          sherpa_onnx_core-2.0.1.dist-info
numpy-2.5.4.dist-info                onnxruntime-1.31.1.dist-info
tqdm-4.70.1.dist-info                sounddevice-0.5.6.dist-info
# ABSENT (verified against full site-packages listing): scipy, soundfile, matplotlib,
# joblib, librosa, torch

# native libs actually present (installed sizes):
sherpa_onnx/lib/_sherpa_onnx.cpython-314-x86_64-linux-gnu.so   5.7 MB   # py3.14 build
sherpa_onnx/lib/libonnxruntime.so                             25.8 MB
sherpa_onnx/lib/libsherpa-onnx-c-api.so                        4.7 MB
sherpa_onnx/lib/libsherpa-onnx-cxx-api.so                    261 KB

# dir(sherpa_onnx) relevant subset — verbatim from sherpa_onnx/__init__.py export list:
OfflineSpeechDenoiser, OfflineSpeechDenoiserConfig,
OfflineSpeechDenoiserDpdfNetModelConfig, OfflineSpeechDenoiserGtcrnModelConfig,
OfflineSpeechDenoiserModelConfig, OfflineSpeechDenoiserVoxLockModelConfig,
OnlineSpeechDenoiser, OnlineSpeechDenoiserConfig, DenoisedAudio,
SileroVadModelConfig, VadModelConfig, VoiceActivityDetector, version, write_wave
```

Interpretation:
- Python package `sherpa_onnx==2.0.1` on **py3.14** (the extension module is literally
  tagged `cpython-314`), already the provider of the Silero VAD used by `src/linux_voice_access/vad.py`
  (threshold 0.3 in `linux-voice-access.toml:61`, 512-sample silero window in `vad.py:25`).
- Both denoisers exist in the installed API. Docs: offline+online × GTCRN, DPDFNet,
  VoxLock ([C API overview](https://k2-fsa.github.io/sherpa/onnx/c-api/html/speech_enhancement.html)).
- Online Python API
  ([DPDFNet Python API](https://k2-fsa.github.io/sherpa/onnx/speech-enhancement/dpdfnet-python-api.html)):
  `OnlineSpeechDenoiser(OnlineSpeechDenoiserConfig(model=OfflineSpeechDenoiserModelConfig(gtcrn=OfflineSpeechDenoiserGtcrnModelConfig(model="./gtcrn_simple.onnx"), num_threads=1, provider="cpu")))`;
  feed `run(chunk, sample_rate)` with `len(chunk) == denoiser.frame_shift_in_samples`,
  collect `DenoisedAudio.samples`; `flush()`/`reset()` between sessions; input rate must
  stay fixed between flushes; resampling to the model rate is internal.
  First measurer command (sanity + `dir()` probe):
  `python -c "import sherpa_onnx as so; print(so.__version__ if hasattr(so,'__version__') else so.version); print([n for n in dir(so) if 'Denoiser' in n])"`
- py3.14 wheel availability upstream (in case of venv rebuilds):
  `sherpa_onnx-2.0.1-cp314-cp314-manylinux2014_x86_64.manylinux_2_17_x86_64.whl` exists
  ([PyPI JSON](https://pypi.org/pypi/sherpa-onnx/2.0.1/json); the cp310 x86_64 wheel is
  4.26 MB), plus `sherpa_onnx_core-2.0.1-py3-none-manylinux_2_14_x86_64.whl` = **10.5 MB**
  ([PyPI JSON](https://pypi.org/pypi/sherpa-onnx-core/2.0.1/json)). Installed native
  footprint measured locally ≈ 36.5 MB. Total extra pip weight if ever needed: ~15 MB wheel.
- Models (both from the
  [speech-enhancement-models release](https://github.com/k2-fsa/sherpa-onnx/releases/tag/speech-enhancement-models)):
  `gtcrn_simple.onnx` = **523 KiB**, docs example processes a **16 kHz** input
  ([models page](https://k2-fsa.github.io/sherpa/onnx/speech-enhancement/models.html));
  16 kHz DPDFNet ONNX: baseline 8.3 MB, dpdfnet2 9.7 MB, dpdfnet4 11.1 MB, dpdfnet8 13.9 MB
  ([DPDFNet repo table](https://github.com/ceva-ip/DPDFNet)).
- **sherpa-onnx verdict: usable. Zero new dependencies. GTCRN model exists, is 16 kHz,
  523 KiB, and streaming is a first-class online API.**
- Threading note: set `num_threads=1` in the denoiser config and respect the existing
  `OMP_NUM_THREADS` pinning rule (`vad.py` docstring: sherpa native libs read it at
  import time; `pin_threads()` must run first).

## 2. Environment constraints (measured locally)

- venv python 3.14, `numpy==2.5.4`, `onnxruntime==1.31.1`, no scipy/soundfile/torch
  (`/project/linux_voice_access/bench/requirements.txt` is the pin list; no scipy line).
- py3.14 wheel reality (PyPI simple index probes 2026-11-24):
  - `scipy`: cp314 manylinux x86_64 wheels exist (≥1.16.1) — fine.
  - `torch`: cp314 manylinux x86_64 wheels exist (2.9.0, 2.10.0, 2.11.0) — fine.
  - `noisereduce`: pure python `py3-none-any` — installs, but see §3.2.
  - `pyrnnoise`: `py3-none-manylinux1_x86_64` wheel (prebuilt native, ABI-free) — fine.
  - `webrtc-noise-gain`: `cp39-abi3-manylinux_2_28_x86_64` wheel → works on any cp≥3.9 — fine.
  - `deepfilternet`: **broken** (see §3.4).
- LLM co-tenancy (AGENTS.md #5): every NN candidate above is ≤1 core at ≤ ~20 % of one
  core (worst case DPDFNet baseline); DeepFilterNet's Rust/torch stacks were rejected
  partly on this axis too.

## 3. Candidate matrix

### 3.1 sherpa-onnx denoiser — GTCRN and DPDFNet (class: ONNX NN, already installed)

- **GTCRN** — [repo](https://github.com/Xiaobin-Rong/gtcrn), MIT, ICASSP 2024
  ([IEEE 10448310](https://ieeexplore.ieee.org/document/10448310)). 48.2 K params,
  **33 MMACs/s**; beats RNNoise by a large margin (VCTK-DEMAND PESQ 2.87 vs 2.29;
  DNS3 BAK 3.90 vs 3.45, own paper's table). Streaming inference RTF **0.07**
  on an i5-12400 ([repo README](https://github.com/Xiaobin-Rong/gtcrn)). sherpa's own
  offline run of the same file logged RTF 0.071 at 1 thread
  ([models page](https://k2-fsa.github.io/sherpa/onnx/speech-enhancement/models.html)).
  → at 160 ms frames: ≈ 11 ms/frame worst published, likely < 6 ms on this box.
- **DPDFNet** — [repo](https://github.com/ceva-ip/DPDFNet), **Apache-2.0**, arXiv
  [2512.16420](https://arxiv.org/abs/2512.16420); "DeepFilterNet2 + DPRNN blocks",
  causal/streaming by design, 8/16/48 kHz exports. 16 kHz: baseline 2.31 M params
  0.36 GMAC/s; dpdfnet2 1.35; dpdfnet4 2.36; dpdfnet8 4.37 (repo table). Streaming API
  adds ~1 model hop (~10–20 ms) of latency; hop-size agnostic buffering
  (also exposed as pip `dpdfnet==0.6.0`, `py3-none-any`, Apache-2.0, CPU-only ONNX
  — [simple index](https://pypi.org/simple/dpdfnet/),
  [libraries.io](https://libraries.io/pypi/dpdfnet)). Online mode has **no** attenuation
  limit (offline-only knob) — the over-suppression safety blend (`attenuation_limit_db`)
  is NOT available streaming; factor that into listening tests.
- Artifact classes (both): DNS-trained suppression treats music/TV speech as noise;
  mild "spectral hollowness" on fricatives; GTCRN's stage is magnitude-mask style →
  phase artifacts possible; DPDFNet suppresses harder → higher over-suppression risk on
  quiet speech. Neither has a documented ASR-WER penalty (unlike DFN, §3.4).
- API shape: true streaming (`run`/`flush`, stateful), whole-file use possible via the
  offline class (same models) — one adapter covers both bench and daemon.

### 3.2 Spectral gating — `noisereduce==3.0.3` (pip)

- [PyPI](https://pypi.org/project/noisereduce/) 3.0.3, MIT, `py3-none-any` wheel
  (pure Python). Declared deps: **scipy, matplotlib, numpy, tqdm, joblib** (PyPI
  `requires_dist`) — matplotlib is a declared dependency (a known packaging wart, even
  though the plotting code paths are peripheral); scipy ≥1.16.1 has cp314 wheels.
  Install cost ≈ noisereduce (tens of kB) + scipy ≈ 35–40 MiB + matplotlib ≈ 10 MiB
  wheels + joblib/tqdm [sizes approximate; wheel index:
  [scipy](https://pypi.org/simple/scipy/), [matplotlib](https://pypi.org/simple/matplotlib/)].
- API: `reduce_noise(y, sr, ...)` is **whole-file batch** (chunk_size/padding are memory
  devices, not streaming; the non-stationary variant filters the noise estimate forward
  AND backward in time ⇒ non-causal). `TorchGate` exists but drags torch and is also
  batch. Verdict: unusable as the live stage; acceptable as an offline "how good could a
  dumb gate get" upper bound during measurement.
- `normalize`: the assignment asks about "noisereduce's own normalize" — **does not
  exist**: not in the documented API (`reduce_noise`, `TorchGate`, v1 import only —
  PyPI page) and the string `normalize` does not appear in `noisereducev1.py`
  ([raw source](https://raw.githubusercontent.com/timsainb/noisereduce/master/noisereduce/noisereducev1.py)).
  Loudness must come from our own AGC (§4.3).
- Artifacts: sparse-bin "musical noise", and with defaults (`n_fft=1024` @ 22 kHz guidance,
  sigmoid gate) over-suppression of low-level onsets — the exact VAD risk here.

### 3.3 RNNoise — `pyrnnoise==0.4.6` (pip) and alternatives

- `pyrnnoise` ([PyPI](https://pypi.org/project/pyrnnoise/) /
  [repo](https://github.com/pengzhendong/pyrnnoise), wrapper Apache-2.0; RNNoise core
  BSD-3 ([xiph/rnnoise](https://github.com/xiph/rnnoise))). Latest release 0.4.6 (Nov
  2026 — alive); wheels are `py3-none-manylinux1_x86_64` (prebuilt native, no cp314
  risk, contrary to the feared py-version problem; `requires_dist` audiolab/click/
  matplotlib/numpy/tqdm — py3.14-buildable, but that matplotlib pull again).
- Fatal fit issue: RNNoise processes **48 kHz only** (10 ms frames;
  [paper](https://arxiv.org/abs/1709.08243)) → a 16 k pipeline needs a 16↔48k resample
  loop. Published quality is the weakest class here: RTF 0.027 but SIGMOS **below the
  unprocessed baseline** on DNS4 (3.884 vs 4.144), PESQ 2.33 vs GTCRN 2.87
  ([comparison w/ sources](https://ifeanyidike.com/blog/2026/deepfilternet-vs-rnnoise-voice-pipeline)),
  tables trace to the DFN2 paper. Skip: GTCRN dominates it at ~1/1000th the download.
- "Peel": **no noise-suppression project named Peel could be found** (PyPI + GitHub web
  searches 2026-11-24) — recorded as unlocatable, not evaluated. Real nearest kin:
  `nnnoiseless` (Rust RNNoise port), NoiseTorch(-ng) (pipewire RNNoise app, retired/NG),
  facebook `denoiser` (torch, 16 kHz, Interspeech 2020, unmaintained ~75 months),
  `resemble-enhance` (torch, 44.1 kHz, batch), DTLN (Datadog, browser-oriented).
  None beats the shortlist on fit.

### 3.4 DNN heavyweight — DeepFilterNet (and the ReNO slot)

- License MIT; model weights MIT/Apache-2.0 ([repo](https://github.com/Rikorose/DeepFilterNet),
  [moonbox ONNX card](https://huggingface.co/moonbox-dev/DeepFilterNet3-ONNX)).
- Published CPU cost: DFN2 RTF 0.04, DFN3 RTF 0.11–0.19 single-threaded on i5-8250U;
  DFN3 int8 ONNX full pipeline RTF 0.017–0.043 at 4 threads (tables in the blog and the
  HF card above). At 160 ms frames that is ~16–30 ms PyTorch — feasible.
- **Install reality on py3.14: blocked.** `deepfilternet==0.5.6` (Aug 2023) declares
  `numpy>=1.22,<2.0` — the venv has numpy 2.5.4 — and classifiers stop at 3.11
  ([PyPI JSON](https://pypi.org/pypi/deepfilternet/json)); its Rust binding `deepfilterlib`
  has wheels only up to cp310 ([simple index](https://pypi.org/simple/deepfilterlib/));
  community fork reaches 3.13 at most
  ([comparison article](https://ifeanyidike.com/blog/2026/deepfilternet-vs-rnnoise-voice-pipeline)).
  A py3.14 build needs maturin/Rust + a numpy downgrade that would break the ASR stack.
  torch itself is fine on 3.14 (cp314 wheels from 2.9.0 —
  [simple index](https://pypi.org/simple/torch/)), but the torch stack costs ~200 MB
  (CPU-only index) to ~2–6 GB (PyPI CUDA wheels; [forum](https://discuss.pytorch.org/t/pytorch-install-is-that-large-5-gbs/213629),
  [SO](https://stackoverflow.com/questions/78947332/how-to-install-torch-without-nvidia))
  — out of proportion for one stage on a co-tenant box.
- Quality caveat independent of install: documented **~20 % WER increase** feeding
  DFN-cleaned audio to Whisper ([issue #483](https://github.com/Rikorose/DeepFilterNet/issues/483)),
  independently reproduced in DeepFilterGAN (arXiv [2505.23515](https://arxiv.org/abs/2505.23515));
  48 kHz only + ~40 ms algorithmic latency + GRU-state continuity gotchas.
  → **DPDFNet in sherpa is the heavyweight we measure instead** (it is literally
  "DeepFilterNet2 + long-range modeling", 16 kHz native, streaming online, zero new deps).
- ReNO: **no PyPI package and no findable maintained implementation** as of 2026-11-24
  (multiple targeted web searches). If the owner insists, the artifact would be
  research-code-only; excluded [INFERENCE from absence of search evidence].

### 3.5 WebRTC APM — `webrtc-noise-gain==1.3.0` (pip, maintained fork)

- [OHF-Voice/webrtc-noise-gain](https://github.com/OHF-Voice/webrtc-noise-gain), wraps
  freedesktop [webrtc-audio-processing](https://gitlab.freedesktop.org/pulseaudio/webrtc-audio-processing/)
  (BSD-3-style; upstream releases to v2.1.0). The rhasspy original is archived (2025-10-07)
  and its PyPI `webrtc-audio-processing` 0.1.3 is ~7 years stale — **use the OHF fork's
  `webrtc-noise-gain`** (1.3.0, 2026, CI-built wheels).
- Fit: the API *is* this pipeline: **16 kHz mono s16le only, `Process10ms(320 bytes)`**,
  returns cleaned bytes + `is_speech`; NS level 0–4, AGC 0–31 dBFS target ([README](https://github.com/OHF-Voice/webrtc-noise-gain)).
  Wheel `webrtc_noise_gain-1.3.0-cp39-abi3-manylinux_2_28_x86_64.whl`
  ([simple index](https://pypi.org/simple/webrtc-noise-gain/)) → works on cp314,
  no deps, zero model files, C++ real-time cost (sub-ms per 10 ms block expected
  [INFERENCE — classic APM NS sized for Raspberry-Pi-class devices]).
- Caveats: legacy (non-ML) spectral NS — markedly weaker than GTCRN/DPDFNet on
  non-stationary room noise; bundled AGC is aggressive (pumping can move VAD floors);
  `is_speech` is a legacy WebRTC VAD, ignore it (silero stays authoritative).

## 4. Zero-dependency DSP floor — exact recipe (numpy-only, no code, no new imports)

State persists across the 160 ms frames (2560 samples @ 16 kHz). Everything float32,
x = int16/32768.

### 4.1 High-pass (DC rumble guard)
2nd-order Butterworth, fc = 80 Hz, bilinear-transform design at 16 kHz, Direct-Form-II
transposed, per-frame state kept. Closed form: with w = tan(pi·80/16000),
K = w²+√2·w+1 → b = [1, −2, 1]/K, a = [1, 2(w²−1)/K, (w²−√2·w+1)/K].

### 4.2 Spectral gate (minimum-statistics, causal)
Per frame, split into 512-sample frames, hop 128 (4× overlap), periodic Hann w[n]:
1. X = rfft(x·w); S_k(f) = smooth over 5 hops (one-pole, τ≈40 ms) of |X_k(f)|².
2. Noise floor: m(f) = sliding **minimum** of S over a 3 s window (61-hop min-pool,
   Med-FilterFast: median of the three decimated sub-window minima),
   F(f) = 1.9·m(f) (MinMax-style bias correction ≈ MMSE 2.12 → use 2.1 if
   conservative). [Method: Gerkmann & Timmerman, "A modified min-statistics based
   noise power estimation algorithm", EUSIPCO 2013 — https://www.ssc-ag.ei.tum.de/fileadmin/publications/audio/2013_MSSC.pdf ]
3. Soft Wiener mask with floor: G_k(f) = max( (S−αF)/(S+ε), β ), α = 2.0, β = 0.02
   (β is the no-detrim guard: 2 % pass-through keeps weak onsets audible to silero).
   Mix down by prop_decrease d = 0.9: G ← 1 − d(1 − G).
4. Smooth G over 3 hops and 8 frequency bins (≈250 Hz); apply G·X, irfft, square-window
   WOLA (Σw² = 3N/8 = 192 → divide by 192), reconstruct.

### 4.3 Ratio-preserving AGC (the loudness stage)
Silero is energy-sensitive and `linux-voice-access.toml:61` runs `vad_threshold = 0.3` — the quiet
control floor is −30 dBFS, so: **linear (SNR-preserving) slow gain only**, no compressor
before VAD in the first pass.
1. Cleaned-frame RMS r; r_db = 20·log10(max(r, 1e-6)).
2. Desired gain g_t_db = clamp(κ·(T − r_db), 0, Gmax) with T = −20 dBFS, κ = 0.6
   (soft: quiet speech drifts toward target, loud speech untouched), Gmax = **+12 dB**.
3. One-pole smoothing on linear g with asymmetric coefficients per 160 ms frame:
   attack α=0.05 (τ≈3 s), release α=0.01 (τ≈16 s) — slower than any utterance, so
   intra-utterance dynamics and the speech-vs-floor contrast (what VAD sees) survive.
4. Apply g with a 2-frame (320 ms) crossfade; safety soft-clip y = tanh(1.2·g·x)/tanh(1.2).
Alternative loudness normalizers considered: `pyloudnorm` (BS.1770-4 K-weighted LUFS;
batch-oriented, MIT) — unnecessary; the above is streaming and dependency-free.
noisereduce offers no normalize (§3.2); WebRTC AGC is candidate #3's built-in (test 0 vs 3 dBFS).

## 5. What the measurer installs (exact, minimal)

```text
# candidate 1 + 4 — already installed in /project/linux_voice_access/.venv (sherpa_onnx 2.0.1).
# Only model downloads (into a repo-local models dir, e.g. bench/models/):
wget https://github.com/k2-fsa/sherpa-onnx/releases/download/speech-enhancement-models/gtcrn_simple.onnx        # 523 KiB
wget https://github.com/k2-fsa/sherpa-onnx/releases/download/speech-enhancement-models/dpdfnet_baseline.onnx     # ~8.3 MB

# candidate 3:
pip install "webrtc-noise-gain==1.3.0"     # abi3 wheel, zero deps, --no-deps also works

# candidate 2: nothing (numpy==2.5.4 present).

# optional offline upper-bound probe only (NOT the live-stage default):
pip install "noisereduce==3.0.3"           # pulls scipy + matplotlib + joblib + tqdm — only if needed
```

## 6. Decision-relevant risks, one line each

- GTCRN: if it over-suppresses the owner's room noise into ASR losses, the fix is
  candidate 2's floor (β, α knobs) or candidate 4 — not DFN (install-blocked).
- Online denoisers expose **no attenuation-limit** — if listening shows over-suppression,
  blend in post-hoc: y = G_mix·clean + (1−G_mix)·raw with G_mix ≈ 0.75 (mirrors the
  offline 12 dB rule; docs: sherpa dpdfnet.html).
- Weights/state live across the whole session; per AC#5, reset the denoiser at session
  start so the debug tee (raw) and cleaned stream stay aligned.
- All four candidates preserve sample count per frame except NN hops add small
  buffering: GTCRN/DPDFNet stream output is chunk-shaped at frame_shift granularity —
  the adapter must queue residuals, not drop them.
