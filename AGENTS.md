# Seabed Engineering Strategy

## Mandatory Improvement Loop
1. **Record & quantify everything by default:** Every live run writes correlated, gitignored artifacts under `results/desktop_sessions/` sharing one `session_id` (`YYYYMMDD_HHMMSS`):
   - `session_<id>.jsonl` — per-command `PhaseTrace` (VAD, STT + Whisper confidence, obs, settle, LLM, vision, exec, E2E, tokens, cost, outcome).
   - `traces_<id>.jsonl` — per-step `StepTrace` for every model/tool call inside single- and multi-step runs (including HTTP 429/5xx failovers, prompts, raw outputs, tool outputs, and escalation flags).
   - `audio_<id>/manifest.jsonl` + WAV clips — 16 kHz mono PCM16 recordings for accepted, barge-in, rejected, busy-dropped, and empty-STT utterances (disable only with `--no-record-audio`).
2. **Test cleanly:** Verify offline unit/replay checks plus targeted live regressions before handing off. Never waste daily free-tier STT quota on synthetic tests.
3. **Review & attribute:** Run `.\.venv\Scripts\python.exe -m src.session_review` (latest session or pass a session ID) and inspect real WAV clips when STT/VAD is involved. Pinpoint **what** went wrong and **where** (VAD, STT, UIA grounding, prompt/model, transport, failover, or execution).
4. **Fix from the root (zero duct tape):** Never add regex command routers, hardcoded app/site/video tables, phonetic typo tables, or one-off phrase workarounds. Fix the general architectural root cause.

## Hard Constraints
- App name is strictly **Seabed** (do not introduce `Skydive` references in `src/`).
- Keep `.env`, `/results/desktop_sessions/`, and `/results/live_isoquant/` ignored in Git; never print secrets or commit/push unless asked.
