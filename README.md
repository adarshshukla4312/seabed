# Seabed

Seabed is a real-time, voice-steerable computer-use agent for Windows. Instead of blocking on a sequential `capture -> send -> wait -> execute` cycle, it runs **four decoupled concurrent loops** (`observe`, `listen`, `infer`, `execute`) backed by latest-wins memory slots, Win32 event hooks, local ONNX acoustic and semantic turn gates, a `$0` local direct-dispatch fast-path, and pre-action safety checks.

Seabed targets sub-second desktop automation by cutting pipeline overhead across capture, speech endpointing, streaming, and execution while holding the underlying model constant.

![Seabed Four Decoupled Concurrent Loops](docs/assets/architecture_4loop.png)

## Headline results

| Benchmark / Metric | Baseline | Seabed | Key mechanism |
| :--- | :---: | :---: | :--- |
| **Same-model static click** (`S1`, `gemini-3.1-flash-lite-preview`) | `1,227.3 ms` (`R0`) | **`884.3 ms`** (`R4`: **`513.4 ms`**) | Persistent pool, `768px` JPEG + `LOW_RES`, compact DSL, `FrameSlot` |
| **Cost per call** (trimmed prompt v2, same model) | `$0.000441` (`1,301` in / `77.1` out) | **`$0.000112`** (`364` in / `14.0` out) | **`-74.6%` cost** with identical model |
| **3-step form streaming** (`S6`) | `1,761.7 ms` 1st action | **`781.5 ms` 1st** (`2.25x`) | Execute step 1 while steps 2 and 3 stream |
| **Idle credit burn** (60 s blinking cursor, `S5`) | `120` calls/min (`$2.33/hr`) | **`0` calls (`$0.00/hr`)** | `160x90` blurred frame diff gate + `SetWinEventHook` + idle backoff |
| **Modal popup guard** (`S3`) & **voice barge-in** (`S4`) | `100%` stale clicks, no cancel | **`100%` rejected**, **`0.043 ms` cancel** | Window/`64x64` ROI diff check + `ui_epoch` fence |
| **Live Windows desktop median** (38 voice sessions) | `5,797 ms` speech-end (`11,548 ms` p95) | **`939.8 ms` post-VAD** / **`1,466 ms` speech-end** | Dual STA UIA, `SmartTurn` + `Kinglet`, `0.65 s` hedged STT, prompt cache |
| **Local direct-dispatch (`$0` LLM)** | `~1,040-1,820 ms` (cloud LLM) | **`262-408 ms` post-VAD** (`521-961 ms` speech-end) | Dual consensus (`Kinglet` + `6.6 KB` safety head, `0` FP / `455` real utterances) |

*A secondary check on Groq `qwen/qwen3.8-27b` (`results/live_groq/`, `n=5`) also reached `529.2 ms` p50 (`700.5 ms` p95, `5/5` hit vs `0/5` baseline). Full `R0 -> R7` ablations, component studies, and Windows desktop testing are in [BENCHMARKS.md](BENCHMARKS.md).*

## Documentation and deliverables

| File | What is inside |
| :--- | :--- |
| **[ARCHITECTURE.md](ARCHITECTURE.md)** | Four-loop design, two-speed voice pipeline, Stratosphere Freefall HUD, module map, and answers to the 4 concurrency challenges |
| **[BENCHMARKS.md](BENCHMARKS.md)** | Single-API `R0 -> R7` ablations, live Windows progression across 38 sessions, DirectDispatch precision, Smart Turn, and STT benchmarks |
| **[CHALLENGES_AND_SOLUTIONS.docx](CHALLENGES_AND_SOLUTIONS.docx)** | First-person engineering letter covering real Windows bugs, audio findings, and root-cause fixes |
| **[benchmark/TEST_SCENARIOS.md](benchmark/TEST_SCENARIOS.md)** | Repeatable voice test suite across 8 categories (launch, tabs, media, reading, multi-step, safety, barge-in, exit) |
| **[results/demo_split_screen.mp4](results/demo_split_screen.mp4)** | Automated `S1`-`S6` browser benchmark split-screen comparison video (sequential baseline vs concurrent engine) |

## Replication guide

### 1. Environment setup (Windows 11)

Requires **Python 3.11+** (Windows 11 for the live voice desktop agent; Linux/macOS works for the `S1`-`S6` browser benchmarks and the local UI design studio).

```powershell
git clone https://github.com/adarshshukla4312/seabed.git
cd seabed
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env
```

Optional extras depending on what you want to run:

```powershell
# Offline faster-whisper fallback (no cloud STT required):
.\.venv\Scripts\python.exe -m pip install -e ".[stt]"

# Browser testbed / Playwright UI tests (only needed for S1-S6 benchmarks & design Playwright checks):
.\.venv\Scripts\python.exe -m playwright install chromium
```

### 2. Zero-API-key verification (runs offline in ~4 s)

Run the 86-test core engineering and safety suite with zero API keys and no browser install required. It exercises `FrameSlot` backpressure, stale modal ROI rejection, `ui_epoch` barge-in cancellation, multiline DSL parsing, near-field Silero VAD filtering, Smart Turn + Kinglet fusion, local direct-dispatch safety checks (`0` false positives), exit telemetry summaries, and parallel hedged STT failover:

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_root_causes_regression -q
```

### 3. Live voice desktop agent setup (Windows 11)

Open `.env` (already pre-configured with `CUA_PROVIDER=groq`, `CUA_MODEL=qwen/qwen3.8-27b`, `TURN_CLASSIFIER_PROVIDER=gemini`, `TURN_CLASSIFIER_MODEL=gemini-decision-2`) and add two free-tier API keys (never commit `.env`):
- `GROQ_API_KEY`: primary planner (`qwen/qwen3.8-27b`), failover (`openai/gpt-oss-120b`), and `0.65 s` parallel STT tail hedge (`whisper-large-v3-turbo`).
- `GEMINI_API_KEY`: Gemini Live streaming STT (`gemini-transcribe-live-1`), cloud turn classifier (`gemini-decision-2`), and vision fallback (`gemini-3.5-flash-lite`).

#### Local CPU ONNX models (optional, zero PyTorch, stored under `.cache/models/`)

Seabed runs immediately with cloud turn classification if you skip the local models below. Adding them enables local prosody silence tuning, `2-5 ms` semantic turn checks, and `$0` sub-second local direct-dispatch:

1. **Silero VAD (`2.1 MiB`):** auto-downloads to `.cache/models/silero_vad.onnx` on first run (`--no-silero` falls back to pure-NumPy spectral VAD).
2. **Smart Turn v3.2 prosody (`8.3 MiB`):**
   ```powershell
   New-Item -ItemType Directory -Force .cache\models\smart_turn | Out-Null
   Invoke-WebRequest -Uri "https://huggingface.co/pipecat-ai/smart-turn-v3/resolve/main/smart-turn-v3.2-cpu.onnx" -OutFile ".cache\models\smart_turn\smart-turn-v3.2-cpu.onnx"
   ```
3. **Kinglet INT8 turn gate (`55.8 MiB`) + `6.6 KB` local DirectDispatch safety head:**
   ```powershell
   .\.venv\Scripts\python.exe -m pip install -e ".[export]"
   .\.venv\Scripts\python.exe -c "from huggingface_hub import hf_hub_download; hf_hub_download('sahilmahendrakar/Kinglet-2B', 'gate/model.pt', local_dir='.cache/models/kinglet_2b'); hf_hub_download('sentence-transformers/all-MiniLM-L6-v2', 'tokenizer.json', local_dir='.cache/models/minilm_tok')"
   .\.venv\Scripts\python.exe scripts\export_kinglet_gate_onnx.py
   .\.venv\Scripts\python.exe scripts\train_direct_dispatch_head.py
   ```

#### Launch, dry-run preview, and session review

Preview the floating HUD (defaults to the **Stratosphere Freefall** Variant B dark avionics theme) with Gemini Live STT without sending real clicks or keystrokes (`--dry-run`):

```powershell
.\.venv\Scripts\python.exe -m src.seabed_app --dry-run --stt gemini-live
```

Launch the live Windows voice agent:

```powershell
.\.venv\Scripts\python.exe -m src.seabed_app --stt gemini-live --turn-gate auto
```

When a run ends (say *"Close Seabed"*, click `×`, or press `Ctrl+C`), Seabed automatically prints a quick-glance summary of commands, `$0` local dispatches, `p50`/`p95` latencies, phase breakdown, and estimated API cost straight to the terminal. For full step-by-step traces, turn decisions, and failure attribution from any saved session:

```powershell
.\.venv\Scripts\python.exe -m src.session_review
```

Key CLI flags:
- `--dry-run` previews HUD state and overlay targets without sending real clicks or keystrokes.
- `--stt {auto,gemini-live,groq,whisper}` selects the speech-to-text backend (`auto` uses `gemini-live` with a `0.65 s` parallel Groq Turbo hedge and local `faster-whisper` offline fallback).
- `--turn-gate {auto,kinglet,gemini,off}` controls local vs cloud end-of-turn classification.
- `--hud-variant {b,a}` defaults to `b` (**Stratosphere Freefall**, chamfered obsidian avionics chassis with Altimeter Slipstream Wing logo, 18-bar FFT peak-hold waveform, and Ripcord Rose STOP keycap); pass `a` for an optional high-contrast light theme.
- `--no-smart-turn` / `--no-direct-dispatch` / `--no-record-audio` disable acoustic prosody tuning, local `$0` fast-path execution, or local 16 kHz WAV clip recording under `results/desktop_sessions/`.

### 4. Reproduce the `S1`-`S6` / `R0`-`R7` browser benchmarks

Run the zero-cost mock SSE dry-run on Windows or Linux:

```powershell
.\.venv\Scripts\python.exe -m benchmark.harness --mode dry-run --output-dir results/dry_run
.\.venv\Scripts\python.exe -m benchmark.analyze --input-dir results/dry_run
```

Run the live single-API suite (`gemini-3.1-flash-lite-preview`, requires `GEMINI_API_KEY`) and open the split-screen latency dashboard (`http://127.0.0.1:8780/`):

```powershell
$env:CUA_PROVIDER="gemini"; $env:CUA_MODEL="gemini-3.1-flash-lite-preview"
.\.venv\Scripts\python.exe -m benchmark.harness --mode live --provider gemini --output-dir results/live_repro
.\.venv\Scripts\python.exe -m benchmark.analyze --input-dir results/live_repro
.\.venv\Scripts\python.exe -m demo.web_dashboard
```

On Linux/macOS with `make` and `uv`, the same steps are available as `make setup`, `make test`, `make bench-dry-run`, `make bench`, and `make dashboard`.

## Key external references

- **UI Automation (Win32):** [Microsoft Learn](https://learn.microsoft.com/en-us/windows/win32/winauto/entry-uiauto-win32)
- **Set-of-Mark visual grounding:** Yang et al., [`arXiv:2310.11441`](https://arxiv.org/abs/2310.11441)
- **Local turn gating & prosody:** Sahil Mahendrakar ([Kinglet write-up](https://www.sahilmahendrakar.com/writings/kinglet), [`Kinglet-2B`](https://huggingface.co/sahilmahendrakar/Kinglet-2B)) and Pipecat AI ([Smart Turn v3](https://github.com/pipecat-ai/smart-turn))
- **Local audio models:** [Silero VAD](https://github.com/snakers4/silero-vad) and [`faster-whisper`](https://github.com/SYSTRAN/faster-whisper)
- **Prior embedding-gate reference:** [Kairo](https://github.com/adarshshukla4312/Kairo) (`kairo-embed-web-gate`)
