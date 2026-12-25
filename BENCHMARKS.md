# Seabed Benchmarks

Seabed cuts desktop automation latency **without changing or fine-tuning the underlying model**. The primary controlled benchmark suite runs on **one single API configuration**: `gemini-3.1-flash-lite-preview` (`temperature=0.0`, `thinking_level=MINIMAL`, committed under `results/live/`), paired with real live Windows 11 voice testing across **38 interactive sessions**.

![Single-API Same-Model Ablation: Gemini 3.1-flash-lite-preview](docs/assets/benchmark_overview.png)

## Quick Glossary

- **`R0 -> R7`**: Cumulative optimization ladder holding the exact same model constant. `R0` is a naive cold-HTTP, `720p` PNG, verbose JSON baseline; `R7` enables every concurrency and safety layer.
- **`S1 -> S6`**: Controlled browser scenarios covering static click speed (`S1`), a moving target under backpressure (`S2`), an unexpected modal popup (`S3`), mid-sentence voice interruption (`S4`), 60 seconds of a blinking cursor (`S5`), and a 3-step form (`S6`).
- **`p50` / `p95`**: Median (50th percentile) and tail (95th percentile) latency in milliseconds. Lower is better.
- **Two live voice clocks**: **`post-VAD`** measures STT + turn gate + planning + execution after end-of-speech silence triggers; **`speech-end`** adds the trailing silence window (`224-640 ms`) so it captures full perceived latency.
- **Data availability**: The controlled browser suites (`results/live/`, `results/live_v2/`, `results/live_groq/`) are committed in this repository. Interactive Windows session logs (`results/desktop_sessions/`) stay local because they include raw microphone clips.

## Headline Results

### 1. Controlled Single-API Suite (`gemini-3.1-flash-lite-preview`)

| Scenario | Baseline (`R0` / naive) | Optimized (`R7`) | What changed |
| :--- | :---: | :---: | :--- |
| **`S1` Static click** (`R0 -> R7`) | `1,227.3 ms` | **`884.3 ms`** (`R4`: **`513.4 ms`**) | Persistent pool, `768px` JPEG + `LOW_RES`, compact DSL, `FrameSlot` |
| **`S1` Cost per call** (trimmed prompt v2) | `$0.000441` (`1,301` in / `77.1` out) | **`$0.000112`** (`364` in / `14.0` out) | **`-74.6%` cost** with same model |
| **`S2` Moving target** (backpressure) | `1,183.0 ms` FIFO frame age | **`3.35 ms`** (`FrameSlot`) | Single-slot latest-wins overwrite (`0.0 ms` obs wait) |
| **`S3` Modal popup takeover** | `100%` destructive clicks (`2/2`) | **`100%` rejected** (`5/5`, `0.001 ms` T1) | Window identity + `64x64` blurred ROI diff |
| **`S4` Mid-sentence voice barge-in** | No cancel fence | **`0.043 ms` cancel**, `0` orphan clicks | `ui_epoch` fence (`841.7 ms` voice-to-action p50, `n=3`) |
| **`S5` 60 s blinking cursor** | `120` calls/min (`$2.33/hr`) | **`0` calls (`$0.00/hr`)** | `160x90` blurred L1 diff gate + idle backoff |
| **`S6` 3-step form streaming** | `1,761.7 ms` 1st / `1,793.5 ms` total | **`781.5 ms` 1st (`2.25x`)** / `852.7 ms` total | Execute step 1 while steps 2 and 3 stream |

### 2. Live Windows 11 Desktop Agent (Final Build)

| Metric | Earlier Desktop Baseline | Final Build | Improvement |
| :--- | :---: | :---: | :---: |
| **Live session `post-VAD` p50** | `~2,125 ms` | **`939.8 ms`** (sub-1 s) | **`-55.8%`** |
| **Live session `speech-end` p50 / p95** | `5,797 / 11,548 ms` (full multi-step run) | **`1,466 / 2,251 ms`** | **`-74.7%` p50 / `-80.5%` p95** |
| **Local direct-dispatch (`$0` LLM)** | `~1,040-1,820 ms` (cloud LLM) | **`262-408 ms` post-VAD** (`521-961 ms` speech-end) | **`0` LLM tokens, `0` FP / `455` real utterances** |
| **Full-page UIA `READ` latency** | `5,174 ms` (`GetVisibleRanges` on 189 ranges) | **`113.4 ms`** (`DocumentRange.GetText()`) | **`45.6x` faster** |
| **Live STT p50 / Turn-gate p50** | `572.5 ms` / `483.0 ms` | **`220.1 ms`** / **`4.5 ms`** (`0` fail-opens) | Concurrent warmup + Smart Turn/Kinglet fusion |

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

- **`R3` (`768px` JPEG + `LOW_RES`)** cut input tokens **64.9%** (`1,301 -> 457`) and lowered `p95` from `2.4 s` to `0.96 s`.
- **`R4` (compact DSL)** cut output tokens **82.9%** (`82.0 -> 14.0`) and cost **66.1%** (`$0.000443 -> $0.000150`).
- **Local overhead at `R7`:** `0.0 ms` observation wait, `0.295 ms` CPU staleness check (`0.363 ms` `p95`), and `5.523 ms` click execution (`100%` hit rate, `6.59 px` mean error). Over `90%` of remaining time is cloud API TTFT.
- **Trimmed prompt v2 (`results/live_v2/s1_ab_v2.jsonl`, `n=8`):** lowered `R0 -> R7` from `1,189.9 ms` (`$0.000441`) to `887.4 ms` (`$0.000112`, **`-74.6%` cost**).

## Retired & Secondary Endpoints (Not Used in Final Ablation or Default Stack)

Only `gemini-3.1-flash-lite-preview` carries the full `R0 -> R7` and `S2 -> S6` single-API ablation study, and only `groq/qwen/qwen3.8-27b` (with `openai/gpt-oss-120b` / `gemini-3.5-flash-lite` failover) is used in the active Windows desktop build. The earlier endpoints below are recorded strictly to explain why they were retired and are **not in use** as primary targets:

| Endpoint | Current Status | Result | Why Retired or Scoped |
| :--- | :--- | :--- | :--- |
| **`isoquant/deepseek-v4.1-flash`** | **Not in use** (retired; local logs excluded from Git) | `R0=4,033.5 ms` -> `R7=2,043.0 ms` (`-49.3%`) | Early Windows testbed; retired completely because its `1.4-2.0 s` TTFT floor made sub-1 s desktop turns impossible. |
| **`gemini-3.5-flash-lite`** (ablation) | **Not in use for `R0 -> R7`** (archived under `results/live_gemini35_archive/`; retained only as a live vision failover) | `R0=2,838 ms`, `R5=790.5 ms`, `R7=3,302.3 ms` | Replaced by `gemini-3.1-flash-lite-preview` for the `R0 -> R7` benchmark after intermittent API `503`s and 3 s tail stalls during `R7`. |
| **`groq/qwen/qwen3.8-27b`** | Active desktop planner & secondary `S1` check (`results/live_groq/`, `n=5`) | `R0=664.4 ms` (`0/5` hit) -> `R7=529.2 ms` (`5/5` hit, `p95=700.5 ms`) | Confirmed `R7` generalizes to a second API; runs over HTTP/1.1 + `TCP_NODELAY` because Python `h2` ran 4x-7x slower through Cloudflare. |

## Live Windows Desktop Testing Progression (38 Sessions)

Tested on a Windows 11 laptop (`Intel Core 5 210H`, `15.7 GB RAM`, CPU-only, headset/array mic) on real desktop tasks (opening and focusing apps, reading web articles into Notepad, minimizing windows, compound calculations, live barge-in, adversarial safety prompts, and voice exit). Raw logs and WAV clips remain local for privacy.

| Stage | Cmds | Speech-End p50 / p95 | Post-VAD p50 | STT p50 | 1st LLM p50 | Turn Gate / Notes |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **1. Initial voice baseline** | 18 | `2,605 ms` / - | `2,125 ms` | `572.5 ms` | `1,481 ms` | Whisper REST + early planner; vision p50 `841 ms`. |
| **2. First neural gate + Groq** | 16 | `1,208 ms` / - | `726 ms` | `215.4 ms` | `387 ms` | Moved to Groq `qwen/qwen3.8-27b` + Gemini Live STT; exposed Notepad typing overrun. |
| **3. Multi-step stress baseline** | 15 | `5,797 / 11,548 ms` | - | - | - | Full article-to-Notepad + window-switch suite before Phase 1-3 upgrades (`8`-step copy, `5 s` vision escalations). |
| **4. Dual STA + Smart Turn + Event bus** | 7 | `1,850 / 2,190 ms` | `1,368.5 ms` | `317.0 ms` | `587 ms` | `7/7` (`100%`) clean run: `0` HTTP 429, `0` fail-opens, `0` auto-vision; 2-step `READ -> CLIP`, 1-step Notepad paste. |
| **5. Noisy-room stress + Phase 3a** | 26 | `2,721 / 4,550 ms` | `2,264.6 ms` | `715.2 ms` | `495 ms` | First live `[LOCAL-DIRECT]` (`exec=8 ms`, `$0` LLM); `0` false positives under heavy Hindi/room noise; exposed Silero proximity & STT hedge gap. |
| **6. Final build (Groq primary)** | 17 | **`1,466 / 2,251 ms`** | **`939.8 ms`** | **`220.1 ms`** | **`411 ms`** | **Sub-1 s post-VAD median** (`-74.7%` speech-end vs Stage 3); `4.5 ms` turn-gate p50; `0` background noise floods; `[LOCAL-DIRECT]` at `304-322 ms` post-VAD (`805-846 ms` speech-end). |
| **7. Final build (live 429 failover)** | 17 | `2,614 / 6,096 ms` | `2,126.2 ms` | **`200.4 ms`** | `1,585 ms` | Groq free-tier 429 burst failed over cleanly to `gemini-3.5-flash-lite` (`16/17` ok/quit, `0` crashes, `0` fail-opens) while 3 `[LOCAL-DIRECT]` turns hit **`262.1 ms`**, `317.1 ms`, and `407.9 ms` post-VAD (`521.0 ms` fastest speech-end, `$0`). |

---

## Appendix: Component Benchmarks

### 1. Local Direct-Dispatch Micro-Policy (`src/direct_dispatch.py`)

Trained with `scripts/train_direct_dispatch_head.py` (pure-NumPy L2-regularized multinomial softmax over Kinglet's frozen 384-dim embeddings, `6,632` bytes `.npz`, `884 ms` training time, zero PyTorch, zero-leakage cosine filter `sim <= 0.86` dropping 47 overlapping train rows):

| Evaluation | Dataset | Precision | False Positives | Latency & Cost |
| :--- | :--- | :---: | :---: | :--- |
| Unseen holdout (unseen apps + negations + window ops + questions + compound) | `n = 54` (`max_train_holdout_sim = 0.8594`) | **`100.0%`** (`14/14` TP, `70%` recall at `th=0.72`) | **`0 / 34`** (`max defer prob = 0.5044`) | `<0.1 ms` head + `~2 ms` Kinglet |
| Offline replay over all recorded live transcripts (with Brave, Notepad, Calculator, Edge, Antigravity open) | `n = 455` real utterances | **`100.0%`** (`39` local dispatches) | **`0 / 455`** | `$0.00` LLM (`0` tokens) |
| Live Windows execution (`Open Edge browser.`, `Open calculator.`, `Close Seabed.`) | Final build live runs (`5` turns) | **`100.0%`** | **`0`** | **`262.1-407.9 ms`** post-VAD (**`521.0-961.2 ms`** speech-end) |

Raw Kinglet cosine scores alone cannot safely dispatch locally (`"Never close Seabed."` scored `0.9975` on `sys:quit`, and `"Minimize Brave browser."` scored `0.9578` on `app:Brave`). Requiring dual consensus with the calibrated safety head plus equivalent `app:*`/`win:*` probability aggregation eliminated every adversarial false positive while restoring local dispatch for already-open apps (`"Switch to Brave browser."`: `0.622 + 0.378 -> 1.000`).

### 2. Acoustic Prosody (`SmartTurnONNX`) & Near-Field VAD Replay

- **`smart-turn-v3.2-cpu.onnx` (`8.28 MiB`, pure-NumPy 80-bin Slaney log-mel):** calibrated on 37 real completed WAV clips (`p50 = 0.967`, `35/37 >= 0.50`) vs 24 artificially 50%-truncated cutoffs (`2/24` false-fast at `th = 0.95`, `20/37` fast `224 ms` endpoints), running in **`26.5 ms` p50 CPU**.
- **Near-field Silero hybrid VAD chunk-by-chunk WAV replay:**
  - Clean desktop session (`7` clips): **`7/7` (`100%`)** real commands preserved.
  - Heavy-noise desktop session (`26` clips): blocked **`5/5`** quiet room noise/hallucination clips before STT, caught distant Hindi Whisper hallucinations acoustically, and cut background-chatter tail stretches by **`45-58%`** (`2.69 s -> 1.18 s`, `8.90 s -> 4.19 s`, `11.2 s -> 4.74 s`).

### 3. Speech-to-Text Comparison (48 Recorded Microphone Clips, `153.57 s`)

Local engines were capped at 2 CPU threads; proxy WER compares local transcripts against logged cloud transcripts (`n = 40`, not human reference text). `moonshine:small-streaming-en`, `faster-whisper small`, and `Earlybird-29M` are **not used in the active live pipeline**; they are listed below solely as offline evaluation evidence showing why Seabed runs Gemini Live + `0.65 s` Groq Whisper Turbo hedge (+ `faster-whisper base.en` offline fallback).

| Engine | Load (ms) | Disk / RSS (MiB) | p50 (ms) | RTF | Proxy WER | Status & Verdict |
| :--- | ---: | ---: | ---: | ---: | ---: | :--- |
| **Gemini Live (`gemini-transcribe-live-1`)** | - | 0 / - | **220.1-294.6** | 0.090 | ref | **Active primary STT** (`9/10` on strict `"Antigravity"` recognition) |
| **Groq `whisper-large-v3-turbo`** (`n = 7`) | - | 0 / - | 509.8 | 0.233 | ref | **Active `0.65 s` parallel tail-hedge** (`~250-510 ms`) |
| **`faster-whisper base.en`** (Seabed prompt) | 5,546.9 | 140.9 / 326.4 | 991.5 | 0.347 | 0.347 | **Active offline fallback** (`"Seabed"` `0/3 -> 2/3` when cloud STT is unavailable) |
| [`moonshine:small-streaming-en`](https://github.com/moonshine-ai/moonshine) | 884.7 | 135.9 / 356.2 | 241.2 | 0.096 | 0.344 | **Not in use (dropped):** burned 356 MiB RAM and misheard Indian-English app names in live tests |
| `faster-whisper small` (`en`) | 2,502.4 | 463.7 / 702.7 | 2,844.0 | 0.893 | **0.306** | **Not in use (too slow):** `2.8 s` median latency (`5.4 s` with `auto` lang) exceeded live budget |
| [Earlybird-29M](https://arxiv.org/abs/2611.14421) (4-bit) | 5,977.6 | 16.8 / 617.5 | 135.5 | 0.054 | **0.519** | **Not in use (rejected):** garbled action verbs and app names (`"extract"` `0/3`, `"notepad"` `0/4`) |

### 4. Local Turn Gate (`scripts/eval_kinglet_gate.py`)

Evaluated on the quantized INT8 ONNX export (`55.75 MiB`, `max_abs_diff = 0.0463` vs FP32) of [Kinglet-2B](https://huggingface.co/sahilmahendrakar/Kinglet-2B):

| Evaluation | Before Normalization | After OS Primitives & Normalization |
| :--- | :---: | :---: |
| Curated prefix suite (`not_yet < 0.50`, `n = 54`) | `43/54` (`79.6%`) | **`49/54` (`90.7%`)** |
| False-early triggers on incomplete clauses (`n = 22`) | **`0/22`** | **`0/22`** |
| Fast-dispatch (`p >= 0.80`, `not_yet <= 0.18`) | `16/32` (`50.0%`) | **`22/32` (`68.8%`)** |
| Real command replay (`n = 120` recorded transcripts) | `28/120` (`23.3%`) | **`47/120` (`39.2%`)** |

On an unseen 26-item paraphrase holdout with zero label overlap, the frozen macOS checkpoint (`chose_wait_share = 0.763`) scored `16/26` (`61.5%`) complete and `13/26` (`50.0%`) exact route, safely deferring unmatched commands (`"Scroll down a bit."`, `"Mute the speakers"`) to `gemini-decision-2` while `SmartTurnONNX` prevents those false-holds from stretching VAD silence.

### 5. Image Encoding & Local CPU Micro-Timings (`results/live/tradeoffs.json`)

| Operation | n | Size / Detail | p50 | p95 |
| :--- | ---: | :--- | ---: | ---: |
| `1280x720 PNG` (`R0` baseline) | 25 | `174.08 KB` (~`1,194` tok) | 14.81 ms | - |
| `768x768 WebP Q72` | 25 | `9.45 KB` (~`1,145` tok) | 42.79 ms | - |
| **`768x768 JPEG Q72 + LOW_RES` (`R3-R7`)** | 25 | **`25.95 KB` (~`312` tok)** | **2.63 ms** | - |
| Direct CDP screenshot / `aiortc` VP8 loopback | 30 / 40 | `768x768` | 26.22 ms / 6.83 ms | 27.83 ms / 7.63 ms |
| `FrameDiffGate` (`160x90` blur + L1) | 200 | ignores 2 px blinking caret | 1.62 ms | 3.68 ms |
| `safety_guard` window + `64x64` ROI check | 200 | pre-click freshness fence | 0.060 ms | 0.113 ms |
| Silero ONNX VAD (`32 ms` chunk) | 112 | `2.1 MiB` ONNX | 0.365 ms | 0.674 ms |
| `SmartTurnONNX` acoustic turn check | 37 | `8.3 MiB` ONNX | 26.5 ms | - |
| `DocumentRange.GetText()` full-page `READ` | live | 1,200 chars on Electron/Chromium | 113.4 ms | - |

## References

- Shukla, A. *Kairo* (`kairo-embed-web-gate` routing reference): <https://github.com/adarshshukla4312/Kairo>
- Mahendrakar, S. *Kinglet / OpenDive*: <https://www.sahilmahendrakar.com/writings/kinglet> | <https://huggingface.co/sahilmahendrakar/Kinglet-2B>
- Mahendrakar, S. (2026). *Earlybird: Predictive Streaming Speech Recognition in 29M Parameters* (`arXiv:2611.14421`): <https://arxiv.org/abs/2611.14421>
- Pipecat AI. *Smart Turn v3*: <https://github.com/pipecat-ai/smart-turn>
- Silero Team. *Silero VAD*: <https://github.com/snakers4/silero-vad>
- Moonshine AI. *Moonshine Voice*: <https://github.com/moonshine-ai/moonshine>
- Sentence Transformers. *`all-MiniLM-L6-v2`*: <https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2>
- Dean, J. & Barroso, L. A. (2013). *The Tail at Scale*, CACM 56(2): 74-80.
