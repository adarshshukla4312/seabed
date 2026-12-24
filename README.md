# Seabed

Seabed is a real-time, voice-steerable computer-use agent for Windows. Instead of blocking on a sequential `capture -> send -> wait -> execute` loop, it runs **four decoupled concurrent loops** (`observe`, `listen`, `infer`, `execute`) backed by latest-wins memory slots, lightweight local ONNX gates, and safety checks before any mouse or keyboard action runs.

Built for the Scogo AI Internship Challenge to demonstrate how much end-to-end latency can be removed **without changing the underlying model**.

![Seabed Four Decoupled Concurrent Loops](docs/assets/architecture_4loop.png)

## Headline Results (Single API: `gemini-3.1-flash-lite-preview`)

| Test | Baseline (`R0` / naive) | Optimized (`R7`) | Key change |
| :--- | :---: | :---: | :--- |
| **Static click speed** (`S1`, `R0 -> R7`) | `1,227.3 ms` | **`884.3 ms`** (`R4`: **`513.4 ms`**) | Persistent pool, `768px` JPEG + `LOW_RES`, compact DSL, `FrameSlot` |
| **Cost per call** (trimmed prompt v2) | `$0.000441` (`1,301` in / `77.1` out) | **`$0.000112`** (`364` in / `14.0` out) | **`-74.6%` cost** with same model |
| **3-step form streaming** (`S6`) | `1,761.7 ms` 1st action | **`781.5 ms` 1st** (`2.25x`) | Execute step 1 while steps 2 and 3 stream |
| **Idle credit burn** (60 s blinking cursor, `S5`) | `120` calls/min (`$2.33/hr`) | **`0` calls (`$0.00/hr`)** | Blurred `160x90` frame diff gate + idle backoff |
| **Modal popup guard** (`S3`) & **voice barge-in** (`S4`) | `100%` stale clicks, no cancel | **`100%` rejected**, **`0.043 ms` cancel** | Window/`64x64` ROI diff check + `ui_epoch` fence |
| **Fastest live Windows turn** (27 desktop test runs) | ~`2,600 ms` speech-end | **`895 ms`** speech-end (`725.9 ms` post-STT median) | Adaptive `256 ms` silence + Silero VAD + Kinglet gate |

*A brief secondary check on Groq `qwen/qwen3.8-27b` (`results/live_groq/`, `n=5`) also hit `529.2 ms` p50 (`700.5 ms` p95, `5/5` hit vs `0/5` baseline). Full ablations, removed/archived API notes, and Windows desktop testing are in [BENCHMARKS.md](BENCHMARKS.md).*

## Documentation & Submission Files

| File | What is inside |
| :--- | :--- |
| **[ARCHITECTURE.md](ARCHITECTURE.md)** | 4-loop design, sequence flow, module map, answers to the 4 core concurrency problems, and external references |
| **[BENCHMARKS.md](BENCHMARKS.md)** | Cumulative `R0 -> R7` ablations, cross-provider numbers, STT audit, turn-gate metrics, and trade-offs |
| **[CHALLENGES_AND_SOLUTIONS.docx](CHALLENGES_AND_SOLUTIONS.docx)** | Visual engineering report covering the real Windows desktop bugs, audio findings, and fixes |
| **[benchmark/TEST_SCENARIOS.md](benchmark/TEST_SCENARIOS.md)** | Repeatable voice test suite across 8 categories (launch, tabs, media, reading, multi-step, safety, barge-in, exit) |
| **[results/demo_split_screen.mp4](results/demo_split_screen.mp4)** | Split-screen comparison demo video (baseline vs concurrent engine) |

## Quickstart

### 1. Environment & API keys

Requires Python 3.11+ (Windows 11 recommended for the live desktop agent; headless Linux works for the `S1`-`S6` browser benchmark suite).

```powershell
# Windows PowerShell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env
```

Set at least one provider key in `.env` (never commit `.env`):
- `GROQ_API_KEY` (fast `qwen/qwen3.8-27b` and `openai/gpt-oss-120b` text planning + Whisper fallback)
- `GOOGLE_AI_STUDIO_API` or `GEMINI_API_KEY` (Gemini Live STT, turn classifier, and vision fallback)

Optional local model assets for live voice gating (stored under `.cache/`, excluded from Git):
- Download or place Silero VAD ONNX (`silero_vad.onnx`) and, for local turn gating, run `scripts/export_kinglet_gate_onnx.py` to export the quantized [Kinglet-2B](https://huggingface.co/sahilmahendrakar/Kinglet-2B) gate (no PyTorch required at runtime). Pass `--no-silero` or `--turn-gate gemini` to run without local ONNX models.

### 2. Verify offline (no API calls)

```powershell
.\.venv\Scripts\python.exe -m unittest tests/test_root_causes_regression.py -q
```

### 3. Run the live Windows voice agent

```powershell
.\.venv\Scripts\python.exe -m src.seabed_app --help
.\.venv\Scripts\python.exe -m src.seabed_app --stt gemini-live --turn-gate auto
```

Key flags:
- `--dry-run` previews HUD actions without clicking or typing.
- `--stt {auto,gemini-live,gemini,groq,google,moonshine,whisper}` selects the speech-to-text backend.
- `--turn-gate {auto,kinglet,gemini,off}` controls local vs cloud end-of-turn detection.
- `--no-record-audio` disables saving local 16 kHz microphone clips under `results/desktop_sessions/`.

### 4. Reproduce the `S1`-`S6` benchmark suite (Linux / Makefile)

```bash
make setup              # installs .venv + moonshine-voice via uv
make bench-dry-run      # zero-cost dry-run against local mock SSE server
make bench              # runs S1-S6 + R0-R7 ablations & regenerates charts in results/live/
make dashboard          # split-screen demo dashboard at http://127.0.0.1:8780
```

## Key External References

- **UI Automation (Win32):** [Microsoft Learn](https://learn.microsoft.com/en-us/windows/win32/winauto/entry-uiauto-win32)
- **Set-of-Mark visual grounding:** Yang et al., [`arXiv:2310.11441`](https://arxiv.org/abs/2310.11441)
- **Local turn gating inspiration:** Sahil Mahendrakar, [Kinglet write-up](https://www.sahilmahendrakar.com/writings/kinglet) & [`Kinglet-2B`](https://huggingface.co/sahilmahendrakar/Kinglet-2B)
- **Local audio models:** [Silero VAD](https://github.com/snakers4/silero-vad) and [Moonshine Voice](https://github.com/moonshine-ai/moonshine)
