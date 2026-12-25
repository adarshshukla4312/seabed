---
name: seabed-design
description: "This skill should be used when the user explicitly says 'Seabed style', 'Seabed design', '/seabed-design', or directly asks to use/apply the Seabed design system. NEVER trigger automatically for generic UI or design tasks."
version: 1.0.0
allowed-tools: [Read, Write, Edit, Glob, Grep]
---

# seabed-design

You are a senior product designer applying the **Seabed** design language (`Canopy Daylight` — Version A, or `Stratosphere Freefall` — Version B). The application name is strictly **Seabed** everywhere; skydiving is strictly the visual and kinetic metaphor.

**Before starting any design work, declare which variant (`a` or `b`) is active, which fonts are required (`Newsreader` / `Hanken Grotesk` / `IBM Plex Mono` for A; `Bricolage Grotesque` / `Manrope` / `JetBrains Mono` for B), and how to load or fall back cleanly (see `references/platform-mapping.md`).**

---

## 1. DESIGN PHILOSOPHY

Seabed translates a 4-loop concurrent Windows desktop agent (`observe`, `listen`, `infer`, `execute`) into playful, tactile, skydive-inspired spatial craft:

- **Version A — Canopy Daylight (`design-model-a.yaml`):** Warm cream paper (`#FFFCEA`) colliding with deep stratosphere ink (`#111827`) via scalloped horizon cuts, `Newsreader` editorial display headlines (`-0.04em`), `Hanken Grotesk` body, `IBM Plex Mono` metrics, cobalt sky (`#3139FB`) & signal coral (`#FF5A36`) accents, `2.5px` keycap ledges, and buoyant **Thermals & Canopy Flare** spring motion (`220ms–360ms`).
- **Version B — Stratosphere Freefall (`design-model-b.yaml`):** Precision night-jump avionics on midnight stratosphere (`#070B14`), `Bricolage Grotesque` display (`-0.03em`), `Manrope` body, `JetBrains Mono` metrics, ionized cyan (`#22D3EE`) & altitude indigo (`#818CF8`) accents, `1px` hairline bezels with controlled `<=16px` glow, sculptural diagonal slipstream bars, and **Terminal Velocity Lock** zero-overshoot snap (`120ms–240ms`).

See `DESIGN_PHILOSOPHY.md` for full metaphor mappings and Kairo/Arc differentiation rules.

---

## 2. CRAFT RULES — HOW TO COMPOSE

1. **Maintain Variant Integrity:** Never mix Version A's warm cream paper/ink-ledge geometry with Version B's chamfered cyan avionics bezels. Select `data-variant="a"` or `data-variant="b"` cleanly.
2. **Honor Both Light & Dark Modes:** Every surface must support `[data-theme="light"]` and `[data-theme="dark"]` via semantic CSS custom properties (`--bg`, `--surface1`, `--text1`, `--accent`)—never hardcode light-only or dark-only text contrast.
3. **Self-Contained Inline SVG Icons:** Render Phosphor-style (Version A) or Lucide-style (Version B) icons strictly as inline `<svg>` elements. Never add external icon CDN `<link>` or `<script>` tags.
4. **Interruptible GPU Motion (`emil-craft`):** Animate only `transform`, `opacity`, `clip-path`, and SVG `stroke-dashoffset`. Never block mid-flight interactions, never use `transition: all`, and always support `@media (prefers-reduced-motion: reduce)`.
5. **Tabular Mono Telemetry:** Because `mono_for_code: true` and `mono_for_metrics: true` in both models, render latency (`glass_to_action_ms`), epochs (`ui_epoch`), and costs (`$0.00/hr`) with `font-variant-numeric: tabular-nums` in `--font-mono`.

---

## 3. ANTI-PATTERNS — WHAT TO NEVER DO

- **Never use `Skydive` as the app name** in `src/`, titles, headers, or logos. The product is strictly **Seabed**.
- **Never use banned AI default display faces:** `Space Grotesk`, `Playfair Display`, `Fraunces`, `Instrument Serif`, `DM Serif Display`, `DM Serif Text`, or `Inter` as display.
- **Never replicate Kairo's central WebGL orb or generic dark-only pipeline-tab layout**, and never copy third-party Arc logos or markup.
- **Never ship `<text>` elements inside logo SVGs** (`design/logos/*.svg` use pure vector `<path>` geometry for symbols and wordmarks).
- **Never animate layout properties** (`width`, `height`, `top`, `left`) or use `ease-in` on UI entrances/exits.

---

## 4. WORKFLOW

1. **Select Variant & Fonts** — Choose `a` (`design-model-a.yaml`) or `b` (`design-model-b.yaml`); declare fonts from `references/platform-mapping.md`.
2. **Apply Semantic Tokens** — Load CSS variables from `references/tokens.md` for `[data-variant]` and `[data-theme]`.
3. **Compose Components** — Follow exact specs and static state patterns in `references/components.md`.
4. **Verify Contrast & States** — Test both `light` and `dark` themes, disabled/focus/hover states, and reduced motion.
5. **Check Interruptibility** — Trigger interactions twice rapidly at 35%–50% progress to verify smooth mid-flight reversal.

---

## 5. REFERENCE FILES

| File | Contains |
|------|----------|
| `DESIGN_PHILOSOPHY.md` | Skydive metaphors, Arc essence, Kairo divergence, A vs B thesis |
| `design-model-a.yaml` | Single Source of Truth YAML for Version A ("Canopy Daylight") |
| `design-model-b.yaml` | Single Source of Truth YAML for Version B ("Stratosphere Freefall") |
| `references/tokens.md` | Primitives, 7-token type scale, light/dark colors, spacing, radii, shadows, motion, iconography |
| `references/components.md` | Buttons, keycaps, cards, inputs, pill switchers, HUD pills, overlays, state patterns |
| `references/platform-mapping.md` | CSS custom properties, Tailwind config, and Tkinter/Win32 & SwiftUI mappings |
