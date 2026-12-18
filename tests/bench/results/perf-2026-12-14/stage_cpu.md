# VS-96 stage CPU — paced corpus passes, both denoise variants
(2026-12-15 protocol: real-time paced passes, one process per config)

`cpu_s_per_pass` = thread CPU accumulated inside each wrapped entry
point per full corpus pass; `cpu_per_wall_s` = the same over session
wall seconds (1.00 = one full core). Rows nest on purpose:
`worker.gate_decode` also appears inside `worker.decide_route` and
`worker.rescue_route`; `router.deliver` covers the stubbed
paste/executor edges. Do not sum the table.

## denoise OFF — 3 passes, wall 429 s

| stage | thread(s) | calls | cpu_s/pass | cpu_per_wall_s | wall_s | max_call_s |
|---|---|---:|---:|---:|---:|---:|
| `worker.asr_transcribe` | linux-voice-access-live-worker | 54 | 4.0535 | 0.028326 | 19.534 | 1.1597 |
| `reader.vad_feed` | linux-voice-access-live-reader | 2612 | 1.3313 | 0.009303 | 4.518 | 0.1031 |
| `worker.rescue_route` | linux-voice-access-live-worker | 96 | 0.7331 | 0.005123 | 3.379 | 0.1139 |
| `worker.gate_decode` | linux-voice-access-live-worker | 96 | 0.7226 | 0.005049 | 3.334 | 0.1133 |
| `reader.emit_segment` | MainThread+linux-voice-access-live-reader | 54 | 0.337 | 0.002355 | 5.346 | 0.7626 |
| `reader.rescuer_feed` | linux-voice-access-live-reader | 2612 | 0.3053 | 0.002133 | 1.071 | 0.0256 |
| `debug.tee_raw` | linux-voice-access-live-reader | 2612 | 0.0402 | 0.000281 | 0.127 | 0.002 |
| `debug.event_io` | MainThread+linux-voice-access-live-reader+linux-voice-access-live-worker | 633 | 0.0245 | 0.000172 | 0.275 | 0.0361 |
| `reader.gate_copy` | linux-voice-access-live-reader | 2612 | 0.0065 | 4.5e-05 | 0.023 | 0.001 |
| `reader.rescue_offer` | linux-voice-access-live-reader | 96 | 0.0055 | 3.8e-05 | 0.023 | 0.0028 |
| `router.deliver` | linux-voice-access-live-worker | 57 | 0.0037 | 2.6e-05 | 0.013 | 0.0024 |
| `router.gate_match` | linux-voice-access-live-worker | 96 | 0.0007 | 5e-06 | 0.002 | 0.0001 |
| `reader.gate_slice` | MainThread+linux-voice-access-live-reader | 54 | 0.0002 | 1e-06 | 0.043 | 0.0287 |
| `worker.decide_route` | linux-voice-access-live-worker | 54 | 0.0002 | 1e-06 | 0.001 | 0.0 |
| `edge.executor_stub` | linux-voice-access-live-worker | 3 | 0.0 | 0.0 | 0.0 | 0.0 |
| `edge.paste_stub` | linux-voice-access-live-worker | 54 | 0.0001 | 1e-06 | 0.0 | 0.0 |

## denoise ON — 3 passes, wall 397 s

| stage | thread(s) | calls | cpu_s/pass | cpu_per_wall_s | wall_s | max_call_s |
|---|---|---:|---:|---:|---:|---:|
| `reader.denoise_feed` | linux-voice-access-live-reader | 2364 | 27.8561 | 0.210307 | 88.386 | 0.0619 |
| `worker.asr_transcribe` | linux-voice-access-live-worker | 54 | 3.1729 | 0.023955 | 10.346 | 0.2921 |
| `reader.vad_feed` | linux-voice-access-live-reader | 2364 | 1.3751 | 0.010382 | 4.314 | 0.0377 |
| `worker.rescue_route` | linux-voice-access-live-worker | 93 | 0.7707 | 0.005819 | 2.436 | 0.0642 |
| `worker.gate_decode` | linux-voice-access-live-worker | 93 | 0.759 | 0.005731 | 2.397 | 0.0634 |
| `reader.emit_segment` | MainThread+linux-voice-access-live-reader | 54 | 0.3948 | 0.002981 | 1.266 | 0.0388 |
| `reader.rescuer_feed` | linux-voice-access-live-reader | 2364 | 0.3256 | 0.002458 | 1.019 | 0.0139 |
| `debug.tee_raw` | linux-voice-access-live-reader | 2364 | 0.0419 | 0.000317 | 0.134 | 0.0005 |
| `debug.event_io` | MainThread+linux-voice-access-live-reader+linux-voice-access-live-worker | 627 | 0.0257 | 0.000194 | 0.133 | 0.0072 |
| `reader.gate_copy` | linux-voice-access-live-reader | 2364 | 0.0085 | 6.4e-05 | 0.026 | 0.0003 |
| `reader.rescue_offer` | linux-voice-access-live-reader | 93 | 0.0054 | 4.1e-05 | 0.017 | 0.0005 |
| `router.deliver` | linux-voice-access-live-worker | 57 | 0.004 | 3e-05 | 0.018 | 0.0034 |
| `router.gate_match` | linux-voice-access-live-worker | 93 | 0.0007 | 5e-06 | 0.002 | 0.0001 |
| `reader.gate_slice` | MainThread+linux-voice-access-live-reader | 54 | 0.0002 | 1e-06 | 0.001 | 0.0001 |
| `worker.decide_route` | linux-voice-access-live-worker | 54 | 0.0002 | 2e-06 | 0.001 | 0.0 |
| `edge.executor_stub` | linux-voice-access-live-worker | 3 | 0.0 | 0.0 | 0.0 | 0.0 |
| `edge.paste_stub` | linux-voice-access-live-worker | 54 | 0.0001 | 1e-06 | 0.0 | 0.0001 |
