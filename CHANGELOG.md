# Changelog

All incremental local versions tracked by `src/versioning.py`.

## v1.1.0 (2026-12-23)
- **Parent:** `v1.0.0`
- **Summary:** Rebrand project to Seabed and add cross-platform Playwright browser auto-detection
- **Delta:** +0 added, ~14 modified, -0 removed

## v1.0.0 (2026-12-22)
- **Parent:** `v0.3.0`
- **Summary:** v1.0.0: Verified live dual-provider benchmarks (Groq R7 529ms p50 / 701ms p95; Gemini 3.1 R0-R7 ablation + 60s idle /bin/bash + barge-in 0.043ms), charts, demo dashboard/HUD/video & README
- **Delta:** +1 added, ~6 modified, -0 removed
- **Metrics:** `r0_p50_ms=1227.298`, `r7_p50_ms=884.344`, `r7_p95_ms=1973.784`, `r7_voice_p50_ms=841.72`, `speedup_x=1.39`, `latency_reduction_pct=27.9`, `s1_click_accuracy_pct=100.0`, `s3_stale_rejection_pct=100.0`, `s4_bargein_cancel_p50_ms=0.043`, `s4_orphan_clicks=0`, `s5_idle_calls=0`, `s5_idle_cost_per_hr=0.0`

## v0.3.0 (2026-12-22)
- **Parent:** `v0.2.0`
- **Summary:** Phase 5: Fix barge-in multi-clause WAV streaming, mock target order, canonical intent, and dry-run verified
- **Delta:** +3 added, ~5 modified, -0 removed

## v0.2.0 (2026-12-22)
- **Parent:** `v0.1.0`
- **Summary:** Phase 4-5: Staleness guard, Silero VAD + Moonshine v2 barge-in fence, 4-loop R1-R7 engine, benchmark harness & chart analyzer
- **Delta:** +8 added, ~1 modified, -0 removed

## v0.1.0 (2026-12-22)
- **Summary:** Phase 1-3: Scaffold, local versioning, S1-S6 testbed, core modules, native Gemini SSE, WebRTC bridge & R0 baseline
- **Delta:** +23 added, ~0 modified, -0 removed

