# seabed-design — Components (Version A & Version B)

Component specifications derived from `design-model-a.yaml` (**Canopy Daylight**) and `design-model-b.yaml` (**Stratosphere Freefall**). Every interactive component renders static side-by-side state rows (`.is-hover`, `.is-focused`, `.is-disabled`) in the Component Library so states are inspectable simultaneously.

---

## 1. BUTTONS

| Variant | Version A ("Canopy Daylight") | Version B ("Stratosphere Freefall") |
|---------|-------------------------------|-------------------------------------|
| **Primary** | `#3139FB` fill, `#FFFFFF` text, `1.5px solid #111827`, `999px` pill, `0 3px 0 #111827` tactile shadow, `11px 20px` | `#22D3EE` fill, `#070B14` text, `1px solid rgba(34,211,238,0.55)`, `6px` radius, `0 0 14px rgba(34,211,238,0.25)`, `10px 18px` |
| **Secondary** | `#F7F3E3` fill, `#111827` text, `1.5px solid #111827`, `999px` pill | `#162036` fill, `#F8FAFC` text, `1px solid #1F2D4A`, `6px` radius |
| **Ghost** | `transparent`, `#111827` text, `999px` pill, hover `#EDE7D1` | `transparent`, `#CBD5E1` text, `6px` radius, hover `#162036` |
| **Destructive (Ripcord)** | `#FF5A36` fill, `#FFFFFF` text, `1.5px solid #111827`, `0 3px 0 #111827` | `#F43F5E` fill, `#FFFFFF` text, `1px solid rgba(244,63,94,0.65)`, `6px` radius |

### Button States
- **Hover:** Version A shifts `-1px` on `Y` (`#242AD9`); Version B intensifies cyan beacon shadow (`<= 16px` blur) and border brightness.
- **Active / Pressed:** Version A compresses `translateY(2px)` into its ink ledge; Version B scales `0.97` over `120ms`.
- **Focus:** `2px` offset ring in `--accent` (`--shadow-focus`).
- **Disabled:** `opacity: 0.4`, `cursor: not-allowed`, zero transform or hover shift.

---

## 2. KEYCAP CHIPS (Skydive Shortcut & Scene Triggers)

| Property | Version A | Version B |
|----------|-----------|-----------|
| Background | `#FFFFFF` (`--surface1` in dark) | `#162036` |
| Text | `#111827` in `--font-mono` (`11px`, `600`) | `#67E8F9` in `--font-mono` (`11px`, `600`) |
| Border | `1.5px solid #111827` | `1px solid #1F2D4A` |
| Bottom Ledge | `border-bottom: 2.5px solid #111827` | `border-bottom: 1px solid #22D3EE` |
| Radius | `8px` (`--radius-control`) | `2px` (`--radius-element`) |
| Padding | `4px 9px` | `3px 8px` |

---

## 3. CARDS & SURFACES

| Variant | Version A | Version B |
|---------|-----------|-----------|
| **Standard Card** | `--surface1` (`#F7F3E3`), `1.5px solid #DFD7BA`, `24px` radius, `24px` padding, `--shadow-1` | `--surface1` (`#0E1525`), `1px solid #162036`, `10px` radius, `20px` padding, `--shadow-1` |
| **Featured Card** | `#FFFFFF` (`--surface1` dark), `1.5px solid #111827`, `32px` radius, `28px` padding, `--shadow-2` | `--surface2` (`#162036`), `1px solid #1F2D4A`, `14px` radius, `24px` padding, `--shadow-2` |
| **Ink / Horizon Band** | `#111827` full-bleed band with `#FFFCEA` scalloped top edge & `#FFFCEA` text | Diagonal `glass-bars` slipstream backdrop behind masked `--surface1` telemetry cards |

---

## 4. INPUTS & TEXTAREAS

| Property | Version A | Version B |
|----------|-----------|-----------|
| Height | `44px` | `40px` |
| Background | `#FFFFFF` (light) / `#111827` (dark) | `#070B14` (dark) / `#FFFFFF` (light) |
| Border (Default) | `1.5px solid #DFD7BA` | `1px solid #1F2D4A` |
| Border (Focus) | `1.5px solid #3139FB` + `0 0 0 3px rgba(49,57,251,0.16)` | `1px solid #22D3EE` + `0 0 0 3px rgba(34,211,238,0.18)` |
| Border (Error) | `1.5px solid #E5484D` | `1px solid #F43F5E` |
| Radius | `14px` (`--radius-component`) | `6px` (`--radius-control`) |
| Font | `Hanken Grotesk` `15px` | `Manrope` `14.5px` |

---

## 5. PILL SWITCHERS & ALTIMETER MODE DIAL

- **Version A (Frosted Canopy Track):** `#EDE7D1` track (`999px` radius, `40px` height) with sliding `#111827` ink capsule (`240ms cubic-bezier(0.22, 1.24, 0.36, 1)`) and synced duplicate-layer `clip-path` `#FFFCEA` text inversion.
- **Version B (Avionics Altitude Rail):** `#0E1525` notched rail (`6px` radius, `36px` height, `1px solid #1F2D4A`) with sliding `#22D3EE` reticle capsule (`140ms cubic-bezier(0.16, 1, 0.3, 1)`), illuminated tick marks, and `#070B14` active text.
- **Interruptibility:** Clicking tab `1 -> 3 -> 5` mid-flight updates target capsule transform immediately from current computed `getBoundingClientRect().left`.

---

## 6. FLOATING HUD PILL (`SeabedHUD`) & THERMAL WAVEFORM

| Property | Version A | Version B |
|----------|-----------|-----------|
| Pill Shell | `#FFFCEA` fill, `1.5px solid #111827`, `999px` pill, crisp dark ink `#111827` (zero white-on-cream text) | `#0E1525` fill, `1px solid #1F2D4A`, `999px` pill, `#F8FAFC` text |
| 18-Bar Thermal Waveform | Rounded capsule bars (`3px` wide, `rx=1.5`) in `#3139FB` / `#10B981`, buoyant spring envelope | Crisp `2px` FFT bars in `#22D3EE` / `#818CF8` with peak-hold ticks |
| Target Reticle (LZ Lock) | Soft cobalt `#3139FB` corner arcs + `#FF5A36` coral center bead + paper-ring ripple | Precision cyan `#22D3EE` laser corner brackets + ghost cursor trail + twin concentric rings |
| Ripcord Stop Button | `#FF5A36` coral pill (`#FFFFFF` label) | `#F43F5E` rose badge (`#FFFFFF` label) |

---

## 7. TOGGLES, CHECKBOXES, BADGES, PROGRESS & OVERLAYS

- **Toggle Switch:** Version A uses a `48×28px` pill (`999px` radius) with `#111827` ink border and buoyant `22px` thumb; Version B uses a `44×24px` chamfered track (`6px` radius) with a `16×16px` rounded-square (`3px`) avionics thumb.
- **Progress / Latency Bar:** Round stroke caps (`stroke-linecap: round`) in Version A (`6px` track, `#3139FB` fill); `4px` segmented instrument track in Version B (`#22D3EE` fill).
- **Tags & Status Badges:** Semantic status tints (`--success-bg` + `--success`, `--warning-bg` + `--warning`, `--error-bg` + `--error`), `999px` pill in A vs `4px` micro-tag in B.
- **Overlays & Drawers:**
  - **Version A:** Pointer-captured bottom sheet (`32px` top radius, `#FFFCEA` surface, `0.35x` rubber-band damping, spring return).
  - **Version B:** Avionics flight-recorder drawer (`14px` radius, `#0E1525` surface, `380ms cubic-bezier(0.32, 0.72, 0, 1)`, velocity flick dismiss `> 0.11 px/ms`).
- **State Patterns (Empty / Loading / Error / Disabled):**
  - Empty states use centered inline SVG emblem + `--subheading` + `--body-sm` (2 lines max) + primary CTA.
  - Loading uses subtle shimmer bars (`opacity` / `transform` pulse only) rather than blocking full-screen spinners.
  - Disabled controls hold layout geometry at `opacity: 0.4` with zero pointer events.
