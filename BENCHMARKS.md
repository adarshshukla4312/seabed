# Seabed Benchmarks

Seabed cuts desktop automation latency **without changing or fine-tuning the underlying model**. To keep every comparison clean and reproducible, the main benchmark suite runs on **one single API configuration**: `gemini-3.1-flash-lite-preview` (`temperature=0.0`, `thinking_level=MINIMAL`, committed under `results/live/`).

![Single-API Same-Model Ablation: Gemini 3.1-flash-lite-preview](docs/assets/benchmark_overview.png)

## Quick Glossary

- **`R0 -> R7`**: Cumulative optimization steps holding the exact same model constant. `R0` is a naive cold-HTTP, `720p` PNG, verbose JSON baseline; `R7` adds every concurrency and safety optimization.
- **`S1 -> S6`**: Controlled browser benchmark scenarios covering static click speed (`S1`), a moving target under backpressure (`S2`), an unexpected modal popup (`S3`), mid-sentence voice interruption (`S4`), 60 seconds of a blinking cursor (`S5`), and a 3-step form (`S6`).
- **`p50` / `p95`**: Median (50th percentile) and tail (95th percentile) latency in milliseconds. Lower is better.
- **`TTFT`**: Time to first token from the model API.
- **Two live voice clocks**: **`post-STT`** measures turn gate + planning + execution after speech-to-text finishes; **`speech-end`** adds the trailing silence wait (`256-640 ms`) and STT round-trip so it reflects what a user actually feels.
- **Data availability**: The complete primary suite (`results/live/`) and trimmed-prompt run (`results/live_v2/`) are committed in this repository. Interactive Windows session logs (`results/desktop_sessions/`) remain local because they contain raw microphone recordings.

## Headline Results (Single API: `gemini-3.1-flash-lite-preview`)

| Scenario | Baseline (`R0` / naive) | Optimized (`R7`) | What changed |
| :--- | :---: | :---: | :--- |
| **`S1` Static click** (`R0 -> R7`) | `1,227.3 ms` | **`884.3 ms`** (`R4`: **`513.4 ms`**) | Persistent pool, `768px` JPEG + `LOW_RES`, compact DSL, `FrameSlot` |
| **`S1` Cost per call** (trimmed prompt v2) | `$0.000441` (`1,301` in / `77.1` out) | **`$0.000112`** (`364` in / `14.0` out) | **`-74.6%` cost** with same model |
| **`S2` Moving target** (backpressure) | `1,183.0 ms` FIFO frame age | **`3.35 ms`** (`FrameSlot`) | Single-slot latest-wins overwrite (`0.0 ms` obs wait) |
| **`S3` Modal popup takeover** | `100%` destructive clicks (`2/2`) | **`100%` rejected** (`5/5`, `0.001 ms` T1) | Window identity + `64x64` blurred ROI diff |
| **`S4` Mid-sentence voice barge-in** | No cancel fence | **`0.043 ms` cancel**, `0` orphan clicks | `ui_epoch` fence (`841.7 ms` voice-to-action p50, `n=3`) |
| **`S5` 60 s blinking cursor** | `120` calls/min (`$2.33/hr`) | **`0` calls (`$0.00/hr`)** | `160x90` blurred L1 diff gate + idle backoff |
| **`S6` 3-step form streaming** | `1,761.7 ms` 1st / `1,793.5 ms` total | **`781.5 ms` 1st (`2.25x`)** / `852.7 ms` total | Execute step 1 while steps 2 and 3 stream |

## Cumulative Same-Model Ablation (`S1`, `gemini-3.1-flash-lite-preview`)

Measured in headless Linux Chrome (`results/live/summary.json`):

| Rung | Change Added | n | p50 (ms) | p95 (ms) | TTFT p50 | Obs p50 | Tok (In / Out) | Cost / Call |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `R0` | Cold HTTP, `720p` PNG, verbose JSON | 16 | 1,227.3 | 2,065.6 | 1,091.4 | 78.0 | 1,301 / 78.6 | $0.000443 |
| `R1` | Persistent connection pool + warmup | 5 | 1,386.8 | 3,104.4 | 1,293.5 | 82.1 | 1,301 / 78.2 | $0.000443 |
| `R2` | Static prompt prefix + text-only history | 5 | 1,184.2 | 2,405.6 | 1,103.4 | 74.1 | 1,301 / 78.4 | $0.000443 |
| `R3` | `768x768` JPEG Q72 + `MEDIA_RESOLUTION_LOW` | 5 | 869.4 | 964.8 | 815.0 | 45.8 | **457** / 82.0 | $0.000237 |
| `R4` | Compact line-based DSL | 5 | **513.4** | 2,090.7 | 462.2 | 42.0 | 515 / **14.0** | **$0.000150** |
| `R5` | Incremental `\n` streaming parser | 5 | 678.1 | 1,862.2 | 540.5 | 42.3 | 515 / 14.0 | $0.000150 |
| `R6` | Background `FrameSlot` + pre-encode | 5 | 1,057.5 | 1,947.4 | 999.1 | **0.0** | 515 / 14.0 | $0.000150 |
| `R7` | `ui_epoch` barge-in + ROI freshness guard | 17 | **884.3** | 1,973.8 | 801.5 | **0.0** | 515 / 14.0 | $0.000150 |

**Key findings:**
- **`R3` (`768px` JPEG + `LOW_RES`)** cut input tokens **64.9%** (`1,301 -> 457`) and lowered `p95` from `2.4 s` to `0.96 s`.
- **`R4` (compact DSL)** cut output tokens **82.9%** (`82.0 -> 14.0`) and cost **66.1%** (`$0.000443 -> $0.000150`).
- **Local overhead at `R7` is negligible:** `0.0 ms` observation wait, `0.295 ms` CPU staleness check (`0.363 ms` `p95`), and `5.523 ms` click execution (`100%` hit rate, `6.59 px` mean error). Over `90%` of remaining latency is cloud API TTFT.
- **Trimmed prompt v2 (`results/live_v2/s1_ab_v2.jsonl`, `n=8`):** cut `R0 -> R7` from `1,189.9 ms` (`1,301 / 77.1` tok, `$0.000441`) to `887.4 ms` (`364 / 14.0` tok, `$0.000112`, **`-74.6%` cost**).

## Secondary Check & Removed Providers

Only `gemini-3.1-flash-lite-preview` carries the full `R0 -> R7` and `S2 -> S6` study. Three other endpoints were tested briefly during development:

| Endpoint | Status | Result | When & Why Changed |
| :--- | :--- | :--- | :--- |
| **`gemini-3.5-flash-lite`** | Archived (`results/live_gemini35_archive/`) | `R0=2,838 ms`, `R5=790.5 ms`, `R7=3,302.3 ms` | First ablation target; hit API `503` and 3 s tail stalls during `R7`, so replaced by `gemini-3.1-flash-lite-preview` for clean reproducibility. |
| **`isoquant/deepseek-v4.1-flash`** | Removed (local-only, excluded from Git) | `R0=4,033.5 ms` -> `R7=2,043.0 ms` (`-49.3%`) | Tested early on Windows before moving to mainstream APIs; removed due to a `1.4-2.0 s` TTFT floor that prevented sub-1s desktop turns. |
| **`groq/qwen/qwen3.8-27b`** | Cross-provider check (`results/live_groq/`, `n=5`) | `R0=664.4 ms` (`0/5` hit) -> `R7=529.2 ms` (`5/5` hit, `p95=700.5 ms`) | One short check confirming the same `R7` stack generalizes to a second provider; uses HTTP/1.1 because Python `h2` ran 4x-7x slower via Cloudflare. |

## Live Windows Desktop Testing Progression

Across **27 interactive voice sessions** on a Windows 11 laptop (`Intel Core 5 210H`, `15.7 GB RAM`, CPU-only, headset mic), Seabed was tested on everyday tasks (opening and switching apps, reading articles into Notepad, canceling dialogs, interrupting searches mid-flight, and exiting by voice). Raw session logs and microphone clips stay local for privacy; the 8 milestones below trace how each fix improved real-world responsiveness.

*(Early runs used the removed Isoquant planner before moving to Groq `qwen/qwen3.8-27b`, with `openai/gpt-oss-120b` only as free-tier `429` failover when `qwen` hits its 100 requests/day cap. Voice transcription moved from Whisper REST to Gemini Live WebSocket STT at Milestone 2.)*

| Milestone | Cmds | Speech-End p50 | Post-STT p50 | STT p50 | 1st LLM p50 | Local Gate / Cloud Fallbacks | What the test established |
| :--- | :---: | ---: | ---: | ---: | ---: | :---: | :--- |
| **1. Initial voice baseline** | 18 | 2,604.6 ms | 2,125.3 ms | 572.5 ms | 1,481.0 ms | none | First live end-to-end voice baseline (Whisper + early endpoint; vision p50 `840.7 ms`). |
| **2. Cloud turn classifier** | 9 | 2,809.0 ms | 2,329.5 ms | 248.8 ms | 1,625.7 ms | `13` cloud (`483 ms`, `0` fail-open) | Switching to Gemini Live cut STT >2x; added cloud end-of-turn checks. |
| **3. First neural turn gate** | 11 | 4,464.4 ms | 3,980.9 ms | 737.0 ms | 1,375.1 ms | `3` local, `12` cloud (`1` fail-open) | First run with quantized [Kinglet](https://huggingface.co/sahilmahendrakar/Kinglet-2B) ONNX and [Silero VAD](https://github.com/snakers4/silero-vad) live. |
| **4. Prewarmed embedding cache** | 9 | 2,728.4 ms | 2,237.4 ms | 349.1 ms | 1,311.4 ms | `5/9` local (`3.1 ms`, `0` fail-open) | LRU cache dropped local gate time from `168-295 ms` to `2-5 ms`; caught `467 ms` barge-in race. |
| **5. Fast Groq planner** | 16 | **1,207.8 ms** | **725.9 ms** | 215.4 ms | **386.8 ms** | bypassed (branch bug) | Moved off Isoquant; `14/16` succeeded; exposed Notepad typing overrun and `elif` bug. |
| **6. Adaptive silence + paste fix** | 10 | 1,333.8 ms | 851.5 ms | 242.8 ms | 508.9 ms | **`7/10` local (`4.0 ms`, `0` fail-open)** | Fastest turn (`895 ms` speech-end, `256 ms` silence); clean Notepad paste; exposed parser drop. |
| **7. Window reuse + caption guard** | 11 | 1,639.0 ms | 1,062.2 ms | **200.4 ms** | 443.7 ms | `13` cloud (`345 ms`, `0` fail-open) | Fixed duplicate browser windows and scroll loops; exposed bare-`DONE` failover glitch. |
| **8. Final verification run** | 6 | 1,900.4 ms | 1,392.0 ms | 208.7 ms | 417.2 ms | `2` local (`2.0-2.6 ms`, `0` fail-open) | Retry guard rescued article-to-Notepad summary live; `264.6 ms` 429 failover; clean voice quit. |

---

## Appendix: Component Benchmarks

### 1. Speech-to-Text Comparison (48 Recorded Microphone Clips, `153.57 s`)

Evaluated locally against 48 real utterances captured on the Windows laptop (local engines capped at 2 CPU threads). Proxy word error rate (WER) compares local transcripts against logged cloud transcripts (`n=40`, not human-verified reference text). Real-time factor (RTF) is processing time divided by clip duration.

| Engine | Load (ms) | Disk / RSS (MiB) | p50 (ms) | RTF | Proxy WER* | Verdict |
| :--- | ---: | ---: | ---: | ---: | ---: | :--- |
| **Gemini Live (`gemini-transcribe-live-1`)** | - | 0 / - | **294.6** | 0.090 | ref | **Cloud winner** (`9/10` on strict `"Antigravity"` recognition) |
| Groq `whisper-large-v3-turbo` (`n=7`) | - | 0 / - | 509.8 | 0.233 | ref | Reliable REST fallback |
| **[`moonshine:small-streaming-en`](https://github.com/moonshine-ai/moonshine)** | **884.7** | 135.9 / 356.2 | **241.2** | 0.096 | 0.344 | **Local winner** (no PyTorch, `3/4` on `"Notepad"`, smooth partials) |
| `faster-whisper base.en` (Seabed prompt) | 5,546.9 | 140.9 / 326.4 | 991.5 | 0.347 | 0.347 | Promptable fallback (`"Seabed"` `0/3 -> 2/3`) |
| `faster-whisper small` (`en`) | 2,502.4 | 463.7 / 702.7 | 2,844.0 | 0.893 | **0.306** | Best local accuracy, too slow (`auto` lang: `5,365.6 ms`) |
| [Earlybird-29M](https://arxiv.org/abs/2611.14421) (4-bit) | 5,977.6 | 16.8 / 617.5 | 135.5 | 0.054 | **0.519** | **Rejected** (`"extract"` `0/3`, `"notepad"` `0/4`; `p95` step `231.9 ms`) |

Listening manually to 8 previously dropped clips (`7` flagged as noise, `1` returning empty text) showed all `8/8` held clear foreground speech. Replacing energy-only detection with pure-ONNX [Silero VAD](https://github.com/snakers4/silero-vad) (`0.365 ms` p50 per `32 ms` chunk) fixed those false drops.

### 2. Local Turn Gate Evaluation (`scripts/eval_kinglet_gate.py`)

Using the frozen INT8 ONNX export (`55.75 MiB`, `max_abs_diff=0.0463` vs FP32) of [Kinglet-2B](https://huggingface.co/sahilmahendrakar/Kinglet-2B)'s `all-MiniLM-L6-v2` gate, evaluated before and after adding 8 universal OS capability candidates, query/role normalization, and app-first window labels:

| Evaluation | Before | After | After Final Run |
| :--- | :---: | :---: | :---: |
| Curated prefix suite (`not_yet < 0.50`, `n=54`) | `43/54` (`79.6%`) | **`49/54` (`90.7%`)** | - |
| False-early triggers on incomplete clauses (`n=22`) | **`0/22`** | **`0/22`** | - |
| Fast-dispatch (`p >= 0.80`, `not_yet <= 0.12 / 0.18`) | `16/32` (`50.0%`) | `20/32` (`62.5%`) / **`22/32` (`68.8%`)** | - |
| Real command replay (`n=120` recorded transcripts) | `28/120` (`23.3%`) | `35/120` (`29.2%`) | **`47/120` (`39.2%`)** |

**Generalization caveat:** Two system candidates share wording with items in the curated 54-case suite (`"What did you just do"`, `"Quit Seabed"`). On an unseen 26-item paraphrase holdout (zero label overlap, run interactively and not yet checked into `scripts/eval_kinglet_gate.py`), the frozen macOS checkpoint (`chose_wait_share=0.763`) scored **`16/26` (`61.5%`)** complete and **`13/26` (`50.0%`)** exact route, holding unmatched commands (`"Scroll down a bit."`, `"Mute the speakers"`, `"Look up weather in Mumbai"`) as `@not_yet`. Those safely fall through to the cloud classifier today.

### 3. Image Encoding Trade-Offs (`n=25`, `results/live/tradeoffs.json`)

| Format | Size | Encode p50 | Est. Prompt Tokens |
| :--- | ---: | ---: | ---: |
| `1280x720 PNG` (`R0` baseline) | 174.08 KB | 14.81 ms | 1,194 |
| `768x768 WebP Q72` | 9.45 KB | 42.79 ms | 1,145 |
| **`768x768 JPEG Q72 + LOW_RES` (`R3-R7`)** | **25.95 KB** | **2.63 ms** | **312** |
| `512x512 JPEG Q72 + LOW_RES` (desktop fallback) | 14.15 KB | 1.23 ms | 312 |

`768x768 JPEG Q72` encodes **`5.6x` faster** than `720p` PNG and **`16.3x` faster** than WebP.

### 4. Local CPU Micro-Timings (`results/live/tradeoffs.json`)

| Stage | n | p50 | p95 |
| :--- | ---: | ---: | ---: |
| Direct CDP screenshot capture | 30 | 26.22 ms | 27.83 ms |
| `aiortc` WebRTC VP8 loopback (`768x768`) | 40 | 6.83 ms | 7.63 ms |
| `FrameDiffGate` (`160x90` blur + L1) | 200 | 1.62 ms | 3.68 ms |
| `safety_guard` window + `64x64` ROI check | 200 | 0.060 ms | 0.113 ms |
| Silero ONNX VAD (`32 ms` chunk) | 112 | 0.365 ms | 0.674 ms |
| Moonshine Medium offline / partial polls | 5 / 3 | 407.18 ms / 2.2-5.9 ms | 438.14 ms |

## References

- Shukla, A. *Kairo* (`kairo-embed-web-gate` routing reference): <https://github.com/adarshshukla4312/Kairo>
- Mahendrakar, S. *Kinglet / OpenDive*: <https://www.sahilmahendrakar.com/writings/kinglet> | <https://huggingface.co/sahilmahendrakar/Kinglet-2B>
- Mahendrakar, S. (2026). *Earlybird: Predictive Streaming Speech Recognition in 29M Parameters* (`arXiv:2611.14421`): <https://arxiv.org/abs/2611.14421>
- Silero Team. *Silero VAD*: <https://github.com/snakers4/silero-vad>
- Moonshine AI. *Moonshine Voice*: <https://github.com/moonshine-ai/moonshine>
- Sentence Transformers. *`all-MiniLM-L6-v2`*: <https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2>
