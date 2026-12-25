# Seabed Design Philosophy — Dual Variants (Canopy Daylight & Stratosphere Freefall)

> **App Name:** Strictly **Seabed** everywhere. Skydiving is our visual and kinetic metaphor—never the application name.

---

## 1. Why Seabed Needs Its Own Visual Language

Seabed is a sub-second, 4-loop concurrent Windows desktop agent (`observe`, `listen`, `infer`, `execute`). Legacy computer-use agents stall in serial request-response loops—freezing between screenshot, reasoning, and click. Seabed drops straight into freefall: it streams actions before speech finishes, drops stale frames via latest-wins `FrameSlot`, gates every click against a `64x64` Landing Zone ROI check, and snaps the ripcord in under `10 ms` whenever the user barges in.

Generic AI "control rooms" (dark single-mode dashboards centered around a glowing WebGL orb and `Stage 0 -> Stage 4` pipeline tabs) hide that kinetic speed behind bureaucratic chrome. Seabed instead translates **skydiving** into playful, legible, human-first spatial craft—combining the **warm editorial storytelling, expressive serif/grotesque/mono typography, tactile keycaps, and dramatic horizon transitions** of classic editorial browser craft with **avionics-grade precision**.

---

## 2. The Seven Skydive Visual & Kinetic Metaphors

| Metaphor | Seabed Engine Reality | Visual & Interaction Expression |
| :--- | :--- | :--- |
| **Canopy** | Safety bounds & state containment (`SeabedHUD` pill, modal & staleness guard) | Buoyant protective capsule framing active state without occluding the desktop |
| **Altimeter** | Real-time latency & epoch telemetry (`glass_to_action_ms`, `ui_epoch`, `$0.00/hr` idle) | Precision numeric mono readouts, swept bezel arc, and notched mode rail |
| **Freefall** | Unblocked streaming execution (Action 1 runs while Actions 2–3 stream) | Zero-wait staggered cards and live action streams with no blocking spinners |
| **Slipstream** | Concurrent 4-loop flow (`FrameSlot` latest-wins, zero queue buildup) | Diagonal glass-bar airflow planes and horizontal `clip-path` wipes |
| **Ripcord** | Instantaneous mid-sentence barge-in & `Esc` / `STOP` abort (`<10 ms`, 0 orphan clicks) | Elastic coral ripcord handle (A) or two-stage cockpit latch (B) with instant `ui_epoch` fence |
| **Landing Zone (LZ)** | Grounded target lock (`64x64` ROI check + corner-bracket reticle + click ripple) | Corner brackets converging onto target coordinates with concentric ripple confirmation |
| **Thermals** | Voice activity uplift (18-bar waveform + Silero VAD + Kinglet turn gate) | Rising breath-driven thermal bars that expand inline command surfaces on click |

---

## 3. Essence Without Imitation & Kairo Divergence

### Editorial & Tactile Essence (Adapted Originally)
- **Editorial Contrast & Warmth:** Paper-white/cream daylight (`#FFFCEA`) colliding with deep stratosphere ink (`#111827`) via scalloped horizon cuts, paired with high-voltage cobalt (`#3139FB`) and signal coral (`#FF5A36`).
- **Expressive Type Hierarchy:** Tightly tracked serif (`Newsreader` at `-0.04em`) or expressive geometric grotesque (`Bricolage Grotesque` at `-0.03em`) paired with humanist/technical sans (`Hanken Grotesk` / `Manrope`) and tracked uppercase mono eyebrows (`IBM Plex Mono` / `JetBrains Mono`).
- **Tactile Controls:** Physical keycap chips with bottom ledges (`2.5px` in A, `1px` cyan bevel in B), sliding pill switchers with synced text inversion, and generous breathing room (`24px–96px`).
- **100% Original Execution:** Zero third-party layout plagiarism, zero copied SVG paths or logos, zero external icon CDN dependencies (all icons are self-contained inline SVGs).

### Explicit Divergence from Kairo
- **No central WebGL voice orb:** Voice energy lives in Seabed's **18-bar Thermal Voice Ribbon** and floating desktop HUD pill—leaving the canvas open for desktop grounding and telemetry.
- **No monolithic dark-only pipeline-tab dashboard:** Seabed ships two complete, distinct design languages (**Version A: Canopy Daylight** and **Version B: Stratosphere Freefall**), each supporting both `[data-theme="light"]` and `[data-theme="dark"]` with full contrast parity.

---

## 4. Dual Variant Architecture (Version A vs. Version B)

Version A and Version B are **not** a CSS color swap or light/dark toggle. They represent two distinct design directions for Seabed across typography, geometry, hero stage medium, iconography, logo construction, and `emil-craft` kinetic physics:

| Axis | Version A — **Canopy Daylight** | Version B — **Stratosphere Freefall** |
| :--- | :--- | :--- |
| **Persona** | Editorial flight-deck paper & playful spatial craft | Night-jump avionics instrument cluster & supersonic telemetry |
| **Primary Mode** | `light` (`#FFFCEA` cream paper, `#F7F3E3` surface, `#111827` ink band) | `dark` (`#070B14` stratosphere obsidian, `#0E1525` surface1, `#162036` surface2) |
| **Signature Accents** | Cobalt Sky `#3139FB`, Signal Coral `#FF5A36`, Canopy Mint `#10B981` | Ionized Cyan `#22D3EE`, Altitude Indigo `#818CF8`, Slipstream Emerald `#34D399`, Ripcord Rose `#F43F5E` |
| **Type Trio** | `Newsreader` (display) / `Hanken Grotesk` (body) / `IBM Plex Mono` (mono) | `Bricolage Grotesque` (display) / `Manrope` (body) / `JetBrains Mono` (mono) |
| **Radii & Borders** | Soft buoyant frames (`14px`–`32px`, `999px` pills, `1.5px` ink border + tactile ledge) | Aerodynamic precision (`2px`–`14px`, hairline `1px` bezels, controlled `<=16px` cyan/indigo glow) |
| **Hero Stage** | `painterly-no-hero` + scalloped paper-to-stratosphere horizon cut + floating keycaps | `sculptural-field` (`glass-bars` diagonal slabs) + `luminous` altimeter ring beacon (`glow`, bleed `30`) |
| **Logo Mark** | **Canopy & Horizon Crest** — 3 buoyant canopy lobes above a converging landing chevron | **Altimeter Slipstream Wing** — 270° swept bezel ring pierced by a 45° delta slipstream wing |
| **Icon Style** | Phosphor-inspired rounded humanist outline (`1.75px` inline SVG) | Lucide-inspired 2px geometric instrument outline (`2px` inline SVG) |
| **Motion Physics** | **Thermals & Canopy Flare** — subtle spring overshoot (`cubic-bezier(0.22, 1.24, 0.36, 1)`) on rare unfurls, `240–360ms` | **Terminal Velocity Lock** — zero-overshoot snap (`cubic-bezier(0.16, 1, 0.3, 1)`), `clip-path` wipes, `120–240ms` |

---

## 5. Non-Negotiable Motion & Accessibility Laws (`emil-craft`)

1. **GPU-Composited Properties Only:** Animate exclusively `transform`, `opacity`, `clip-path`, and SVG `stroke-dashoffset`. Never write `transition: all`. Keep animated `blur()` strictly `<= 16px`.
2. **Interruptibility First:** Every interactive transition (ripcord drag, target lock retargeting, barge-in wind shear, mode switcher, command ribbon, telemetry drawer) reads or overrides live computed state without blocking clicks with `isAnimating` locks.
3. **Honest Entrances & Anchored Popovers:** Never start entrances from `scale(0)`—use `scale(0.92–0.97)` + `opacity: 0`. Trigger-anchored panels use explicit `transform-origin` toward their trigger.
4. **Reduced Motion & Pointer Discipline:** Every view implements `@media (prefers-reduced-motion: reduce)` and `[data-reduced-motion="true"]` (preserving color/opacity state feedback while removing spatial displacement), and gates hover lifts behind `@media (hover: hover) and (pointer: fine)`.
