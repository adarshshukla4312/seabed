# Changelog

All incremental local versions tracked by `src/versioning.py`.

## v1.2.0 (2026-12-25)
- **Parent:** `v1.1.0`
- **Summary:** Add Smart Turn v3.2 prosody, `$0` local direct-dispatch safety head (`262-408 ms` post-VAD, `0` FP / `455` utterances), `0.65 s` parallel hedged STT, dual-STA UIA + `SetWinEventHook` bus, near-field Silero VAD, automatic exit telemetry summary, and Stratosphere Freefall live HUD (`86` core offline tests passing)

## v1.1.0 (2026-12-23)
- **Parent:** `v1.0.0`
- **Summary:** Rebrand project to Seabed and add cross-platform Playwright browser auto-detection
- **Delta:** +0 added, ~14 modified, -0 removed

## v1.0.0 (2026-12-22)
- **Parent:** `v0.3.0`
- **Summary:** Verified live dual-provider benchmarks (Groq R7 529ms p50 / 701ms p95; Gemini 3.1 R0-R7 ablation, 60s idle $0 burn, 0.043ms barge-in cancel), benchmark charts, split-screen demo dashboard, HUD overlay, demo video, and README
- **Delta:** +1 added, ~6 modified, -0 removed
- **Metrics:** `r0_p50_ms=1227.298`, `r7_p50_ms=884.344`, `r7_p95_ms=1973.784`, `r7_voice_p50_ms=841.72`, `speedup_x=1.39`, `latency_reduction_pct=27.9`, `s1_click_accuracy_pct=100.0`, `s3_stale_rejection_pct=100.0`, `s4_bargein_cancel_p50_ms=0.043`, `s4_orphan_clicks=0`, `s5_idle_calls=0`, `s5_idle_cost_per_hr=0.0`

## v0.3.0 (2026-12-22)
- **Parent:** `v0.2.0`
- **Summary:** Fixed multi-clause barge-in WAV streaming, mock target ordering, canonical intent handling, and end-to-end dry-run verification
- **Delta:** +3 added, ~5 modified, -0 removed

## v0.2.0 (2026-12-22)
- **Parent:** `v0.1.0`
- **Summary:** Added staleness guard, Silero VAD + Moonshine v2 barge-in fence, 4-loop concurrent engine (R1-R7), benchmark harness, and chart analyzer
- **Delta:** +8 added, ~1 modified, -0 removed

## v0.1.0 (2026-12-22)
- **Summary:** Initial scaffold, local versioning engine, deterministic S1-S6 testbed, core perception/execution modules, native Gemini SSE client, WebRTC bridge, and sequential R0 baseline
- **Delta:** +23 added, ~0 modified, -0 removed

