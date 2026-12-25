# Seabed Design Philosophy

> **Benthic stillness beneath high-altitude speed.**
> Governing brand, kinetic, spatial, typographic, and editorial treatise for **Seabed** (`v1.1.0`) — Dual Variant Architecture: **Version A ("Alabaster & Canopy Flare")** and **Version B ("Limestone & Wind-Shear")**.

---

## Preamble: Why a Voice Desktop Assistant Needs Stillness

Most software built around large language models looks as though it is shouting to prove that it is fast. Dark navy voids, electric cyan pulse rings, neon purple-pink radial blurs, and identical boxed metric cards all broadcast the same anxious message: *look at how much compute is happening behind this glass.*

Seabed's actual engineering tells the opposite story.

Under the hood, Seabed runs four decoupled async loops (`observe`, `listen`, `infer`, `execute`) tuned for measured sub-second responsiveness on Windows desktops: `10 FPS` continuous frame capture into a latest-wins `FrameSlot` (`3.35 ms` p50 frame age vs `1,183 ms` FIFO), `0.365 ms` Silero ONNX VAD chunks, `2–5 ms` local INT8 `KingletGateONNX` turn-completeness gating, **`0.043 ms`** p50 `ui_epoch` mid-flight barge-in cancellation with `0` orphan clicks, and streaming `\n`-delimited DSL actions that cut single-step latency from `1,227.3 ms` (`R0`) to `884.3 ms` (`R7`) and execute the first action of a 3-step form in `781.5 ms` (`2.25×` faster than batch JSON).

Yet when the room is quiet and nothing on your screen changes except a blinking `2 px` text caret, Seabed spends **`$0.00/hr`** — `15` thumbnails checked across `60 s`, `0` diff triggers (`0.007%` changed pixels against a `1.5%` threshold), `0` API calls. When a surprise modal appears over a button mid-click, a `0.060 ms` `64×64` Gaussian-blurred ROI check catches `MAD > 12.0` and aborts before a single mouse event reaches Win32 `SendInput`. When an intended click falls underneath Seabed's own floating HUD pill, the pill checks `is_point_in_pill(x, y)`, quietly steps aside via `set_pill_hidden(True)`, lets the click through, and returns without stealing foreground focus (`WS_EX_NOACTIVATE`).

That is the physical paradox inside the name **Seabed**: **high-altitude speed above the waterline, calm benthic stillness below it.**

This document governs a complete, dual-variant redesign — **Version A** and **Version B** — built so every surface, logo mark, desktop HUD state, and micro-interaction can be experienced and compared side by side. Both variants are human-crafted, dual-polarity (native Light and Dark), mathematically verified for WCAG 2.1 AA contrast, and deliberately insulated against generic AI interface clichés.

> **Strict Product Naming Boundary (Non-Negotiable):**
> The product is named **Seabed** everywhere. This philosophy document analyzes the **skydiving kinetic inspiration** requested for the visual and motion language, because it lives in `design/`, outside runtime source code. Across `src/` — as well as inside `design/tokens_{a,b}.{json,css}` and `design/seabed_tokens.py` — the word `skydive` MUST appear **`0` times** (case-insensitive). Runtime code and machine-readable tokens use pure atmospheric and aerodynamic identifiers (`canopy`, `flare`, `thermal`, `wind_shear`, `dropzone`, `altitude`, `horizon`, `still_air`, `freefall`).

---

## 1. Brand Principles & The Anti-Vibecoded Standard

### 1.1 Six Governing Principles

1. **Stillness Until Earned (Zero-Burn Restraint).**
   Visual energy is budgeted with the same discipline as inference tokens. Resting surfaces sit on calm, low-chroma mineral and paper grounds; color saturation and GPU motion emerge only to communicate genuine acoustic onset, epoch transitions, grounding lock, or safety arrest.

2. **Atmosphere Through Grain, Never Flat Plastic.**
   Untextured flat cards feel sterile; glowing neon gradient blobs feel machine-generated. Seabed builds physical warmth by layering calibrated, multi-stop atmospheric horizon and altitude gradients underneath procedural inline SVG fractal grain (`feTurbulence`, `opacity 0.042–0.055`). The eye reads cotton rag paper in Version A and honed sea-glass limestone in Version B — with zero external noise PNGs and crisp 256-color GIF quantization.

3. **One Frame, One Calm Thought (Framed Hierarchy).**
   Inspired by Arc's spatial restraint, Seabed wraps calm reading and workspace canvases (`8–12 px` inner radius) inside softly framed outer shells (`22–32 px` outer radius) paired with quiet left navigation rails (`236–248 px`). Major sections open on `104–112 px` of vertical air; prose stays inside a humane `58–62 ch` measure (`560–600 px`). Unequal ideas are never forced into identical `3×2` grid boxes.

4. **Deceleration Over Acceleration (Aerodynamic Tactility).**
   Confidence in a desktop agent does not come from how violently a cursor leaps across the monitor — it comes from how effortlessly it *stops*. Every transition uses strictly GPU-composited properties (`transform` and `opacity`), cancels cleanly mid-flight when re-triggered, and lands with deliberate physics: buoyant aerodynamic feathering in Version A, taut wind-shear snap and magnetic lock in Version B.

5. **Honest Numbers in a Quiet Voice.**
   Seabed never buries real measurements beneath vague hype, and never dumps raw internal enums (`STALE_FRAME_ABORT`, `EPOCH_CANCELLED`, `DESTRUCTIVE CLICK!`) into alarming red banners. Every surface separates two clear registers: warm plain-English human copy in the foreground, accompanied by quiet `tabular-nums` monospace telemetry proving the exact millisecond, pixel, or dollar figure underneath.

6. **Dual Polarity, Mathematical Contrast, Zero Shortcut Aesthetics.**
   Both Version A and Version B are crafted natively for **Light and Dark** themes — breaking cleanly from dark-only developer cockpits. Every text-on-surface and text-on-gradient-stop pairing clears **`>= 4.95:1`** (comfortably exceeding WCAG 2.1 AA `4.50:1`), every interactive border and state indicator clears **`>= 3.25:1`** (exceeding WCAG 2.1 SC 1.4.11 `3.00:1`), `0` hex values are shared between Version A and Version B, and `#010101` (Win32 HUD chroma-key transparency) never appears anywhere in either palette.

### 1.2 The Anti-Vibecoded Manifesto

| Banned Pattern / Cliché | Exact Example Rejected | Why It Erodes Craft | Seabed Standard |
|---|---|---|---|
| **Default AI Typography Clichés** | `Inter`, `Space Grotesk`, `Playfair Display` | Instant signature of unedited template output; `Inter` homogenizes editorial voice, `Space Grotesk` reads as generic hype, `Playfair` introduces theatrical fashion contrast where calm utility belongs. | **Version A:** `Fraunces` + `Plus Jakarta Sans` + `IBM Plex Mono`. **Version B:** `Bricolage Grotesque` + `DM Sans` + `Fragment Mono`. All 21 Latin `.woff2` files bundled locally in `design/fonts/` under OFL-1.1 (zero CDN calls). |
| **KAIRO Font & Cobalt Echo** | `Geist` + `JetBrains Mono`; `#0007CD` / `#638CFF` on `#0F0F0F` | Blurs Seabed into sibling repository `adarshshukla4312/Kairo`, erasing Seabed's calm coastal-instrument character. | Original dual-polarity mineral/paper worlds: terracotta/sage/ochre/slate (A) and pine-teal/botanical-fig/moss/brass/rust (B). |
| **Legacy Cyan-on-Navy Neon** | `#090E1A` / `#0A0F1C` + `#22D3EE` / `#38BDF8` (legacy `web_dashboard.py` & `seabed_hud.py`) | Default dark-slate "hacker console" trope; causes glare fatigue on light desktops and gives every badge equal neon urgency (legacy `MUTED` `#475569` on `#0A0F1C` even fell below `3:1`). | Warm Alabaster & Peat-Umber (A) and Sea-Glass Limestone & Pelagic Slate (B) with mathematically verified AA/AAA contrast across all 7 states. |
| **Purple-Pink SaaS Mesh Blobs** | `#EC4899` / `#A855F7` / `#D946EF` blurred hero orbs | Signals generic generative-AI marketing wallpaper rather than a disciplined systems-engineered Windows assistant. | Low-saturation multi-stop horizon & altitude washes (`#F5E6D6`/`#E2ECE5`/`#EDF1F4` in A; `#E0ECE8`/`#E3EAF1`/`#F2E8E3` in B) anchored by fine `feTurbulence` grain. |
| **Uniform Bento Card Soup** | Symmetrical `3×2` dark-bordered card grids with centered icons | Flattens editorial hierarchy, wraps dissimilar ideas in repetitive chrome, and clutters quiet reading layouts. | Asymmetric editorial cadence: generous vertical air (`104–112 px`), narrow prose measures (`560–600 px`), unboxed copy paired with framed visual stages. |
| **Uncalibrated Scream Alerts** | Raw `#EF4444` banners + `DESTRUCTIVE CLICK!` / `EPOCH_CANCELLED` | Triggers startle fatigue and reads like a compiler crash log instead of a composed desktop partner. | Calibrated mineral danger tones (`#9E2D31`/`#F28E91` Crimson Shear in A; `#A13527`/`#F28F80` Rust Shear in B) paired with calm plain-English reassurance. |
| **Literal Skydiving Clipart & Mascots** | Parachute icons, cloud illustrations, cartoon eyes on floating orbs | Cheapens a subtle kinetic inspiration into novelty clipart — or clones KAIRO's two-eyed orb mascot. | Abstract pure-`<path>` horizon/altitude geometry (`Mark A` and `Mark B`) and aerodynamic physics expressed strictly through easing, spacing, elevation, and grain. |

---

## 2. The Skydiving Kinetic Metaphor System

**The Zero Clip-Art Covenant:** Nothing in Seabed will ever depict a parachute canopy, a jumping figure, clouds, goggles, or an airplane. Skydiving is not Seabed's *subject matter*; it is Seabed's **kinetic grammar** — a vocabulary for how an intelligent instrument moves through altitude layers, rides stillness without burning fuel, cuts cleanly across a sudden change of mind, and flares to a feather-light halt right before contact.

All eight kinetic concepts translate directly into Seabed engineering mechanics, spatial geometry, and GPU-composited (`transform`/`opacity`) motion curves:

| # | Kinetic Concept | Real Seabed Engineering Mechanism | Spatial / Visual Expression (Zero Clip-Art) | GPU Motion (`transform` / `opacity`) — Version A vs. Version B |
|---|---|---|---|---|
| **1** | **Altitude** | Vertical abstraction stack: Grounded Win32 OS desktop (`UIA`) → Floating HUD Pill (`WS_EX_TOPMOST`, `WS_EX_NOACTIVATE`) → Mode/Ablation rung (`R0` naive vs `R7` 4-loop; Voice vs Inline Text vs Gemini Live) → Deep trace inspection (`PhaseTrace` / `StepTrace`). | 5-step surface & elevation ladder (`well` → `ground` → `rail` → inset `canvas` → frosted floating pill → modal/toast) and Mark B's three graduated altitude bands. | **A:** Gentle vertical lift (`translateY(-2px -> 0)`, `340ms cubic-bezier(0.16, 1, 0.3, 1)`). **B:** Crisp stepped elevation lock (`translateY(-4px -> 0)`, `scale(0.985 -> 1)`, `250ms cubic-bezier(0.22, 1.18, 0.36, 1)`). |
| **2** | **Horizon Curvature** | Wide peripheral desktop awareness: the `observe` loop quietly maintains fresh `OSStateSlot` + `FrameSlot` snapshots without crowding the foreground task. | Multi-stop atmospheric horizon gradients across outer frames — subtly brighter along the upper horizon edge, settling into grounded density below — echoed in Mark A's asymmetric horizon arc above a benthic fold. | Ultra-slow ambient layer drift via `transform: translate3d(...)` on an oversized composited pseudo-layer (never repainting `background-position`), halted cleanly under `prefers-reduced-motion`. |
| **3** | **Air Density** | Acoustic & visual signal pressure: zero-burn stillness during idle (`$0.00/hr`) vs concentrated vocal energy (`18-bar` FFT spectrum, `0.365 ms` Silero VAD, `KingletGateONNX` `@not_yet` probability). | Calibrated `feTurbulence` grain (`opacity 0.055` A / `0.046` B in light) paired with frosted chrome compression (`blur(20px) saturate(1.5)` A / `blur(18px) saturate(1.6)` B) when hovering over dense canvas layers. | `scaleY()` compression across the 18 HUD waveform bars and smooth badge `opacity` modulation proportional to live acoustic energy and EOT confidence. |
| **4** | **Freefall Momentum** | Unblocked concurrent throughput: speculative `OSStateSlot.refresh()` fired at VAD onset (`0.0 ms` voice clock), streaming `\n`-delimited DSL (`LineParser.feed`) executing Step 1 in `781.5 ms` while Steps 2–3 still decode (`S6`, `2.25×` speedup), latest-wins `FrameSlot` (`3.35 ms` age). | Open horizontal timeline ribbons and overlapping concurrent tracks (`observe` / `listen` / `infer` / `execute`) instead of stacked sequential boxes. | High initial launch velocity (`cubic-bezier(0.16, 1, 0.3, 1)` in A; taut `cubic-bezier(0.2, 0.9, 0.25, 1)` in B) driving `scaleX()` and `translateX()` pipeline sweeps. |
| **5** | **Canopy Flare / Deceleration** | Pre-click safety arrest: Tier-1 `0.001 ms` `HWND` / `#MODAL_ACTIVE` identity check + Tier-2 `0.060 ms` `64×64` Gaussian-blurred ROI L1 `MAD > 12.0` (`STALE_FRAME_ABORT`, `100%` modal rejection) + destructive `ASK` confirmation before Win32 `SendInput`. | Soft expanding safety halo and composed `ASK` sheet rising gently above the shifted zone — never a flashing full-screen alarm. | **A (Signature):** Long, cushioned exponential flare (`460ms cubic-bezier(0.16, 1, 0.3, 1)`) — swift approach feathering smoothly to a zero-overshoot hover short of the target. **B:** Controlled aerodynamic flare-brake (`340ms cubic-bezier(0.2, 0.9, 0.25, 1)`) with a crisp arrest settle. |
| **6** | **Wind Shear** | Mid-flight voice barge-in: `192 ms` sustained voiced onset → `pause_for_speech()` freezes OS actions while keeping gathered notes → `TurnClassifier.classify_bargein` routes `stop` / `stop_and_answer` / `continue` / `steer` / `replace` → `trigger_bargein()` increments `ui_epoch`, cancels HTTP stream, and drains `action_queue` in `0.043 ms` p50 (`0` orphan clicks). | Clean lateral vector slice at the `ui_epoch` boundary: retired trajectory shears away horizontally while the steered or replaced plan enters cleanly. | **A:** Cross-vector slide (`translateX(-14px)` + `opacity: 0` in `220ms cubic-bezier(0.18, 0.94, 0.32, 1)`), new trajectory settles on `340ms` flare. **B (Signature):** Razor-sharp lateral shear (`165ms cubic-bezier(0.12, 0.98, 0.2, 1)`) with immediate epoch tick and instant mid-flight re-triggerability. |
| **7** | **Thermal Drift** | Buoyant idle & adaptive EOT hold: `LISTENING` calm breath → `HEARING` vocal lift → `FINISHING` Kinglet `@not_yet` tail extension (`640 ms` mid-clause vs `256 ms` safe short command, `2.8 s` cloud join hold) + `160×90` blurred `FrameDiffGate` exponential idle backoff (`0.5s → 1s → 2s → 5s`) gliding at `$0.00/hr`. | Uncrowded breathing margins and hairline pulse ribbons conveying sustained lift at zero compute burn, completely immune to `2 px` blinking text carets. | **A:** Warm buoyant wave (`drift_cycle: 3600ms`, `cubic-bezier(0.45, 0.05, 0.55, 0.95)`, gentle `translateY`/`scaleY` sine breath). **B:** Restrained instrument-needle micro-drift (`drift_cycle: 2800ms`, `cubic-bezier(0.42, 0, 0.58, 1)`, subtle `opacity` cadence that locks dead-still under `1.5%` diff). |
| **8** | **Dropzone Lock** | Grounding precision: Win32 UIA `#id` tree + Kinglet top-K ranking → automatic `768px` Set-of-Mark (SoM) JPEG escalation (`max_marks=40`, skipping text-only models) → HUD pill pass-through (`is_point_in_pill` → `set_pill_hidden(True)` → click → restore) → corner-bracket target box, cubic-eased ghost cursor, and concentric touchdown ripples. | Four minimal corner brackets converging onto the resolved control + graceful pill tuck-aside (`translateY` + `opacity`) whenever the target sits behind the HUD. | **A:** Soft converging brackets (`scale(1.12 -> 1.0)`, `340ms cubic-bezier(0.16, 1, 0.3, 1)`) with warm expanding touchdown ripple. **B:** Magnetic reticle lock (`scale(1.16 -> 0.99 -> 1.0)`, `250ms cubic-bezier(0.22, 1.18, 0.36, 1)`) with taut high-contrast click decay. |

---

## 3. Reactive Behavior Model Across Seabed's 6 Real Runtime Domains

Every bespoke interaction in `INTERACTION_IDS` (`design/seabed_tokens.py`) corresponds **1-to-1** to a real, code-verified Seabed runtime subsystem. Nothing is decorative theater; every curve, state badge, and interrupt rule reflects real production execution paths.

### 3.1 The 6-Domain × 6-Interaction Engineering Truth Table

| Canonical `interaction_id` | Interaction Name | Seabed Runtime Subsystem | Verified Code Constants & Measured Telemetry | Canonical State Flow | Mid-Flight Interruptibility & `prefers-reduced-motion` Parity |
|---|---|---|---|---|---|
| **`thermal-lift`** | **Thermal Lift** | **1. Acoustic Intake, Silero VAD & Kinglet Adaptive EOT Hold** | `16 kHz` WASAPI FIR mic → `32 ms` (`512`-sample) chunks (`src/audio_bargein.py`); Silero ONNX VAD (`0.365 ms` p50 chunk) + `512 ms` (`16`-chunk) pre-roll + speculative `OSStateSlot.refresh()` at VAD onset (`src/seabed_app.py`); local INT8 `KingletGateONNX` (`all-MiniLM-L6-v2`, `2–5 ms` CPU) scoring `@not_yet` / `@handoff` / `@none` (`src/kinglet_gate.py`); adaptive tail silence **`256 ms`** (`8` chunks, safe short command) / **`480 ms`** default / **`640 ms`** (`silence_chunks + 5` when `not_yet_prob >= 0.70`); cloud `TurnClassifier.classify_eot` **`2.8 s`** join window; **`220 ms`** post-action echo guard. | `LISTENING` (idle breath) → `HEARING` (18-bar spectrum + live partial + adaptive tail meter `256ms`/`480ms`/`640ms`) → `FINISHING` (Kinglet `@not_yet` / `2.8 s` hold buoyancy) → `THINKING` (joined dispatch) or calm `rejected_noise` return to `LISTENING`. | Clicking or re-triggering mid-hold cancels active `rAF`/Web Animation handles cleanly with zero overlapping timers; reduced-motion replaces vertical wave travel with calm opacity level bars and static tail-duration chips. |
| **`wind-shear-cut`** | **Wind-Shear Cut** | **2. Mid-Flight Barge-In, Pause Fence & `ui_epoch` Cancel / Steer / Replace** | **`192 ms`** (`6`-chunk live `--bargein-ms 192`; class default `9` chunks / `288 ms`) sustained voiced barge-in + loud monosyllable rescue (`should_rescue_loud_bargein`); non-destructive `planner.pause_for_speech()` clears `_speech_pause_ev` preserving gathered `READ`/`WIN`/`CLIP` notes; `TurnClassifier.classify_bargein` resolves `stop`, `stop_and_answer`, `continue`, `steer`, `replace`; `ConcurrentAgent.trigger_bargein()` bumps monotonic `ui_epoch`, cancels `active_infer_task`, drains `action_queue` in **`0.043 ms` p50** (`0.048 ms` p95, **`0` orphan clicks**, `100%` green final hit). | `ACTING` (`epoch=1`, blue target active) → `pause_for_speech` (mid-air hold) → branch: (a) `steer`/`continue` (`THINKING`, notes kept), (b) `replace` (`ABORTED` → `epoch=2`, old stream sheared, new target locked), or (c) `stop` (`ABORTED` → `LISTENING`). | Built specifically for rapid mid-flight clicks: every trigger increments `ui_epoch` monotonically and immediately retires prior animation promises with zero stale landings; reduced-motion performs an instant epoch tick and opacity crossfade. |
| **`dropzone-lock`** | **Dropzone Lock** | **3. UIA `#id` Grounding → `768px` Set-of-Mark Escalation & HUD Pill Pass-Through** | Single-pass Win32 UIA tree (`#1..#N`) ranked by Kinglet top-K (`rank_element_ids`, finishing common turns in one text call `387–509 ms`); automatic **`768px` Set-of-Mark JPEG** vision fallback (`max_width=768, quality=76, max_marks=40`) skipping text-only models (`gpt-oss-*`); self-collision pass-through (`hud.is_point_in_pill(x, y)` → `hud.set_pill_hidden(True)` via `SW_HIDE=0` → click → restore via `SW_SHOWNOACTIVATE=4`); corner-bracket box, cubic-eased ghost cursor (`0.18–0.22 s`), concentric click ripples. | `THINKING` (UIA scan) → direct `#id` lock OR `768px` SoM numbered mark escalation → pill tucks aside smoothly if covering target → target brackets lock → ghost cursor glides → concentric touchdown ripple → pill restores. | Interrupting mid-glide immediately cancels cursor travel and restores pill visibility (preventing any stuck-hidden HUD state); reduced-motion fades reticle & SoM badges in place and steps pill opacity cleanly out of the target zone. |
| **`canopy-flare`** | **Canopy Flare** | **4. Tier-1/2 Pre-Click Staleness Guard (`64×64` ROI MAD `> 12.0`) & Destructive `ASK` Gate** | Tier-1 (`0.001 ms` p50): active window `HWND`/URL + `#MODAL_ACTIVE` identity check; Tier-2 (`0.060 ms` p50 CPU): **`64×64`** local ROI crop with `3×3` Gaussian blur L1 **`MAD > 12.0`** (`ROI_SIZE=64, ROI_BLUR_KSIZE=3, ROI_MAD_THRESHOLD=12.0`) → **`STALE_FRAME_ABORT`** (`100%` modal rejection vs `100%` destructive clicks in `R0`, `0%` false aborts on blinking carets); optional Tier-3 DOM label check + Chrome caption guard (`BLOCKED_CAPTION`); destructive **`ASK`** response card (`12.0 s`, `"Yes"` / `"No"` monosyllable reply). | `ACTING` (approach vector active) → unexpected modal shifts ROI (`MAD 41.8 > 12.0`) → **Canopy Flare arrest** (`STALE_FRAME_ABORT`, cursor flares & halts short, `0` clicks fired) → composed `ASK` card invites `"Yes"` or `"No"`. | Re-triggering mid-flare resets modal overlay and cursor cleanly; reduced-motion swaps glide-and-brake animation for an instant arrest badge, static ROI diff readout (`MAD 41.8 > 12.0`), and calm `ASK` card fade. |
| **`still-air-drift`** | **Still Air Drift** | **5. Continuous Awareness Idle Gate (`160×90` `FrameDiffGate` + Exponential Backoff = `$0.00/hr`)** | `FrameDiffGate`: **`160×90`** `INTER_AREA` thumbnail + grayscale + `3×3` Gaussian blur (`PIXEL_DIFF_THRESHOLD=18, CHANGED_RATIO_THRESHOLD=0.015` [1.5% changed pixels]), **`1.624 ms` p50 CPU**; exponential backoff schedule **`(0.5s, 1.0s, 2.0s, 5.0s)`**; measured `S5` 60-second blinking-cursor result: **`15` frames checked, `0` triggers, `max_diff_ratio = 0.00007` (`0.007%`), `0` LLM calls, `$0.00/hr`** (vs naive 2 FPS `120` calls/min / `$2.33/hr`); instant reset to `0.5s` on genuine change `>= 1.5%`. | `STILL AIR` (blinking 2px caret → `Δ 0.007% < 1.5%` → backoff climbs `0.5s → 1s → 2s → 5s`, `$0.00/hr` flat) → real scene shift (`8.4% >= 1.5%`) → instant wake-up (`0.5s` cadence, fresh `FrameSlot` overwrite at `3.35 ms`). | Toggling between "Blinking Caret" and "Scene Change" mid-cycle immediately cancels pending backoff timers; reduced-motion steps opacity calmly across the four backoff rungs without continuous floating oscillation. |
| **`altitude-switch`** | **Altitude Switch** | **6. Mode Switching, Streaming `\n`-DSL, R0-vs-R7 Ablation & `PhaseTrace`/`StepTrace` Failover** | Modes: Unified Voice/Text Planner, Inline Pill Text Entry (clears/restores `WS_EX_NOACTIVATE` + `_prev_fg_hwnd`), Native Gemini Live (`--gemini-live`, `--duplex`); ablation ladder `R0` (`1,227.3 ms`, `1,301` in / `78.6` out tok, `$0.000443`) → `R4` (`513.4 ms`, compact DSL) → `R7` (`884.3 ms`, `515` in / `14.0` out tok, `$0.000150`; trimmed v2 `$0.000112`, `-74.6%`; `S6` 3-step `1,761.7 ms` → `781.5 ms` 1st action, `2.25×`); `\n`-DSL (`C #id`, `T`, `K`, `S`, `READ`, `ASK`, `SAY`, `DONE`, ~83% fewer output tokens); failover chain (`qwen3.8-27b` → `gpt-oss-120b` → `gemini-3.5-flash-lite` → `gpt-oss-20b`) honoring HTTP `429` `Retry-After` cooldowns (`15–1800 s`); `PhaseTrace` (`800 ms` budget) & `StepTrace` logs. | Frosted sliding capsule switches altitude (`Voice` / `Inline Text` / `Gemini Live` / `R0 vs R7`) → streaming `\n`-DSL lines arrive sequentially → smooth `grid-template-rows: 0fr → 1fr` disclosure opens `PhaseTrace` budget bar & `StepTrace` HTTP `429` failover hop. | Rapid mode switching retargets the capsule `translateX()` mid-flight and cancels stale DSL stream intervals cleanly; reduced-motion highlights the selected segment immediately and expands trace disclosures without glide delay. |

### 3.2 Canonical 7-State HUD Invariant (`src/seabed_hud.py`)

Both the native Win32/Tkinter HUD (`src/seabed_hud.py`) and its interactive web counterpart (`hud-pill` surface) preserve the exact 7 runtime states:
`LISTENING`, `HEARING`, `THINKING`, `ACTING`, `ABORTED`, `MUTED`, `ERROR`.

- Win32 transparent chroma-key `_CHROMA = "#010101"` is **strictly reserved** for window transparency and forbidden from every design token.
- To make Version A and Version B unmistakably testable even in the floating pill itself, **Version A** renders a **warm sunlit alabaster pill (`#F9F4EB`)** with earthy high-contrast state rings (`5.86:1–7.29:1`), whereas **Version B** renders a **deep pelagic slate instrument pill (`#151D21`)** with luminous calibrated mineral indicators (`7.12:1–9.36:1`).

---

## 4. Aesthetic Anchor Alignment: The Essence of Arc

Before drawing a single token, we studied **both eras of Arc Browser's public craft directly from primary sources**:

### 4.1 Primary Anchor 1 — `npx getdesign@latest add arc` (`DESIGN.md`)
- **Typographic Pairing Principle:** *"Serif for feeling, grotesque for instruction."* Display headlines (`76 px` / `64 px` / `48 px`) carry tight negative tracking (`-0.057em` to `-0.04em`), paired with airy feather-light UI sans prose (`350` weight, `20 px / 1.45` lead and `17 px / 1.54` body) where inline emphasis steps softly (`350 → 400`) instead of screaming in heavy bold, and tracked uppercase monospace eyebrows (`13 px`, `+0.14em` tracking) reserved exclusively for short structural labels.
- **Breathing Room & Editorial Scale:** Spacing progression `4 / 9 / 16 / 24 / 32 / 72 / 100 / 116 / 150 px`. Major sections open on `116–150 px` of vertical space; desktop layout anchors near `1069 px` inside generous outer margins; reading prose caps around `590–660 px`.
- **Framing, Micro-Hairlines & Tactile Key Chips:**
  - Generously rounded visual frames (`32 px` radius in Version A; crisper `22 px` machined radius in Version B).
  - Whisper-thin `0.5 px` hairline rings (`box-shadow: 0 0 0 0.5px ...`) rather than heavy solid `1–2 px` box borders everywhere.
  - Tactile keyboard chips with subtle vertical gradient highlight and a crisp `2 px` physical bottom ledge (`inset 0 2px 2px ..., 0 2px 0 ...`).
  - Floating pill switchers pairing soft ambient shadow with translucent frosted glass (`backdrop-filter: blur(20px) saturate(1.5–1.6)`).

### 4.2 Primary Anchor 2 — `https://arc.net/faq` & `style_0.css`
- **Archival Warmth & Intimate Reading Calm:** Classic Arc `/faq` sets its ground to warm archival buttercream (`#FFFCEC`, accompanied by `#F5F4E2` / `#E1E0CE`), locks reading columns to an unhurried `500 px` column, and presents unboxed prose with generous line-height (`1.75`).
- **Framed Left Sidebar + Calm Inset Canvas (`.window--arc` & `.window--dia`):** Outer atmospheric chrome wraps the inner workspace (`9.7 px` / `6 px` shell padding), pairing a `226.5–249 px` left rail (quiet `0.75 px` dividers, recessed command wells, smooth `grid-template-rows: 0fr → 1fr` disclosures at `280ms cubic-bezier(0.16, 1, 0.3, 1)`) with a calm `8–12 px`-radius inset canvas.
- **Inline SVG Fractal Grain (`.window--arc:before`):** Procedural `feTurbulence type="fractalNoise" baseFrequency="0.9" numOctaves="2" stitchTiles="stitch"` with `feColorMatrix` alpha `0.55` at `opacity: 0.06` (`pointer-events: none`). Seabed refines this exact technique into dual light/dark inline SVG data URIs (`0.055`/`0.048` in A; `0.046`/`0.042` at `baseFrequency="0.95"` in B) — zero external image fetches, zero muddiness, and clean GIF palette compression.
- **Earnest Human Cadence:** Direct, warm, unhurried first-person copy that respects the user's intelligence (*"No, absolutely not. Zero chance. Never."*).

### 4.3 What Seabed Deliberately Leaves Behind from Arc

| Arc Detail Inspected | Why Seabed Leaves It Behind | Seabed's Original Choice |
|---|---|---|
| `Inter` fallback recommended in `arc/DESIGN.md` | Explicitly banned as a generic AI/template default (`ORIGINAL_REQUEST.md`). Also never reference commercial `Exposure VAR`, `ABC Oracle`, `ABC Favorit Mono`, or `Marlin`. | Local OFL WOFF2 stacks: `Fraunces` + `Plus Jakarta Sans` + `IBM Plex Mono` (A) and `Bricolage Grotesque` + `DM Sans` + `Fragment Mono` (B). |
| Dec 2026 stark `#0B0B0B` / `#FFFFFF` monochrome farewell & classic `#3139FB` royal blue | Either too austere for daily voice telemetry or too unmistakably tied to Arc's own brand blue (`#3139FB` is in `BANNED_HEXES`). | Calibrated mineral/coastal dual-polarity palettes with warm terracotta/sage/ochre (A) and pine-teal/botanical-fig/moss/brass (B). |
| macOS traffic-light dots, browser URL bars, scalloped paper tears, Dia glyphs | Seabed is a Windows desktop voice assistant, not a web browser. | Clean framed workspace rails, tactile key chips, floating HUD pill, and pure geometric horizon/altitude surfaces. |
| Triple-ribbon "A" logomark | Belongs strictly to Arc. | Original pure-`<path>` Seabed marks: **Horizon Arc & Benthic Fold** (A) and **Stepped Altitude & Dropzone Notch** (B). |

---

## 5. Explicit KAIRO Differentiation (`adarshshukla4312/Kairo`)

Because `adarshshukla4312/Kairo` is the repository author's own sibling multimodal/voice orchestrator — and because Seabed's legacy `#090E1A` / `#22D3EE` dashboard drifted uncomfortably close to dark-cockpit territory — we audited KAIRO directly (`Kiaro/DESIGN.md`, `index.css`, `GrainBackdrop.tsx`, `TopControlBar.tsx`, `KairoPillFluid.tsx`, `kairo-symbol-fluid.svg`) to guarantee **complete visual, structural, kinetic, and verbal independence**.

| Dimension | KAIRO (`adarshshukla4312/Kairo`) — Explicitly Avoided | Seabed Version A (*Alabaster & Canopy Flare*) | Seabed Version B (*Limestone & Wind-Shear*) |
|---|---|---|---|
| **Color Polarity** | Dark-only (`#0F0F0F` obsidian floor, `#000000` telemetry wells, zero light mode). | **Dual Light + Dark** (Default Light: Warm Alabaster `#FAF6EE` + Sunlit Sheet `#FFFDF9`; Dark: Warm Peat-Umber `#161311`). | **Dual Light + Dark** (Default Light: Sea-Glass Limestone `#F2F5F4` + Calm Paper `#FAFCFB`; Dark: Deep Pelagic Slate `#12181B`). |
| **Accent World** | Electric Cobalt (`#0007CD` / `#638CFF` Contrast-Split Blue Rule; both hard-banned in `BANNED_HEXES`). | Terracotta Flare (`#A14023`/`#EC997C`), Horizon Slate (`#34546C`/`#97B9D4`), Coastal Sage (`#295D4D`/`#7FCAB3`), Ochre Thermal (`#7F5310`/`#E8BD6F`), Crimson Shear (`#9E2D31`/`#F28E91`). | Altimeter Pine-Teal (`#1D5754`/`#7BCAC4`), Dusk Botanical Fig (`#62416A`/`#CBA6D6`), Mineral Moss (`#2C603D`/`#87CC99`), Brass Thermal (`#7B5313`/`#E3BA6D`), Rust Shear (`#A13527`/`#F28F80`). |
| **Typography** | `Geist` / `Inter` + `JetBrains Mono` (`11–24 px` compact cockpit scale, zero serif, zero fluid `clamp()`). | `Fraunces` (editorial soft serif, `clamp(2.75rem, 5vw, 4.5rem)`, `-0.04em`) + `Plus Jakarta Sans` + `IBM Plex Mono`. | `Bricolage Grotesque` (sculptural grotesque, `clamp(2.6rem, 4.8vw, 4.25rem)`, `-0.038em`) + `DM Sans` + `Fragment Mono`. |
| **Workspace Layout** | Viewport-locked `100dvh` cockpit: `56 px` top bar (`TopControlBar.tsx`) + fixed `380–420 px` right telemetry rail; no sidebar. | **Arc-inspired framed left sidebar** (`248 px`, `#F1EAE0`) + calm inset canvas (`#FFFDF9`, `12 px` radius, `32 px` outer frame); responsive `1280×720+` and `375×812`. | **Arc-inspired framed left sidebar** (`236 px`, `#E5ECE9`) + calm inset canvas (`#FAFCFB`, `8 px` radius, `22 px` outer frame); responsive `1280×720+` and `375×812`. |
| **Grain & Surface** | WebGL `<GrainGradient>` (`@paper-design/shaders-react`) in dark navy/cobalt corner glows. | Zero-WebGL inline SVG `feTurbulence` (`baseFrequency=0.9`, `opacity=0.055/0.048`, `160 px`) over sunlit apricot-sand / sage-haze / cirrus washes. | Zero-WebGL inline SVG `feTurbulence` (`baseFrequency=0.95`, `opacity=0.046/0.042`, `140 px`) over celadon mist / cloud-slate / muted shell washes. |
| **Logo & Identity** | Anthropomorphic circular cobalt orb (`kairo-symbol-fluid.svg`) with **two vertical `#F5F6F8` capsule eyes** peeking behind a dock. | **Mark A ("Horizon Arc & Benthic Fold"):** Pure-`<path>` abstract asymmetric dual-arc canopy curving over a calm seabed contour with open thermal negative space (zero face, zero eyes). | **Mark B ("Stepped Altitude & Dropzone Notch"):** Pure-`<path>` geometric silhouette of three graduated altitude bands converging onto a benthic dropzone notch (zero face, zero eyes). |
| **Motion Metaphor** | Viscous WebGL liquid wave (`KairoPillFluid.tsx`) sloshing inside a dark dock. | **Buoyant Canopy Flare:** Cushioned `cubic-bezier(0.16, 1, 0.3, 1)` deceleration (`140–460 ms`), GPU `transform`/`opacity` only. | **Taut Wind-Shear & Magnetic Lock:** `cubic-bezier(0.2, 0.9, 0.25, 1)` shear & `cubic-bezier(0.22, 1.18, 0.36, 1)` magnetic lock (`95–340 ms`), GPU `transform`/`opacity` only. |
| **Voice & Tone** | Control-room pipeline codes (`B1_MICRO`, `P4_SPEC_PARALLEL_VERIFY`). | Warm atelier notebook — human, sensory, unhurried plain English + quiet mono telemetry. | Quiet flight-instrument wit — crisp, observant, reassuring plain English + quiet mono telemetry. |

**Non-Aesthetic Engineering Discipline Retained:** Seabed keeps the engineering rigor worth admiring in KAIRO — pure-`<path>` SVGs with zero `<text>`/`<tspan>`, optical tuning down to `16 px`, `font-variant-numeric: tabular-nums` on every latency/cost readout, clear `:focus-visible` outlines, and full `prefers-reduced-motion` parity — while forging a 100% independent visual language.

---

## 6. Dual Conceptual Architecture: Version A vs. Version B

Version A and Version B are **two complete, equally production-grade brand systems** — never a "good vs. bad" pair and never a simple light/dark toggle. Every hex below is mathematically calibrated to match `design/tokens_a.json`, `design/tokens_b.json`, `design/tokens_a.css`, and `design/tokens_b.css` with **zero drift**.

### 6.1 Mathematical WCAG 2.1 AA Calibration Proof
During palette calibration, initial draft muted inks (`#736C65` in A; `#64747A` in B) scored below `4.50:1` against the recessed framed rail and well surfaces (`4.33:1` and `4.05:1`). Both muted inks and light-mode semantic accents were mathematically darkened inside their exact hue families so **every text token and semantic accent clears `>= 4.95:1` across all 5 light surfaces (`ground`, `rail`, `canvas`, `elevated`, `well`) AND every single atmospheric gradient hex stop**, while **every UI boundary/border clears `>= 3.25:1`** (WCAG 2.1 SC 1.4.11):
- **Version A muted ink calibrated to `#625B54`:** `6.20:1` (`ground`), `5.59:1` (`rail`), `6.57:1` (`canvas`), `5.89:1` (`elevated`), `5.16:1` (`well`). Minimum text-on-surface ratio across all of Version A: **`4.96:1`**; minimum gradient-stop text ratio: **`5.01:1`**; minimum UI boundary ratio: **`3.34:1`**.
- **Version B muted ink calibrated to `#506066`:** `5.97:1` (`ground`), `5.46:1` (`rail`), `6.36:1` (`canvas`), `5.73:1` (`elevated`), `5.10:1` (`well`). Minimum text-on-surface ratio across all of Version B: **`4.95:1`**; minimum gradient-stop text ratio: **`4.95:1`**; minimum UI boundary ratio: **`3.25:1`**.
- **Dark-mode button contrast split:** Luminous dark-mode accents carry deep chromatic ink (`#1C1410`, `#121A21`, `#10211B`, `#211708`, `#261012` in A; `#0D1D1C`, `#1D1321`, `#0E1F14`, `#211707`, `#26100D` in B), yielding **`7.76:1–10.03:1`** on dark-mode filled controls.
- **Strict Disjointness & Chroma-Key Safety:** `0` hex colors are shared globally between Version A and Version B, and `0` occurrences of Win32 chroma-key `#010101` exist anywhere in either token file.

### 6.2 Complete Side-by-Side Specification Matrix

| Dimension | Version A — *"Alabaster & Canopy Flare"* | Version B — *"Limestone & Wind-Shear"* |
|---|---|---|
| **Archetype** | **Warm Sunlit Editorial Atelier.** Cotton rag paper, warm mineral pigments, buoyant deceleration that feathers to a whisper on landing. | **Crisp High-Altitude Atmospheric Instrument.** Honed limestone drafting table, cool sea-glass clarity, taut shear cut and magnetic reticle lock. |
| **Tagline** | *"One breath ahead of your hands."* | *"Zero point zero four milliseconds to let go."* |
| **Light Surfaces (`ground` / `rail` / `canvas` / `elevated` / `well`)** | Warm Alabaster `#FAF6EE` · Parchment Mist `#F1EAE0` · Sunlit Sheet `#FFFDF9` · Warm Linen `#F6F0E6` · Recessed Clay `#EAE1D5` | Sea-Glass Limestone `#F2F5F4` · Mineral Mist `#E5ECE9` · Calm Paper `#FAFCFB` · Cool Chalk `#EBF1EF` · Recessed Shale `#DCE5E2` |
| **Light Inks (`primary` / `secondary` / `muted` / `eyebrow`)** | `#1C1917` · `#524C46` · `#625B54` · `#645D56` | `#161E21` · `#435258` · `#506066` · `#526268` |
| **Light UI Borders (`subtle` / `default` / `strong`)** | `#DDD3C5` (`0.75px` hairline) · `#82786C` · `#61584F` | `#CBD7D3` (`1px` hairline) · `#6E7F85` · `#4E5E64` |
| **Dark Surfaces (`ground` / `rail` / `canvas` / `elevated` / `well`)** | Warm Peat-Umber `#161311` · Charcoal Clay `#1F1B18` · Dark Umber `#1B1714` · Warm Stone `#27221E` · Deep Earth `#120F0D` | Deep Pelagic Slate `#12181B` · Twilight Stone `#1A2226` · Dark Pelagic `#161E22` · Mineral Deck `#222C31` · Abyssal Well `#0E1316` |
| **Dark Inks (`primary` / `secondary` / `muted` / `eyebrow`)** | `#F6F1E7` · `#C9C0B5` · `#A99F94` · `#AEA498` | `#EFF4F3` · `#B9C7CB` · `#9AAAB0` · `#9EAEB4` |
| **Calibrated Accents (Light / Dark)** | Primary (Terracotta Flare): `#A14023` / `#EC997C`<br>Secondary (Horizon Slate): `#34546C` / `#97B9D4`<br>Success (Coastal Sage): `#295D4D` / `#7FCAB3`<br>Warning (Ochre Thermal): `#7F5310` / `#E8BD6F`<br>Danger (Crimson Shear): `#9E2D31` / `#F28E91` | Primary (Altimeter Pine-Teal): `#1D5754` / `#7BCAC4`<br>Secondary (Dusk Botanical Fig): `#62416A` / `#CBA6D6`<br>Success (Mineral Moss): `#2C603D` / `#87CC99`<br>Warning (Brass Thermal): `#7B5313` / `#E3BA6D`<br>Danger (Rust Shear): `#A13527` / `#F28F80` |
| **Atmospheric Hero Gradient Stops (Light / Dark)** | Light: `#F5E6D6` · `#E2ECE5` · `#EDF1F4` over `#FAF6EE → #F5EFE5`<br>Dark: `#291C17` · `#1A2220` · `#211A16` over `#161311 → #1B1714` | Light: `#E0ECE8` · `#E3EAF1` · `#F2E8E3` over `#F2F5F4 → #E8EFED`<br>Dark: `#152326` · `#1F1B26` · `#172126` over `#12181B → #161E22` |
| **Signature Native HUD Pill (`src/seabed_hud.py`)** | **Light Warm Alabaster Pill** (`#F9F4EB` fill, `#82786C` rim, `#1C1917` text; 7 states `5.86:1–7.29:1`, min UI `3.69:1`) | **Dark Deep Pelagic Pill** (`#151D21` fill, `#6B818A` rim, `#EFF4F3` text; 7 states `7.12:1–9.36:1`, min UI `3.84:1`) |
| **Typography Triad (Local OFL WOFF2 in `design/fonts/`)** | **12 local files:** `Fraunces` (`400/500/600` normal & italic, `-0.04em`) + `Plus Jakarta Sans` (`300/400/500/600`) + `IBM Plex Mono` (`400/500`, `tabular-nums`, `0.14em` eyebrows) | **9 local files:** `Bricolage Grotesque` (`400/500/600/700`, `-0.038em`) + `DM Sans` (`300/400/500/600`) + `Fragment Mono` (`400`, `tabular-nums`, `0.15em` eyebrows) |
| **Procedural Grain (`feTurbulence`)** | `fractalNoise`, `baseFrequency=0.9`, `numOctaves=2`, `alpha=0.55`, `160 px` tile, `opacity: 0.055` (`multiply`) light / `0.048` (`soft-light`) dark | `fractalNoise`, `baseFrequency=0.95`, `numOctaves=2`, `alpha=0.50`, `140 px` tile, `opacity: 0.046` (`multiply`) light / `0.042` (`screen`) dark |
| **Radii & Layout Geometry** | Soft editorial silhouette: `key: 6px`, `sm: 8px`, `md: 14px`, `lg: 20px`, `inset: 12px`, `frame: 32px`, `pill: 9999px`; `shell_pad: 10px`, `sidebar_w: 248px`, `prose_max_ch: 58` | Crisp machined silhouette: `key: 4px`, `sm: 6px`, `md: 10px`, `lg: 14px`, `inset: 8px`, `frame: 22px`, `pill: 9999px`; `shell_pad: 8px`, `sidebar_w: 236px`, `prose_max_ch: 62` |
| **Elevation & Iconography** | Warm umber diffused shadows (`rgba(38, 28, 20, ...)`); `1.5 px` stroke, `round` caps & joins (`organic-humanist-line`) | Cool pelagic architectural shadows (`rgba(12, 22, 28, ...)`); `1.75 px` stroke, `square` caps, `miter` joins (`precision-instrument-line`) |
| **Motion Curves & Timings** | `primary_settle: cubic-bezier(0.16, 1, 0.3, 1)` · `spring_settle: cubic-bezier(0.24, 1.12, 0.38, 1)` · `shear_abort: cubic-bezier(0.18, 0.94, 0.32, 1)` · `140 / 220 / 340 / 460 ms` (`drift_cycle: 3600ms`) | `primary_settle: cubic-bezier(0.2, 0.9, 0.25, 1)` · `spring_settle: cubic-bezier(0.22, 1.18, 0.36, 1)` · `shear_abort: cubic-bezier(0.12, 0.98, 0.2, 1)` · `95 / 165 / 250 / 340 ms` (`drift_cycle: 2800ms`) |
| **Pure-`<path>` Logo Suite (`design/logos/`)** | **Mark A ("Horizon Arc & Benthic Fold"):** Sculpted asymmetric dual-arc canopy curving above a calm benthic horizon line with an open thermal negative-space pocket; paired with bespoke pure-`<path>` lowercase `seabed` wordmark. | **Mark B ("Stepped Altitude & Dropzone Notch"):** Three graduated curved altitude bands converging decisively onto a calm benthic dropzone notch; paired with bespoke pure-`<path>` sculptural `Seabed` wordmark. |

---

## 7. Editorial Voice, Tone & Micro-Copy Matrix

### 7.1 Five Voice Rules

1. **Two-Register Separation.** Every Seabed status and card keeps **Human Voice** (warm plain English in Display or UI Sans) cleanly distinct from **Telemetry Proof** (quiet `tabular-nums` monospace eyebrow or footer carrying exact ms/px/cost evidence). Never fuse them into `STATUS: EPOCH_CANCELLED (0.04ms)`.
2. **Poise Under Interruption.** When a popup hijacks focus (`S3`), a user cuts in mid-breath (`S4`), or an inference provider returns HTTP `429`, Seabed confirms safety and next steps calmly — zero exclamation-mark panic, zero ALL-CAPS blame.
3. **Em-Dashes & Single-Word Italic Warmth.** Borrow Arc's quiet human rhythm: concise clauses linked with an em-dash (`—`), using single-word italic stress sparingly in Version A editorial headings (*"Built to wait in* still *air."*) and dry precision in Version B (*"Fast enough to* let go*."*).
4. **Grounded Truth Only.** Every line reflects real Seabed mechanics (`0.043 ms` epoch cancel, `$0.00/hr` caret stillness, `64×64` ROI MAD guard, `256 ms` / `640 ms` adaptive tail silence, pill auto-hide pass-through). Zero inflated claims.
5. **Distinct Personalities Across A & B.** Version A writes like a **warm atelier notebook** (grounded in breath, hands, light, and unhurried craft). Version B writes with **quiet flight-instrument wit** (crisp, observant, lightly buoyant, never bureaucratic).

### 7.2 Ten-Scenario Micro-Copy Matrix

| # | Runtime Scenario | Legacy / Robotic Anti-Pattern (Observed Previously) | Version A Copy (*Alabaster & Canopy Flare*) | Version B Copy (*Limestone & Wind-Shear*) | Quiet Mono Telemetry Companion (`tabular-nums`) |
|---|---|---|---|---|---|
| **1** | **Listening (Ready / Idle)** | `Listening — say a command...` / `READY • Online STT (en-IN) + Isoquant` | **Listening softly — speak whenever you're ready.** | **Mic open — clear air, waiting on your word.** | `LISTENING · SILERO 0.37ms · KINGLET LOCAL` |
| **2** | **Hearing / EOT Hold (`FINISHING`)** | `Hearing you...` / `FINISHING • Keep speaking...` | **Still with you — take your breath, finish the thought.** | **Holding the line — mid-clause pause detected.** | `HEARING · @not_yet 0.78 · TAIL 640ms · HOLD 2.8s` |
| **3** | **Barge-In Steer (`steer` / `continue`)** | `STEER • Updating plan...` | **Heard you — keeping what I gathered and shifting course.** | **Course adjusted — notes kept, plan re-trimmed.** | `STEER · PAUSE_FENCE · NOTES PRESERVED · EPOCH 2` |
| **4** | **Barge-In Abort / Replace (`ABORTED`)** | `BARGE-IN • 0.04ms` / `EPOCH_CANCELLED` / `STOPPED • Cancelled` | **Dropped cleanly — switched mid-breath, nothing clicked.** | **Sheared cleanly — prior run cleared, zero orphans.** | `ABORTED · UI_EPOCH +1 · 0.043ms · 0 ORPHANS` |
| **5** | **SoM Vision Escalation (`768px`)** | `Visual SoM check (768px)...` | **Taking a closer look — the window tree was quiet here.** | **Escalating to visual marks — scanning the frame.** | `SOM_VISION · 768PX JPEG · 40 MARKS · UIA FALLBACK` |
| **6** | **Stale Frame Abort (`64×64` ROI MAD `> 12.0`)** | `STALE_FRAME_ABORT` / `DESTRUCTIVE CLICK!` | **Hold — the screen shifted right under us. Hands stayed off.** | **Flared short — popup crossed the dropzone before click.** | `STALE_ABORT · TIER-2 ROI 64×64 · MAD 41.8 > 12.0 · 0.06ms` |
| **7** | **Destructive `ASK` Confirmation** | `ASK • Awaiting reply` / `Need your input.` | **Before I touch that — say yes if you'd like me to proceed.** | **Confirm before release — say yes to commit, no to hold.** | `ASK · DESTRUCTIVE GUARD · AWAITING YES / NO` |
| **8** | **`$0.00/hr` Idle Hold (`FrameDiffGate`)** | `$0.00 IDLE BURN` / `4-Layer Local Gate: 0 calls ($0.00/hr actual)` | **Nothing moved but your cursor — resting at zero spend.** | **Still air — blinking caret ignored, zero calls spent.** | `DIFF_GATE 160×90 · Δ 0.007% < 1.5% · BACKOFF 5.0s · $0.00/hr` |
| **9** | **Provider Failover (HTTP `429` / `5xx`)** | `ERR` / `http_429` / raw error toast | **Primary route paused to cool down — gliding onto backup.** | **Rate limit hit — rerouted cleanly to fallback engine.** | `STEP_TRACE · HTTP 429 · COOLDOWN 60s · FAILOVER -> GPT-OSS-120B` |
| **10** | **Empty / Muted State (`MUTED`)** | `MIC MUTED • Click pill to type` | **Mic resting — click here to type without losing your window.** | **Quiet mode — click pill to type; focus stays where you left it.** | `MUTED · INLINE ENTRY READY · NOACTIVATE PRESERVED` |

---

## 8. Governance & Verification Invariants

This philosophy is enforced continuously by code, schema, and independent visual critique:

1. **Machine-Readable Single Source of Truth (`design/`):**
   - Schema: `design/tokens_schema.json` (JSON Schema Draft 2020-12 enforcing all 11 top-level token sections).
   - Dual token definitions: `design/tokens_a.json` & `design/tokens_b.json`.
   - Dual non-colliding stylesheets: `design/tokens_a.css` & `design/tokens_b.css` (`[data-variant="a"|"b"]`, `[data-theme="light"|"dark"]`, 6 surface utilities, `@media (prefers-reduced-motion: reduce)` and `[data-reduced-motion="true"]`).
   - Python contract & validator: `design/seabed_tokens.py` (`load_tokens`, `contrast_ratio`, `validate_token_spec`, `validate_pair_distinctness`, `SURFACE_IDS`, `INTERACTION_IDS`, `HUD_STATE_KEYS`, `BANNED_FONTS`, `BANNED_HEXES`, `HUD_CHROMA_KEY`).
   - Offline OFL font bundle: `design/fonts/` (`21` unmodified `@fontsource/*` Latin `.woff2` files — `12` Version A, `9` Version B — plus `design/fonts/LICENSES.txt`, zero external font requests).

2. **Hard Automated Quality Gates:**
   - `validate_token_spec(load_tokens("a"), verify_fonts_exist=True) == []`
   - `validate_token_spec(load_tokens("b"), verify_fonts_exist=True) == []`
   - `validate_pair_distinctness(load_tokens("a"), load_tokens("b")) == []`
   - Every pure-`<path>` SVG in `design/logos/` (Milestone M2) carries **`0` `<text>`, `<tspan>`, or `<image>` nodes** and reads crisply at `16 px`, `32 px`, `64 px`, and `256 px` on light, dark, and grainy grounds.
   - `grep -rni 'skydive' src/` MUST remain **`0` hits** across every milestone (including Milestone M3 `src/seabed_hud.py`).
   - Zero console/page/asset errors and zero horizontal overflow at `1280×720+` desktop and `375×812` mobile in headless Chromium.

3. **Six-Dimension Visual Critic Rubric (Mandatory Build → Render → Critique → Rebuild Loop):**
   Every visual surface, logo sheet, and recorded GIF passes independent evaluation across:
   1. **Personal, human-crafted quality** (zero AI/vibecoded clichés, authentic Seabed identity).
   2. **Grainy-gradient tactile depth** (subtle authentic fine grain layered cleanly over atmospheric gradients, never flat and never muddy).
   3. **Arc-caliber spatial layout & UX** (framed hierarchy, quiet left navigation, generous whitespace, effortless side-by-side A/B comparison).
   4. **Color subtlety & harmony** (restrained calibrated tones with verified WCAG 2.1 AA contrast across light & dark).
   5. **Logo originality & optical craft** (memorable pure-`<path>` marks legible from `16 px` through `256 px`, zero resemblance to Arc or KAIRO).
   6. **Motion smoothness & distinct A/B character** (GPU-composited, mid-flight interruptible, reduced-motion parity, zero clipping or flicker across all 24 two-pass `ffmpeg` GIFs).
