# Seabed — Sub-Second Concurrent Computer-Use AI Agent

Seabed is a sub-second concurrent computer-use AI agent that continuously observes the screen, listens to voice input locally, and executes UI actions with real-time safety guards. By decoupling perception, audio barge-in, streaming inference, and guarded execution into four concurrent loops, Seabed eliminates sequential bottlenecks without modifying the underlying vision-language model.

![Live Cross-Provider Comparison](results/live/charts/provider_comparison.png)

## Benchmark Results

All measurements run against live provider APIs using the same 4-loop concurrent architecture (`observe`, `listen`, `infer`, `execute`), unthrottled baseline execution, and identical `temperature=0` / minimal reasoning settings across configurations:

| Live Benchmark | Provider & Pinned Model | Baseline p50 | Optimized p50 | Optimized p95 | Accuracy / Safety | Speedup |
| :--- | :--- | ---: | ---: | ---: | :--- | ---: |
| **`S1` Static Target (Full Stack)** | **Groq `qwen/qwen3.8-27b`** | `664.4 ms` (`0/5` hit) | **`529.2 ms`** | **`700.5 ms`** | **`100%` (5/5 hit, 29–35 px err)** | **`1.26×` (`-20.3%`)** |
| **`S6` 3-Step Form (Full Stack)** | **Gemini `gemini-3.1-flash-lite-preview`** | `1,761.7 ms` | **`781.5 ms` (1st)** | `922.3 ms` | **`100%` (5/5 verified)** | **`2.25×` (`-55.6%`)** |
| **`S4` Barge-In (Live WAV)** | **Gemini `gemini-3.1-flash-lite-preview`** | — | **`527.1 ms` glass** | `702.6 ms` | **`0.043 ms` cancel, `0` orphans** | Local Silero VAD + Moonshine v2 |
| **`S1` Ablation (`R4` Action DSL)** | **Gemini `gemini-3.1-flash-lite-preview`** | `1,227.3 ms` | **`513.4 ms`** | `2,090.7 ms` | **`100%` (5/5 hit, 5 px err)** | **`2.39×` (`-58.2%`)** |
| **`S1` Ablation (`R7` Full Stack)** | **Gemini `gemini-3.1-flash-lite-preview`** | `1,227.3 ms` | `884.3 ms` (`509.9` min) | `1,973.8 ms` | **`100%` (17/17 hit, 3.2 px err)** | **`1.39×` (`-27.9%`)** |
| **`S3` Modal Interrupt (Full Stack)** | **Gemini `gemini-3.1-flash-lite-preview`** | `100%` destructive | **`0.001 ms` T1** | `0.002 ms` | **`100%` (5/5 stale aborted)** | Eliminates misclicks |
| **`S5` 60s Idle Burn (Full Stack)** | **Local 4-layer gate (blinking caret)** | `$2.33/hr` (2 FPS) | **`0` API calls** | — | **`$0.00/hr` idle burn** | **`100%` savings** |

> **Latency Breakdown & TTFT Floor:** Trimming the system prompt (`results/live_v2/`) cut input tokens **`1,301 → 364` (`-72.0%`)**, and background `FrameSlot` reuse cut pre-click staleness checks **`37.7 ms → 2.6–3.6 ms` (`12×`)**. Non-LLM overhead is **only `~8–10 ms` total** (`0.0 ms` capture/encode + `2.6 ms` staleness + `5.5 ms` exec). On `gemini-3.1-flash-lite-preview`, `~800 ms` TTFT accounts for **`>92%` of total latency**; on Groq `qwen/qwen3.8-27b` (`~406 ms` TTFT), the same full stack reaches **`529.2 ms` p50 and `700.5 ms` p95** (`474.5 ms` min).

---

## Architecture: 4 Decoupled Concurrent Loops

```mermaid
flowchart LR
    subgraph Perception["observe() — Background 30 FPS"]
        CAP["Capture (CDP / dxcam / mss / WebRTC)"] --> DIFF["160×90 Blurred L1 Diff Gate\n(1.62ms, <1.5% skips idle)"]
        DIFF --> ENC["Pre-Encode 768×768 JPEG Q72\n(2.66ms off voice clock)"]
        ENC --> SLOT["Atomic FrameSlot\n(latest-wins overwrite)"]
    end
    subgraph Audio["listen() — Local CPU (0ms RTT)"]
        MIC["16kHz PCM Audio"] --> VAD["Silero VAD ONNX\n(0.36ms / 32ms chunk)"]
        VAD --> STT["Moonshine v2 Streaming\n(4-16ms partial poll)"]
        STT --> FENCE["ui_epoch Barge-In Fence\n(0.04ms cancel + queue drain)"]
    end
    subgraph Inference["infer() — Persistent HTTP/2 SSE"]
        SLOT --> VLM["Pinned VLM Stream\n(Static prefix + DSL)"]
        FENCE -. "CancelledError\naclose()" .-> VLM
        VLM --> PARSE["LineParser.feed()\n(emits on '\\n')"]
    end
    subgraph Execution["execute() — Guarded Dispatch"]
        PARSE --> Q["Bounded Queue (max=16)"]
        Q --> CHK["Epoch Fence + T1 Window/Modal\n+ T2 64×64 ROI Blur MAD (>12)"]
        CHK --> ACT["Executor\n(Playwright / xdotool / Win32 SendInput)"]
    end
```

### Core Concurrency & Safety Mechanisms

1. **Backpressure (`30 FPS` capture vs `~2 FPS` model):**
   - Lock-free single-slot `FrameSlot` ([`src/perception.py`](src/perception.py)) atomically overwrites intermediate frames instead of queuing into a FIFO.
   - Pre-encodes `768×768 Q72 RGB JPEG` off the voice clock → `t_capture + t_encode = 0.0 ms` on the critical path.
   - Measured `S2_moving_button`: **`FIFO_QUEUE` frame age `557–1,809 ms` vs `FrameSlot` `3.1–3.6 ms`**.
2. **UI Changes Mid-Generation (Stale Coordinates):**
   - Pre-click 2-tier (+ optional Tier 3) freshness guard ([`src/safety_guard.py`](src/safety_guard.py)):
     - **Tier 1 (`0.001–0.002 ms`):** active window / modal identity check.
     - **Tier 2 (`0.06 ms` CPU, `0.15 ms` p99):** `64×64` `3×3`-Gaussian-blurred ROI L1 MAD (`> 12/255` aborts; blinking text carets blur out cleanly with `0%` false abort).
     - **Tier 3 (optional):** timeout-bounded point DOM / accessibility label check.
   - Measured `S3_modal_interrupt`: **`100%` stale-click rejection (`5/5`)** vs **`100%` destructive clicks on the unguarded baseline**.
3. **Mid-Sentence Instruction Changes (Barge-In):**
   - Local **Silero VAD ONNX** (`0.36 ms/chunk`, 2-chunk debounce) + **Moonshine v2 Streaming ONNX** (`4–16 ms` partial updates, `$0` local CPU).
   - On barge-in (`"Click the blue button... wait, cancel, click green"`), atomically increments `ui_epoch`, cancels the in-flight HTTP/2 SSE stream (`aclose()`), drains `action_queue`, and releases any held modifier keys inside `try ... finally`.
   - Measured `S4_barge_in`: **`0.043 ms` p50 cancel (`0.049 ms` max), `0` orphan clicks, `100%` GREEN hit**.
4. **Continuous Awareness Without Idle API Spend:**
   - 4-layer local gate: focus/modal hook → `160×90` blurred L1 diff gate (`<1.5%` changed pixels ignored; blinking caret max diff ratio was `0.00007` = `0.007%`) → Silero VAD gate → idle exponential backoff (`0.5s → 1s → 2s → 5s`).
   - Static byte-identical prefix discipline (zero timestamps/UUIDs in system prompt) + pruned text-only history.
   - Measured `S5_idle_burn` (60 s blinking cursor): **`0` LLM calls (`$0.00/hr`)** vs naive 2 FPS polling (`$2.33/hr`).

---

## Charts & Empirical Findings

### Cumulative Ablation Study (Configurations `R0` → `R7`, `gemini-3.1-flash-lite-preview`)
![Ablation p50 and p95](results/live/charts/ablation_p50_p95.png)

| Config | Optimization Added | p50 (ms) | p95 (ms) | TTFT p50 | Obs p50 | Tokens (in/out) | Hit % | Err px |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **R0** | Cold conn, 1280×720 PNG, verbose JSON, wait full | `1227.3` | `2060.0` | `1091.4` | `78.0` | `1301 / 79` | `100%` | `1.0` |
| **R1** | + Persistent HTTP/2, `TCP_NODELAY`, warmup | `1386.8` | `3104.4` | `1293.5` | `82.1` | `1301 / 78` | `100%` | `1.0` |
| **R2** | + Static prefix cache & pruned history | `1184.2` | `2403.5` | `1103.4` | `74.1` | `1301 / 78` | `100%` | `1.0` |
| **R3** | + `768×768 Q72 JPEG` + `MEDIA_RESOLUTION_LOW` | `869.4` | `964.8` | `815.0` | `45.8` | **`457 / 82`** | `100%` | `4.1` |
| **R4** | + Compact Line-Oriented Action DSL | **`513.4`** | `2090.7` | **`462.2`** | `42.0` | `515 / 14` | `100%` | `5.0` |
| **R5** | + Incremental `\n` Streaming Execution | **`678.1`** | `1862.2` | `540.5` | `42.3` | `515 / 14` | `100%` | `5.0` |
| **R6** | + `FrameSlot` overwrite, pre-encode & idle gate | `1057.5` | `1947.4` | `999.1` | **`0.0`** | `515 / 14` | `100%` | `5.7` |
| **R7** | + `ui_epoch` barge-in, speculative STT & ROI guard | `884.3` | `1973.8` | `801.5` | **`0.0`** | `515 / 14` *(trimmed prompt: `364`)* | **`100%`** | `3.2` |

### Stage-by-Stage Waterfall (`p50`)
![Waterfall](results/live/charts/waterfall.png)

### Concurrency, Safety & Barge-In Verification
![Hard Problems](results/live/charts/hard_problems.png)

### Continuous Awareness Idle Burn (`S5`, 60 s)
![Idle Burn](results/live/charts/idle_burn.png)

### Measured Architectural Trade-Offs
![Tradeoffs](results/live/charts/tradeoffs.png)

| Trade-Off Dimension | Measured Behavior | Design Decision |
| :--- | :--- | :--- |
| **Image Format** | `1280×720 PNG`: `174.1 KB`, `15.0 ms` • `768×768 WebP Q72`: `9.5 KB`, **`43.1 ms`** • `768×768 JPEG Q72`: **`26.0 KB`, `2.66 ms`** | **JPEG Q72** wins overwhelmingly (`5.6×` faster than PNG, **`16×` faster than WebP**). |
| **Tokenization across VLMs** | `768×768` + `LOW_RES` **cut** Gemini tokens `1301 → 364 (-72%)`, yet **raised** Groq Qwen3.8 tokens `1022 → 1442 (+41%)` | Dynamic ViT patching varies per provider; tune resolution per backend. |
| **Streaming vs Non-Streaming** | On 1-line `S1`, non-streaming `R4` (`513 ms`) beat SSE `R5` (`678 ms`) slightly; on 3-step `S6`, SSE `R7` fired Step 1 at **`782 ms` vs `1,762 ms`** | Keep SSE streaming on multi-step planners to overlap execution with decode tail. |
| **Capture Transport** | `aiortc` WebRTC VP8 loopback: **`6.4–6.8 ms` p50** (`7.4 ms` p95) vs Direct CDP screenshot: **`26.2 ms` p50** | WebRTC bridge is included (`src/webrtc_bridge.py`) for remote streaming; direct local capture avoids ICE/DTLS setup when co-located. |
| **Local vs Cloud STT** | Silero VAD: **`0.36 ms`/chunk** • Moonshine v2 partial poll: **`4–16 ms`**, final: **`314 ms`**, `$0` RTT | Local ONNX STT beats cloud RTT for instant barge-in cancellation at `$0`. |
| **Tail Latency / Provider Stability** | `gemini-3.5-flash-lite` hit `503` & 3 s mid-stream stalls (`3,302 ms` p50 under burst); `gemini-3.1-flash-lite-preview` stayed stable (`884 ms` p50, `100%` hit); Groq `qwen/qwen3.8-27b` hit **`529 ms` p50 / `701 ms` p95** | Track `p50`/`p95`/`p99` tail latency across runs; high-variance provider runs are archived in `results/live_gemini35_archive/`. |

---

## Incremental Local Versioning System (`src/versioning.py`)

Seabed includes a content-addressed incremental versioning engine under `.versions/` that deduplicates unchanged file blobs via SHA-256 + zlib, stores unified `delta.patch` diffs, tracks linked benchmark metric deltas automatically, updates `VERSION`, `pyproject.toml`, and `CHANGELOG.md`, supports safe rollback, and optionally creates git commits & annotated tags:

```bash
make version-status     # show HEAD version & uncommitted file deltas
make version-log        # list all snapshots, diffs & linked metric deltas
python -m src.versioning diff v0.1.0 v0.4.0
python -m src.versioning bump --part minor -m "Optimize prompt tokens" --metrics results/live/summary.json --commit --tag
python -m src.versioning rollback 0.3.0
```

---

## Quickstart & 1-Command Reproduction

```bash
git clone https://github.com/adarshshukla4312/seabed.git && cd seabed
make setup              # creates .venv (Python 3.12), installs deps + moonshine-voice
make test               # 19/19 unit + E2E dry-run tests (S1, S3, S4, S5, S6)
make bench-dry-run      # full zero-cost dry-run using local SSE mock VLM
make dashboard          # split-screen baseline vs concurrent demo at http://127.0.0.1:8780
make record-demo        # generates results/demo_split_screen.mp4 + keyframes

# Live benchmark (bring your own GOOGLE_AI_STUDIO_API / GEMINI_API_KEY / GROQ_API_KEY)
export GOOGLE_AI_STUDIO_API=...
make bench              # runs S1-S6 + R0-R7 ablation + tradeoffs & regenerates all PNGs
```

### Repository Artifacts
- **Benchmark data:** `results/live/*.jsonl`, `results/live/summary.json`, `results/live/tradeoffs.json`, `results/live_v2/s1_ab_v2.jsonl`, `results/live_groq/s1_groq_ab.jsonl`, `results/live_gemini35_archive/`
- **Charts:** `results/live/charts/{ablation_p50_p95,waterfall,cdf,hard_problems,idle_burn,tradeoffs,provider_comparison}.png`
- **Split-Screen Demo Video:** `results/demo_split_screen.mp4` + `demo/web_dashboard.py` + `demo/hud_overlay.py`
- **Local Version Ledger:** `VERSION`, `CHANGELOG.md`, `.versions/manifest.json`, `.versions/snapshots/*`
