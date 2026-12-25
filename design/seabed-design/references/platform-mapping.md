# seabed-design — Platform Mapping (Web CSS, Tailwind, Win32 Tkinter HUD, SwiftUI)

---

## 1. HTML / CSS / WEB

### Font Loading (Optional Web Enhancement + Offline System Fallbacks)

Preview and studio HTML pages load Google Fonts asynchronously without blocking offline Playwright capture, paired with clean system fallbacks:

**Version A ("Canopy Daylight"):**
```html
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Hanken+Grotesk:wght@400;500;600;700&family=IBM+Plex+Mono:wght@400;500;600&family=Newsreader:ital,opsz,wght@0,6..72,400..600;1,6..72,400..500&display=swap" rel="stylesheet">
```

**Version B ("Stratosphere Freefall"):**
```html
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Bricolage+Grotesque:opsz,wght@12..96,600..800&family=JetBrains+Mono:wght@400;500;600;700&family=Manrope:wght@400;500;600;700&display=swap" rel="stylesheet">
```

### CSS Custom Properties — Version A ("Canopy Daylight")

```css
:root,
[data-variant="a"] {
  --background: #FFFCEA;
  --bg: var(--background);
  --paper-pure: #FFFFFF;
  --surface1: #F7F3E3;
  --surface2: #EDE7D1;
  --surface3: #DFD7BA;
  --ink-band: #111827;
  --border: #EDE7D1;
  --border-visible: #DFD7BA;
  --text1: #111827;
  --text2: #4A453B;
  --text3: #6B6556;
  --text4: #9C9480;
  --accent: #3139FB;
  --accent-hover: #242AD9;
  --accent-subtle: #EEF0FF;
  --accent-secondary: #FF5A36;
  --success: #10B981;
  --success-bg: #ECFDF5;
  --warning: #F59E0B;
  --warning-bg: #FFFBEB;
  --error: #E5484D;
  --error-bg: #FEF2F2;

  --font-display: "Newsreader", Georgia, "Times New Roman", serif;
  --font-body: "Hanken Grotesk", system-ui, -apple-system, sans-serif;
  --font-mono: "IBM Plex Mono", ui-monospace, Consolas, monospace;

  --text-display: 68px;
  --text-heading: 36px;
  --text-subheading: 20px;
  --text-body: 15px;
  --text-body-sm: 13.5px;
  --text-caption: 12px;
  --text-label: 11px;

  --space-2xs: 2px;
  --space-xs: 4px;
  --space-sm: 8px;
  --space-md: 16px;
  --space-lg: 24px;
  --space-xl: 32px;
  --space-2xl: 48px;
  --space-3xl: 64px;
  --space-4xl: 96px;

  --radius-element: 4px;
  --radius-control: 8px;
  --radius-component: 14px;
  --radius-featured: 24px;
  --radius-container: 32px;
  --radius-pill: 999px;

  --ease-fast: cubic-bezier(0.23, 1, 0.32, 1);
  --ease-medium: cubic-bezier(0.23, 1, 0.32, 1);
  --ease-emphasis: cubic-bezier(0.22, 1.24, 0.36, 1);
  --duration-fast: 160ms;
  --duration-medium: 240ms;
  --duration-emphasis: 360ms;

  --shadow-1: 0 2px 6px rgba(17, 24, 39, 0.06), 0 1px 0 rgba(17, 24, 39, 0.08);
  --shadow-2: 0 10px 28px rgba(17, 24, 39, 0.10), 0 2px 6px rgba(49, 57, 251, 0.08);
  --shadow-3: 0 24px 60px rgba(17, 24, 39, 0.18), 0 4px 14px rgba(17, 24, 39, 0.08);
}

[data-variant="a"][data-theme="dark"] {
  --background: #0B101B;
  --bg: var(--background);
  --paper-pure: #111827;
  --surface1: #111827;
  --surface2: #1E293B;
  --surface3: #334155;
  --ink-band: #FFFCEA;
  --border: #1E293B;
  --border-visible: #334155;
  --text1: #FFFCEA;
  --text2: #DFD7BA;
  --text3: #9C9480;
  --text4: #6B6556;
  --accent: #6070FC;
  --accent-hover: #8F9BFD;
  --accent-subtle: #090B42;
  --success-bg: #064E3B;
  --warning-bg: #78350F;
  --error-bg: #7F1D1D;
  --shadow-1: 0 2px 8px rgba(0, 0, 0, 0.35), inset 0 1px 0 rgba(255, 252, 234, 0.06);
  --shadow-2: 0 14px 34px rgba(0, 0, 0, 0.50), inset 0 1px 0 rgba(255, 252, 234, 0.08);
  --shadow-3: 0 28px 68px rgba(0, 0, 0, 0.65), 0 0 0 1px rgba(255, 252, 234, 0.08);
}
```

### CSS Custom Properties — Version B ("Stratosphere Freefall")

```css
[data-variant="b"] {
  --background: #070B14;
  --bg: var(--background);
  --surface1: #0E1525;
  --surface2: #162036;
  --surface3: #1F2D4A;
  --border: #162036;
  --border-visible: #1F2D4A;
  --text1: #F8FAFC;
  --text2: #CBD5E1;
  --text3: #94A3B8;
  --text4: #64748B;
  --accent: #22D3EE;
  --accent-hover: #67E8F9;
  --accent-subtle: #083344;
  --accent-secondary: #818CF8;
  --success: #34D399;
  --success-bg: #064E3B;
  --warning: #FBBF24;
  --warning-bg: #78350F;
  --error: #F43F5E;
  --error-bg: #4C0519;

  --font-display: "Bricolage Grotesque", system-ui, -apple-system, sans-serif;
  --font-body: "Manrope", system-ui, -apple-system, sans-serif;
  --font-mono: "JetBrains Mono", ui-monospace, Consolas, monospace;

  --text-display: 68px;
  --text-heading: 34px;
  --text-subheading: 18px;
  --text-body: 14.5px;
  --text-body-sm: 13px;
  --text-caption: 12px;
  --text-label: 11px;

  --space-2xs: 2px;
  --space-xs: 4px;
  --space-sm: 8px;
  --space-md: 16px;
  --space-lg: 24px;
  --space-xl: 32px;
  --space-2xl: 48px;
  --space-3xl: 64px;
  --space-4xl: 96px;

  --radius-element: 2px;
  --radius-control: 6px;
  --radius-component: 10px;
  --radius-featured: 10px;
  --radius-container: 14px;
  --radius-pill: 999px;

  --ease-fast: cubic-bezier(0.16, 1, 0.3, 1);
  --ease-medium: cubic-bezier(0.16, 1, 0.3, 1);
  --ease-emphasis: cubic-bezier(0.32, 0.72, 0, 1);
  --duration-fast: 120ms;
  --duration-medium: 180ms;
  --duration-emphasis: 240ms;

  --shadow-1: inset 0 1px 0 rgba(248, 250, 252, 0.07), 0 4px 16px rgba(0, 0, 0, 0.45);
  --shadow-2: inset 0 1px 0 rgba(34, 211, 238, 0.18), 0 12px 32px rgba(0, 0, 0, 0.60), 0 0 14px rgba(34, 211, 238, 0.14);
  --shadow-3: inset 0 1px 0 rgba(248, 250, 252, 0.12), 0 24px 64px rgba(0, 0, 0, 0.78), 0 0 16px rgba(129, 140, 248, 0.18);
}

[data-variant="b"][data-theme="light"] {
  --background: #F8FAFC;
  --bg: var(--background);
  --surface1: #EFF4FA;
  --surface2: #E2E8F0;
  --surface3: #CBD5E1;
  --border: #CBD5E1;
  --border-visible: #94A3B8;
  --text1: #070B14;
  --text2: #334155;
  --text3: #475569;
  --text4: #64748B;
  --accent: #0891B2;
  --accent-hover: #0E7490;
  --accent-subtle: #ECFEFF;
  --accent-secondary: #6366F1;
  --success-bg: #ECFDF5;
  --warning-bg: #FFFBEB;
  --error-bg: #FFF1F2;
  --shadow-1: 0 1px 3px rgba(7, 11, 20, 0.08), 0 0 0 1px rgba(7, 11, 20, 0.06);
  --shadow-2: 0 10px 24px rgba(7, 11, 20, 0.12), 0 0 0 1px rgba(6, 182, 212, 0.25);
  --shadow-3: 0 20px 48px rgba(7, 11, 20, 0.18);
}
```

---

## 2. WIN32 / TKINTER (`src/seabed_hud.py`)

`SeabedHUD(variant="a"|"b")` maps the same semantic palette into Tkinter desktop overlays (default `"b"`):

| Slot | Variant `"a"` (Canopy Daylight) | Variant `"b"` (Stratosphere Freefall) |
|------|---------------------------------|---------------------------------------|
| Pill background | `#FFFCEA` | `#0E1525` |
| Pill inset / entry bg | `#F7F3E3` | `#162036` |
| Pill border | `#111827` | `#1F2D4A` |
| Primary ink (text + entry cursor) | `#111827` | `#F8FAFC` |
| Muted text | `#4A453B` | `#94A3B8` |
| Active listening / waveform | `#3139FB` | `#22D3EE` |
| Hearing / thermal surge | `#F59E0B` | `#FBBF24` |
| Acting / LZ lock | `#10B981` | `#34D399` |
| Ripcord / aborted | `#FF5A36` | `#F43F5E` |

**Contrast Invariant for `variant="a"`:** Every text label, button glyph, `tk.Entry`, overlay pill, response card, and toast banner on `#FFFCEA` / `#F7F3E3` uses `#111827` or `#334155` ink—never `#FFFFFF` on cream.

---

## 3. REACT / TAILWIND CONFIG

```js
/** @type {import('tailwindcss').Config} */
module.exports = {
  content: ["./src/**/*.{js,ts,jsx,tsx}"],
  theme: {
    extend: {
      colors: {
        background: "var(--background)",
        surface: { 1: "var(--surface1)", 2: "var(--surface2)", 3: "var(--surface3)" },
        border: { DEFAULT: "var(--border)", visible: "var(--border-visible)" },
        text: { 1: "var(--text1)", 2: "var(--text2)", 3: "var(--text3)", 4: "var(--text4)" },
        accent: { DEFAULT: "var(--accent)", subtle: "var(--accent-subtle)" },
        success: { DEFAULT: "var(--success)", bg: "var(--success-bg)" },
        warning: { DEFAULT: "var(--warning)", bg: "var(--warning-bg)" },
        error: { DEFAULT: "var(--error)", bg: "var(--error-bg)" },
      },
      fontFamily: {
        display: ["var(--font-display)"],
        body: ["var(--font-body)"],
        mono: ["var(--font-mono)"],
      },
      borderRadius: {
        element: "var(--radius-element)",
        control: "var(--radius-control)",
        component: "var(--radius-component)",
        container: "var(--radius-container)",
        pill: "var(--radius-pill)",
      },
      boxShadow: {
        1: "var(--shadow-1)",
        2: "var(--shadow-2)",
        3: "var(--shadow-3)",
      },
    },
  },
  plugins: [],
};
```
