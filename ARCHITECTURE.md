# Seabed Architecture

Seabed is a real-time, voice-steerable computer-use agent for Windows. Traditional desktop agents run one blocking chain (`capture -> send to model -> wait -> execute`), so every step waits on screenshot encoding, network round-trips, and full response decoding. Seabed splits that pipeline into **four decoupled concurrent loops** (`observe`, `listen`, `infer`, `execute`) backed by latest-wins memory slots, local CPU neural gates, a `$0` local direct-dispatch fast-path, and pre-action safety checks.

![Seabed Four Decoupled Concurrent Loops](docs/assets/architecture_4loop.png)

## At a Glance

| Loop | What it does | Why it exists | Measured impact |
| :--- | :--- | :--- | :--- |
| **`observe`** | Runs a Win32 `SetWinEventHook` bus, dual persistent COM STA threads, and a `10 FPS` `DXGI`/`mss` background capture loop | Moves UIA scanning, focus tracking, and JPEG encoding off the voice clock | **`0.0 ms`** wait on voice clock, **`113 ms`** full-page `READ`, **`$0.00/hr`** idle burn |
| **`listen`** | Pairs the headset mic over WASAPI, filters ambient chatter with near-field [Silero VAD](https://github.com/snakers4/silero-vad), streams Gemini Live STT with a `0.65 s` Groq Turbo tail hedge, and fuses [Smart Turn v3.2](https://github.com/pipecat-ai/smart-turn) prosody with [Kinglet](https://huggingface.co/sahilmahendrakar/Kinglet-2B) ONNX | Cuts silence delay on crisp commands, waits on mid-clause pauses, and executes unambiguous quit/stop/app intents locally | **`0.37 ms`** VAD chunk, **`220 ms`** STT p50, **`4.5 ms`** turn-gate p50, **`262-408 ms`** post-VAD local dispatch |
| **`infer`** | Streams a compact line-based command DSL over ranked UIA text; escalates to visual [Set-of-Mark](https://arxiv.org/abs/2310.11441) screenshots only when needed | Cuts output tokens by ~83%, overlaps action 1 with decoding of actions 2 and 3, and races slow provider tails via EWMA hedging | **`-28%` to `-49%`** end-to-end latency on the same model, **`939.8 ms`** live post-VAD p50 |
| **`execute`** | Runs UIA control patterns (`Invoke`/`SelectionItem`/`ValuePattern`) on a dedicated action STA with DPI-aware Win32 `SendInput` fallback behind freshness, caption, and confirmation guards | Stops stale clicks after popups, avoids duplicate windows, preserves clipboard contents, and renders live visual feedback on a dual-theme HUD | **`0.043 ms`** barge-in cancel, **`100%`** stale popup rejection, **`31.9 ms`** live exec p50 |

## System Flow

```mermaid
flowchart LR
    subgraph L["Listen Loop (Local DSP + Neural Gates)"]
        MIC(["Headset Mic<br/>WASAPI 16 kHz FIR"]) --> VAD["Near-Field Silero VAD<br/>+ Hedged Gemini Live STT"]
        VAD --> GATE{"Smart Turn v3.2 + Kinglet<br/>+ 6.6 KB Safety Head"}
    end

    subgraph O["Observe Loop (Event-Driven, Latest-Wins)"]
        SCR(["SetWinEventHook + Dual STA<br/>DXGI / mss + Win32 UIA"]) --> DIFF["Diff Gate (160x90)<br/>+ JPEG Pre-Encode"]
        DIFF --> SLOTS(["FrameSlot + OSStateSlot<br/>Single-Slot Overwrite"])
    end

    subgraph P["Infer & Execute (Two-Speed + Guarded)"]
        INF["GeneralPlanner<br/>Compact DSL + SoM<br/>+ EWMA Hedged Failover"] --> Q["LineParser + Queue<br/>(ui_epoch fenced)"]
        Q --> EXEC["Win32Executor + Dual HUD<br/>UIA Patterns -> SendInput"]
    end

    GATE -->|complex intent| INF
    GATE -.->|"$0 direct-dispatch<br/>or pause / ui_epoch++"| EXEC
    SLOTS -->|latest state| INF
    SLOTS -.->|ROI check| EXEC
```

## Key Engineering Decisions

| Area | Choice made | Why it beat the alternative |
| :--- | :--- | :--- |
| **Perception & OS events** | **Dual persistent COM STA workers** (`Seabed-UIA-Perception` and `Seabed-UIA-Action`) plus a Win32 `SetWinEventHook` bus (`EVENT_SYSTEM_FOREGROUND`, `OBJECT_CREATE`, `OBJECT_NAMECHANGE`) and `DocumentRange.GetText()`-first reading | Eliminated per-call COM init overhead and stopped slow page reads from blocking clicks. Reading `DocumentRange` before `GetVisibleRanges` cut Electron and Chromium page extraction from `5,174 ms` to **`113 ms`** (`45x` faster). |
| **Grounding & tab coherence** | **Accessibility-first (UIA text)** with cached `RuntimeId` and `SelectionItemIsSelectedProperty`, escalating to `768px` [Set-of-Mark](https://arxiv.org/abs/2310.11441) JPEG screenshots only when UIA is empty or stuck | Common desktop actions finish in one text call (`387-509 ms`) instead of sending ~2K-token screenshots every turn. Preserving all visible `TabItem` siblings intact in prompt ranking stopped tab-switching loops. |
| **Audio & hedged STT** | Speaker-proximity **Silero ONNX VAD** (`2.1 MiB`, honors calibrated `speech_rms_ema`, `keep_thresh`, and `self_speaking` TTS gating), **concurrent startup warmup**, and **parallel tail-hedged STT** (Gemini Live primary, racing `groq:whisper-large-v3-turbo` after `0.65 s`) | Healthy turns (~90%, `162-247 ms`) spend zero Groq STT quota. Stalled WebSocket turns cut recovery from `2.1-2.8 s` down to under `1.0 s`, while near-field energy floors block distant room voices before STT. |
| **Acoustic + semantic turn gating** | Pure-NumPy 80-bin Slaney log-mel + **[Smart Turn v3.2](https://github.com/pipecat-ai/smart-turn) ONNX** (`8.3 MiB`, `26.5 ms` p50 CPU) fused symmetrically with INT8 **[Kinglet](https://huggingface.co/sahilmahendrakar/Kinglet-2B) ONNX** (`55.8 MiB`, `2-5 ms` CPU) and `gemini-decision-2` cloud fallback (`220 ms`, `0` fail-opens) | High-confidence acoustic completion (`>= 0.90`) overrides frozen macOS Kinglet false-holds so crisp Windows commands finish in `224-320 ms`, while rising mid-clause pitch (`< 0.35`) stretches silence to `640-768 ms`. |
| **Two-speed local direct-dispatch** | Pure-NumPy L2-regularized multinomial softmax safety head (`direct_dispatch_head.npz`, `6.6 KB`, `<0.1 ms` CPU, zero PyTorch) over Kinglet's 384-dim embeddings requiring **dual consensus** and aggregating split `app:*` + `win:*` probability mass | Inspired by my earlier `bge-small-en-v1.5` embedding gate in [Kairo](https://github.com/adarshshukla4312/Kairo). Raw Kinglet cosines scored `"Never close Seabed."` at `0.9975` on `sys:quit` and `"Minimize Brave browser."` at `0.9578` on `app:Brave`; the calibrated safety head achieved **`0` false positives** across 54 unseen holdout prompts and 455 real logged utterances while executing clean quit/stop/app commands at **`$0` LLM cost** in **`262-408 ms` post-VAD** (`521-961 ms` speech-end). |
| **Streaming DSL & execution** | Compact line-based DSL (`C #id`, `T`, `K`, `L`, `READ`, `CLIP`, `FOCUS`, `WINOP`, `ASK`, `QUIT`) with UIA-pattern-first execution (`Invoke`/`SelectionItem`/`ValuePattern`) falling back to DPI-aware `SendInput` and clipboard-preserving `Ctrl+V` (`>=12` chars) | Cuts output tokens by **~83%** vs JSON, overlaps step 1 with decoding of steps 2 and 3, prevents dropped keys in Win11 Notepad, and auto-continues bare `L`/`FOCUS` steps on compound goals. |
| **Transport & failover** | **HTTP/1.1 + `TCP_NODELAY`** for Groq (`4x-7x` faster than Python `h2` against Cloudflare); **HTTP/2** for Gemini; **EWMA hedged tail racing** across `groq/qwen/qwen3.8-27b` -> `groq/openai/gpt-oss-120b` -> `gemini/gemini-3.5-flash-lite` (vision) -> `groq/openai/gpt-oss-20b` | Pre-warmed failover pools skip cold TLS setup on HTTP `429` or tail stalls, honor `Retry-After` cooldowns, and automatically skip text-only models when screenshots are required. |

## How Seabed Solves the 4 Core Concurrency Problems

1. **Screen streams at 30 FPS while the model runs at ~2 FPS (backpressure)**
   `FrameSlot` and `OSStateSlot` overwrite a single latest-wins slot atomically rather than buffering frames in a FIFO queue. In the moving-target benchmark (`S2`), a FIFO queue aged frames to **`1,183.0 ms` median**, while `FrameSlot` kept frames **`3.35 ms` old** with **`0.0 ms`** observation wait on the voice clock.
2. **The UI changes while coordinates are being generated**
   Before every click, Seabed checks active window identity (`HWND`/URL and modal flag, **`0.001 ms`**) and compares a `64x64` Gaussian-blurred region-of-interest (ROI) diff around the target (`0.060 ms` CPU median). Blinking cursors blur out with zero false aborts, while unexpected modal popups abort **`100%`** of stale clicks (benchmark `S3`, vs **`100%`** destructive clicks without guards).
3. **The user changes instructions mid-sentence (barge-in)**
   In the controlled interruption benchmark (`S4`), conflicting speech increments `ui_epoch`, cancels the active HTTP stream, drains queued actions, and releases held modifier keys in **`0.043 ms` median** (`0` orphan clicks). On the live desktop, sustained speech calls `pause_for_speech()` to freeze OS side effects right away while `gemini-decision-2` decides between `stop`, `stop_and_answer` (abort and summarize progress), `steer`/`continue` (keep gathered notes), or `replace`.
4. **Continuous awareness without burning inference credits**
   Event-driven focus hooks (`SetWinEventHook`), a `160x90` blurred frame diff gate (`1.62 ms` CPU median, ignores 2 px carets), local ONNX VAD/prosody/turn gates, and exponential idle backoff (`0.5 s -> 5.0 s`) keep the agent continuously aware locally. Over a 60-second blinking-cursor test (`S5`), Seabed made **`0` LLM calls (`$0.00/hr`)**, compared to `$2.33/hr` for naive 2 FPS polling on `gemini-3.1-flash-lite-preview`.

## Voice Turn, Local Fast-Path & Barge-In Flow

![Two-Speed Voice Turn and Mid-Sentence Barge-In Flow](docs/assets/turn_pipeline.png)

```mermaid
sequenceDiagram
    participant U as User (Mic)
    participant L as Listen + Local Gates
    participant P as Planner + Failover
    participant E as Execute + Dual HUD

    U->>L: Speak command (VAD onset refreshes OSStateSlot off-clock)
    L->>L: Fused Smart Turn v3.2 + Kinglet silence (224-256 ms crisp / 640-768 ms mid-clause)
    L->>L: Gemini Live STT (~220 ms p50; 0.65 s parallel Groq Turbo hedge)
    L->>L: Kinglet ONNX (~2-5 ms) + DirectDispatch safety head (<0.1 ms)
    alt Dual consensus on safe quit / stop / app
        L->>E: Execute locally ($0 LLM, 262-408 ms post-VAD)
    else Cloud planner required
        opt Gate uncertain (not_yet > 0.18)
            L->>L: Cloud TurnClassifier (gemini-decision-2, ~220 ms, 0 fail-opens)
        end
        L->>P: Final transcript + latest OS/frame slots
        P-->>E: Stream DSL lines as each '\n' arrives
    end
    opt Sustained interruption while acting
        U->>L: "Wait, stop that / switch to Notepad"
        L-->>E: pause_for_speech() halts side effects immediately
        L->>P: Classify: stop | stop_and_answer | steer | replace
    end
    E->>E: Freshness + caption + confirmation guards -> UIA pattern / SendInput
```

## Dual-Variant Visual HUD & Design System

Seabed ships a non-activating floating control pill and click-through desktop overlay ([`src/seabed_hud.py`](src/seabed_hud.py)) plus a browser-based comparison studio ([`demo/ab_studio.py`](demo/ab_studio.py)) across two distinct design directions documented in [`design/seabed-design/DESIGN_PHILOSOPHY.md`](design/seabed-design/DESIGN_PHILOSOPHY.md):

| Variant | CLI flag | Palette & visual identity | Where it lives |
| :--- | :--- | :--- | :--- |
| **Canopy Daylight (A)** | `--hud-variant a` | Warm paper surface (`#FFFCEA`), ink borders (`#111827`), cobalt (`#1D4ED8`) and signal coral (`#C82814`) state badges | `src/seabed_hud.py`, `design/logos/seabed-logo-a-*.svg`, `design/seabed-design/design-model-a.yaml` |
| **Stratosphere Freefall (B)** | `--hud-variant b` (default) | Chamfered night-cockpit obsidian chassis (`#070B14`), recessed `#0E1525` instrument bays, `#1F2D4A` hairline bezel, Altimeter Slipstream Wing vector logo with radar sweep, 18-bar cyan/indigo FFT waveform with `#A5F3FC` peak-hold ticks, `#162036` keycaps, and Ripcord Rose `#BE123C` STOP button | `src/seabed_hud.py`, `design/logos/seabed-logo-b-*.svg`, `design/seabed-design/design-model-b.yaml` |

Both themes enforce `>= 4.5:1` contrast, show real-time 18-bar audio waveforms, target-lock corner brackets, click ripples, inline keyboard fallback, and response/confirmation cards without stealing window focus from the active desktop app. Run `make ab-studio` (`http://127.0.0.1:8782/`) to inspect both variants side by side alongside 24 recorded interaction GIFs (`results/ab_gifs/`).

## Module Map

| File | Responsibility |
| :--- | :--- |
| `src/seabed_app.py` | Live Windows orchestrator: concurrent warmup, audio loop, fused Smart Turn/Kinglet silence, parallel tail-hedged STT, local direct-dispatch, HUD callbacks |
| `src/concurrent_agent.py` | Decoupled `observe` / `infer` / `execute` benchmark engine (cumulative `R0` to `R7` ablations) |
| `src/general_planner.py` | Multi-step UIA-first planner, Set-of-Mark vision escalation, EWMA hedged failover, compound-goal continuation, pause fence |
| `src/os_state.py` | Dual persistent COM STA workers, `SetWinEventHook` event bus, `OSStateSlot`, `DocumentRange`-first reader, UIA pattern dispatch, `WINOP` window control |
| `src/audio_bargein.py` | Headset-paired WASAPI capture, 63-tap sinc FIR resampler, speaker-proximity Silero ONNX VAD, Gemini Live & Groq Whisper STT |
| `src/smart_turn.py` | Pure-NumPy Whisper Slaney log-mel extractor and `SmartTurnONNX` acoustic prosody detector (`smart-turn-v3.2-cpu.onnx`) |
| `src/kinglet_gate.py` | Quantized INT8 ONNX turn and candidate gate with LRU embedding cache and `encode_query()` |
| `src/direct_dispatch.py` | Calibrated local safety verifier (`direct_dispatch_head.npz`) with dual consensus and equivalent `app:*`/`win:*` probability aggregation |
| `src/turn_classifier.py` | Cloud end-of-turn and barge-in intent classifier (`gemini-decision-2` / Drex, fail-open) |
| `src/dsl.py` | Compact DSL grammar (`C`, `T`, `K`, `L`, `READ`, `CLIP`, `FOCUS`, `WINOP`, `SAY`, `ASK`, `QUIT`) and streaming `LineParser` |
| `src/executor.py` | UIA-pattern-first execution with DPI-aware Win32 `SendInput`, clipboard-preserving `Ctrl+V`, and UTF-16LE fallback |
| `src/safety_guard.py` | Window identity + `64x64` blurred ROI freshness checks + optional DOM label verification |
| `src/seabed_hud.py` | Dual-theme (`a` / `b`) non-activating floating control pill and click-through visual target overlay |
| `src/session_logger.py` / `session_review.py` | Correlated per-session timing logs, step traces, turn decisions, and post-run attribution |
| `scripts/train_direct_dispatch_head.py` | Zero-PyTorch pure-NumPy L2 softmax trainer with zero-leakage cosine filtering (`sim <= 0.86`, runs in `0.88 s`) |
| `demo/web_dashboard.py` & `demo/ab_studio.py` | Split-screen latency comparison dashboard (`:8780`) and interactive A/B design review studio (`:8782`) |

**Local logs vs committed benchmarks:** Reproducible `S1`-`S6` / `R0`-`R7` benchmark outputs live in `results/live/`, `results/live_v2/`, and `results/live_groq/`. Interactive Windows sessions write four local files per run under `results/desktop_sessions/` (`session_<id>.jsonl`, `traces_<id>.jsonl`, `turn_decisions_<id>.jsonl`, and `audio_<id>/` WAV clips), which stay excluded from Git for privacy.

## Known Limits & Next Steps

- **Fresh UWP window hydration:** Some UWP apps (such as Windows Calculator) emit `EVENT_SYSTEM_FOREGROUND` ~200 ms before their XAML UIA controls finish populating. Adding a brief re-scan when a freshly launched window reports `0` elements will prevent premature vision escalation on multi-step launch-and-act commands.
- **Full Windows bi-encoder fine-tune:** The local safety head gives 100% precision on `quit`/`stop`/`app` intents over Kinglet's frozen macOS encoder, while unmatched commands (`"Scroll down a bit"`, `"Mute volume"`) still fall back to `gemini-decision-2` (`~220 ms`). Fine-tuning `bge-small-en-v1.5` or `all-MiniLM-L6-v2` end-to-end on Windows prefixes and system controls would expand local coverage further.
- **Free-tier API caps:** Groq's free tier enforces `7,000` input tokens/minute and `100` requests/day on `qwen/qwen3.8-27b`, occasionally triggering failover to `openai/gpt-oss-120b` or `gemini-3.5-flash-lite` during rapid bursts.
- **Further reading:** Full ablation tables, component studies, and live Windows progression are in [BENCHMARKS.md](BENCHMARKS.md). Real desktop failures and engineering fixes are documented in [CHALLENGES_AND_SOLUTIONS.docx](CHALLENGES_AND_SOLUTIONS.docx).

## References

- Shukla, A. *Kairo* (`kairo-embed-web-gate` embedding gate reference): <https://github.com/adarshshukla4312/Kairo>
- Mahendrakar, S. *Kinglet / OpenDive write-up*: <https://www.sahilmahendrakar.com/writings/kinglet> and model weights: <https://huggingface.co/sahilmahendrakar/Kinglet-2B>
- Pipecat AI. *Smart Turn v3* (`smart-turn-v3.2-cpu.onnx`): <https://github.com/pipecat-ai/smart-turn>
- Microsoft Learn. *UI Automation Overview (Win32)*: <https://learn.microsoft.com/en-us/windows/win32/winauto/entry-uiauto-win32>
- Yang, J. et al. (2023). *Set-of-Mark Prompting Unleashes Extraordinary Visual Grounding in GPT-4V* (`arXiv:2310.11441`): <https://arxiv.org/abs/2310.11441>
- Silero Team. *Silero VAD*: <https://github.com/snakers4/silero-vad>
- SYSTRAN. *`faster-whisper`*: <https://github.com/SYSTRAN/faster-whisper>
- Sentence Transformers. *`all-MiniLM-L6-v2`*: <https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2>
- Dean, J. & Barroso, L. A. (2013). *The Tail at Scale* (hedged request racing), CACM 56(2): 74-80.
