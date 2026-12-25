# seabed-design — Tokens (Version A & Version B)

All values below are derived directly from `design-model-a.yaml` (**Version A — Canopy Daylight**) and `design-model-b.yaml` (**Version B — Stratosphere Freefall**).

---

## 0. PRIMITIVES

### Version A — Canopy Daylight (`design-model-a.yaml`)

**Neutral (Warm Cream Paper & Stratosphere Ink)**

| Step | Hex | Use |
|------|-----|-----|
| 50 | `#FFFCEA` | Primary daylight canvas (Warm Cream Paper) |
| 100 | `#F7F3E3` | Light surfaces, HUD pill, cards |
| 200 | `#EDE7D1` | Secondary surfaces, borders (light) |
| 300 | `#DFD7BA` | Visible borders (light) |
| 400 | `#9C9480` | Disabled / ghost text |
| 500 | `#6B6556` | Tertiary text, captions |
| 600 | `#4A453B` | Secondary body text (light) |
| 700 | `#334155` | Strong borders (dark) |
| 800 | `#1E293B` | Dark secondary surfaces |
| 900 | `#111827` | Ink text (light), Stratosphere band, card surface (dark) |
| 950 | `#0B101B` | Dark mode page background |

**Brand (Cobalt Sky) & Signal Coral**

| Step | Cobalt (`brand`) | Signal Coral (`coral`) |
|------|-----------------|------------------------|
| 50 | `#EEF0FF` | `#FFF1ED` |
| 100 | `#DCE0FF` | `#FFE0D6` |
| 200 | `#BAC2FE` | — |
| 300 | `#8F9BFD` | — |
| 400 | `#6070FC` | — |
| 500 | `#3139FB` (primary accent) | `#FF5A36` (ripcord / canopy apex) |
| 600 | `#242AD9` | `#E04422` |
| 700 | `#1B20B2` | — |
| 800 | `#15198A` | — |
| 900 | `#0F1266` | `#6E1D0C` |
| 950 | `#090B42` | — |

**Status Colors (Version A)**

| Color | 50 (bg tint) | 500 (foreground) | 900 (dark tint) |
|-------|-------------|-----------------|-----------------|
| Red | `#FEF2F2` | `#E5484D` | `#7F1D1D` |
| Green (Canopy Mint) | `#ECFDF5` | `#10B981` | `#064E3B` |
| Amber (Thermal Amber) | `#FFFBEB` | `#F59E0B` | `#78350F` |

- **Spacing Primitives (A):** `[0, 2, 4, 8, 12, 16, 20, 24, 32, 48, 64, 96]`
- **Radii Primitives (A):** `[0, 4, 8, 14, 24, 32, 999]`

---

### Version B — Stratosphere Freefall (`design-model-b.yaml`)

**Neutral (Midnight Stratosphere & Slate Frost)**

| Step | Hex | Use |
|------|-----|-----|
| 50 | `#F8FAFC` | Primary text (dark), Alabaster canvas (light) |
| 100 | `#EFF4FA` | Light mode surface1 |
| 200 | `#CBD5E1` | Secondary text (dark), borders (light) |
| 300 | `#94A3B8` | Tertiary text (dark), visible borders (light) |
| 400 | `#64748B` | Disabled text |
| 500 | `#475569` | Muted text (light) |
| 600 | `#334155` | Secondary text (light) |
| 700 | `#1F2D4A` | Surface3, visible bezel borders (dark) |
| 800 | `#162036` | Surface2, subtle borders (dark) |
| 900 | `#0E1525` | Surface1, instrument panels (dark) |
| 950 | `#070B14` | Primary Midnight Stratosphere background |

**Brand (Ionized Cyan) & Altitude Indigo**

| Step | Cyan (`brand`) | Indigo (`indigo`) |
|------|---------------|-------------------|
| 50 | `#ECFEFF` | — |
| 100 | `#CFFAFE` | `#E0E7FF` |
| 200 | `#A5F3FC` | — |
| 300 | `#67E8F9` | — |
| 400 | `#22D3EE` (primary dark accent) | `#818CF8` |
| 500 | `#06B6D4` | `#6366F1` |
| 600 | `#0891B2` (light mode accent) | — |
| 700 | `#0E7490` | — |
| 800 | `#155E75` | — |
| 900 | `#164E63` | `#1E1B4B` |
| 950 | `#083344` | — |

**Status Colors (Version B)**

| Color | 50 (bg tint) | 500 (foreground) | 900 (dark tint) |
|-------|-------------|-----------------|-----------------|
| Red (Ripcord Rose) | `#FFF1F2` | `#F43F5E` | `#4C0519` |
| Green (Slipstream Emerald) | `#ECFDF5` | `#34D399` | `#064E3B` |
| Amber (Altitude Amber) | `#FFFBEB` | `#FBBF24` | `#78350F` |

- **Spacing Primitives (B):** `[0, 2, 4, 8, 12, 16, 20, 24, 32, 48, 64, 96]`
- **Radii Primitives (B):** `[0, 2, 6, 10, 14, 999]`

---

## 1. TYPOGRAPHY

### Font Stacks

| Role | Version A ("Canopy Daylight") | Version B ("Stratosphere Freefall") |
|------|-------------------------------|-------------------------------------|
| **Display** | `"Newsreader"`, Georgia, serif | `"Bricolage Grotesque"`, system-ui, sans-serif |
| **Body / UI** | `"Hanken Grotesk"`, system-ui, sans-serif | `"Manrope"`, system-ui, sans-serif |
| **Mono / Code / Metrics** | `"IBM Plex Mono"`, ui-monospace, monospace | `"JetBrains Mono"`, ui-monospace, monospace |

### Mono Font Rules
Both variants set **`mono_for_code: true`** and **`mono_for_metrics: true`**. All latency readouts (`glass_to_action_ms`), frame epochs (`ui_epoch`), token costs (`$0.00/hr`), keycap labels, and DSL actions use `--font-mono` with `font-variant-numeric: tabular-nums`.

### 7-Token Type Scale

| Token | Version A Size / LH / Track / Weight | Version B Size / LH / Track / Weight | Use |
|-------|--------------------------------------|--------------------------------------|-----|
| `--display` | `68px` / `1.04` / `-0.04em` / `500` | `68px` / `1.02` / `-0.03em` / `700` | Hero titles, big KPI anchors |
| `--heading` | `36px` / `1.15` / `-0.03em` / `500` | `34px` / `1.12` / `-0.025em` / `700` | Section headings |
| `--subheading` | `20px` / `1.30` / `-0.015em` / `600` | `18px` / `1.30` / `-0.01em` / `600` | Card titles, pane headers |
| `--body` | `15px` / `1.55` / `0em` / `400` | `14.5px` / `1.50` / `0em` / `400` | Primary prose & UI copy |
| `--body-sm` | `13.5px` / `1.50` / `0em` / `400` | `13px` / `1.45` / `0em` / `500` | Secondary labels, descriptions |
| `--caption` | `12px` / `1.40` / `0.02em` / `500` | `12px` / `1.40` / `0.01em` / `500` | Timestamps, telemetry units |
| `--label` | `11px` / `1.30` / `0.14em` / `600` (uppercase) | `11px` / `1.30` / `0.12em` / `600` (uppercase) | Tracked mono eyebrows, keycaps |

---

## 2. COLOR SYSTEM (Semantic Tokens)

### Version A — Canopy Daylight

| Token | Light Mode (Primary) | Dark Mode (Secondary) | Role |
|-------|----------------------|-----------------------|------|
| `--background` (`--bg`) | `#FFFCEA` | `#0B101B` | Page canvas |
| `--surface1` | `#F7F3E3` | `#111827` | Cards, elevated containers |
| `--surface2` | `#EDE7D1` | `#1E293B` | Secondary grouped surfaces |
| `--surface3` | `#DFD7BA` | `#334155` | Inset areas, hover fills |
| `--border` | `#EDE7D1` | `#1E293B` | Subtle dividers |
| `--border-visible` | `#DFD7BA` | `#334155` | Inputs, keycaps, active borders |
| `--text1` | `#111827` | `#FFFCEA` | Primary ink |
| `--text2` | `#4A453B` | `#DFD7BA` | Secondary text |
| `--text3` | `#6B6556` | `#9C9480` | Captions, placeholders |
| `--text4` | `#9C9480` | `#6B6556` | Disabled text |
| `--accent` | `#3139FB` | `#6070FC` | Primary Cobalt Sky CTA |
| `--accent-subtle` | `#EEF0FF` | `#090B42` | Accent background tint |
| `--coral` | `#FF5A36` | `#FF5A36` | Ripcord & canopy apex accent |
| `--success` / `--success-bg` | `#10B981` / `#ECFDF5` | `#10B981` / `#064E3B` | Confirmed LZ lock |
| `--warning` / `--warning-bg` | `#F59E0B` / `#FFFBEB` | `#F59E0B` / `#78350F` | Hearing / thermal alert |
| `--error` / `--error-bg` | `#E5484D` / `#FEF2F2` | `#E5484D` / `#7F1D1D` | Ripcord abort / error |

### Version B — Stratosphere Freefall

| Token | Dark Mode (Primary) | Light Mode (Secondary) | Role |
|-------|---------------------|------------------------|------|
| `--background` (`--bg`) | `#070B14` | `#F8FAFC` | Page canvas |
| `--surface1` | `#0E1525` | `#EFF4FA` | Avionics panels, cards |
| `--surface2` | `#162036` | `#E2E8F0` | Secondary instrument wells |
| `--surface3` | `#1F2D4A` | `#CBD5E1` | Elevated chips, active tracks |
| `--border` | `#162036` | `#CBD5E1` | Hairline bezel dividers |
| `--border-visible` | `#1F2D4A` | `#94A3B8` | Input frames, focused bezels |
| `--text1` | `#F8FAFC` | `#070B14` | Primary high-contrast text |
| `--text2` | `#CBD5E1` | `#334155` | Secondary descriptions |
| `--text3` | `#94A3B8` | `#475569` | Captions, telemetry units |
| `--text4` | `#64748B` | `#64748B` | Disabled text |
| `--accent` | `#22D3EE` | `#0891B2` | Ionized Cyan primary lock |
| `--accent-subtle` | `#083344` | `#ECFEFF` | Cyan tint surface |
| `--indigo` | `#818CF8` | `#6366F1` | Secondary Altitude Indigo |
| `--success` / `--success-bg` | `#34D399` / `#064E3B` | `#34D399` / `#ECFDF5` | Slipstream Emerald |
| `--warning` / `--warning-bg` | `#FBBF24` / `#78350F` | `#FBBF24` / `#FFFBEB` | Altitude Amber |
| `--error` / `--error-bg` | `#F43F5E` / `#4C0519` | `#F43F5E` / `#FFF1F2` | Ripcord Rose |

---

## 3. SPACING & RADII

### Spacing (4px / 8px Grid — Shared)
`--space-2xs: 2px`, `--space-xs: 4px`, `--space-sm: 8px`, `--space-md: 16px`, `--space-lg: 24px`, `--space-xl: 32px`, `--space-2xl: 48px`, `--space-3xl: 64px`, `--space-4xl: 96px`.

### Radii Mapping

| Token | Version A | Version B | Role |
|-------|-----------|-----------|------|
| `--radius-element` | `4px` | `2px` | Checkboxes, small indicators |
| `--radius-control` | `8px` | `6px` | Keycaps, inputs (B), buttons (B) |
| `--radius-component` | `14px` | `10px` | Standard inputs (A), cards (B) |
| `--radius-featured` | `24px` | `10px` | Standard cards (A) |
| `--radius-container` | `32px` | `14px` | Painterly containers (A), modals |
| `--radius-pill` | `999px` | `999px` | Floating HUD pill, switchers, badges |

---

## 4. ELEVATION & MOTION

| Level | Version A (Tactile Paper) | Version B (Rim & Beacon) |
|-------|---------------------------|--------------------------|
| `--shadow-1` | `0 2px 6px rgba(17,24,39,0.06), 0 1px 0 rgba(17,24,39,0.08)` | `inset 0 1px 0 rgba(248,250,252,0.07), 0 4px 16px rgba(0,0,0,0.45)` |
| `--shadow-2` | `0 10px 28px rgba(17,24,39,0.10), 0 2px 6px rgba(49,57,251,0.08)` | `inset 0 1px 0 rgba(34,211,238,0.18), 0 12px 32px rgba(0,0,0,0.60), 0 0 14px rgba(34,211,238,0.14)` |
| `--shadow-3` | `0 24px 60px rgba(17,24,39,0.18), 0 4px 14px rgba(17,24,39,0.08)` | `inset 0 1px 0 rgba(248,250,252,0.12), 0 24px 64px rgba(0,0,0,0.78), 0 0 16px rgba(129,140,248,0.18)` |

| Timing | Version A (Thermals & Canopy Flare) | Version B (Terminal Velocity Lock) |
|--------|---------------------------------------|------------------------------------|
| Fast | `160ms cubic-bezier(0.23, 1, 0.32, 1)` | `120ms cubic-bezier(0.16, 1, 0.3, 1)` |
| Normal | `240ms cubic-bezier(0.23, 1, 0.32, 1)` | `180ms cubic-bezier(0.16, 1, 0.3, 1)` |
| Emphasis / Signature | `360ms cubic-bezier(0.22, 1.24, 0.36, 1)` | `240ms cubic-bezier(0.32, 0.72, 0, 1)` |

---

## 5. ICONOGRAPHY

> **Fallback disclosure:** All icons in Seabed web surfaces are rendered as **100% self-contained inline `<svg>` glyphs** (zero external icon CDN requests) following these best-match fallback profiles:

- **Version A ("Canopy Daylight"):** `Phosphor` (`regular`, `1.75px` rounded humanist strokes, soft caps).
- **Version B ("Stratosphere Freefall"):** `Lucide` (`2px` geometric strokes, 24×24 grid, rounded caps).
- **Color rule:** Inherit `currentColor` (`--text1`, `--text2`, or `--accent`); reserve `--coral` / `--error` strictly for ripcord abort and critical alerts.
