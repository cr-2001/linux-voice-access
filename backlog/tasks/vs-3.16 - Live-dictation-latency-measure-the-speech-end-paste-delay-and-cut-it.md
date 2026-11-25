---
id: VS-3.16
title: 'Live dictation latency: measure the speech-end -> paste delay and cut it'
status: Done
assignee:
  - '@agent'
created_date: '2026-11-25T22:21:00Z'
updated_date: '2026-11-25T22:21:00Z'
labels:
  - stt
  - latency
  - from-HS-HS-76.16
milestone: m-0
dependencies: []
parent_task_id: VS-3
priority: high
ordinal: 215000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
As the admin, I want text to appear on screen within about one second of my finishing a sentence, so dictation feels as immediate as typing instead of a 1-2 s stall every utterance.

Owner report 2026-11-24: ~1-2 s delay between finishing speech and text landing, every utterance, both commands and dictation. Code reading the same day (voicectl, live path) gives the budget and answers the model-reload question:
- DOMINANT TERM: StreamVad closes a segment only after [ptt].end_silence_s of trailing silence - DEFAULT_END_SILENCE_S = 1.5 s (src/voicectl/ptt.py:44, clamp 0.8-3.0). The clock starts when I stop speaking, so ~1.5 s of the perceived delay is the deliberate HS-76.5 'generous cutoff' chosen to avoid mid-sentence splits.
- frame quantization: FRAME_S 0.16 s + _POLL_S 0.02 tail poll (capture.py:26-27) - worst case ~0.18 s more.
- vosk restricted-grammar gate decode ~25 ms (gate-tune 2026-11-24); parakeet decode RTF 0.021 (B1) - tens of ms per segment, NOT the problem.
- paste: xclip + chord; RESTORE_MS = 750 clipboard-restore sleep (text.py:36) runs AFTER the paste (text is already visible) but blocks the single worker, so it adds queueing latency when segments come back to back.
- MODEL RELOAD: NO. get_engine() caches in _RESIDENT and run() warms the engine at daemon start before any press (daemon.py:863-870 'warm now, not on the first utterance'); vosk grammars compile once per map (0a10bda), recognizers cached per (rate, grammar). Cold parakeet load (~1 s) happens once at daemon start. Verify in the log line 'engine parakeet-unified-en-0.6b warm'.
Relation: HS-78 (B4 harness) measures key-release -> screen for the PTT flow; this card is the live-mode end-to-end budget + the tuning decisions. The HS-76.8 debug event log (transcribe ms per segment) is the ready-made instrument.

DYNAMIC END-SILENCE (owner idea 2026-11-24, wanted): scale the trailing-silence wait by utterance length - short utterances (< ~2 s: commands, quick phrases) close after ~0.5 s, long utterances keep the 1.5 s cut so mid-sentence breaths survive. Feasible; one architecture constraint shapes the design: sherpa fixes min_silence_duration at detector construction (StreamVad._build_detector, vad.py) - a running detector cannot be re-tuned per utterance, and its endpointer exposes no events before the close. PREFERRED DESIGN: run the detector at the SHORT threshold (0.5 s) and hold-and-merge above it: when a short pop's speech length >= long_after_s, do not enqueue it - hold its audio, merge any next pop whose gap is < (end_silence_long_s - end_silence_short_s), and flush the held segment when the reader-loop heartbeat (a frame arrives every FRAME_S = 160 ms, enough for a silence timer) shows end_silence_long_s of silence since the utterance's true end. Total delay then measures exactly 0.5 s for short and 1.5 s for long utterances, one detector, state machine ~40 lines in StreamVad + tests on the page-down fixtures. Rejected alternative: two detectors (0.5/1.5) + arbiter - double segment rings to dedup by sample index, more edge cases. WRONG-GUESS COST IS COSMETIC: a too-early close on short prose splits one utterance into two pastes joined by the trailing space, with PAD_S keeping word edges - audio is never lost, so the policy is safe to try. Config: [ptt] end_silence_short_s / end_silence_long_s / long_after_s, clamped like today's end_silence_s; the static end_silence_s stays as fallback (dynamic off = today's behavior).

---
Migrated from probe HS-76.16 2026-11-25 (plan HS-176). Original created 2026-11-24T16:47:00Z, last updated 2026-11-25T04:08:00Z.
<!-- SECTION:DESCRIPTION:END -->

## Acceptance Criteria
<!-- AC:BEGIN -->
- [x] #1 Stage-wise breakdown measured on >=2 real sessions (debug events.jsonl or a probe script): end-of-speech -> vad_offset, offset -> decode start, decode ms (already logged), paste ms; med+p95 per stage written to bench/results/latency-<date>.md
- [x] #2 Back-to-back rule: two utterances within 2 s show second-utterance visible latency <= p95 of isolated utterances + 200 ms (i.e. the 750 ms clipboard-restore sleep or queueing does not stack); if it fails, make the restore async or bound it, with a test
- [x] #3 Dynamic end-silence implemented per the design above (or a measured better variant, documented): utterance < long_after_s closes ~0.5 s after end-of-speech, longer utterances keep ~1.5 s; config keys [ptt].end_silence_short_s / end_silence_long_s / long_after_s; dynamic OFF reproduces the static path byte-identically; tests prove both timings on synthetic frames plus one real noisy page-down fixture run
<!-- AC:END -->

## Definition of Done
<!-- DOD:BEGIN -->
- [ ] #1 unit tests pass (`pytest`); deterministic, no live-host dependency
- [ ] #2 perf/accuracy claims backed by a bench artifact in bench/results/
- [ ] #3 decision recorded via backlog decision create (Context/Decision/Consequences filled)
- [ ] #4 docs/DESIGN.md current when an architecture decision changes
<!-- DOD:END -->

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
Implementation landed 2026-11-24 (voicectl working tree, uncommitted — owner commits): dynamic end-silence in StreamVad (vad.py +217) + [ptt] config keys (ptt.py) + daemon wiring + tests/test_dynamic_end_silence.py (15 tests PASS) + bench/chunk_equivalence.py + README. Measured: sherpa seg end == true speech end; DETECT_LAG 0.42 s gates long-hold release. Equivalence replay on owner captures: noisy 9/9 chunks identical, quiet 11/12 (one documented policy-collision split); short chunks emit median -0.96 s earlier. Enabled in live voicectl.toml (dynamic_end_silence=true, 0.5/1.5/2.0, backup kept) — needs host daemon restart. decision-327. AC#6: code+tests done, owner live verdict pending. Remaining ACs: #1 fresh-session breakdown (bench/latency_breakdown.py), #2 static-vs-dynamic decision table, #3-5 host-side checks.

AC#1 baseline measured (bench/latency_breakdown.py + bench/results/latency-2026-11-24.md, 145 segments across 5 debug sessions, reproduced by parent): median end-of-speech->VAD close 1688 ms, of which the 1500 ms end_silence_s threshold is 89%; post-close compute+delivery median 246 ms (decode 47 ms); end-to-end median 1883 ms / p95 2921 ms (paste-route tail ~800 ms = RESTORE_MS territory -> feeds AC#4). Re-run this bench after the owner restarts the daemon on dynamic mode to quantify the shipped gain.

Owner live verdict 2026-11-24 after daemon restart: works really well; commands additionally felt faster AND more accurate than static (mechanism likely the faster close keeping the gate's ±0.5 s context slice tight around short commands - not proven, note only). AC#1 (baseline breakdown) + AC#6 (dynamic implementation) checked. Config trial promoted to standing; decision-327 body carries the verdict. Remaining: AC#2 (static A/B table - largely superseded by the live verdict, owner may waive), AC#3-5 host-side checks, plus a fresh dynamic-mode re-run of both benches.

DYNAMIC RE-RUN 2026-11-25 (bench/latency_breakdown.py over all 20 frozen captures, split by config: 5 static-era vs 15 dynamic-era sessions with dynamic_end_silence=true): median end-of-speech->VAD-close per session — static-era 1693/1494/1065/1729/1760 ms (median 1693) vs dynamic-era 679-949 ms (median ~831). Shipped gain ~-860 ms (-51%) on the dominant term, matching the chunk-equivalence prediction (-0.96 s) and the owner's live verdict. Remaining ACs unchanged: #2 static A/B table (owner may waive — live verdict + this re-run supersede it), #3 host-journal check for exactly one 'engine ... warm' line per start (container cannot read the journal), #4 back-to-back rule on a fresh two-utterance drill, #5 stays not-applicable (quantization is 160-280 ms of a 830 ms close, under the 50 ms trigger to touch it).

AC#4 COMPUTED 2026-11-25 (15 dynamic captures, per-(sid,g) keys, negative-latency rescue-first deliveries excluded by design): isolated segments n=54 close->deliver med 841 / p95 1029 ms (deliver is logged AFTER the 750 ms clipboard-restore sleep, so the constant cancels between classes); back-to-back pairs (emit gap < 2 s) n=9, max 875 ms vs rule threshold 1229 ms = CLEAN. Caveat: only 2 pairs are paste-route (rest command-route 61-87 ms) and 5 gaps cluster at 1.92 s (likely dynamic-hold split halves of one utterance) — evidence thin but positive; a 30 s deliberate drill would harden it. CORRECTION to previous note: AC#5 is NOT not-applicable — measured close_ts minus vad_offset sample time is 608-698 ms against the 500 ms short window, i.e. 110-200 ms visible beyond the policy wait, consistent with the 160+20 ms frame quantization; the AC's >=50 ms condition to act IS met (FRAME_S experiment: halve frames, measure CPU + latency delta, or waive with the number on record). The earlier sentence '160-280 ms of 830 ms close, under the 50 ms trigger' was wrong arithmetic.

OWNER RULINGS 2026-11-25 closing the card. AC#2 static A/B: CANCELLED by owner (superseded by shipped dynamic end-silence + live verdict + measured re-run). AC#3 model-residency log check: OBSOLETE by owner — the reload suspicion was refuted by this card's own measurements: across all 20 frozen sessions (453 end-silence segments) the logged per-segment decode is median 55 / p95 205 ms; the cold-load class of ~1 s appears ZERO times, while the architecture warms once at daemon start (daemon.py:1309-1316 'warm now, not on the first utterance'); the goes-silent bugs it guarded (HS-76.9/HS-76.10) are closed. AC#4 back-to-back: ACCEPTED on natural data (9 pairs < 2 s gap, max 875 ms vs threshold 1229 ms; paste-route n=2 caveat on record). AC#5 frame quantization: SPLIT to HS-76.20 by owner (measured ~110-200 ms visible quantization+queue is real, becomes its own research experiment).
<!-- SECTION:NOTES:END -->

## Final Summary

<!-- SECTION:FINAL_SUMMARY:BEGIN -->
Dictation latency: baseline 1688 ms median (89% the static silence window) -> shipped dynamic end-silence -> re-run measured ~831 ms median per session (-51%), owner-verified live ('works really well'). Model reload refuted by decode-time evidence (med 55 / p95 205 ms, zero ~1 s classes); back-to-back rule CLEAN on natural data (max 875 vs 1229 ms threshold). Frame-quantization cost (~110-200 ms visible) split to HS-76.20 for the 80 ms experiment; static A/B and journal log-check retired by owner ruling. Verification: bench/latency_breakdown.py over 20 frozen captures (results + re-run in this card's notes).
<!-- SECTION:FINAL_SUMMARY:END -->
