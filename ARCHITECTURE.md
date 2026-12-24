# Seabed Architecture

Seabed is a real-time, voice-steerable computer-use agent for Windows. Traditional desktop agents run a single blocking cycle (`capture -> send to model -> wait -> execute`), so every step waits on screenshot encoding, network round-trips, and full response generation. Seabed splits that work into **four decoupled concurrent loops** (`observe`, `listen`, `infer`, `execute`) connected by latest-wins memory slots, lightweight local neural gates, and safety checks before any mouse or keyboard event fires.

![Seabed Four Decoupled Concurrent Loops](docs/assets/architecture_4loop.png)

## At a Glance

| Loop | What it does | Why it exists | Headline impact |
| :--- | :--- | :--- | :--- |
| **`observe`** | Captures the screen (`DXGI`/`mss`, `10 FPS`) and Windows [UI Automation](https://learn.microsoft.com/en-us/windows/win32/winauto/entry-uiauto-win32) (UIA) element trees in the background | Moves screenshot capture and JPEG encoding off the voice critical path | **`0.0 ms`** wait on voice clock, **`$0.00/hr`** idle burn |
| **`listen`** | Cleans headset microphone audio, runs [Silero VAD](https://github.com/snakers4/silero-vad) + streaming speech-to-text (STT) + a local turn gate | Filters room noise, handles natural mid-sentence pauses, and skips unnecessary cloud turn checks | **`0.37 ms`** VAD chunk, **`2-5 ms`** local gate |
| **`infer`** | Streams a compact line-based command language (DSL) over structured UIA text; escalates to visual [Set-of-Mark](https://arxiv.org/abs/2310.11441) screenshots only when needed | Cuts token bloat and lets step 1 execute while step 2 is still generating | **`-20%` to `-49%`** end-to-end latency on the same model |
| **`execute`** | Verifies screen freshness, window safety, and destructive-action confirmation before calling Win32 `SendInput` and updating the HUD overlay | Stops stale clicks after UI popups, duplicate app windows, and stuck modifier keys | **`0.04 ms`** barge-in cancel, **`0`** orphan clicks |

## System Flow

```mermaid
flowchart LR
    subgraph L["Listen Loop (Local DSP + Gate)"]
        MIC(["Headset Mic<br/>WASAPI 16 kHz FIR"]) --> VAD["Silero ONNX VAD<br/>+ Streaming STT"]
        VAD --> GATE{"Turn Gate<br/>Kinglet ONNX (~3 ms)<br/>+ TurnClassifier"}
    end

    subgraph O["Observe Loop (Latest-Wins)"]
        SCR(["Screen & UIA<br/>DXGI / mss + Win32"]) --> DIFF["Diff Gate (160x90)<br/>+ JPEG Pre-Encode"]
        DIFF --> SLOTS(["FrameSlot + OSStateSlot<br/>Single-Slot Overwrite"])
    end

    subgraph P["Infer & Execute"]
        INF["GeneralPlanner<br/>Compact DSL + SoM<br/>+ 429 Failover"] --> Q["LineParser + Queue<br/>(ui_epoch fenced)"]
        Q --> EXEC["Win32Executor + HUD<br/>Guards + SendInput"]
    end

    GATE -->|intent| INF
    GATE -.->|"pause / ui_epoch++"| EXEC
    SLOTS -->|latest state| INF
    SLOTS -.->|ROI freshness| EXEC
```

## Key Engineering Decisions

| Area | Choice made | Why it beat the alternative |
| :--- | :--- | :--- |
| **Grounding** | **Accessibility-first (UIA text)**, escalating to `768px` [Set-of-Mark](https://arxiv.org/abs/2310.11441) JPEG screenshots only when UIA is empty, stuck, or ambiguous | Common desktop actions finish in one text call (`387-509 ms`) instead of sending ~2K-token screenshots every turn. |
| **Transport** | **HTTP/1.1 + `TCP_NODELAY`** for Groq; **HTTP/2** for Gemini; **WebSocket** for Gemini Live STT | Python `h2` ran **4x to 7x slower** against Cloudflare (`api.groq.com`). On a single Windows PC, in-memory slots avoid WebRTC setup overhead (`src/webrtc_bridge.py` is kept for remote scenarios). |
| **Audio & turn gating** | Pure-ONNX **[Silero VAD](https://github.com/snakers4/silero-vad)** (`2.1 MiB`) + quantized **[Kinglet-2B](https://huggingface.co/sahilmahendrakar/Kinglet-2B) gate** (`55.8 MiB`, `all-MiniLM-L6-v2` base) before cloud end-of-turn (EOT) calls | No PyTorch runtime needed. Previously in [Kairo](https://github.com/adarshshukla4312/Kairo), a fine-tuned `bge-small-en-v1.5` embedding gate routed web-search calls; under time and data constraints here, adopting Kinglet gave a ready-made CPU gate that rescued `8/8` dropped speech clips and fast-routed `39%` of replayed commands in `2-5 ms`. |
| **Streaming action DSL** | Line-based commands (`C #id`, `T`, `K`, `L`, `READ`, `CLIP`, `FOCUS`, `ASK`, `QUIT`) emitted as soon as each `\n` arrives | Cuts output tokens by **~83%** vs JSON and overlaps action execution with model decoding. Supports multiline text and clipboard payloads cleanly. |
| **Windows reliability** | **Focus-before-launch** (reuses running app windows unless a new window is requested), **clipboard-preserving `Ctrl+V`** for `>=12`-char typing, and Chrome caption-button guards | Prevents duplicate browser windows, avoids dropped characters in Windows 11 Notepad under high-speed synthetic typing, and blocks accidental window closes when asked to close a single tab. |
| **Provider failover** | `groq/qwen/qwen3.8-27b` -> `groq/openai/gpt-oss-120b` (text) -> `gemini/gemini-3.5-flash-lite` (vision) -> `groq/openai/gpt-oss-20b` (text) | Automatically skips text-only models when screenshots are required and honors `Retry-After` / HTTP `429` cooldown windows (`15 s` to `30 min`). |

## How Seabed Solves the 4 Core Concurrency Problems

1. **Screen streams at 30 FPS while the model runs at ~2 FPS (backpressure)**
   Instead of queueing stale screenshots in a FIFO buffer, `FrameSlot` and `OSStateSlot` overwrite a single latest-wins slot atomically. In our moving-target benchmark (`S2`), a FIFO queue aged frames to **`1,183.0 ms` median**, while `FrameSlot` kept frames **`3.35 ms` old** with **`0.0 ms`** capture wait on the voice clock.
2. **The UI changes while coordinates are being generated**
   Before every click, Seabed checks active window identity (`HWND`/URL and modal flag, **`0.001 ms`**) and compares a `64x64` Gaussian-blurred region-of-interest (ROI) diff around the target (`0.060 ms` CPU median). Blinking cursors blur out with no false aborts, while unexpected modal dialogs abort **`100%`** of stale clicks (benchmark `S3`, vs **`100%`** destructive clicks without guards).
3. **The user changes instructions mid-sentence (barge-in)**
   In the controlled audio interruption test (`S4`), conflicting speech atomically increments `ui_epoch`, cancels the in-flight HTTP stream, drains queued actions, and releases held modifier keys in **`0.043 ms` median** (`0` orphan clicks). On the live desktop, sustained speech calls `pause_for_speech()` to freeze new OS side effects while a lightweight classifier decides whether to `stop`, `stop_and_answer` (abort and summarize progress), `steer`/`continue` (keep gathered notes), or `replace` the goal.
4. **Continuous awareness without burning inference credits**
   A layered local gate filters focus changes, runs a `160x90` blurred frame diff (`1.62 ms` CPU median, ignores 2 px blinking carets), runs Silero VAD + Kinglet ONNX locally, and applies exponential idle backoff (`0.5 s -> 5.0 s`). Across a 60-second blinking-cursor test (`S5`), Seabed sent **`0` LLM requests (`$0.00/hr`)**, compared to `$2.33/hr` on `gemini-3.1-flash-lite-preview` for naive 2 FPS polling.

## Voice Turn & Barge-In Timeline

![Voice Turn and Mid-Sentence Barge-In Flow](docs/assets/turn_pipeline.png)

```mermaid
sequenceDiagram
    participant U as User (Mic)
    participant L as Listen + Gate
    participant P as Planner + Failover
    participant E as Execute + HUD

    U->>L: Speak command (VAD onset triggers background UIA refresh)
    L->>L: Adaptive silence (256 ms safe / 480 ms default / 640 ms mid-clause)
    L->>L: Gemini Live STT (~209-243 ms) -> Kinglet ONNX (~2-5 ms)
    alt Gate uncertain (not_yet > 0.18)
        L->>L: Cloud TurnClassifier EOT (288-537 ms, fail-open)
    end
    L->>P: Final transcript + latest OS/frame slots
    P-->>E: Stream DSL commands as each '\n' arrives
    opt Sustained interruption while acting
        U->>L: "Wait, stop that / change target"
        L-->>E: pause_for_speech() halts new OS side effects immediately
        L->>P: Classify: stop | stop_and_answer | steer | replace
    end
    E->>E: Freshness + caption + confirmation guards -> Win32 SendInput
```

## Module Map

| File | Responsibility |
| :--- | :--- |
| `src/seabed_app.py` | Live Windows orchestrator: audio loop, adaptive silence, Kinglet gating, HUD callbacks |
| `src/concurrent_agent.py` | Decoupled `observe` / `infer` / `execute` benchmark engine (cumulative `R0` to `R7` configs) |
| `src/general_planner.py` | Multi-step UIA-first planner, Set-of-Mark vision escalation, failover, guards, pause fence |
| `src/os_state.py` | Single-pass Win32 UIA scanner, `OSStateSlot`, visible text reader, installed app index |
| `src/audio_bargein.py` | Headset-paired WASAPI capture, 63-tap sinc FIR resampler, Silero ONNX VAD, STT backends |
| `src/kinglet_gate.py` | Quantized INT8 ONNX turn and candidate gate with LRU embedding cache |
| `src/turn_classifier.py` | Cloud end-of-turn and barge-in intent classifier (`gemini-decision-1`, fail-open) |
| `src/dsl.py` | Compact DSL grammar and streaming `LineParser` with multiline `T`/`CLIP` continuation |
| `src/executor.py` | DPI-aware Win32 `SendInput`, clipboard-preserving `Ctrl+V`, UTF-16LE fallback |
| `src/safety_guard.py` | Window identity + `64x64` blurred ROI freshness checks + optional DOM label check |
| `src/seabed_hud.py` | Non-activating floating status pill and click-through visual target overlay |
| `src/session_logger.py` / `session_review.py` | Per-session timing traces, audio manifests, and post-run failure inspection |

**Local logs vs committed benchmarks:** Reproducible `S1`-`S6` / `R0`-`R7` benchmark data lives in `results/live/`, `results/live_v2/`, and `results/live_groq/`. Interactive desktop sessions also write four local files per run under `results/desktop_sessions/` (`session_<id>.jsonl`, `traces_<id>.jsonl`, `turn_decisions_<id>.jsonl`, and `audio_<id>/` WAV clips), which are excluded from Git for privacy because they contain raw microphone recordings.

## Known Limits & Next Steps

- **macOS bias in the frozen turn gate:** Kinglet's published checkpoint was trained on macOS accessibility data and skews toward waiting (`chose_wait_share=0.763`). Unmatched complete commands (such as `"Scroll down a bit."` or `"Mute the speakers"`) safely fall back to the cloud classifier today instead of triggering early. Next step: fine-tune `all-MiniLM-L6-v2` on balanced Windows prefixes, `@none`, and `@handoff` pairs.
- **No acoustic prosody yet:** Combining text gating with an audio turn detector such as [Smart Turn v3](https://github.com/pipecat-ai/smart-turn) would distinguish rising mid-thought pitch from falling sentence-ending pitch directly from the waveform.
- **Free-tier API cap:** Groq's `qwen/qwen3.8-27b` caps at `100` requests/day on the free tier, triggering failover to `openai/gpt-oss-120b` (fast, occasional empty response handled by Seabed's retry guard). Moving to a paid tier or dedicated endpoint removes that ceiling.
- **Further reading:** Full ablation tables, STT comparisons, and live testing results are in [BENCHMARKS.md](BENCHMARKS.md). Engineering failures and fixes from live Windows testing are in [CHALLENGES_AND_SOLUTIONS.docx](CHALLENGES_AND_SOLUTIONS.docx).

## References

- Shukla, A. *Kairo* (`kairo-embed-web-gate` embedding gate reference): <https://github.com/adarshshukla4312/Kairo>
- Mahendrakar, S. *Kinglet / OpenDive write-up*: <https://www.sahilmahendrakar.com/writings/kinglet> and model weights: <https://huggingface.co/sahilmahendrakar/Kinglet-2B>
- Microsoft Learn. *UI Automation Overview (Win32)*: <https://learn.microsoft.com/en-us/windows/win32/winauto/entry-uiauto-win32>
- Yang, J. et al. (2023). *Set-of-Mark Prompting Unleashes Extraordinary Visual Grounding in GPT-4V* (`arXiv:2310.11441`): <https://arxiv.org/abs/2310.11441>
- Silero Team. *Silero VAD*: <https://github.com/snakers4/silero-vad>
- Moonshine AI. *Moonshine Voice*: <https://github.com/moonshine-ai/moonshine>
- Sentence Transformers. *`all-MiniLM-L6-v2`*: <https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2>
- Pipecat AI. *Smart Turn v3*: <https://github.com/pipecat-ai/smart-turn>
