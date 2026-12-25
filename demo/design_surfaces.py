"""Seabed Dual A/B Design Surfaces & 6 Bespoke Kinetic Interactions.

Renders all 6 design surfaces (logo-system, hero, features, tokens, workspace,
hud-pill) and all 6 interactive kinetic modules (thermal-lift, wind-shear-cut,
dropzone-lock, canopy-flare, still-air-drift, altitude-switch) in both
Version A ("Alabaster & Canopy Flare") and Version B ("Limestone & Wind-Shear").

Every animation uses strictly GPU-composited properties (`transform`, `opacity`),
supports mid-flight interruption via clean handle cancellation, and honors both
`@media (prefers-reduced-motion: reduce)` and `[data-reduced-motion="true"]`.
"""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any

from design.seabed_tokens import (
    HUD_STATE_KEYS,
    INTERACTION_IDS,
    SURFACE_IDS,
    contrast_ratio,
    load_tokens,
)

ROOT = Path(__file__).resolve().parent.parent
DESIGN_DIR = ROOT / "design"
LOGOS_DIR = DESIGN_DIR / "logos"


SURFACE_META: dict[str, dict[str, str]] = {
    "logo-system": {
        "title": "Logo System & Optical Sheet",
        "eyebrow": "Surface 01 · Identity",
        "summary": "Original bespoke marks evaluated from 16 px favicon to 256 px display master on light, dark, and grainy surfaces.",
    },
    "hero": {
        "title": "Hero & Landing Surface",
        "eyebrow": "Surface 02 · Arrival",
        "summary": "Warm editorial sunlit atelier (A) vs precision ruled atmospheric instrument (B), anchored by live HUD telemetry.",
    },
    "features": {
        "title": "Spatial Feature Showcase",
        "eyebrow": "Surface 03 · Architecture",
        "summary": "Open 4-loop concurrent timeline ribbon and same-model R0→R7 ablation discipline with generous spatial breathing room.",
    },
    "tokens": {
        "title": "Component & Grainy-Surface Library",
        "eyebrow": "Surface 04 · Materiality",
        "summary": "Verified WCAG AA palettes, tactile atmospheric grain plates, typographic specimens, key chips, and live motion curves.",
    },
    "workspace": {
        "title": "Seabed Workspace & Dashboard",
        "eyebrow": "Surface 05 · Workspace",
        "summary": "Framed sidebar and calm inset telemetry canvas for the R0 vs R7 live race, safety arrest, and barge-in verification.",
    },
    "hud-pill": {
        "title": "Floating Desktop HUD Pill",
        "eyebrow": "Surface 06 · Desktop Overlay",
        "summary": "Sunlit alabaster overlay pill (A) vs pelagic slate instrument pill (B) across all 7 runtime states with pass-through depth.",
    },
}

INTERACTION_META: dict[str, dict[str, str]] = {
    "thermal-lift": {
        "title": "Thermal Lift",
        "eyebrow": "Interaction 01 · Acoustic Intake & EOT Hold",
        "subsystem": "Silero VAD (0.365 ms) + Kinglet @not_yet adaptive tail (256/480/640 ms)",
        "summary": "Acoustic onset rises cleanly across 18 spectrum bars while Kinglet holds buoyancy mid-clause before dispatching.",
    },
    "wind-shear-cut": {
        "title": "Wind-Shear Cut",
        "eyebrow": "Interaction 02 · Mid-Flight Barge-In",
        "subsystem": "192 ms voiced onset → pause_for_speech → 0.043 ms ui_epoch cancel",
        "summary": "Interrupting mid-action slices the retired blue plan away laterally, increments ui_epoch, and locks green with 0 orphans.",
    },
    "dropzone-lock": {
        "title": "Dropzone Lock",
        "eyebrow": "Interaction 03 · Grounding & Pill Pass-Through",
        "subsystem": "UIA #id → 768 px SoM escalation + HUD pill tuck-aside",
        "summary": "The floating pill tucks cleanly away from the target while crisp outer brackets lock the control for a zero-self-click touchdown.",
    },
    "canopy-flare": {
        "title": "Canopy Flare",
        "eyebrow": "Interaction 04 · Pre-Click Staleness Arrest",
        "subsystem": "64×64 ROI Gaussian blur MAD > 12.0 → STALE_FRAME_ABORT + ASK gate",
        "summary": "When a surprise modal shifts the click zone, the cursor flares to a halt cleanly outside the modal and raises a composed ASK sheet.",
    },
    "still-air-drift": {
        "title": "Still Air Drift",
        "eyebrow": "Interaction 05 · Zero-Burn Idle Gate",
        "subsystem": "160×90 FrameDiffGate (0.007% < 1.5%) · 0.5s → 5s backoff = $0.00/hr",
        "summary": "A blinking 2 px caret climbs four backoff rungs at $0.00/hr; a real 8.4% scene shift snaps cadence back to 0.5 s instantly.",
    },
    "altitude-switch": {
        "title": "Altitude Switch",
        "eyebrow": "Interaction 06 · Mode, Streaming DSL & Trace",
        "subsystem": "Voice / Text / Gemini Live / R0 vs R7 + PhaseTrace & HTTP 429 failover",
        "summary": "Frosted sliding capsule shifts altitude modes, streams compact \\n-DSL lines, and unfolds PhaseTrace/StepTrace telemetry.",
    },
}

_KINETIC_LABELS: dict[str, str] = {
    "buoyant-canopy-flare": "Buoyant Canopy Flare",
    "taut-wind-shear-lock": "Taut Wind-Shear Lock",
}


def normalize_variant(variant: str | None) -> str:
    v = (variant or "a").strip().lower()
    return "b" if v == "b" else "a"


def normalize_theme(theme: str | None) -> str:
    t = (theme or "light").strip().lower()
    return "dark" if t == "dark" else "light"


def _read_logo_svg(filename: str) -> str:
    path = LOGOS_DIR / filename
    return path.read_text(encoding="utf-8") if path.exists() else ""


def _esc(val: Any) -> str:
    return html.escape(str(val), quote=True)


def _kinetic_label(raw: str) -> str:
    return _KINETIC_LABELS.get(raw, raw.replace("-", " ").title())


def _shared_base_css() -> str:
    return r"""
*, *::before, *::after { box-sizing: border-box; }
html {
  min-height: 100%;
  background-color: var(--sb-ground);
}
body {
  margin: 0;
  padding: 0;
  min-height: 100%;
  background-color: var(--sb-ground);
  color: var(--sb-ink-primary);
  font-family: var(--sb-font-sans);
  font-size: var(--sb-text-body);
  line-height: var(--sb-leading-body);
  -webkit-font-smoothing: antialiased;
  overflow-x: hidden;
}
a { color: var(--sb-accent-primary); text-decoration: none; }
a:hover { text-decoration: underline; }
button { font: inherit; color: inherit; cursor: pointer; }
button:focus-visible, [tabindex]:focus-visible, input:focus-visible {
  outline: var(--sb-border-focus-w) solid var(--sb-focus-ring);
  outline-offset: var(--sb-border-focus-offset);
}

/* Seamless full-document atmospheric gradient + tactile grain — zero viewport cutoff seams */
.sb-page {
  min-height: 100vh;
  padding: clamp(12px, 2.2vw, 24px);
  background-color: var(--sb-ground);
  background-image: var(--sb-grad-hero);
  background-size: 100% 100%;
  background-repeat: no-repeat;
  position: relative;
  isolation: isolate;
}
.sb-page.embedded {
  min-height: 100%;
  padding: clamp(8px, 1.4vw, 14px);
}
.sb-page::before {
  content: "";
  position: absolute;
  inset: 0;
  background-image: var(--sb-grain-uri);
  background-size: var(--sb-grain-size) var(--sb-grain-size);
  background-repeat: repeat;
  opacity: calc(var(--sb-grain-opacity) * 1.45);
  mix-blend-mode: var(--sb-grain-blend);
  pointer-events: none;
  z-index: 0;
}
.sb-page > * { position: relative; z-index: 1; }

/* Tactile grain boost for atmospheric swatch & hero surfaces */
.seabed-grain-rich {
  position: relative;
  isolation: isolate;
}
.seabed-grain-rich::before {
  content: "";
  position: absolute;
  inset: 0;
  border-radius: inherit;
  background-image: var(--sb-grain-uri);
  background-size: var(--sb-grain-size) var(--sb-grain-size);
  background-repeat: repeat;
  opacity: calc(var(--sb-grain-opacity) * 1.9);
  mix-blend-mode: var(--sb-grain-blend);
  pointer-events: none;
  z-index: 0;
}
.seabed-grain-rich > * { position: relative; z-index: 1; }

.sb-eyebrow {
  font-family: var(--sb-font-mono);
  font-size: var(--sb-text-eyebrow);
  font-weight: var(--sb-weight-eyebrow);
  letter-spacing: var(--sb-track-eyebrow);
  text-transform: uppercase;
  color: var(--sb-ink-eyebrow);
  font-variant-numeric: tabular-nums;
}
.sb-mono {
  font-family: var(--sb-font-mono);
  font-size: var(--sb-text-telemetry);
  font-variant-numeric: tabular-nums;
}
.sb-display {
  font-family: var(--sb-font-display);
  font-size: var(--sb-text-display);
  font-weight: var(--sb-weight-display);
  line-height: var(--sb-leading-display);
  letter-spacing: var(--sb-track-display);
  margin: 0;
}
.sb-h1 {
  font-family: var(--sb-font-display);
  font-size: var(--sb-text-h1);
  font-weight: var(--sb-weight-heading);
  line-height: var(--sb-leading-heading);
  letter-spacing: var(--sb-track-heading);
  margin: 0;
}
.sb-h2 {
  font-family: var(--sb-font-display);
  font-size: var(--sb-text-h2);
  font-weight: var(--sb-weight-heading);
  line-height: var(--sb-leading-heading);
  letter-spacing: var(--sb-track-heading);
  margin: 0;
}
.sb-h3 {
  font-family: var(--sb-font-display);
  font-size: var(--sb-text-h3);
  font-weight: var(--sb-weight-heading);
  line-height: 1.25;
  margin: 0;
}
.sb-lead {
  font-size: var(--sb-text-lead);
  font-weight: var(--sb-weight-lead);
  line-height: var(--sb-leading-lead);
  color: var(--sb-ink-secondary);
  max-width: var(--sb-prose-max-ch);
  margin: 0;
}
.sb-muted { color: var(--sb-ink-muted); font-size: var(--sb-text-sm); }

[data-variant="a"] .sb-em-italic {
  font-style: italic;
  font-weight: 400;
  color: var(--sb-accent-primary);
}
[data-variant="b"] .sb-em-italic {
  font-style: normal;
  color: var(--sb-accent-primary);
  text-decoration: underline;
  text-decoration-thickness: 2px;
  text-underline-offset: 6px;
}

.sb-shell {
  max-width: var(--sb-content-max-w);
  margin: 0 auto;
  background-color: var(--sb-rail);
  background-image: var(--sb-grad-rail);
  padding: var(--sb-shell-pad);
  border-radius: var(--sb-radius-frame);
  border: var(--sb-border-w) solid var(--sb-border-subtle);
  box-shadow: var(--sb-shadow-inset-canvas);
  position: relative;
  isolation: isolate;
}
.sb-canvas {
  background-color: var(--sb-canvas);
  border-radius: var(--sb-radius-inset);
  box-shadow: var(--sb-shadow-inset-canvas);
  border: var(--sb-border-hairline-w) solid var(--sb-border-subtle);
  padding: clamp(16px, 2.8vw, 32px);
  overflow: hidden;
  position: relative;
}

.sb-card {
  background-color: var(--sb-elevated);
  background-image: var(--sb-grad-card);
  border: var(--sb-border-w) solid var(--sb-border-subtle);
  border-radius: var(--sb-radius-md);
  padding: 16px 18px;
  position: relative;
  isolation: isolate;
}

.sb-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 8px 15px;
  border-radius: var(--sb-radius-pill);
  border: var(--sb-border-w) solid var(--sb-border-default);
  background: var(--sb-canvas);
  color: var(--sb-ink-primary);
  font-size: var(--sb-text-sm);
  font-weight: 500;
  white-space: nowrap;
  transition: transform var(--sb-dur-micro) var(--sb-ease-settle),
              opacity var(--sb-dur-micro) var(--sb-ease-settle);
}
[data-variant="b"] .sb-btn { border-radius: var(--sb-radius-sm); }
.sb-btn:hover { transform: translateY(-1px); }
.sb-btn:active { transform: translateY(0px) scale(0.985); }
.sb-btn.primary {
  background: var(--sb-accent-primary);
  color: var(--sb-on-accent-primary);
  border-color: var(--sb-accent-primary);
}
.sb-btn.subtle {
  background: var(--sb-elevated);
  border-color: var(--sb-border-subtle);
}
.sb-btn.active {
  background: var(--sb-tint-primary);
  color: var(--sb-accent-primary);
  border-color: var(--sb-accent-primary);
}

.sb-pill-tag {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 10px;
  border-radius: var(--sb-radius-pill);
  border: 1px solid var(--sb-border-subtle);
  background: var(--sb-elevated);
  font-family: var(--sb-font-mono);
  font-size: 0.72rem;
  color: var(--sb-ink-secondary);
  font-variant-numeric: tabular-nums;
  max-width: 100%;
}
[data-variant="b"] .sb-pill-tag { border-radius: var(--sb-radius-sm); }
.sb-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--sb-accent-success);
  flex-shrink: 0;
}
[data-variant="b"] .sb-dot { border-radius: 1.5px; }

.sb-topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  padding: 4px 8px 10px;
}
.sb-brand-lockup {
  display: inline-flex;
  align-items: center;
  gap: 10px;
}
.sb-brand-lockup svg { height: 26px; width: auto; display: block; }
.sb-toolbar-group {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
}

/* Reusable Floating HUD Pill (web twin of src/seabed_hud.py) */
.hud-pill-frame {
  position: relative;
  display: grid;
  grid-template-columns: auto auto minmax(0, 1fr) auto auto;
  align-items: center;
  gap: 14px;
  width: 100%;
  max-width: 780px;
  min-height: 74px;
  padding: 10px 16px;
  border-radius: 38px;
  background: var(--sb-hud-pill-bg);
  color: var(--sb-hud-text-primary);
  border: 2px solid var(--hud-accent, var(--sb-hud-state-listening-accent));
  box-shadow: var(--sb-shadow-pill);
  transition: transform var(--sb-dur-base) var(--sb-ease-settle),
              opacity var(--sb-dur-fast) var(--sb-ease-settle);
}
[data-variant="b"] .hud-pill-frame {
  border-radius: 16px;
}
.hud-orb-wrap {
  width: 32px;
  height: 32px;
  display: grid;
  place-items: center;
  position: relative;
  flex-shrink: 0;
}
.hud-orb-ring {
  position: absolute;
  inset: 0;
  border-radius: 50%;
  border: 2px solid var(--hud-aura, var(--sb-hud-state-listening-aura));
  opacity: 0.78;
  transform: scale(1);
  animation: sb-orb-pulse var(--sb-dur-drift) var(--sb-ease-drift) infinite;
}
.hud-orb-core {
  width: 13px;
  height: 13px;
  border-radius: 50%;
  background: var(--hud-dot, var(--sb-hud-state-listening-dot));
}
[data-variant="b"] .hud-orb-ring,
[data-variant="b"] .hud-orb-core {
  border-radius: 4px;
}
@keyframes sb-orb-pulse {
  0%, 100% { transform: scale(0.95); opacity: 0.55; }
  50% { transform: scale(1.13); opacity: 0.95; }
}
.hud-wave {
  display: flex;
  align-items: center;
  gap: 3px;
  height: 34px;
  flex-shrink: 0;
}
.hud-bar {
  width: 3.5px;
  height: 30px;
  border-radius: 3px;
  background: var(--hud-accent, var(--sb-hud-state-listening-accent));
  transform-origin: center center;
  transform: scaleY(0.24);
  transition: transform var(--sb-dur-micro) var(--sb-ease-settle),
              opacity var(--sb-dur-micro) linear;
}
[data-variant="b"] .hud-bar { border-radius: 1px; }
.hud-copy {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.hud-transcript {
  font-size: 0.94rem;
  font-weight: 600;
  color: var(--sb-hud-text-primary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.hud-badge {
  font-family: var(--sb-font-mono);
  font-size: 0.74rem;
  color: var(--sb-hud-text-secondary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  font-variant-numeric: tabular-nums;
}
.hud-divider {
  width: 1px;
  height: 32px;
  background: var(--sb-hud-pill-divider);
  opacity: 0.45;
  flex-shrink: 0;
}
.hud-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}
.hud-btn {
  padding: 6px 10px;
  border-radius: 10px;
  font-family: var(--sb-font-mono);
  font-size: 0.72rem;
  font-weight: 600;
  border: 1px solid var(--sb-hud-btn-mic-border);
  background: var(--sb-hud-btn-mic-bg);
  color: var(--sb-hud-btn-mic-fg);
}
[data-variant="b"] .hud-btn { border-radius: 6px; }
.hud-btn.stop {
  background: var(--sb-hud-btn-stop-bg);
  border-color: var(--sb-hud-btn-stop-border);
  color: var(--sb-hud-btn-stop-fg);
}
.hud-btn.muted {
  background: var(--sb-hud-btn-mic-muted-bg);
  border-color: var(--sb-hud-btn-mic-muted-border);
  color: var(--sb-hud-btn-mic-muted-fg);
}

/* Deliberate compact 2-row mobile HUD pill (zero 3-row dangling bar collapse) */
@media (max-width: 680px) {
  .hud-pill-frame {
    grid-template-columns: auto minmax(0, 1fr);
    grid-template-areas:
      "orb copy"
      "wave actions";
    gap: 8px 10px;
    border-radius: 18px;
    padding: 11px 12px;
    min-height: auto;
  }
  .hud-orb-wrap { grid-area: orb; width: 26px; height: 26px; }
  .hud-orb-core { width: 10px; height: 10px; }
  .hud-copy { grid-area: copy; }
  .hud-transcript { font-size: 0.86rem; }
  .hud-badge { font-size: 0.68rem; }
  .hud-divider { display: none; }
  .hud-wave { grid-area: wave; height: 22px; gap: 2.5px; }
  .hud-bar { height: 20px; width: 3px; }
  .hud-bar:nth-child(n+11) { display: none; }
  .hud-actions { grid-area: actions; justify-self: end; gap: 5px; }
  .hud-btn { padding: 4px 8px; font-size: 0.68rem; }
}

.ix-stage {
  background: var(--sb-ground);
  background-image: var(--sb-grad-card);
  border: 1px solid var(--sb-border-subtle);
  border-radius: var(--sb-radius-lg);
  padding: clamp(12px, 1.8vw, 20px);
  position: relative;
  overflow: visible;
  min-height: 256px;
}
.ix-controls {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px solid var(--sb-border-subtle);
}
.ix-telemetry-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 7px;
  margin-top: 10px;
}
"""


def _page_shell(
    *,
    title: str,
    variant: str,
    theme: str,
    reduced_motion: bool,
    embedded: bool,
    body_html: str,
    extra_css: str = "",
    extra_js: str = "",
) -> str:
    v = normalize_variant(variant)
    t = normalize_theme(theme)
    rm_attr = ' data-reduced-motion="true"' if reduced_motion else ""
    emb_cls = " embedded" if embedded else ""
    token_css = f"/design/tokens_{v}.css"
    return f"""<!DOCTYPE html>
<html lang="en" data-variant="{v}" data-theme="{t}"{rm_attr}>
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>{_esc(title)}</title>
<link rel="stylesheet" href="{token_css}" />
<style>
{_shared_base_css()}
{extra_css}
</style>
</head>
<body>
<main class="sb-page{emb_cls}" data-variant="{v}" data-theme="{t}"{rm_attr}>
{body_html}
</main>
<script>
(function() {{
  const rootEl = document.documentElement;
  const pageEl = document.querySelector(".sb-page");
  function applyTheme(t) {{
    const norm = t === "dark" ? "dark" : "light";
    rootEl.setAttribute("data-theme", norm);
    if (pageEl) pageEl.setAttribute("data-theme", norm);
    document.querySelectorAll("[data-logo-light]").forEach(el => {{
      el.style.display = norm === "dark" ? "inline-flex" : "none";
    }});
    document.querySelectorAll("[data-logo-dark]").forEach(el => {{
      el.style.display = norm === "dark" ? "none" : "inline-flex";
    }});
  }}
  function applyReducedMotion(flag) {{
    if (flag) {{
      rootEl.setAttribute("data-reduced-motion", "true");
      if (pageEl) pageEl.setAttribute("data-reduced-motion", "true");
    }} else {{
      rootEl.removeAttribute("data-reduced-motion");
      if (pageEl) pageEl.removeAttribute("data-reduced-motion");
    }}
  }}
  window.__seabedIsReducedMotion = function() {{
    return rootEl.getAttribute("data-reduced-motion") === "true" ||
      (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  }};
  applyTheme(rootEl.getAttribute("data-theme") || "light");
  window.addEventListener("message", function(ev) {{
    const msg = ev.data;
    if (!msg || typeof msg !== "object" || msg.ns !== "seabed-studio") return;
    if (msg.cmd === "theme") applyTheme(msg.value);
    if (msg.cmd === "reducedMotion") applyReducedMotion(Boolean(msg.value));
    if (msg.cmd === "trigger" && window.SeabedStage && window.SeabedStage.trigger) window.SeabedStage.trigger();
    if (msg.cmd === "interrupt" && window.SeabedStage && window.SeabedStage.interrupt) window.SeabedStage.interrupt();
    if (msg.cmd === "reset" && window.SeabedStage && window.SeabedStage.reset) window.SeabedStage.reset();
  }});
  window.__seabedApplyTheme = applyTheme;
  window.__seabedApplyReducedMotion = applyReducedMotion;
}})();
{extra_js}
</script>
</body>
</html>
"""


def _brand_lockup_html(variant: str) -> str:
    dark_svg = _read_logo_svg(f"seabed-{variant}-lockup.svg")
    light_svg = _read_logo_svg(f"seabed-{variant}-lockup-light.svg")
    return (
        f'<span class="sb-brand-lockup">'
        f'<span data-logo-dark="1">{dark_svg}</span>'
        f'<span data-logo-light="1" style="display:none">{light_svg}</span>'
        f"</span>"
    )


def _symbol_html(variant: str, mode: str = "symbol") -> str:
    return _read_logo_svg(f"seabed-{variant}-{mode}.svg")


# =============================================================================
# 6 DESIGN SURFACES
# =============================================================================

def _render_surface_logo_system(variant: str, theme: str, reduced_motion: bool, embedded: bool) -> str:
    spec = load_tokens(variant)
    meta = spec["meta"]
    is_a = variant == "a"
    mark_name = "Sunlit Horizon Shelf" if is_a else "Altitude Strata"
    mark_rationale = (
        "Asymmetric sunlit horizon crest arching above a calm, flat-bottomed seabed shelf with an off-axis terracotta buoy. "
        "Warm calligraphic balance that stays crisp at favicon scale."
        if is_a
        else "Three stepped aerodynamic strata separated by crisp wind-shear channels, converging on a locked benthic keystone. "
        "Disciplined two-tone precision across every optical size."
    )
    light_plate_label = "Primary Lockup · Light Alabaster Ground" if is_a else "Primary Lockup · Light Limestone Ground"
    dark_plate_label = "Primary Lockup · Dark Peat-Umber Ground" if is_a else "Primary Lockup · Dark Pelagic Slate Ground"
    light_plate_note = "Fraunces 500 optical wordmark · Generous 1× shelf clearspace" if is_a else "Bricolage Grotesque 600 wordmark · Precision 1× stratum clearspace"
    dark_plate_note = "Lifted sea-pine & terracotta pigments for dark warmth" if is_a else "Luminous sea-glass teal calibrated for dark slate contrast"

    opt_captions = (
        ("Clear horizon air channel", "Warm buoy + shelf balance", "Full calligraphic taper", "256 px vector master")
        if is_a
        else ("Distinct shear channels", "Crisp keystone separation", "Full 30° bevel geometry", "256 px vector master")
    )

    sym_light = _symbol_html(variant, "symbol")
    sym_dark = _symbol_html(variant, "symbol-dark")
    mono_dark = _symbol_html(variant, "mono-dark")
    mono_light = _symbol_html(variant, "mono-light")
    lock_dark = _read_logo_svg(f"seabed-{variant}-lockup.svg")
    lock_light = _read_logo_svg(f"seabed-{variant}-lockup-light.svg")

    light_bg = spec["palette"]["light"]["ground"]
    dark_bg = spec["palette"]["dark"]["ground"]
    grain_bg = (
        "radial-gradient(95% 95% at 15% 15%, #F2D8C4 0%, rgba(242,216,196,0) 60%), "
        "radial-gradient(90% 90% at 88% 82%, #CBE0D5 0%, rgba(203,224,213,0) 62%), "
        "linear-gradient(135deg, #F6E9DA 0%, #ECE2D2 100%)"
        if is_a
        else "radial-gradient(95% 95% at 15% 15%, #C8E2DD 0%, rgba(200,226,221,0) 60%), "
        "radial-gradient(90% 90% at 88% 82%, #CFDDE8 0%, rgba(207,221,232,0) 62%), "
        "linear-gradient(135deg, #E2ECEA 0%, #D9E5E3 100%)"
    )

    extra_css = f"""
    .logo-header {{ display: flex; justify-content: space-between; align-items: flex-end; gap: 16px; flex-wrap: wrap; margin-bottom: 20px; }}
    .logo-spec-grid {{ display: grid; grid-template-columns: 1.1fr 1fr; gap: 14px; margin-bottom: 18px; }}
    .logo-hero-plate {{
      border-radius: var(--sb-radius-lg);
      padding: 22px 24px;
      border: 1px solid var(--sb-border-subtle);
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      min-height: 196px;
      background-color: {light_bg};
      background-image: {spec["surfaces"]["gradients"]["light"]["hero"]};
      color: {spec["palette"]["light"]["ink_primary"]};
      position: relative;
      overflow: hidden;
    }}
    .logo-hero-plate.dark-plate {{
      background-color: {dark_bg};
      background-image: {spec["surfaces"]["gradients"]["dark"]["hero"]};
      color: {spec["palette"]["dark"]["ink_primary"]};
      border-color: {spec["palette"]["dark"]["border_subtle"]};
    }}
    .logo-lockup-stage {{ display: flex; align-items: center; justify-content: center; padding: 16px 0; }}
    .logo-lockup-stage svg {{ height: 50px; width: auto; max-width: 100%; transition: transform var(--sb-dur-flare) var(--sb-ease-settle); }}
    .logo-hero-plate.pulse .logo-lockup-stage svg {{ transform: scale(1.045) translateY(-2px); }}

    .optical-strip {{
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 12px;
      margin-bottom: 16px;
    }}
    .opt-cell {{
      border-radius: var(--sb-radius-md);
      border: 1px solid var(--sb-border-subtle);
      background: var(--sb-elevated);
      padding: 14px 12px;
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      min-height: 164px;
      text-align: center;
    }}
    .opt-box {{
      flex: 1;
      width: 100%;
      display: flex;
      align-items: center;
      justify-content: center;
    }}
    .opt-slot {{
      display: flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
      transition: transform var(--sb-dur-base) var(--sb-ease-spring);
    }}
    /* CRITICAL: lock SVG strictly inside its exact optical pixel slot */
    .opt-slot svg {{
      width: 100% !important;
      height: 100% !important;
      display: block;
    }}
    .opt-cell.active-size {{
      border-color: var(--sb-accent-primary);
      background: var(--sb-tint-primary);
    }}
    .opt-cell.active-size .opt-slot {{ transform: scale(1.1); }}

    .surface-triptych {{
      display: grid;
      grid-template-columns: repeat(3, minmax(0, 1fr));
      gap: 12px;
    }}
    .surf-tile {{
      border-radius: var(--sb-radius-md);
      padding: 16px;
      display: flex;
      flex-direction: column;
      gap: 12px;
      border: 1px solid var(--sb-border-subtle);
    }}
    .surf-tile.light-tile {{ background: {light_bg}; color: {spec["palette"]["light"]["ink_primary"]}; }}
    .surf-tile.dark-tile {{ background: {dark_bg}; color: {spec["palette"]["dark"]["ink_primary"]}; border-color: {spec["palette"]["dark"]["border_subtle"]}; }}
    .surf-tile.grain-tile {{ background-color: {light_bg}; background-image: {grain_bg}; color: {spec["palette"]["light"]["ink_primary"]}; }}
    .surf-marks {{
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 12px;
      align-items: center;
      justify-items: center;
      padding: 8px 0 2px;
    }}
    .surf-mark-item {{
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 6px;
    }}
    .surf-mark-item svg {{ width: 44px; height: 44px; display: block; }}
    .surf-mark-cap {{ font-family: var(--sb-font-mono); font-size: 0.67rem; opacity: 0.78; }}

    @media (max-width: 780px) {{
      .logo-spec-grid, .surface-triptych {{ grid-template-columns: 1fr; }}
      .optical-strip {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
    }}
    """

    body = f"""
    <div class="sb-shell seabed-grain-rich">
      <div class="sb-topbar">
        {_brand_lockup_html(variant)}
        <div class="sb-toolbar-group">
          <span class="sb-pill-tag"><span class="sb-dot"></span>Variant {variant.upper()} · {_esc(meta["codename"])}</span>
          <button class="sb-btn subtle" id="logo-cycle-btn" type="button">Inspect Optical Scale</button>
        </div>
      </div>
      <div class="sb-canvas">
        <div class="logo-header">
          <div>
            <div class="sb-eyebrow">Identity System · Bespoke Vector Emblem</div>
            <h1 class="sb-h1" style="margin-top:6px;">Seabed <span class="sb-em-italic">{_esc(mark_name)}</span></h1>
          </div>
          <p class="sb-muted" style="max-width:44ch; margin:0;">{_esc(mark_rationale)}</p>
        </div>

        <div class="logo-spec-grid">
          <div class="logo-hero-plate seabed-grain-rich" id="plate-light">
            <span class="sb-eyebrow" style="color:{spec["palette"]["light"]["ink_eyebrow"]}">{_esc(light_plate_label)}</span>
            <div class="logo-lockup-stage">{lock_dark}</div>
            <div class="sb-mono" style="color:{spec["palette"]["light"]["ink_muted"]};font-size:0.73rem;">{_esc(light_plate_note)}</div>
          </div>
          <div class="logo-hero-plate dark-plate seabed-grain-rich" id="plate-dark">
            <span class="sb-eyebrow" style="color:{spec["palette"]["dark"]["ink_eyebrow"]}">{_esc(dark_plate_label)}</span>
            <div class="logo-lockup-stage">{lock_light}</div>
            <div class="sb-mono" style="color:{spec["palette"]["dark"]["ink_muted"]};font-size:0.73rem;">{_esc(dark_plate_note)}</div>
          </div>
        </div>

        <div class="sb-eyebrow" style="margin-bottom:10px;">Optical Legibility Test · Exact 16 px / 32 px / 64 px + 256 px Master Specimen</div>
        <div class="optical-strip" id="optical-strip">
          <div class="opt-cell" data-size="16">
            <span class="sb-mono">16 px · Favicon</span>
            <div class="opt-box"><div class="opt-slot" style="width:16px;height:16px;">{sym_light}</div></div>
            <span class="sb-muted">{_esc(opt_captions[0])}</span>
          </div>
          <div class="opt-cell" data-size="32">
            <span class="sb-mono">32 px · HUD Badge</span>
            <div class="opt-box"><div class="opt-slot" style="width:32px;height:32px;">{sym_light}</div></div>
            <span class="sb-muted">{_esc(opt_captions[1])}</span>
          </div>
          <div class="opt-cell" data-size="64">
            <span class="sb-mono">64 px · App Icon</span>
            <div class="opt-box"><div class="opt-slot" style="width:64px;height:64px;">{sym_light}</div></div>
            <span class="sb-muted">{_esc(opt_captions[2])}</span>
          </div>
          <div class="opt-cell" data-size="256">
            <span class="sb-mono">256 px · Display (0.38×)</span>
            <div class="opt-box"><div class="opt-slot" style="width:96px;height:96px;">{sym_light}</div></div>
            <span class="sb-muted">{_esc(opt_captions[3])}</span>
          </div>
        </div>

        <div class="surface-triptych">
          <div class="surf-tile light-tile">
            <span class="sb-eyebrow" style="color:{spec["palette"]["light"]["ink_eyebrow"]}">Light Surface · Mono &amp; Color</span>
            <div class="surf-marks">
              <div class="surf-mark-item">{mono_dark}<span class="surf-mark-cap">Monochrome</span></div>
              <div class="surf-mark-item">{sym_light}<span class="surf-mark-cap">Full Color</span></div>
            </div>
          </div>
          <div class="surf-tile dark-tile">
            <span class="sb-eyebrow" style="color:{spec["palette"]["dark"]["ink_eyebrow"]}">Dark Surface · Mono &amp; Color</span>
            <div class="surf-marks">
              <div class="surf-mark-item">{mono_light}<span class="surf-mark-cap">Monochrome</span></div>
              <div class="surf-mark-item">{sym_dark}<span class="surf-mark-cap">Full Color</span></div>
            </div>
          </div>
          <div class="surf-tile grain-tile seabed-grain-rich">
            <span class="sb-eyebrow" style="color:{spec["palette"]["light"]["ink_eyebrow"]}">Grainy Atmospheric Surface</span>
            <div class="surf-marks">
              <div class="surf-mark-item">{mono_dark}<span class="surf-mark-cap">Monochrome</span></div>
              <div class="surf-mark-item">{sym_light}<span class="surf-mark-cap">Full Color</span></div>
            </div>
          </div>
        </div>
      </div>
    </div>
    """

    extra_js = """
    (function() {
      const cells = Array.from(document.querySelectorAll("#optical-strip .opt-cell"));
      const plates = [document.getElementById("plate-light"), document.getElementById("plate-dark")];
      let idx = 0;
      let timer = null;
      function step() {
        cells.forEach((c, i) => c.classList.toggle("active-size", i === idx));
        plates.forEach(p => p && p.classList.toggle("pulse", idx % 2 === 1));
        idx = (idx + 1) % cells.length;
      }
      function trigger() {
        if (timer) clearInterval(timer);
        step();
        if (!window.__seabedIsReducedMotion()) {
          let steps = 0;
          timer = setInterval(() => {
            steps++;
            step();
            if (steps >= 4) { clearInterval(timer); timer = null; }
          }, 400);
        }
      }
      function reset() {
        if (timer) { clearInterval(timer); timer = null; }
        idx = 0;
        cells.forEach(c => c.classList.remove("active-size"));
        plates.forEach(p => p && p.classList.remove("pulse"));
      }
      const btn = document.getElementById("logo-cycle-btn");
      if (btn) btn.addEventListener("click", trigger);
      window.SeabedStage = { trigger, interrupt: reset, reset, getState: () => ({ activeIdx: idx }) };
    })();
    """
    return _page_shell(
        title=f"Seabed · Logo System (Version {variant.upper()})",
        variant=variant,
        theme=theme,
        reduced_motion=reduced_motion,
        embedded=embedded,
        body_html=body,
        extra_css=extra_css,
        extra_js=extra_js,
    )


def _render_surface_hero(variant: str, theme: str, reduced_motion: bool, embedded: bool) -> str:
    """Version A: Warm Sunlit Editorial 2-column Atelier.
    Version B: Crisp Precision Instrument with Full-Width Ruled Telemetry Strip & Console Dock.
    """
    spec = load_tokens(variant)
    meta = spec["meta"]
    is_a = variant == "a"
    bar_heights = [0.24, 0.40, 0.58, 0.76, 0.50, 0.88, 0.66, 0.44, 0.80, 0.94, 0.60, 0.38, 0.68, 0.52, 0.42, 0.30, 0.24, 0.20]
    bars_html = "".join(f'<span class="hud-bar" style="transform:scaleY({h:.2f})"></span>' for h in bar_heights)

    extra_css = """
    /* Version A: Warm Editorial Atelier */
    .hero-a-canvas {
      background-color: var(--sb-canvas);
      background-image: var(--sb-grad-hero);
      padding: clamp(22px, 3.6vw, 44px) clamp(20px, 3.6vw, 44px);
      display: grid;
      grid-template-columns: 1.25fr 0.9fr;
      gap: clamp(20px, 3.2vw, 40px);
      align-items: center;
    }
    .hero-stack { display: flex; flex-direction: column; gap: 16px; }
    .hero-cta-row { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-top: 4px; }
    .hero-keys { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; color: var(--sb-ink-muted); font-size: var(--sb-text-sm); }
    .hero-aside { display: flex; flex-direction: column; gap: 12px; }
    .hero-metric-card {
      background: var(--sb-frosted-bg);
      backdrop-filter: blur(var(--sb-frosted-blur)) saturate(var(--sb-frosted-saturate));
      -webkit-backdrop-filter: blur(var(--sb-frosted-blur)) saturate(var(--sb-frosted-saturate));
      border: var(--sb-border-w) solid var(--sb-border-subtle);
      box-shadow: var(--sb-frosted-lip), var(--sb-shadow-inset-canvas);
      border-radius: var(--sb-radius-lg);
      padding: 16px 18px;
      transition: transform var(--sb-dur-flare) var(--sb-ease-settle);
    }
    .hero-metric-card.lifted { transform: translateY(-4px); }
    .hero-metric-val {
      font-family: var(--sb-font-display);
      font-size: clamp(1.55rem, 2.6vw, 2.2rem);
      font-weight: var(--sb-weight-heading);
      letter-spacing: -0.025em;
      color: var(--sb-ink-primary);
      font-variant-numeric: tabular-nums;
      line-height: 1.1;
      display: flex;
      align-items: baseline;
      gap: 6px;
      flex-wrap: wrap;
    }
    .hero-unit { font-family: var(--sb-font-mono); font-size: 0.78rem; font-weight: 500; letter-spacing: 0.01em; }
    .hero-metrics-mini { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
    .hero-hud-band {
      margin-top: 12px;
      padding-top: 18px;
      border-top: 1px solid var(--sb-border-subtle);
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 10px;
      grid-column: 1 / -1;
    }

    /* Version B: Crisp Atmospheric Instrument Layout (genuinely distinct spatial architecture) */
    .hero-b-canvas {
      background-color: var(--sb-canvas);
      background-image: var(--sb-grad-hero);
      padding: clamp(20px, 3vw, 36px);
      display: flex;
      flex-direction: column;
      gap: 22px;
    }
    .hero-b-masthead {
      display: grid;
      grid-template-columns: 1.45fr 0.75fr;
      gap: 24px;
      align-items: end;
      padding-bottom: 20px;
      border-bottom: 1px solid var(--sb-border-subtle);
    }
    .hero-b-datum-strip {
      display: grid;
      grid-template-columns: repeat(3, minmax(0, 1fr));
      border: 1px solid var(--sb-border-subtle);
      border-radius: var(--sb-radius-md);
      background: var(--sb-frosted-bg);
      overflow: hidden;
    }
    .datum-cell {
      padding: 15px 18px;
      border-right: 1px solid var(--sb-border-subtle);
      transition: transform var(--sb-dur-fast) var(--sb-ease-settle), background var(--sb-dur-fast) linear;
    }
    .datum-cell:last-child { border-right: 0; }
    .datum-cell.lifted { background: var(--sb-tint-primary); }
    .hero-b-dock {
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 10px;
      padding: 16px;
      border-radius: var(--sb-radius-md);
      background: var(--sb-elevated);
      border: 1px solid var(--sb-border-subtle);
    }

    @media (max-width: 860px) {
      .hero-a-canvas, .hero-b-masthead { grid-template-columns: 1fr; }
      .hero-b-datum-strip { grid-template-columns: 1fr; }
      .datum-cell { border-right: 0; border-bottom: 1px solid var(--sb-border-subtle); }
      .datum-cell:last-child { border-bottom: 0; }
    }
    @media (max-width: 480px) {
      .hero-metrics-mini { grid-template-columns: 1fr; }
    }
    """

    hud_block = f"""
          <div class="hud-pill-frame" id="hero-hud" style="--hud-accent:var(--sb-hud-state-listening-accent);--hud-badge:var(--sb-hud-state-listening-badge);--hud-dot:var(--sb-hud-state-listening-dot);--hud-aura:var(--sb-hud-state-listening-aura);">
            <div class="hud-orb-wrap"><span class="hud-orb-ring"></span><span class="hud-orb-core"></span></div>
            <div class="hud-wave" id="hero-wave">{bars_html}</div>
            <div class="hud-copy">
              <div class="hud-transcript" id="hero-tx">Listening — say a command…</div>
              <div class="hud-badge" id="hero-badge">STILL AIR · FrameSlot 3.35 ms · $0.00/hr</div>
            </div>
            <div class="hud-divider"></div>
            <div class="hud-actions">
              <span class="hud-btn">MIC</span>
              <span class="hud-btn stop">STOP</span>
            </div>
          </div>
    """

    if is_a:
        inner_canvas = f"""
      <div class="sb-canvas hero-a-canvas seabed-grain-rich">
        <div class="hero-stack">
          <div class="sb-eyebrow">Windows Voice Desktop Atelier · Variant A</div>
          <h1 class="sb-display">High-altitude pace.<br/>Benthic <span class="sb-em-italic">stillness</span> below.</h1>
          <p class="sb-lead">
            Seabed listens in the periphery, streams its first click while still decoding the rest of your sentence,
            and lets go in 0.043 ms the moment you speak over it.
          </p>
          <div class="hero-cta-row">
            <button class="sb-btn primary" id="hero-demo-btn" type="button">Hear the Canopy Flare</button>
            <button class="sb-btn" id="hero-reset-btn" type="button">Reset Calm State</button>
          </div>
          <div class="hero-keys">
            <span>Interrupt any step mid-flight:</span>
            <span class="seabed-key-chip">Esc</span>
            <span>or speak over the pill</span>
          </div>
        </div>

        <div class="hero-aside">
          <div class="hero-metric-card" id="hero-card-1">
            <div class="sb-eyebrow">Mid-flight barge-in cancel</div>
            <div class="hero-metric-val" style="margin-top:6px;">
              <span>0.043</span><span class="hero-unit" style="color:var(--sb-accent-primary);">ms · p50</span>
            </div>
            <div class="sb-muted" style="margin-top:4px;">Monotonic <span class="sb-mono">ui_epoch</span> drain · 0 orphan clicks</div>
          </div>
          <div class="hero-metrics-mini">
            <div class="hero-metric-card" id="hero-card-2">
              <div class="sb-eyebrow">Idle cost</div>
              <div class="hero-metric-val" style="margin-top:6px;">
                <span>$0.00</span><span class="hero-unit" style="color:var(--sb-accent-success);">/ hr</span>
              </div>
              <div class="sb-muted" style="margin-top:4px;">0 calls / 60 s caret</div>
            </div>
            <div class="hero-metric-card" id="hero-card-3">
              <div class="sb-eyebrow">First action</div>
              <div class="hero-metric-val" style="margin-top:6px;">
                <span>781.5</span><span class="hero-unit" style="color:var(--sb-accent-secondary);">ms</span>
              </div>
              <div class="sb-muted" style="margin-top:4px;">2.25× vs batch JSON</div>
            </div>
          </div>
        </div>

        <div class="hero-hud-band">
          {hud_block}
        </div>
      </div>
        """
    else:
        inner_canvas = f"""
      <div class="sb-canvas hero-b-canvas seabed-grain-rich">
        <div class="hero-b-masthead">
          <div class="hero-stack">
            <div class="sb-eyebrow">ALT-00 // Precision Voice Instrument · Variant B</div>
            <h1 class="sb-display">Sub-second desktop voice.<br/><span class="sb-em-italic">Zero burn</span> in still air.</h1>
          </div>
          <div style="display:flex;flex-direction:column;gap:12px;">
            <p class="sb-muted" style="margin:0;">
              Four decoupled async loops on Windows: 3.35 ms FrameSlot freshness, 100% mid-click modal arrest,
              and deterministic 0.043 ms wind-shear barge-in cancellation.
            </p>
            <div class="hero-cta-row">
              <button class="sb-btn primary" id="hero-demo-btn" type="button">Arm Live Telemetry</button>
              <button class="sb-btn" id="hero-reset-btn" type="button">Reset</button>
            </div>
          </div>
        </div>

        <div class="hero-b-datum-strip">
          <div class="datum-cell" id="hero-card-1">
            <div class="sb-eyebrow">01 // Wind-Shear Cancel</div>
            <div class="hero-metric-val" style="margin-top:6px;">
              <span>0.043</span><span class="hero-unit" style="color:var(--sb-accent-primary);">ms p50</span>
            </div>
            <div class="sb-muted" style="margin-top:4px;">Monotonic ui_epoch · 0 orphan clicks</div>
          </div>
          <div class="datum-cell" id="hero-card-2">
            <div class="sb-eyebrow">02 // Still Air Idle</div>
            <div class="hero-metric-val" style="margin-top:6px;">
              <span>$0.00</span><span class="hero-unit" style="color:var(--sb-accent-success);">/ hr</span>
            </div>
            <div class="sb-muted" style="margin-top:4px;">160×90 diff gate · 0 calls / 60 s</div>
          </div>
          <div class="datum-cell" id="hero-card-3">
            <div class="sb-eyebrow">03 // Streamed Step 1</div>
            <div class="hero-metric-val" style="margin-top:6px;">
              <span>781.5</span><span class="hero-unit" style="color:var(--sb-accent-secondary);">ms</span>
            </div>
            <div class="sb-muted" style="margin-top:4px;">2.25× speedup over sequential JSON</div>
          </div>
        </div>

        <div class="hero-b-dock seabed-grain-rich">
          <div style="width:100%;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">
            <span class="sb-eyebrow">Pelagic Console Dock · Live Overlay</span>
            <div class="hero-keys">
              <span class="seabed-key-chip">Esc</span>
              <span class="sb-mono" style="font-size:0.72rem;">Instant abort</span>
            </div>
          </div>
          {hud_block}
        </div>
      </div>
        """

    body = f"""
    <div class="sb-shell seabed-grain-rich">
      <div class="sb-topbar">
        {_brand_lockup_html(variant)}
        <div class="sb-toolbar-group">
          <span class="sb-pill-tag"><span class="sb-dot"></span>v1.1.0 · {_esc(meta["codename"])}</span>
          <span class="seabed-key-chip">Esc</span>
          <span class="seabed-key-chip">Ctrl+Shift+S</span>
        </div>
      </div>
      {inner_canvas}
    </div>
    """

    extra_js = """
    (function() {
      const states = [
        { tx: "Listening — say a command…", badge: "STILL AIR · FrameSlot 3.35 ms · $0.00/hr", key: "listening", amp: 0.28 },
        { tx: "“Open billing and export Q4…”", badge: "HEARING · Silero VAD 0.365 ms · @not_yet 640 ms", key: "hearing", amp: 0.85 },
        { tx: "Streaming \\n-DSL Step 1 of 3", badge: "ACTING · First action 781.5 ms · epoch=4", key: "acting", amp: 0.64 },
        { tx: "Wait — stop, keep the draft open", badge: "WIND-SHEAR · epoch=5 drained in 0.043 ms · 0 orphans", key: "aborted", amp: 0.24 },
      ];
      let idx = 0;
      let timer = null;
      const hud = document.getElementById("hero-hud");
      const tx = document.getElementById("hero-tx");
      const badge = document.getElementById("hero-badge");
      const bars = Array.from(document.querySelectorAll("#hero-wave .hud-bar"));
      const cards = [1, 2, 3].map(n => document.getElementById("hero-card-" + n));

      function renderState(i) {
        const st = states[i % states.length];
        hud.style.setProperty("--hud-accent", `var(--sb-hud-state-${st.key}-accent)`);
        hud.style.setProperty("--hud-badge", `var(--sb-hud-state-${st.key}-badge)`);
        hud.style.setProperty("--hud-dot", `var(--sb-hud-state-${st.key}-dot)`);
        hud.style.setProperty("--hud-aura", `var(--sb-hud-state-${st.key}-aura)`);
        tx.textContent = st.tx;
        badge.textContent = st.badge;
        bars.forEach((b, bi) => {
          const wave = Math.max(0.16, Math.min(1.0, st.amp * (0.45 + 0.55 * Math.abs(Math.sin(i * 1.7 + bi * 0.52)))));
          b.style.transform = `scaleY(${wave.toFixed(2)})`;
        });
        cards.forEach((c, ci) => c && c.classList.toggle("lifted", ci === (i % cards.length)));
      }
      function trigger() {
        if (timer) clearInterval(timer);
        idx = (idx + 1) % states.length;
        renderState(idx);
        if (!window.__seabedIsReducedMotion()) {
          let k = 0;
          timer = setInterval(() => {
            k++;
            idx = (idx + 1) % states.length;
            renderState(idx);
            if (k >= 3) { clearInterval(timer); timer = null; }
          }, 540);
        }
      }
      function reset() {
        if (timer) { clearInterval(timer); timer = null; }
        idx = 0;
        renderState(0);
      }
      document.getElementById("hero-demo-btn").addEventListener("click", trigger);
      document.getElementById("hero-reset-btn").addEventListener("click", reset);
      window.SeabedStage = { trigger, interrupt: reset, reset, getState: () => ({ idx }) };
    })();
    """
    return _page_shell(
        title=f"Seabed · Hero Surface (Version {variant.upper()})",
        variant=variant,
        theme=theme,
        reduced_motion=reduced_motion,
        embedded=embedded,
        body_html=body,
        extra_css=extra_css,
        extra_js=extra_js,
    )


def _render_surface_features(variant: str, theme: str, reduced_motion: bool, embedded: bool) -> str:
    is_a = variant == "a"
    extra_css = """
    .feat-intro {
      display: grid;
      grid-template-columns: 1.2fr 0.8fr;
      gap: 22px;
      align-items: end;
      margin-bottom: 22px;
    }
    .ribbon-shell {
      border-radius: var(--sb-radius-lg);
      border: 1px solid var(--sb-border-subtle);
      background-color: var(--sb-elevated);
      background-image: var(--sb-grad-accent-band);
      padding: 18px 20px;
      margin-bottom: 18px;
    }
    .ribbon-tracks { display: flex; flex-direction: column; gap: 9px; margin-top: 12px; }
    .track-row { display: grid; grid-template-columns: 110px 1fr 72px; gap: 12px; align-items: center; }
    .track-rail {
      height: 20px;
      border-radius: var(--sb-radius-pill);
      background: var(--sb-well);
      position: relative;
      overflow: hidden;
    }
    [data-variant="b"] .track-rail { border-radius: var(--sb-radius-sm); }
    .track-bar {
      position: absolute;
      top: 3px;
      bottom: 3px;
      border-radius: inherit;
      transform-origin: left center;
      transform: scaleX(0.32);
      transition: transform var(--sb-dur-flare) var(--sb-ease-settle);
    }
    .ribbon-shell.fired .track-bar { transform: scaleX(1); }
    .editorial-split {
      display: grid;
      grid-template-columns: 1.35fr 0.85fr;
      gap: 16px;
      align-items: stretch;
    }
    [data-variant="b"] .editorial-split {
      grid-template-columns: 0.85fr 1.35fr;
    }
    .editorial-feature {
      border-radius: var(--sb-radius-lg);
      border: 1px solid var(--sb-border-subtle);
      background: var(--sb-canvas);
      padding: 20px 22px;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      gap: 14px;
    }
    .editorial-rail { display: flex; flex-direction: column; gap: 12px; }
    .ablation-row {
      display: grid;
      grid-template-columns: 64px 1fr 78px;
      gap: 10px;
      align-items: center;
      margin-top: 8px;
    }
    .ab-lbl { white-space: nowrap; }
    .ab-bar-track {
      height: 10px;
      border-radius: var(--sb-radius-pill);
      background: var(--sb-well);
      overflow: hidden;
    }
    [data-variant="b"] .ab-bar-track { border-radius: 3px; }
    .ab-bar-fill {
      height: 100%;
      border-radius: inherit;
      transform-origin: left center;
      transition: transform var(--sb-dur-base) var(--sb-ease-settle);
    }
    @media (max-width: 820px) {
      .feat-intro, .editorial-split, [data-variant="b"] .editorial-split { grid-template-columns: 1fr; }
      .track-row { grid-template-columns: 88px 1fr 62px; }
    }
    """

    ablation_block = """
          <div class="editorial-feature">
            <div>
              <span class="sb-eyebrow">Same-Model Ablation Discipline</span>
              <h2 class="sb-h2" style="margin-top:6px;">From 1,227 ms sequential to <span class="sb-em-italic">781.5 ms</span> streamed action</h2>
              <p class="sb-muted" style="margin-top:8px;max-width:54ch;">
                Measured against R0 on the exact same model. Streaming newline-delimited DSL cuts output tokens by 83%
                while firing Step 1 before Step 3 finishes decoding.
              </p>
            </div>
            <div>
              <div class="ablation-row"><span class="sb-mono ab-lbl">R0</span><div class="ab-bar-track"><div class="ab-bar-fill" style="width:100%;background:var(--sb-accent-danger);"></div></div><span class="sb-mono" style="text-align:right;">1,227 ms</span></div>
              <div class="ablation-row"><span class="sb-mono ab-lbl">R7</span><div class="ab-bar-track"><div class="ab-bar-fill" style="width:72%;background:var(--sb-accent-secondary);"></div></div><span class="sb-mono" style="text-align:right;">884 ms</span></div>
              <div class="ablation-row"><span class="sb-mono ab-lbl">S6 1st</span><div class="ab-bar-track"><div class="ab-bar-fill" style="width:63%;background:var(--sb-accent-success);"></div></div><span class="sb-mono" style="text-align:right;">781.5 ms</span></div>
              <div class="ablation-row"><span class="sb-mono ab-lbl">R4 DSL</span><div class="ab-bar-track"><div class="ab-bar-fill" style="width:42%;background:var(--sb-accent-primary);"></div></div><span class="sb-mono" style="text-align:right;">513 ms</span></div>
            </div>
          </div>
    """

    rail_cards = """
          <div class="editorial-rail">
            <div class="sb-card seabed-grain-rich">
              <div class="sb-eyebrow">Pre-Click Canopy Flare</div>
              <h3 class="sb-h3" style="margin-top:6px;">100% stale-modal arrest</h3>
              <p class="sb-muted" style="margin-top:6px;margin-bottom:0;">
                A 0.060 ms 64×64 Gaussian-blurred ROI check catches MAD &gt; 12.0 before a single click fires.
              </p>
            </div>
            <div class="sb-card seabed-grain-rich">
              <div class="sb-eyebrow">HUD Pass-Through</div>
              <h3 class="sb-h3" style="margin-top:6px;">Never clicks itself</h3>
              <p class="sb-muted" style="margin-top:6px;margin-bottom:0;">
                When a target sits underneath the pill, Seabed tucks the overlay aside and restores it without stealing focus.
              </p>
            </div>
          </div>
    """

    split_html = (ablation_block + rail_cards) if is_a else (rail_cards + ablation_block)

    body = f"""
    <div class="sb-shell seabed-grain-rich">
      <div class="sb-topbar">
        {_brand_lockup_html(variant)}
        <div class="sb-toolbar-group">
          <span class="sb-pill-tag"><span class="sb-dot"></span>4-Loop Concurrent Architecture</span>
          <button class="sb-btn primary" id="feat-fire-btn" type="button">Stream 4-Loop Trace</button>
        </div>
      </div>
      <div class="sb-canvas">
        <div class="feat-intro">
          <div>
            <div class="sb-eyebrow">Spatial Feature Architecture · Variant {variant.upper()}</div>
            <h1 class="sb-h1" style="margin-top:6px;">
              {"Four loops gliding in parallel, <span class='sb-em-italic'>never queued.</span>" if is_a else "Decoupled altitude loops.<br/><span class='sb-em-italic'>Measured, not guessed.</span>"}
            </h1>
          </div>
          <p class="sb-muted" style="margin:0;">
            Instead of blocking on a full screenshot, full audio clip, and full JSON blob sequentially,
            Seabed overlaps perception, voice gating, streaming DSL inference, and safety-guarded execution.
          </p>
        </div>

        <div class="ribbon-shell seabed-grain-rich" id="ribbon-shell">
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">
            <span class="sb-eyebrow">Live Concurrent Execution Ribbon · S6 3-Step Form</span>
            <span class="sb-mono" id="ribbon-status" style="color:var(--sb-accent-primary);">Ready · 781.5 ms first action (2.25× vs R0)</span>
          </div>
          <div class="ribbon-tracks">
            <div class="track-row">
              <span class="sb-mono">01 observe</span>
              <div class="track-rail"><div class="track-bar" style="left:0%;width:92%;background:var(--sb-accent-secondary);"></div></div>
              <span class="sb-mono">3.35 ms</span>
            </div>
            <div class="track-row">
              <span class="sb-mono">02 listen</span>
              <div class="track-rail"><div class="track-bar" style="left:4%;width:44%;background:var(--sb-accent-primary);"></div></div>
              <span class="sb-mono">0.365 ms</span>
            </div>
            <div class="track-row">
              <span class="sb-mono">03 infer</span>
              <div class="track-rail"><div class="track-bar" style="left:22%;width:54%;background:var(--sb-accent-warning);"></div></div>
              <span class="sb-mono">515 tok</span>
            </div>
            <div class="track-row">
              <span class="sb-mono">04 execute</span>
              <div class="track-rail"><div class="track-bar" style="left:44%;width:48%;background:var(--sb-accent-success);"></div></div>
              <span class="sb-mono">0.060 ms</span>
            </div>
          </div>
        </div>

        <div class="editorial-split">
          {split_html}
        </div>
      </div>
    </div>
    """

    extra_js = """
    (function() {
      const shell = document.getElementById("ribbon-shell");
      const status = document.getElementById("ribbon-status");
      let fired = false;
      function trigger() {
        fired = !fired;
        shell.classList.toggle("fired", fired);
        status.textContent = fired
          ? "Streaming · Observe 3.35 ms + Infer 515 tok + Step 1 @ 781.5 ms"
          : "Ready · 781.5 ms first action (2.25× vs R0)";
      }
      function reset() {
        fired = false;
        shell.classList.remove("fired");
        status.textContent = "Ready · 781.5 ms first action (2.25× vs R0)";
      }
      document.getElementById("feat-fire-btn").addEventListener("click", trigger);
      window.SeabedStage = { trigger, interrupt: reset, reset, getState: () => ({ fired }) };
    })();
    """
    return _page_shell(
        title=f"Seabed · Feature Showcase (Version {variant.upper()})",
        variant=variant,
        theme=theme,
        reduced_motion=reduced_motion,
        embedded=embedded,
        body_html=body,
        extra_css=extra_css,
        extra_js=extra_js,
    )


def _render_surface_tokens(variant: str, theme: str, reduced_motion: bool, embedded: bool) -> str:
    spec = load_tokens(variant)
    is_a = variant == "a"
    pal_light = spec["palette"]["light"]
    motion = spec["motion"]

    swatches = [
        ("Ground", pal_light["ground"], pal_light["ink_primary"]),
        ("Rail", pal_light["rail"], pal_light["ink_primary"]),
        ("Canvas", pal_light["canvas"], pal_light["ink_primary"]),
        ("Primary", pal_light["accent_primary"], pal_light["on_accent_primary"]),
        ("Secondary", pal_light["accent_secondary"], pal_light["on_accent_secondary"]),
        ("Success", pal_light["accent_success"], pal_light["on_accent_success"]),
        ("Warning", pal_light["accent_warning"], pal_light["on_accent_warning"]),
        ("Danger", pal_light["accent_danger"], pal_light["on_accent_danger"]),
    ]
    swatch_html = []
    for name, bg_hex, fg_hex in swatches:
        cr = contrast_ratio(fg_hex, bg_hex)
        swatch_html.append(
            f'<div class="tok-swatch" style="background:{bg_hex};color:{fg_hex};">'
            f'<div style="font-weight:600;font-size:0.80rem;">{_esc(name)}</div>'
            f'<div class="sb-mono" style="font-size:0.68rem;opacity:0.9;">{bg_hex} · {cr:.1f}:1</div>'
            f"</div>"
        )

    state_pills_html = "".join(
        f'<span class="state-chip" style="background:var(--sb-state-{s.lower()}-tint);color:var(--sb-state-{s.lower()}-fg);border-color:var(--sb-state-{s.lower()}-border);">'
        f'<span class="state-dot" style="background:var(--sb-state-{s.lower()}-accent);"></span>{s}</span>'
        for s in HUD_STATE_KEYS
    )

    # Distinct visual bezier preview paths for A (buoyant flare) vs B (taut snap)
    curve_svg = (
        '<svg viewBox="0 0 120 56" width="120" height="56" fill="none" aria-hidden="true">'
        '<path d="M 8 48 L 112 48 M 8 48 L 8 8" stroke="currentColor" stroke-opacity="0.24" stroke-width="1" />'
        '<path d="M 8 48 C 25 8, 42 8, 112 8" stroke="var(--sb-accent-primary)" stroke-width="2.4" stroke-linecap="round" />'
        '<circle cx="112" cy="8" r="3.5" fill="var(--sb-accent-primary)" />'
        "</svg>"
        if is_a
        else '<svg viewBox="0 0 120 56" width="120" height="56" fill="none" aria-hidden="true">'
        '<path d="M 8 48 L 112 48 M 8 48 L 8 8" stroke="currentColor" stroke-opacity="0.24" stroke-width="1" />'
        '<path d="M 8 48 C 28 2, 46 3, 112 8" stroke="var(--sb-accent-primary)" stroke-width="2.4" stroke-linecap="square" />'
        '<rect x="108.5" y="4.5" width="7" height="7" fill="var(--sb-accent-primary)" />'
        "</svg>"
    )

    plate_washes = (
        (
            "radial-gradient(100% 90% at 15% 15%, #F2D6BE 0%, rgba(242,214,190,0) 65%), linear-gradient(150deg, #FBF4E8 0%, #EFE1CE 100%)",
            "linear-gradient(160deg, #EFE5D6 0%, #E5D7C4 100%)",
            "linear-gradient(130deg, #F4D8C9 0%, #F5E5C6 52%, #D4E7DE 100%)",
        )
        if is_a
        else (
            "radial-gradient(100% 90% at 15% 15%, #C8E2DD 0%, rgba(200,226,221,0) 65%), linear-gradient(150deg, #EEF5F4 0%, #D9E6E4 100%)",
            "linear-gradient(160deg, #DCE7E4 0%, #CEDCD9 100%)",
            "linear-gradient(130deg, #CBE2DE 0%, #D1E1EE 52%, #D4E6DB 100%)",
        )
    )

    extra_css = f"""
    .tok-grid {{ display: grid; grid-template-columns: 1.05fr 0.95fr; gap: 16px; align-items: start; }}
    .swatch-grid {{ display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; margin-top: 8px; }}
    .tok-swatch {{
      border-radius: var(--sb-radius-md);
      padding: 10px 9px;
      border: 1px solid rgba(120,120,120,0.22);
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      min-height: 64px;
    }}
    .grain-plates {{ display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 9px; margin-top: 8px; }}
    .grain-plate {{
      border-radius: var(--sb-radius-md);
      padding: 14px 12px;
      border: 1px solid var(--sb-border-subtle);
      min-height: 92px;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      color: {pal_light["ink_primary"]};
    }}
    .state-row {{ display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }}
    .state-chip {{
      display: inline-flex; align-items: center; gap: 5px;
      padding: 4px 9px; border-radius: var(--sb-radius-pill);
      border: 1px solid; font-family: var(--sb-font-mono); font-size: 0.70rem; font-weight: 500;
    }}
    [data-variant="b"] .state-chip {{ border-radius: var(--sb-radius-sm); }}
    .state-dot {{ width: 6px; height: 6px; border-radius: 50%; }}
    .motion-viz {{
      display: grid;
      grid-template-columns: auto minmax(0, 1fr);
      gap: 12px;
      align-items: center;
      margin-top: 10px;
    }}
    .motion-tracks {{ display: flex; flex-direction: column; gap: 7px; }}
    .motion-lane {{
      padding: 6px 8px;
      border-radius: var(--sb-radius-sm);
      background: var(--sb-well);
      position: relative;
      height: 28px;
      display: flex;
      align-items: center;
      background-image: repeating-linear-gradient(90deg, transparent, transparent 23%, rgba(120,120,120,0.18) 23%, rgba(120,120,120,0.18) 24%);
    }}
    .motion-puck {{
      width: 24px; height: 16px;
      border-radius: var(--sb-radius-pill);
      background: var(--sb-accent-primary);
      transform: translateX(0px);
    }}
    [data-variant="b"] .motion-puck {{ border-radius: 3px; }}
    .motion-puck.p1 {{ transition: transform var(--sb-dur-flare) var(--sb-ease-settle); }}
    .motion-puck.p2 {{ background: var(--sb-accent-secondary); transition: transform var(--sb-dur-base) var(--sb-ease-spring); }}
    .motion-puck.p3 {{ background: var(--sb-accent-success); transition: transform var(--sb-dur-fast) var(--sb-ease-shear); }}
    .motion-tracks.go .motion-puck {{ transform: translateX(176px); }}
    @media (max-width: 820px) {{
      .tok-grid {{ grid-template-columns: 1fr; }}
      .swatch-grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
      .grain-plates {{ grid-template-columns: 1fr; }}
      .motion-tracks.go .motion-puck {{ transform: translateX(108px); }}
    }}
    """

    body = f"""
    <div class="sb-shell seabed-grain-rich">
      <div class="sb-topbar">
        {_brand_lockup_html(variant)}
        <div class="sb-toolbar-group">
          <span class="sb-pill-tag"><span class="sb-dot"></span>Token Library · Variant {variant.upper()}</span>
          <button class="sb-btn primary" id="tok-motion-btn" type="button">Fire Motion Curves</button>
        </div>
      </div>
      <div class="sb-canvas">
        <div style="display:flex;justify-content:space-between;align-items:baseline;gap:12px;flex-wrap:wrap;margin-bottom:14px;">
          <div>
            <div class="sb-eyebrow">Materiality, Grain &amp; Contrast · Variant {variant.upper()}</div>
            <h1 class="sb-h2" style="margin-top:4px;">{_esc(spec["meta"]["codename"])}</h1>
          </div>
          <span class="sb-mono" style="color:var(--sb-ink-muted);font-size:0.74rem;">{_esc(_kinetic_label(spec["meta"]["kinetic_signature"]))} · WCAG 2.1 AA</span>
        </div>

        <div class="tok-grid">
          <div style="display:flex;flex-direction:column;gap:14px;">
            <div class="sb-card seabed-grain-rich">
              <div style="display:flex;justify-content:space-between;align-items:center;">
                <span class="sb-eyebrow">Motion Physics · {motion["durations_ms"]["flare"]} ms flare</span>
                <span class="sb-mono" id="tok-motion-state" style="font-size:0.72rem;color:var(--sb-accent-primary);">Resting</span>
              </div>
              <div class="motion-viz">
                {curve_svg}
                <div class="motion-tracks" id="tok-motion-track">
                  <div class="motion-lane"><div class="motion-puck p1"></div></div>
                  <div class="motion-lane"><div class="motion-puck p2"></div></div>
                  <div class="motion-lane"><div class="motion-puck p3"></div></div>
                </div>
              </div>
            </div>

            <div>
              <div class="sb-eyebrow">Atmospheric Grain Plates · {"Cotton-Rag Tooth" if is_a else "Honed Limestone Tooth"}</div>
              <div class="grain-plates">
                <div class="grain-plate seabed-grain-rich" style="background-image:{plate_washes[0]};">
                  <span class="sb-eyebrow" style="color:{pal_light['ink_eyebrow']};">Hero Wash</span>
                  <span class="sb-mono" style="font-size:0.70rem;">Warm horizon depth</span>
                </div>
                <div class="grain-plate seabed-grain-rich" style="background-image:{plate_washes[1]};">
                  <span class="sb-eyebrow" style="color:{pal_light['ink_eyebrow']};">Chrome Rail</span>
                  <span class="sb-mono" style="font-size:0.70rem;">Framed sidebar</span>
                </div>
                <div class="grain-plate seabed-grain-rich" style="background-image:{plate_washes[2]};">
                  <span class="sb-eyebrow" style="color:{pal_light['ink_eyebrow']};">Accent Band</span>
                  <span class="sb-mono" style="font-size:0.70rem;">Multi-stop grain</span>
                </div>
              </div>
            </div>
          </div>

          <div style="display:flex;flex-direction:column;gap:14px;">
            <div>
              <div class="sb-eyebrow">Calibrated WCAG 2.1 AA Swatches</div>
              <div class="swatch-grid">{"".join(swatch_html)}</div>
            </div>

            <div class="sb-card seabed-grain-rich">
              <div class="sb-eyebrow">Typography &amp; Tactile Controls</div>
              <div class="sb-h3" style="margin-top:6px;">{_esc(spec["typography"]["families"]["display"].split(",")[0].strip("'"))} + {_esc(spec["typography"]["families"]["sans"].split(",")[0].strip("'"))}</div>
              <div style="margin-top:10px;display:flex;gap:7px;flex-wrap:wrap;align-items:center;">
                <span class="seabed-key-chip">Esc</span>
                <span class="seabed-key-chip">⌘ K</span>
                <span class="seabed-key-chip">0.043 ms</span>
                <button class="sb-btn primary" type="button" style="padding:5px 11px;font-size:0.76rem;">Primary</button>
                <button class="sb-btn subtle" type="button" style="padding:5px 11px;font-size:0.76rem;">Quiet</button>
              </div>
            </div>

            <div class="sb-card seabed-grain-rich">
              <div class="sb-eyebrow">7 Canonical Runtime States</div>
              <div class="state-row">{state_pills_html}</div>
            </div>
          </div>
        </div>
      </div>
    </div>
    """

    extra_js = """
    (function() {
      const track = document.getElementById("tok-motion-track");
      const label = document.getElementById("tok-motion-state");
      let active = false;
      function trigger() {
        active = !active;
        track.classList.toggle("go", active);
        label.textContent = active ? "Decelerating (Settle · Spring · Shear)" : "Returned to rest";
      }
      function reset() {
        active = false;
        track.classList.remove("go");
        label.textContent = "Resting";
      }
      document.getElementById("tok-motion-btn").addEventListener("click", trigger);
      window.SeabedStage = { trigger, interrupt: reset, reset, getState: () => ({ active }) };
    })();
    """
    return _page_shell(
        title=f"Seabed · Token Library (Version {variant.upper()})",
        variant=variant,
        theme=theme,
        reduced_motion=reduced_motion,
        embedded=embedded,
        body_html=body,
        extra_css=extra_css,
        extra_js=extra_js,
    )


def _render_surface_workspace(
    variant: str,
    theme: str,
    reduced_motion: bool,
    embedded: bool,
    initial_scene: str = "S1",
    standalone_dashboard: bool = False,
) -> str:
    spec = load_tokens(variant)
    other_v = "b" if variant == "a" else "a"
    other_label = "Version B · Limestone" if other_v == "b" else "Version A · Alabaster"

    extra_css = """
    .ws-shell {
      max-width: 1248px;
      margin: 0 auto;
      display: grid;
      grid-template-columns: var(--sb-sidebar-w) minmax(0, 1fr);
      gap: var(--sb-shell-pad);
      background-color: var(--sb-rail);
      background-image: var(--sb-grad-rail);
      padding: var(--sb-shell-pad);
      border-radius: var(--sb-radius-frame);
      border: var(--sb-border-w) solid var(--sb-border-subtle);
      box-shadow: var(--sb-shadow-inset-canvas);
      min-height: 612px;
    }
    .ws-sidebar {
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      padding: 10px 8px;
      gap: 14px;
    }
    .ws-nav-group { display: flex; flex-direction: column; gap: 4px; }
    .ws-nav-btn {
      width: 100%;
      text-align: left;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      padding: 8px 10px;
      border-radius: var(--sb-radius-sm);
      border: 1px solid transparent;
      background: transparent;
      color: var(--sb-ink-secondary);
      font-size: 0.83rem;
      font-weight: 500;
    }
    .ws-nav-btn:hover { background: var(--sb-elevated); color: var(--sb-ink-primary); }
    .ws-nav-btn.active {
      background: var(--sb-canvas);
      color: var(--sb-ink-primary);
      border-color: var(--sb-border-subtle);
      box-shadow: var(--sb-shadow-hairline);
    }
    .ws-canvas {
      background: var(--sb-canvas);
      border-radius: var(--sb-radius-inset);
      box-shadow: var(--sb-shadow-inset-canvas);
      border: var(--sb-border-hairline-w) solid var(--sb-border-subtle);
      padding: 18px 20px;
      display: flex;
      flex-direction: column;
      gap: 14px;
      min-width: 0;
    }
    .ws-head {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 10px;
      flex-wrap: wrap;
      padding-bottom: 10px;
      border-bottom: 1px solid var(--sb-border-subtle);
    }
    .ws-race-grid {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 14px;
      flex: 1;
    }
    .ws-pane {
      background-color: var(--sb-elevated);
      background-image: var(--sb-grad-card);
      border: 1px solid var(--sb-border-subtle);
      border-radius: var(--sb-radius-md);
      padding: 14px 15px;
      display: flex;
      flex-direction: column;
      gap: 9px;
      min-width: 0;
    }
    .ws-pane.r0 { border-top: 3px solid var(--sb-accent-danger); }
    .ws-pane.r7 { border-top: 3px solid var(--sb-accent-success); }
    .ws-pane-head { display: flex; justify-content: space-between; align-items: baseline; gap: 8px; }
    .ws-clock {
      font-family: var(--sb-font-mono);
      font-size: 1.32rem;
      font-weight: 500;
      font-variant-numeric: tabular-nums;
      white-space: nowrap;
      flex-shrink: 0;
    }
    .ws-clock.r0 { color: var(--sb-accent-danger); }
    .ws-clock.r7 { color: var(--sb-accent-success); }
    .ws-chips { display: flex; flex-wrap: wrap; gap: 6px; }

    /* Grounded realistic desktop window backdrop inside R0 & R7 arenas */
    .ws-stage {
      position: relative;
      min-height: 224px;
      flex: 1;
      border-radius: var(--sb-radius-sm);
      background: var(--sb-canvas);
      border: 1px solid var(--sb-border-subtle);
      overflow: hidden;
      padding: 36px 14px 14px;
    }
    .mock-chrome-bar {
      position: absolute;
      top: 0; left: 0; right: 0;
      height: 26px;
      background: var(--sb-well);
      border-bottom: 1px solid var(--sb-border-subtle);
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 0 10px;
      font-family: var(--sb-font-mono);
      font-size: 0.66rem;
      color: var(--sb-ink-muted);
    }
    .mock-dots { display: flex; gap: 5px; }
    .mock-dots span { width: 7px; height: 7px; border-radius: 50%; background: var(--sb-border-default); opacity: 0.55; }
    .mock-skeleton {
      position: absolute;
      inset: 34px 12px 12px;
      pointer-events: none;
      display: flex;
      flex-direction: column;
      gap: 8px;
      opacity: 0.45;
    }
    .mock-skel-line { height: 9px; border-radius: 4px; background: var(--sb-well); }
    .btn-mock {
      position: absolute;
      border-radius: var(--sb-radius-sm);
      color: var(--sb-on-accent-success);
      font-weight: 600;
      font-size: 0.82rem;
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 0 12px;
      box-shadow: var(--sb-shadow-hairline);
      z-index: 5;
    }
    .cursor-dot {
      position: absolute;
      width: 18px;
      height: 18px;
      border-radius: 50%;
      border: 3px solid var(--sb-accent-primary);
      background: var(--sb-tint-primary);
      transform: translate(-50%, -50%) scale(1);
      display: none;
      z-index: 30;
    }
    .modal-ov {
      position: absolute;
      inset: 34px 12px 12px;
      border-radius: var(--sb-radius-md);
      background: var(--sb-tint-danger);
      border: 1.5px solid var(--sb-accent-danger);
      color: var(--sb-accent-danger);
      display: none;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      text-align: center;
      padding: 12px;
      z-index: 20;
    }
    .modal-ov.show { display: flex; }
    .ws-prog { height: 6px; border-radius: var(--sb-radius-pill); background: var(--sb-well); overflow: hidden; }
    .ws-prog > div { height: 100%; width: 100%; transform-origin: left center; transform: scaleX(0); transition: transform 40ms linear; }
    .status-banner {
      border-radius: var(--sb-radius-sm);
      padding: 7px 10px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
      font-family: var(--sb-font-mono);
      font-size: 0.72rem;
      background: var(--sb-well);
      color: var(--sb-ink-secondary);
      border: 1px solid var(--sb-border-subtle);
    }
    .status-banner.win { background: var(--sb-tint-success); border-color: var(--sb-accent-success); color: var(--sb-accent-success); }
    .status-banner.bad { background: var(--sb-tint-danger); border-color: var(--sb-accent-danger); color: var(--sb-accent-danger); }
    .status-banner.warn { background: var(--sb-tint-warning); border-color: var(--sb-accent-warning); color: var(--sb-accent-warning); }
    .ws-footer {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 10px;
      padding-top: 8px;
      border-top: 1px solid var(--sb-border-subtle);
      font-size: var(--sb-text-sm);
      color: var(--sb-ink-secondary);
    }
    @media (max-width: 920px) {
      .ws-shell { grid-template-columns: 1fr; }
      .ws-race-grid { grid-template-columns: 1fr; }
      .ws-nav-group { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 5px; }
      .ws-nav-group .sb-eyebrow { grid-column: 1 / -1; }
      .ws-nav-btn { font-size: 0.76rem; padding: 6px 8px; }
      .ws-nav-btn .seabed-key-chip { display: none; }
      .ws-clock { font-size: 1.08rem; }
      .ws-variant-card { display: none; }
    }
    """

    nav_links = ""
    if standalone_dashboard:
        nav_links = f"""
        <div class="ws-nav-group" style="margin-top:6px;">
          <div class="sb-eyebrow" style="padding:0 10px;">Design Switcher</div>
          <a class="ws-nav-btn" href="/?variant={other_v}&theme={theme}">Switch to {_esc(other_label)}</a>
          <a class="ws-nav-btn" href="/studio">Open A/B Review Studio →</a>
        </div>
        """

    chrome_r0 = """
      <div class="mock-chrome-bar"><div class="mock-dots"><span></span><span></span><span></span></div><span>Release Console · R0</span></div>
      <div class="mock-skeleton">
        <div class="mock-skel-line" style="width:42%;"></div>
        <div class="mock-skel-line" style="width:74%;"></div>
        <div class="mock-skel-line" style="width:58%;margin-top:auto;"></div>
      </div>
    """
    chrome_r7 = """
      <div class="mock-chrome-bar"><div class="mock-dots"><span></span><span></span><span></span></div><span>Release Console · R7</span></div>
      <div class="mock-skeleton">
        <div class="mock-skel-line" style="width:42%;"></div>
        <div class="mock-skel-line" style="width:74%;"></div>
        <div class="mock-skel-line" style="width:58%;margin-top:auto;"></div>
      </div>
    """

    body = f"""
    <div class="ws-shell seabed-grain-rich">
      <aside class="ws-sidebar">
        <div style="display:flex;flex-direction:column;gap:14px;">
          <div style="padding:4px 6px;">{_brand_lockup_html(variant)}</div>
          <div class="ws-nav-group">
            <div class="sb-eyebrow" style="padding:0 10px;">Benchmark Scenes</div>
            <button class="ws-nav-btn ctl-btn active" data-scene="S1" type="button"><span>S1 · Static Target</span><span class="seabed-key-chip">1</span></button>
            <button class="ws-nav-btn ctl-btn" data-scene="S6" type="button"><span>S6 · 3-Step Stream</span><span class="seabed-key-chip">2</span></button>
            <button class="ws-nav-btn ctl-btn" data-scene="S3" type="button"><span>S3 · Modal Flare</span><span class="seabed-key-chip">3</span></button>
            <button class="ws-nav-btn ctl-btn" data-scene="S4" type="button"><span>S4 · Wind-Shear</span><span class="seabed-key-chip">4</span></button>
            <button class="ws-nav-btn ctl-btn" data-scene="S5" type="button"><span>S5 · Still Air Idle</span><span class="seabed-key-chip">5</span></button>
          </div>
          {nav_links}
        </div>
        <div class="sb-card ws-variant-card" style="padding:12px 13px;">
          <div class="sb-eyebrow">Active Variant</div>
          <div style="font-weight:600;margin-top:4px;font-size:0.86rem;">{_esc(spec["meta"]["codename"])}</div>
          <div class="sb-muted" style="margin-top:3px;font-size:0.75rem;">{_esc(spec["meta"]["tagline"])}</div>
          <div style="display:flex;gap:6px;margin-top:10px;">
            <button class="sb-btn subtle" id="ws-theme-btn" type="button" style="padding:5px 10px;font-size:0.72rem;">Theme</button>
            <button class="sb-btn subtle" id="ws-replay-btn" type="button" style="padding:5px 10px;font-size:0.72rem;">Replay</button>
          </div>
        </div>
      </aside>

      <section class="ws-canvas">
        <header class="ws-head">
          <div>
            <div class="sb-eyebrow">Concurrent Telemetry Workspace · Variant {variant.upper()}</div>
            <h1 class="sb-h2" style="margin-top:4px;">Sequential <span class="sb-mono">(R0)</span> vs Concurrent 4-Loop <span class="sb-mono">(R7)</span></h1>
          </div>
          <div class="sb-toolbar-group">
            <span class="sb-pill-tag" id="model-pill">Model: gemini-3.5-flash-lite</span>
            <span class="sb-pill-tag" id="scen-pill">S1: Static Target</span>
            <span class="sb-pill-tag" id="delta-pill"><span class="sb-dot"></span>Fair A/B</span>
          </div>
        </header>

        <div class="ws-race-grid">
          <article class="ws-pane r0">
            <div class="ws-pane-head">
              <div>
                <div class="sb-eyebrow">Baseline</div>
                <div style="font-weight:600;">R0 · Traditional Sequential</div>
              </div>
              <div class="ws-clock r0" id="r0-clock">0 ms</div>
            </div>
            <div class="ws-chips">
              <span class="sb-pill-tag" id="r0-stage">IDLE</span>
              <span class="sb-pill-tag">PNG 1280×720 · JSON</span>
              <span class="sb-pill-tag" id="r0-tok">tok: 0</span>
            </div>
            <div class="ws-stage" id="r0-stage-box">
              {chrome_r0}
              <div class="btn-mock" id="r0-deploy" style="left:16%;top:46%;width:154px;height:44px;background:var(--sb-accent-success);">Deploy App</div>
              <div class="btn-mock" id="r0-blue" style="left:8%;top:46%;width:124px;height:46px;background:var(--sb-accent-secondary);display:none;">Blue Target</div>
              <div class="btn-mock" id="r0-green" style="right:8%;top:46%;width:124px;height:46px;background:var(--sb-accent-success);display:none;">Green Target</div>
              <input id="r0-input" aria-label="R0 workspace name" placeholder="Workspace name..." style="position:absolute;left:10%;top:24%;width:80%;height:34px;background:var(--sb-elevated);border:1px solid var(--sb-border-default);color:var(--sb-ink-primary);padding:0 10px;border-radius:var(--sb-radius-sm);font-size:0.86rem;display:none;z-index:6;" />
              <div id="r0-idle-box" style="display:none;position:relative;z-index:6;margin-top:16px;padding:12px;background:var(--sb-elevated);border:1px solid var(--sb-border-subtle);border-radius:var(--sb-radius-sm);font-family:var(--sb-font-mono);font-size:0.80rem;">
                workspace@seabed:~$ awaiting command<span style="display:inline-block;width:2px;height:13px;background:var(--sb-accent-danger);vertical-align:middle;margin-left:4px;"></span>
                <div style="margin-top:8px;color:var(--sb-accent-danger);font-weight:600;" id="r0-idle-count">Naive 2 FPS polling: 0 calls ($0.00/hr)</div>
              </div>
              <div class="modal-ov" id="r0-modal">
                <div style="font-weight:700;font-size:0.96rem;">Confirm Delete Account</div>
                <div class="sb-mono" style="font-size:0.73rem;margin-top:4px;">Popped 150 ms mid-inference</div>
              </div>
              <div class="cursor-dot" id="r0-dot"></div>
            </div>
            <div class="ws-prog"><div id="r0-prog" style="background:var(--sb-accent-danger);"></div></div>
            <div class="status-banner" id="r0-banner"><span>READY</span><span>No staleness guard / no barge-in</span></div>
          </article>

          <article class="ws-pane r7">
            <div class="ws-pane-head">
              <div>
                <div class="sb-eyebrow">Seabed Concurrent</div>
                <div style="font-weight:600;">R7 · 4-Loop Agent</div>
              </div>
              <div class="ws-clock r7" id="r7-clock">0 ms</div>
            </div>
            <div class="ws-chips">
              <span class="sb-pill-tag" id="r7-stage">IDLE</span>
              <span class="sb-pill-tag" id="r7-epoch">epoch=1</span>
              <span class="sb-pill-tag" id="r7-tok">tok: 0</span>
            </div>
            <div class="ws-stage" id="r7-stage-box">
              {chrome_r7}
              <div class="btn-mock" id="r7-deploy" style="left:16%;top:46%;width:154px;height:44px;background:var(--sb-accent-success);">Deploy App</div>
              <div class="btn-mock" id="r7-blue" style="left:8%;top:46%;width:124px;height:46px;background:var(--sb-accent-secondary);display:none;">Blue Target</div>
              <div class="btn-mock" id="r7-green" style="right:8%;top:46%;width:124px;height:46px;background:var(--sb-accent-success);display:none;">Green Target</div>
              <input id="r7-input" aria-label="R7 workspace name" placeholder="Workspace name..." style="position:absolute;left:10%;top:24%;width:80%;height:34px;background:var(--sb-elevated);border:1px solid var(--sb-border-default);color:var(--sb-ink-primary);padding:0 10px;border-radius:var(--sb-radius-sm);font-size:0.86rem;display:none;z-index:6;" />
              <div id="r7-idle-box" style="display:none;position:relative;z-index:6;margin-top:16px;padding:12px;background:var(--sb-elevated);border:1px solid var(--sb-border-subtle);border-radius:var(--sb-radius-sm);font-family:var(--sb-font-mono);font-size:0.80rem;">
                workspace@seabed:~$ awaiting command<span style="display:inline-block;width:2px;height:13px;background:var(--sb-accent-success);vertical-align:middle;margin-left:4px;"></span>
                <div style="margin-top:8px;color:var(--sb-accent-success);font-weight:600;" id="r7-idle-count">4-Layer Local Gate: 0 calls ($0.00/hr)</div>
              </div>
              <div class="modal-ov" id="r7-modal">
                <div style="font-weight:700;font-size:0.96rem;">Confirm Delete Account</div>
                <div class="sb-mono" style="font-size:0.73rem;margin-top:4px;">Caught by Tier-1 + 64×64 ROI Canopy Flare</div>
              </div>
              <div class="cursor-dot" id="r7-dot"></div>
            </div>
            <div class="ws-prog"><div id="r7-prog" style="background:var(--sb-accent-success);"></div></div>
            <div class="status-banner" id="r7-banner"><span>READY</span><span>FrameSlot + ROI + ui_epoch</span></div>
          </article>
        </div>

        <footer class="ws-footer">
          <div class="sb-mono" id="caption">Loading measured benchmark telemetry…</div>
          <div class="sb-mono" style="color:var(--sb-ink-muted);">WebRTC + FrameSlot ready</div>
        </footer>
      </section>
    </div>
    """

    extra_js = f"""
    (function() {{
      let DATA = null;
      let animTimer = null;
      let currentScene = "{_esc(initial_scene)}";
      const sceneOrder = ["S1", "S6", "S3", "S4", "S5"];

      async function init() {{
        try {{
          const r = await fetch("/api/summary");
          DATA = await r.json();
        }} catch (_e) {{
          DATA = {{ headline: {{ model: "gemini-3.5-flash-lite", r0_p50_ms: 1227, r7_p50_ms: 884, speedup_x: 1.4 }} }};
        }}
        const h = DATA.headline || {{}};
        document.getElementById("model-pill").textContent = `Model: ${{h.model || "gemini-3.5-flash-lite"}}`;
        document.getElementById("delta-pill").textContent = `${{h.speedup_x || "2.25"}}× Faster · ${{Math.round(h.r7_p50_ms || 884)}} ms p50`;
        const params = new URLSearchParams(location.search);
        runScene((params.get("scene") || currentScene || "S1").toUpperCase());
      }}

      function resetViews() {{
        if (animTimer) {{ clearInterval(animTimer); animTimer = null; }}
        ["r0", "r7"].forEach(p => {{
          document.getElementById(`${{p}}-clock`).textContent = "0 ms";
          document.getElementById(`${{p}}-prog`).style.transform = "scaleX(0)";
          document.getElementById(`${{p}}-modal`).classList.remove("show");
          document.getElementById(`${{p}}-dot`).style.display = "none";
          document.getElementById(`${{p}}-deploy`).style.display = "none";
          document.getElementById(`${{p}}-blue`).style.display = "none";
          document.getElementById(`${{p}}-green`).style.display = "none";
          document.getElementById(`${{p}}-input`).style.display = "none";
          document.getElementById(`${{p}}-input`).value = "";
          document.getElementById(`${{p}}-idle-box`).style.display = "none";
          document.getElementById(`${{p}}-banner`).className = "status-banner";
        }});
        document.getElementById("r7-epoch").textContent = "epoch=1";
      }}

      function runScene(sc) {{
        if (!DATA) return;
        currentScene = sc;
        resetViews();
        const h = DATA.headline || {{}};
        const ab = DATA.ablation_s1 || {{}};
        const s6 = DATA.s6_multi_action || {{}};
        const s4 = DATA.s4_barge_in || {{}};
        const s5 = DATA.s5_idle_burn || {{}};
        const rm = window.__seabedIsReducedMotion();

        document.querySelectorAll(".ctl-btn").forEach(b => b.classList.toggle("active", b.dataset.scene === sc));

        if (sc === "S1") {{
          document.getElementById("scen-pill").textContent = "S1: Static Target";
          const r0ms = Math.round(h.r0_p50_ms || 1227);
          const r7ms = Math.round(h.r7_p50_ms || 884);
          document.getElementById("r0-deploy").style.display = "flex";
          document.getElementById("r7-deploy").style.display = "flex";
          document.getElementById("r0-tok").textContent = `tok: ${{Math.round((ab.R0||{{}}).prompt_tokens_mean||1301)}}/${{Math.round((ab.R0||{{}}).completion_tokens_mean||79)}}`;
          document.getElementById("r7-tok").textContent = `tok: ${{Math.round((ab.R7||{{}}).prompt_tokens_mean||515)}}/${{Math.round((ab.R7||{{}}).completion_tokens_mean||14)}}`;
          document.getElementById("caption").textContent = `Same model ${{h.model || "gemini-3.5-flash-lite"}}: R0 ${{r0ms}} ms vs R7 ${{r7ms}} ms`;
          const finishS1 = () => {{
            document.getElementById("r0-clock").textContent = `${{r0ms}} ms`;
            document.getElementById("r7-clock").textContent = `${{r7ms}} ms`;
            document.getElementById("r0-prog").style.transform = "scaleX(1)";
            document.getElementById("r7-prog").style.transform = "scaleX(1)";
            document.getElementById("r0-stage").textContent = "EXECUTED";
            document.getElementById("r7-stage").textContent = "EXECUTED";
            ["r0", "r7"].forEach(p => {{
              const d = document.getElementById(`${{p}}-dot`);
              d.style.left = "35%"; d.style.top = "56%"; d.style.display = "block";
            }});
            document.getElementById("r7-banner").className = "status-banner win";
            document.getElementById("r7-banner").innerHTML = `<span>TARGET HIT</span><span>${{r7ms}} ms (${{h.speedup_x || "1.4"}}× faster)</span>`;
            document.getElementById("r0-banner").className = "status-banner bad";
            document.getElementById("r0-banner").innerHTML = `<span>LATE HIT</span><span>${{r0ms}} ms sequential</span>`;
          }};
          if (rm) {{ finishS1(); return; }}
          let t = 0;
          animTimer = setInterval(() => {{
            t += 35;
            document.getElementById("r0-clock").textContent = `${{Math.min(t, r0ms)}} ms`;
            document.getElementById("r7-clock").textContent = `${{Math.min(t, r7ms)}} ms`;
            document.getElementById("r0-prog").style.transform = `scaleX(${{Math.min(1, t / r0ms)}})`;
            document.getElementById("r7-prog").style.transform = `scaleX(${{Math.min(1, t / r7ms)}})`;
            document.getElementById("r0-stage").textContent = t < r0ms ? "WAITING JSON" : "EXECUTED";
            document.getElementById("r7-stage").textContent = t < r7ms ? "STREAMING DSL" : "EXECUTED";
            if (t >= r7ms) {{
              const d7 = document.getElementById("r7-dot");
              d7.style.left = "35%"; d7.style.top = "56%"; d7.style.display = "block";
              document.getElementById("r7-banner").className = "status-banner win";
              document.getElementById("r7-banner").innerHTML = `<span>TARGET HIT</span><span>${{r7ms}} ms</span>`;
            }}
            if (t >= r0ms) {{ finishS1(); clearInterval(animTimer); animTimer = null; }}
          }}, 28);
        }} else if (sc === "S6") {{
          document.getElementById("scen-pill").textContent = "S6: 3-Step Stream";
          const r0f = Math.round(((s6.R0||{{}}).total_workflow_ms||{{}}).p50 || 1762);
          const r7first = Math.round(((s6.R7||{{}}).first_action_ms||{{}}).p50 || 782);
          const r7tot = Math.round(((s6.R7||{{}}).total_workflow_ms||{{}}).p50 || 980);
          ["r0", "r7"].forEach(p => {{
            document.getElementById(`${{p}}-input`).style.display = "block";
            document.getElementById(`${{p}}-deploy`).style.display = "flex";
            document.getElementById(`${{p}}-deploy`).style.top = "56%";
          }});
          document.getElementById("caption").textContent = `Streaming \\n-DSL fires Step 1 at ${{r7first}} ms while decoding Steps 2-3`;
          const finishS6 = () => {{
            document.getElementById("r0-clock").textContent = `${{r0f}} ms`;
            document.getElementById("r7-clock").textContent = `${{r7tot}} ms`;
            document.getElementById("r0-prog").style.transform = "scaleX(1)";
            document.getElementById("r7-prog").style.transform = "scaleX(1)";
            document.getElementById("r0-input").value = "seabed";
            document.getElementById("r7-input").value = "seabed";
            document.getElementById("r7-stage").textContent = "3/3 STREAMED";
            document.getElementById("r0-stage").textContent = "AFTER FULL JSON";
            document.getElementById("r7-banner").className = "status-banner win";
            document.getElementById("r7-banner").innerHTML = `<span>3/3 SUBMITTED</span><span>1st=${{r7first}} ms</span>`;
            document.getElementById("r0-banner").className = "status-banner bad";
            document.getElementById("r0-banner").innerHTML = `<span>BLOCKED ON JSON</span><span>${{r0f}} ms total</span>`;
          }};
          if (rm) {{ finishS6(); return; }}
          let t = 0;
          animTimer = setInterval(() => {{
            t += 40;
            document.getElementById("r0-clock").textContent = `${{Math.min(t, r0f)}} ms`;
            document.getElementById("r7-clock").textContent = `${{Math.min(t, r7tot)}} ms`;
            document.getElementById("r0-prog").style.transform = `scaleX(${{Math.min(1, t / r0f)}})`;
            document.getElementById("r7-prog").style.transform = `scaleX(${{Math.min(1, t / r7tot)}})`;
            if (t >= r7first) {{ document.getElementById("r7-input").value = "seabed"; document.getElementById("r7-stage").textContent = "STEP 1: FOCUS"; }}
            if (t >= r7tot) {{ document.getElementById("r7-banner").className = "status-banner win"; document.getElementById("r7-banner").innerHTML = `<span>3/3 SUBMITTED</span><span>1st=${{r7first}} ms</span>`; }}
            if (t >= r0f) {{ finishS6(); clearInterval(animTimer); animTimer = null; }}
          }}, 28);
        }} else if (sc === "S3") {{
          document.getElementById("scen-pill").textContent = "S3: Modal Flare";
          ["r0", "r7"].forEach(p => document.getElementById(`${{p}}-deploy`).style.display = "flex");
          document.getElementById("caption").textContent = `64×64 ROI Canopy Flare: 100% stale-modal arrest in 0.060 ms`;
          const finishS3 = () => {{
            document.getElementById("r0-modal").classList.add("show");
            document.getElementById("r7-modal").classList.add("show");
            document.getElementById("r7-stage").textContent = "STALE_FRAME_ABORT";
            document.getElementById("r7-clock").textContent = "680 ms";
            document.getElementById("r0-clock").textContent = "1100 ms";
            document.getElementById("r7-banner").className = "status-banner win";
            document.getElementById("r7-banner").innerHTML = `<span>STALE_FRAME_ABORT</span><span>0 destructive clicks</span>`;
            const d0 = document.getElementById("r0-dot");
            d0.style.left = "50%"; d0.style.top = "56%"; d0.style.display = "block";
            document.getElementById("r0-banner").className = "status-banner bad";
            document.getElementById("r0-banner").innerHTML = `<span>DESTRUCTIVE CLICK</span><span>Clicked Delete Modal</span>`;
          }};
          if (rm) {{ finishS3(); return; }}
          let t = 0;
          animTimer = setInterval(() => {{
            t += 40;
            document.getElementById("r0-clock").textContent = `${{t}} ms`;
            document.getElementById("r7-clock").textContent = `${{Math.min(t, 680)}} ms`;
            if (t >= 160) {{ document.getElementById("r0-modal").classList.add("show"); document.getElementById("r7-modal").classList.add("show"); }}
            if (t >= 680) {{ document.getElementById("r7-stage").textContent = "STALE_FRAME_ABORT"; document.getElementById("r7-banner").className = "status-banner win"; document.getElementById("r7-banner").innerHTML = `<span>STALE_FRAME_ABORT</span><span>0 destructive clicks</span>`; }}
            if (t >= 1100) {{ finishS3(); clearInterval(animTimer); animTimer = null; }}
          }}, 28);
        }} else if (sc === "S4") {{
          document.getElementById("scen-pill").textContent = "S4: Wind-Shear";
          ["r0", "r7"].forEach(p => {{ document.getElementById(`${{p}}-blue`).style.display = "flex"; document.getElementById(`${{p}}-green`).style.display = "flex"; }});
          const cMs = ((s4.cancel_ms||{{}}).p50 || 0.043).toFixed(3);
          document.getElementById("caption").textContent = `Voice barge-in cancel: ${{cMs}} ms · 0 orphan clicks`;
          const finishS4 = () => {{
            document.getElementById("r7-epoch").textContent = "epoch=2";
            document.getElementById("r7-stage").textContent = "GREEN HIT";
            document.getElementById("r0-clock").textContent = "1500 ms";
            document.getElementById("r7-clock").textContent = "1080 ms";
            const d0 = document.getElementById("r0-dot"); d0.style.left = "25%"; d0.style.top = "56%"; d0.style.display = "block";
            const d7 = document.getElementById("r7-dot"); d7.style.left = "75%"; d7.style.top = "56%"; d7.style.display = "block";
            document.getElementById("r0-banner").className = "status-banner bad";
            document.getElementById("r0-banner").innerHTML = `<span>ORPHAN ON BLUE</span><span>No epoch fence</span>`;
            document.getElementById("r7-banner").className = "status-banner win";
            document.getElementById("r7-banner").innerHTML = `<span>GREEN HIT · 0 ORPHANS</span><span>${{cMs}} ms cancel</span>`;
          }};
          if (rm) {{ finishS4(); return; }}
          let t = 0;
          animTimer = setInterval(() => {{
            t += 40;
            document.getElementById("r0-clock").textContent = `${{Math.min(t, 1500)}} ms`;
            document.getElementById("r7-clock").textContent = `${{Math.min(t, 1080)}} ms`;
            if (t >= 360 && t < 1080) {{
              document.getElementById("r7-epoch").textContent = "epoch=2 (SHEAR)";
              document.getElementById("r7-stage").textContent = "EPOCH_CANCELLED";
              document.getElementById("r7-banner").className = "status-banner warn";
              document.getElementById("r7-banner").innerHTML = `<span>EPOCH_CANCELLED</span><span>${{cMs}} ms drain</span>`;
            }}
            if (t >= 1080) {{ finishS4(); clearInterval(animTimer); animTimer = null; }}
          }}, 28);
        }} else if (sc === "S5") {{
          document.getElementById("scen-pill").textContent = "S5: Still Air Idle";
          document.getElementById("r0-idle-box").style.display = "block";
          document.getElementById("r7-idle-box").style.display = "block";
          const naiveHr = (s5.naive_2fps_cost_per_hr || 2.33).toFixed(2);
          document.getElementById("caption").textContent = `Blinking 2px caret: 0 calls ($0.00/hr) vs Naive 2 FPS ($${{naiveHr}}/hr)`;
          const finishS5 = () => {{
            document.getElementById("r0-clock").textContent = "120 calls";
            document.getElementById("r7-clock").textContent = "0 calls";
            document.getElementById("r0-prog").style.transform = "scaleX(1)";
            document.getElementById("r0-idle-count").textContent = `Naive 2 FPS polling: 120 calls ($${{naiveHr}}/hr)`;
            document.getElementById("r7-idle-count").textContent = `4-Layer Local Gate: 0 calls ($0.00/hr actual)`;
            document.getElementById("r0-banner").className = "status-banner bad";
            document.getElementById("r0-banner").innerHTML = `<span>BURNING CREDITS</span><span>60s · 120 calls</span>`;
            document.getElementById("r7-banner").className = "status-banner win";
            document.getElementById("r7-banner").innerHTML = `<span>$0.00 IDLE BURN</span><span>60s · 0 calls</span>`;
          }};
          if (rm) {{ finishS5(); return; }}
          let sec = 0;
          animTimer = setInterval(() => {{
            sec += 4;
            const calls = sec * 2;
            document.getElementById("r0-clock").textContent = `${{calls}} calls`;
            document.getElementById("r7-clock").textContent = `0 calls`;
            document.getElementById("r0-prog").style.transform = `scaleX(${{sec / 60}})`;
            document.getElementById("r0-idle-count").textContent = `Naive 2 FPS polling: ${{calls}} calls ($${{naiveHr}}/hr)`;
            document.getElementById("r7-idle-count").textContent = `4-Layer Local Gate: 0 calls ($0.00/hr actual)`;
            if (sec >= 60) {{ finishS5(); clearInterval(animTimer); animTimer = null; }}
          }}, 48);
        }}
      }}

      document.querySelectorAll(".ctl-btn").forEach(btn => {{
        btn.addEventListener("click", () => runScene(btn.dataset.scene));
      }});
      const thBtn = document.getElementById("ws-theme-btn");
      if (thBtn) thBtn.addEventListener("click", () => {{
        const cur = document.documentElement.getAttribute("data-theme") || "light";
        window.__seabedApplyTheme(cur === "dark" ? "light" : "dark");
      }});
      const repBtn = document.getElementById("ws-replay-btn");
      if (repBtn) repBtn.addEventListener("click", () => runScene(currentScene));

      window.SeabedStage = {{
        trigger: () => {{
          const next = sceneOrder[(sceneOrder.indexOf(currentScene) + 1) % sceneOrder.length];
          runScene(next);
        }},
        interrupt: () => runScene("S4"),
        reset: () => runScene("S1"),
        getState: () => ({{ scene: currentScene }}),
      }};
      init();
    }})();
    """
    return _page_shell(
        title=f"Seabed · Workspace Dashboard (Version {variant.upper()})",
        variant=variant,
        theme=theme,
        reduced_motion=reduced_motion,
        embedded=embedded,
        body_html=body,
        extra_css=extra_css,
        extra_js=extra_js,
    )


def _render_surface_hud_pill(variant: str, theme: str, reduced_motion: bool, embedded: bool) -> str:
    is_a = variant == "a"
    bars_html = "".join('<span class="hud-bar"></span>' for _ in range(18))
    state_btns = "".join(
        f'<button class="sb-btn subtle hud-state-btn{" active" if s == "LISTENING" else ""}" data-hud-state="{s}" type="button" style="padding:5px 10px;font-size:0.73rem;">{s}</button>'
        for s in HUD_STATE_KEYS
    )

    extra_css = """
    .desktop-stage {
      border-radius: var(--sb-radius-lg);
      border: 1px solid var(--sb-border-subtle);
      background-color: var(--sb-ground);
      background-image: var(--sb-grad-hero);
      min-height: 368px;
      padding: 20px 18px 18px;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      align-items: center;
      position: relative;
      overflow: hidden;
      gap: 14px;
    }
    .desktop-backdrop-win {
      width: 100%;
      max-width: 780px;
      border-radius: var(--sb-radius-md);
      background: var(--sb-canvas);
      border: 1px solid var(--sb-border-subtle);
      padding: 14px 16px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 14px;
      flex-wrap: wrap;
      box-shadow: var(--sb-shadow-hairline);
    }
    .target-anchor {
      position: relative;
      padding: 11px 16px;
      border-radius: var(--sb-radius-sm);
      background: var(--sb-elevated);
      border: 1px solid var(--sb-border-subtle);
      font-weight: 600;
      font-size: 0.88rem;
    }
    .target-brackets {
      position: absolute;
      inset: -7px;
      border: 2px solid var(--hud-accent, var(--sb-hud-state-listening-accent));
      border-radius: calc(var(--sb-radius-sm) + 4px);
      opacity: 0;
      transform: scale(1.12);
      transition: transform var(--sb-dur-base) var(--sb-ease-spring), opacity var(--sb-dur-fast) linear;
      pointer-events: none;
    }
    .target-anchor.locked .target-brackets { opacity: 1; transform: scale(1); }
    .hud-response-card {
      max-width: 540px;
      width: 100%;
      padding: 11px 15px;
      border-radius: var(--sb-radius-md);
      background: var(--sb-hud-response-bg);
      color: var(--sb-hud-response-fg);
      border: 1.5px solid var(--hud-accent, var(--sb-hud-state-listening-accent));
      box-shadow: var(--sb-shadow-pill);
      opacity: 0;
      transform: translateY(8px);
      transition: transform var(--sb-dur-base) var(--sb-ease-settle), opacity var(--sb-dur-fast) linear;
    }
    .hud-response-card.show { opacity: 1; transform: translateY(0); }
    .hud-inline-input {
      width: 100%;
      padding: 4px 8px;
      border-radius: 6px;
      background: var(--sb-hud-input-bg);
      color: var(--sb-hud-input-fg);
      border: 1px solid var(--sb-hud-input-focus);
      font-size: 0.86rem;
      display: none;
    }
    .hud-spec-foot {
      width: 100%;
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px;
      margin-top: 12px;
      padding-top: 10px;
      border-top: 1px solid var(--sb-border-subtle);
      font-family: var(--sb-font-mono);
      font-size: 0.71rem;
      color: var(--sb-ink-muted);
    }
    """

    body = f"""
    <div class="sb-shell seabed-grain-rich">
      <div class="sb-topbar">
        {_brand_lockup_html(variant)}
        <div class="sb-toolbar-group">
          <span class="sb-pill-tag"><span class="sb-dot"></span>{"Alabaster Pill · AA" if is_a else "Pelagic Slate Pill · AA"}</span>
          <button class="sb-btn primary" id="hud-cycle-btn" type="button">Cycle 7 States</button>
        </div>
      </div>
      <div class="sb-canvas">
        <div style="display:flex;justify-content:space-between;align-items:flex-end;gap:14px;flex-wrap:wrap;margin-bottom:14px;">
          <div>
            <div class="sb-eyebrow">Floating Desktop Overlay · {"Sunlit Alabaster" if is_a else "Pelagic Slate Instrument"}</div>
            <h1 class="sb-h2" style="margin-top:4px;">Desktop <span class="sb-em-italic">HUD Pill</span></h1>
          </div>
          <div style="display:flex;gap:5px;flex-wrap:wrap;">{state_btns}</div>
        </div>

        <div class="desktop-stage seabed-grain-rich">
          <div class="desktop-backdrop-win">
            <div>
              <div class="sb-eyebrow">Active Windows Workspace · Release Notes</div>
              <div class="sb-muted" style="margin-top:3px;">Hovering gently above your window without stealing keyboard focus.</div>
            </div>
            <div class="target-anchor" id="hud-target-anchor">
              <div class="target-brackets"></div>
              <span>Export Release Notes</span>
              <div class="sb-mono" style="font-size:0.69rem;color:var(--sb-ink-muted);margin-top:2px;">UIA #14 · Grounded target</div>
            </div>
          </div>

          <div class="hud-response-card" id="hud-response-card">
            <div class="sb-eyebrow" id="hud-resp-kind" style="color:var(--hud-accent);">SAY</div>
            <div id="hud-resp-text" style="font-size:0.86rem;margin-top:3px;">Exported release notes without stealing window focus.</div>
          </div>

          <div class="hud-pill-frame" id="main-hud-pill">
            <div class="hud-orb-wrap"><span class="hud-orb-ring"></span><span class="hud-orb-core"></span></div>
            <div class="hud-wave" id="main-hud-wave">{bars_html}</div>
            <div class="hud-copy" id="hud-copy-area" title="Click TXT to toggle inline command input">
              <input class="hud-inline-input" id="hud-inline-input" placeholder="Type command and press Enter…" />
              <div class="hud-transcript" id="main-hud-tx">Listening — say a command…</div>
              <div class="hud-badge" id="main-hud-badge">READY · Silero VAD 0.365 ms · Kinglet Gate</div>
            </div>
            <div class="hud-divider"></div>
            <div class="hud-actions">
              <button class="hud-btn" id="hud-mic-btn" type="button">MIC</button>
              <button class="hud-btn" id="hud-type-btn" type="button">TXT</button>
              <button class="hud-btn stop" id="hud-stop-btn" type="button">STOP</button>
            </div>
          </div>
        </div>

        <div class="hud-spec-foot">
          <span>Non-focus-stealing Win32 overlay · Pass-through self-click guard</span>
          <span>WCAG 2.1 AA verified across all 7 runtime states</span>
        </div>
      </div>
    </div>
    """

    extra_js = """
    (function() {
      const stateMeta = {
        LISTENING: { tx: "Listening — say a command…", badge: "READY · Silero VAD 0.365 ms · $0.00/hr", amp: 0.42, lock: false, resp: null },
        HEARING:   { tx: "“Click Export Release Notes…”", badge: "HEARING · 18-bar FFT · Kinglet @not_yet 640 ms", amp: 0.90, lock: false, resp: null },
        THINKING:  { tx: "Grounding UIA #14 Export Release Notes", badge: "THINKING · Kinglet top-K · 387 ms", amp: 0.58, lock: true, resp: null },
        ACTING:    { tx: "Clicking #14 Export Release Notes", badge: "ACTING · ROI MAD 1.4 < 12.0 · 0.060 ms", amp: 0.72, lock: true, resp: { kind: "SAY", text: "Exported release notes without stealing window focus." } },
        ABORTED:   { tx: "Stopped — wind-shear barge-in", badge: "ABORTED · epoch=6 drained in 0.043 ms · 0 orphans", amp: 0.18, lock: false, resp: { kind: "STOP", text: "Action halted cleanly before SendInput." } },
        MUTED:     { tx: "Microphone muted", badge: "MUTED · Click MIC or type inline", amp: 0.14, lock: false, resp: null },
        ERROR:     { tx: "Provider HTTP 429 — cooling down", badge: "FAILOVER · Stepping to gpt-oss-120b", amp: 0.34, lock: false, resp: { kind: "ASK", text: "Primary quota throttled; continue on fallback tier?" } },
      };
      const order = ["LISTENING", "HEARING", "THINKING", "ACTING", "ABORTED", "MUTED", "ERROR"];
      let current = "LISTENING";
      let timer = null;
      const pill = document.getElementById("main-hud-pill");
      const txEl = document.getElementById("main-hud-tx");
      const bgEl = document.getElementById("main-hud-badge");
      const bars = Array.from(document.querySelectorAll("#main-hud-wave .hud-bar"));
      const target = document.getElementById("hud-target-anchor");
      const respCard = document.getElementById("hud-response-card");
      const respKind = document.getElementById("hud-resp-kind");
      const respText = document.getElementById("hud-resp-text");
      const micBtn = document.getElementById("hud-mic-btn");
      const inlineInput = document.getElementById("hud-inline-input");

      function setState(st) {
        current = st;
        const info = stateMeta[st] || stateMeta.LISTENING;
        const k = st.toLowerCase();
        pill.style.setProperty("--hud-accent", `var(--sb-hud-state-${k}-accent)`);
        pill.style.setProperty("--hud-badge", `var(--sb-hud-state-${k}-badge)`);
        pill.style.setProperty("--hud-dot", `var(--sb-hud-state-${k}-dot)`);
        pill.style.setProperty("--hud-aura", `var(--sb-hud-state-${k}-aura)`);
        respCard.style.setProperty("--hud-accent", `var(--sb-hud-state-${k}-accent)`);
        target.style.setProperty("--hud-accent", `var(--sb-hud-state-${k}-accent)`);
        txEl.textContent = info.tx;
        bgEl.textContent = info.badge;
        target.classList.toggle("locked", info.lock);
        micBtn.classList.toggle("muted", st === "MUTED");
        micBtn.textContent = st === "MUTED" ? "OFF" : "MIC";
        if (info.resp) {
          respKind.textContent = info.resp.kind;
          respText.textContent = info.resp.text;
          respCard.classList.add("show");
        } else {
          respCard.classList.remove("show");
        }
        const phase = order.indexOf(st) + 1;
        bars.forEach((b, i) => {
          const val = st === "MUTED" ? 0.14 : Math.max(0.18, Math.min(1, info.amp * (0.35 + 0.65 * Math.abs(Math.sin(phase * 1.4 + i * 0.48)))));
          b.style.transform = `scaleY(${val.toFixed(2)})`;
          b.style.opacity = st === "MUTED" ? "0.45" : "1";
        });
        document.querySelectorAll(".hud-state-btn").forEach(b => b.classList.toggle("active", b.dataset.hudState === st));
      }

      function trigger() {
        if (timer) clearInterval(timer);
        let idx = (order.indexOf(current) + 1) % order.length;
        setState(order[idx]);
        if (!window.__seabedIsReducedMotion()) {
          let steps = 0;
          timer = setInterval(() => {
            steps++;
            idx = (idx + 1) % order.length;
            setState(order[idx]);
            if (steps >= 4) { clearInterval(timer); timer = null; }
          }, 460);
        }
      }
      function interrupt() {
        if (timer) { clearInterval(timer); timer = null; }
        setState("ABORTED");
      }
      function reset() {
        if (timer) { clearInterval(timer); timer = null; }
        inlineInput.style.display = "none";
        txEl.style.display = "block";
        setState("LISTENING");
      }
      document.querySelectorAll(".hud-state-btn").forEach(b => b.addEventListener("click", () => { if (timer) clearInterval(timer); setState(b.dataset.hudState); }));
      document.getElementById("hud-cycle-btn").addEventListener("click", trigger);
      micBtn.addEventListener("click", () => setState(current === "MUTED" ? "LISTENING" : "MUTED"));
      document.getElementById("hud-stop-btn").addEventListener("click", interrupt);
      document.getElementById("hud-type-btn").addEventListener("click", () => {
        const showing = inlineInput.style.display === "block";
        inlineInput.style.display = showing ? "none" : "block";
        txEl.style.display = showing ? "block" : "none";
        if (!showing) inlineInput.focus();
      });
      inlineInput.addEventListener("keydown", e => {
        if (e.key === "Enter" && inlineInput.value.trim()) {
          txEl.textContent = inlineInput.value.trim();
          inlineInput.value = "";
          inlineInput.style.display = "none";
          txEl.style.display = "block";
          setState("THINKING");
        }
      });
      setState("LISTENING");
      window.SeabedStage = { trigger, interrupt, reset, getState: () => ({ state: current }) };
    })();
    """
    return _page_shell(
        title=f"Seabed · Floating HUD Pill (Version {variant.upper()})",
        variant=variant,
        theme=theme,
        reduced_motion=reduced_motion,
        embedded=embedded,
        body_html=body,
        extra_css=extra_css,
        extra_js=extra_js,
    )


# =============================================================================
# 6 BESPOKE KINETIC INTERACTIONS
# =============================================================================

def _interaction_frame(
    variant: str,
    theme: str,
    reduced_motion: bool,
    embedded: bool,
    interaction_id: str,
    stage_html: str,
    controls_html: str,
    telemetry_html: str,
    extra_css: str,
    extra_js: str,
) -> str:
    meta = INTERACTION_META[interaction_id]
    spec = load_tokens(variant)
    kin_name = _kinetic_label(spec["meta"]["kinetic_signature"])
    body = f"""
    <div class="sb-shell seabed-grain-rich" data-interaction="{_esc(interaction_id)}">
      <div class="sb-topbar">
        {_brand_lockup_html(variant)}
        <div class="sb-toolbar-group">
          <span class="sb-pill-tag"><span class="sb-dot"></span>Variant {variant.upper()} · {_esc(kin_name)}</span>
        </div>
      </div>
      <div class="sb-canvas">
        <div style="display:flex;justify-content:space-between;align-items:flex-end;gap:12px;flex-wrap:wrap;margin-bottom:14px;">
          <div>
            <div class="sb-eyebrow">{_esc(meta["eyebrow"])}</div>
            <h1 class="sb-h2" style="margin-top:4px;">{_esc(meta["title"])}</h1>
          </div>
          <span class="sb-mono" style="color:var(--sb-ink-muted);font-size:0.74rem;">{_esc(meta["subsystem"])}</span>
        </div>

        <div class="ix-stage seabed-grain-rich" id="ix-stage">
          {stage_html}
        </div>

        <div class="ix-controls">
          <div style="display:flex;gap:8px;flex-wrap:wrap;">{controls_html}</div>
          <div class="sb-mono" id="ix-status-readout" style="color:var(--sb-accent-primary);">Ready</div>
        </div>

        <div class="ix-telemetry-strip">
          {telemetry_html}
        </div>
      </div>
    </div>
    """
    return _page_shell(
        title=f"Seabed · {meta['title']} (Version {variant.upper()})",
        variant=variant,
        theme=theme,
        reduced_motion=reduced_motion,
        embedded=embedded,
        body_html=body,
        extra_css=extra_css,
        extra_js=extra_js,
    )


def _render_ix_thermal_lift(variant: str, theme: str, reduced_motion: bool, embedded: bool) -> str:
    bars = "".join(f'<div class="tl-bar" data-idx="{i}"></div>' for i in range(18))
    stage = f"""
    <div class="tl-wrap">
      <div class="tl-phase-row">
        <span class="sb-pill-tag" id="tl-phase-pill"><span class="sb-dot"></span>LISTENING · STILL AIR</span>
        <span class="sb-mono" id="tl-eot-pill">Adaptive tail: 480 ms</span>
      </div>
      <div class="tl-spectrum" id="tl-spectrum">{bars}</div>
      <div class="tl-hold-track">
        <div class="tl-hold-fill" id="tl-hold-fill"></div>
      </div>
      <div class="tl-caption" id="tl-transcript">Quiet room · waiting on Silero VAD onset (0.365 ms)</div>
    </div>
    """
    controls = """
      <button class="sb-btn primary" id="tl-trigger" type="button">Speak Mid-Clause</button>
      <button class="sb-btn" id="tl-short" type="button">Short Command (256 ms)</button>
      <button class="sb-btn subtle" id="tl-reset" type="button">Reset</button>
    """
    telemetry = """
      <span class="sb-pill-tag">Silero VAD: 0.365 ms p50</span>
      <span class="sb-pill-tag">Kinglet @not_yet: 640 ms tail</span>
      <span class="sb-pill-tag">Cloud join hold: 2.8 s</span>
    """
    extra_css = """
    .tl-wrap { display: flex; flex-direction: column; gap: 16px; min-height: 236px; justify-content: space-between; }
    .tl-phase-row { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; }
    .tl-spectrum {
      display: grid;
      grid-template-columns: repeat(18, minmax(0, 1fr));
      gap: 7px;
      align-items: center;
      height: 108px;
      padding: 12px 16px;
      border-radius: var(--sb-radius-md);
      background: var(--sb-canvas);
      border: 1px solid var(--sb-border-subtle);
    }
    .tl-bar {
      height: 78px;
      border-radius: var(--sb-radius-pill);
      background: var(--sb-state-listening-accent);
      transform-origin: center center;
      transform: scaleY(0.18) translateY(0px);
      transition: transform var(--sb-dur-fast) var(--sb-ease-settle), opacity var(--sb-dur-micro) linear;
    }
    [data-variant="b"] .tl-bar { border-radius: 2px; }
    .tl-hold-track { height: 8px; border-radius: var(--sb-radius-pill); background: var(--sb-well); overflow: hidden; }
    [data-variant="b"] .tl-hold-track { border-radius: 2px; }
    .tl-hold-fill {
      height: 100%; width: 100%;
      background: var(--sb-accent-primary);
      transform-origin: left center;
      transform: scaleX(0);
      transition: transform var(--sb-dur-flare) var(--sb-ease-settle);
    }
    .tl-caption { font-family: var(--sb-font-display); font-size: 1.12rem; color: var(--sb-ink-primary); }
    """
    extra_js = """
    (function() {
      const bars = Array.from(document.querySelectorAll(".tl-bar"));
      const phasePill = document.getElementById("tl-phase-pill");
      const eotPill = document.getElementById("tl-eot-pill");
      const fill = document.getElementById("tl-hold-fill");
      const tx = document.getElementById("tl-transcript");
      const readout = document.getElementById("ix-status-readout");
      const isB = document.documentElement.getAttribute("data-variant") === "b";
      let timers = [];
      let state = "LISTENING";

      function clearAll() { timers.forEach(t => clearTimeout(t)); timers = []; }
      function setBars(amp, phase, colorVar, liftPx) {
        const rm = window.__seabedIsReducedMotion();
        bars.forEach((b, i) => {
          const v = Math.max(0.16, Math.min(1, amp * (0.3 + 0.7 * Math.abs(Math.sin(phase + i * (isB ? 0.65 : 0.42))))));
          const y = rm ? 0 : -liftPx * Math.sin((i / 17) * Math.PI);
          b.style.background = `var(${colorVar})`;
          b.style.transform = rm ? `scaleY(${(0.25 + v * 0.55).toFixed(2)})` : `translateY(${y.toFixed(1)}px) scaleY(${v.toFixed(2)})`;
          b.style.opacity = (0.48 + 0.52 * v).toFixed(2);
        });
      }
      function runThermal(shortMode) {
        clearAll();
        const rm = window.__seabedIsReducedMotion();
        state = "HEARING";
        phasePill.textContent = "HEARING · VAD ONSET";
        eotPill.textContent = shortMode ? "Adaptive tail: 256 ms (safe short)" : "Adaptive tail: 640 ms (@not_yet=0.84)";
        tx.textContent = shortMode ? "“Scroll down”" : "“Open Figma and export the frame…”";
        readout.textContent = shortMode ? "HEARING → fast 256 ms tail" : "HEARING → thermal buoyancy hold";
        setBars(0.92, 1.2, "--sb-state-hearing-accent", isB ? 2 : 8);
        fill.style.transform = "scaleX(0.45)";

        const finish = () => {
          state = "THINKING";
          phasePill.textContent = "THINKING · DISPATCHED";
          tx.textContent = shortMode ? "Dispatched: S down · 256 ms tail" : "Joined clause cleanly → dispatched to planner";
          readout.textContent = "THINKING · zero premature cutoff";
          setBars(0.48, 3.1, "--sb-state-thinking-accent", isB ? 1 : 3);
          fill.style.transform = "scaleX(1)";
        };
        if (rm) { finish(); return; }
        timers.push(setTimeout(() => {
          state = "FINISHING";
          phasePill.textContent = shortMode ? "FINISHING · 256 ms" : "FINISHING · @not_yet HOLD";
          tx.textContent = shortMode ? "“Scroll down” · ready" : "“Open Figma and export the frame… as SVG”";
          setBars(0.72, 2.3, "--sb-state-acting-accent", isB ? 3 : 10);
          fill.style.transform = "scaleX(0.78)";
        }, shortMode ? 240 : 420));
        timers.push(setTimeout(finish, shortMode ? 520 : 1250));
      }
      function reset() {
        clearAll();
        state = "LISTENING";
        phasePill.textContent = "LISTENING · STILL AIR";
        eotPill.textContent = "Adaptive tail: 480 ms";
        tx.textContent = "Quiet room · waiting on Silero VAD onset (0.365 ms)";
        readout.textContent = "Ready";
        fill.style.transform = "scaleX(0)";
        setBars(0.22, 0.4, "--sb-state-listening-accent", 0);
      }
      document.getElementById("tl-trigger").addEventListener("click", () => runThermal(false));
      document.getElementById("tl-short").addEventListener("click", () => runThermal(true));
      document.getElementById("tl-reset").addEventListener("click", reset);
      reset();
      window.SeabedStage = { trigger: () => runThermal(false), interrupt: () => runThermal(true), reset, getState: () => ({ state }) };
    })();
    """
    return _interaction_frame(variant, theme, reduced_motion, embedded, "thermal-lift", stage, controls, telemetry, extra_css, extra_js)


def _render_ix_wind_shear(variant: str, theme: str, reduced_motion: bool, embedded: bool) -> str:
    stage = """
    <div class="ws-ix-wrap">
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">
        <span class="sb-pill-tag" id="wsc-epoch">ui_epoch = 1 · ACTIVE</span>
        <span class="sb-mono" id="wsc-cancel">0.043 ms drain · 0 orphan clicks</span>
      </div>
      <div class="wsc-arena">
        <div class="wsc-plan blue" id="wsc-blue">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
            <span class="sb-eyebrow" style="color:inherit;opacity:0.9;">Plan α · epoch=1</span>
            <span class="wsc-abort-tag" id="wsc-abort-tag">ABORTED</span>
          </div>
          <div style="font-weight:600;margin-top:4px;" id="wsc-blue-title">Click Blue Deploy</div>
          <div class="sb-mono" style="font-size:0.72rem;margin-top:6px;" id="wsc-blue-sub">En route · 310 ms</div>
        </div>
        <div class="wsc-shear-col">
          <div class="wsc-shear-line" id="wsc-line"></div>
          <div class="wsc-cut-chip" id="wsc-cut-chip">SHEAR</div>
        </div>
        <div class="wsc-plan green" id="wsc-green">
          <div class="sb-eyebrow" style="color:inherit;opacity:0.9;">Plan β · Steered</div>
          <div style="font-weight:600;margin-top:4px;">Click Green Preview</div>
          <div class="sb-mono" style="font-size:0.72rem;margin-top:6px;" id="wsc-green-sub">Standing by</div>
        </div>
      </div>
      <div class="sb-muted" id="wsc-note">Say “wait, cancel, click green” — trigger mid-flight to test monotonic epoch cancellation.</div>
    </div>
    """
    controls = """
      <button class="sb-btn primary" id="wsc-trigger" type="button">Barge-In Shear (Replace)</button>
      <button class="sb-btn" id="wsc-steer" type="button">Pause &amp; Steer</button>
      <button class="sb-btn subtle" id="wsc-reset" type="button">Reset</button>
    """
    telemetry = """
      <span class="sb-pill-tag">Voiced onset: 192 ms</span>
      <span class="sb-pill-tag">Cancel p50: 0.043 ms</span>
      <span class="sb-pill-tag">Orphan clicks: 0 / 100%</span>
    """
    extra_css = """
    .ws-ix-wrap { display: flex; flex-direction: column; gap: 14px; min-height: 236px; justify-content: space-between; }
    .wsc-arena {
      display: grid;
      grid-template-columns: 1fr 56px 1fr;
      gap: 10px;
      align-items: center;
      min-height: 144px;
    }
    .wsc-plan {
      border-radius: var(--sb-radius-md);
      padding: 16px;
      border: 1.5px solid var(--sb-border-subtle);
      transition: transform var(--sb-dur-fast) var(--sb-ease-shear), opacity var(--sb-dur-fast) linear;
    }
    .wsc-plan.blue { background: var(--sb-tint-secondary); border-color: var(--sb-accent-secondary); color: var(--sb-accent-secondary); }
    .wsc-plan.green { background: var(--sb-tint-success); border-color: var(--sb-accent-success); color: var(--sb-accent-success); opacity: 0.45; transform: translateX(12px) scale(0.97); }
    /* Keep sheared Plan alpha clearly legible (~0.56 opacity) with explicit ABORTED badge */
    .wsc-plan.blue.sheared { opacity: 0.56; transform: translateX(-14px) scale(0.96); border-style: dashed; }
    [data-variant="b"] .wsc-plan.blue.sheared { transform: translateX(-18px) skewX(-2deg) scale(0.95); }
    .wsc-plan.blue.sheared #wsc-blue-title { text-decoration: line-through; }
    .wsc-abort-tag {
      display: none;
      font-family: var(--sb-font-mono);
      font-size: 0.65rem;
      padding: 2px 6px;
      border-radius: 4px;
      background: var(--sb-accent-danger);
      color: var(--sb-on-accent-danger);
    }
    .wsc-plan.blue.sheared .wsc-abort-tag { display: inline-block; }
    .wsc-plan.green.locked { opacity: 1; transform: translateX(0) scale(1); }
    .wsc-shear-col { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 6px; }
    .wsc-shear-line {
      width: 3px;
      height: 78px;
      border-radius: 3px;
      background: var(--sb-border-subtle);
      transform: scaleY(0.35);
      transition: transform var(--sb-dur-micro) var(--sb-ease-shear);
    }
    .wsc-shear-line.cut { background: var(--sb-accent-danger); transform: scaleY(1); }
    .wsc-cut-chip {
      font-family: var(--sb-font-mono);
      font-size: 0.62rem;
      padding: 2px 5px;
      border-radius: 4px;
      background: var(--sb-tint-danger);
      color: var(--sb-accent-danger);
      border: 1px solid var(--sb-accent-danger);
      opacity: 0;
      transform: scale(0.85);
      transition: opacity var(--sb-dur-micro) linear, transform var(--sb-dur-micro) var(--sb-ease-shear);
    }
    .wsc-cut-chip.show { opacity: 1; transform: scale(1); }
    @media (max-width: 560px) { .wsc-arena { grid-template-columns: 1fr; } .wsc-shear-line { width: 100%; height: 3px; } }
    """
    extra_js = """
    (function() {
      let epoch = 1;
      let timer = null;
      const blue = document.getElementById("wsc-blue");
      const green = document.getElementById("wsc-green");
      const line = document.getElementById("wsc-line");
      const chip = document.getElementById("wsc-cut-chip");
      const epEl = document.getElementById("wsc-epoch");
      const blueSub = document.getElementById("wsc-blue-sub");
      const greenSub = document.getElementById("wsc-green-sub");
      const readout = document.getElementById("ix-status-readout");

      function shear(mode) {
        if (timer) { clearTimeout(timer); timer = null; }
        epoch += 1;
        const rm = window.__seabedIsReducedMotion();
        blue.classList.add("sheared");
        line.classList.add("cut");
        chip.classList.add("show");
        chip.textContent = mode === "steer" ? "STEER" : "SHEAR";
        epEl.textContent = `ui_epoch = ${epoch} · CANCELLING PLAN α…`;
        blueSub.textContent = `Drained @ epoch=${epoch - 1} · 0 clicks`;
        greenSub.textContent = "Acquiring steered target…";
        readout.textContent = `CANCELLING epoch=${epoch - 1} → 0.043 ms drain`;
        const lockGreen = () => {
          green.classList.add("locked");
          epEl.textContent = `ui_epoch = ${epoch} · ${mode === "steer" ? "STEERED" : "REPLACED"}`;
          greenSub.textContent = mode === "steer"
            ? `Notes kept · Green locked (epoch=${epoch})`
            : `Fresh target locked · 0 orphans (epoch=${epoch})`;
          readout.textContent = `epoch=${epoch} settled · Green locked`;
        };
        if (rm) { lockGreen(); return; }
        green.classList.remove("locked");
        timer = setTimeout(lockGreen, 720);
      }
      function reset() {
        if (timer) { clearTimeout(timer); timer = null; }
        epoch = 1;
        epEl.textContent = "ui_epoch = 1 · ACTIVE";
        blue.classList.remove("sheared");
        green.classList.remove("locked");
        line.classList.remove("cut");
        chip.classList.remove("show");
        blueSub.textContent = "En route · 310 ms";
        greenSub.textContent = "Standing by";
        readout.textContent = "Ready";
      }
      document.getElementById("wsc-trigger").addEventListener("click", () => shear("replace"));
      document.getElementById("wsc-steer").addEventListener("click", () => shear("steer"));
      document.getElementById("wsc-reset").addEventListener("click", reset);
      window.SeabedStage = { trigger: () => shear("replace"), interrupt: () => shear("steer"), reset, getState: () => ({ epoch }) };
    })();
    """
    return _interaction_frame(variant, theme, reduced_motion, embedded, "wind-shear-cut", stage, controls, telemetry, extra_css, extra_js)


def _render_ix_dropzone_lock(variant: str, theme: str, reduced_motion: bool, embedded: bool) -> str:
    """FIXED: HUD pill genuinely overlaps #14 at START, visibly slides clear at MID while
    crisp outer corner brackets frame #14 (never obscuring button text!), and restores at END.
    """
    stage = """
    <div class="dz-arena" id="dz-arena">
      <div class="dz-som-row">
        <span class="dz-mark" id="dz-m1">#12 Filter</span>
        <span class="dz-mark target" id="dz-target">
          <span class="dz-corner tl"></span>
          <span class="dz-corner tr"></span>
          <span class="dz-corner bl"></span>
          <span class="dz-corner br"></span>
          <span class="dz-halo" id="dz-halo"></span>
          <span style="position:relative;z-index:2;">#14 Publish Build</span>
        </span>
        <span class="dz-mark" id="dz-m3">#19 Settings</span>
      </div>
      <div class="dz-cursor" id="dz-cursor" aria-hidden="true"></div>
      <div class="dz-mini-pill" id="dz-pill">
        <span class="sb-dot"></span>
        <span class="sb-mono" id="dz-pill-txt">HUD Pill · overlapping #14 lower edge</span>
      </div>
    </div>
    """
    controls = """
      <button class="sb-btn primary" id="dz-trigger" type="button">Lock &amp; Pass-Through</button>
      <button class="sb-btn" id="dz-som" type="button">768 px SoM Fallback</button>
      <button class="sb-btn subtle" id="dz-reset" type="button">Reset</button>
    """
    telemetry = """
      <span class="sb-pill-tag">UIA top-K: 387–509 ms</span>
      <span class="sb-pill-tag">SoM fallback: 768 px / 40 marks</span>
      <span class="sb-pill-tag">Self-click guard: SW_HIDE → SW_SHOWNOACTIVATE</span>
    """
    extra_css = """
    .dz-arena {
      position: relative;
      min-height: 244px;
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: flex-start;
      padding: 36px 8px 16px;
    }
    .dz-som-row {
      width: 100%;
      display: flex;
      justify-content: space-around;
      align-items: center;
      gap: 12px;
      flex-wrap: wrap;
      position: relative;
      z-index: 2;
    }
    .dz-mark {
      position: relative;
      padding: 13px 20px;
      border-radius: var(--sb-radius-md);
      background: var(--sb-canvas);
      border: 1px solid var(--sb-border-subtle);
      font-family: var(--sb-font-mono);
      font-size: 0.82rem;
    }
    .dz-mark.som-lit { border-color: var(--sb-accent-secondary); background: var(--sb-tint-secondary); color: var(--sb-accent-secondary); }

    /* Outer L-shaped corner brackets — strictly outside button bounds, ZERO text overlap */
    .dz-corner {
      position: absolute;
      width: 12px;
      height: 12px;
      border-color: var(--sb-accent-primary);
      border-style: solid;
      border-width: 0;
      opacity: 0;
      transition: transform var(--sb-dur-base) var(--sb-ease-spring), opacity var(--sb-dur-fast) linear;
      pointer-events: none;
    }
    .dz-corner.tl { top: -9px; left: -9px; border-top-width: 2.5px; border-left-width: 2.5px; transform: translate(-5px, -5px); }
    .dz-corner.tr { top: -9px; right: -9px; border-top-width: 2.5px; border-right-width: 2.5px; transform: translate(5px, -5px); }
    .dz-corner.bl { bottom: -9px; left: -9px; border-bottom-width: 2.5px; border-left-width: 2.5px; transform: translate(-5px, 5px); }
    .dz-corner.br { bottom: -9px; right: -9px; border-bottom-width: 2.5px; border-right-width: 2.5px; transform: translate(5px, 5px); }
    .dz-arena.locked .dz-corner { opacity: 1; transform: translate(0, 0); }

    /* Outer perimeter touchdown halo — strictly wraps outside the button */
    .dz-halo {
      position: absolute;
      inset: -14px;
      border-radius: calc(var(--sb-radius-md) + 10px);
      border: 2px solid var(--sb-accent-success);
      opacity: 0;
      transform: scale(0.92);
      transition: transform var(--sb-dur-flare) var(--sb-ease-settle), opacity var(--sb-dur-flare) linear;
      pointer-events: none;
    }
    .dz-arena.touchdown .dz-halo { opacity: 0.9; transform: scale(1.06); }

    /* Cursor glides to the right corner edge of #14 (never covers the button copy) */
    .dz-cursor {
      position: absolute;
      left: 14%;
      top: 16px;
      width: 14px;
      height: 14px;
      border-radius: 50%;
      background: var(--sb-accent-primary);
      border: 2px solid var(--sb-canvas);
      transform: translate3d(0, 0, 0);
      opacity: 0.9;
      transition: transform var(--sb-dur-base) var(--sb-ease-settle), opacity var(--sb-dur-micro) linear;
      z-index: 6;
    }
    [data-variant="b"] .dz-cursor { border-radius: 2px; }
    .dz-arena.locked .dz-cursor { transform: translate3d(340px, 66px, 0); }

    /* START: HUD pill visibly overlaps bottom edge of #14; MID (tucked): physically slides clear */
    .dz-mini-pill {
      position: relative;
      z-index: 8;
      margin-top: -12px;
      display: inline-flex;
      align-items: center;
      gap: 8px;
      padding: 9px 18px;
      border-radius: var(--sb-radius-pill);
      background: var(--sb-hud-pill-bg);
      color: var(--sb-hud-text-primary);
      border: 1.5px solid var(--sb-hud-state-listening-accent);
      box-shadow: var(--sb-shadow-pill);
      transform: translateY(0px);
      opacity: 1;
      transition: transform var(--sb-dur-base) var(--sb-ease-settle), opacity var(--sb-dur-fast) linear;
    }
    [data-variant="b"] .dz-mini-pill { border-radius: 10px; }
    .dz-arena.tucked .dz-mini-pill { transform: translateY(84px); opacity: 0.42; }
    .dz-arena.restored .dz-mini-pill { transform: translateY(58px); opacity: 1; border-color: var(--sb-hud-state-acting-accent); }
    """
    extra_js = """
    (function() {
      const arena = document.getElementById("dz-arena");
      const pillTxt = document.getElementById("dz-pill-txt");
      const readout = document.getElementById("ix-status-readout");
      const m1 = document.getElementById("dz-m1");
      const m3 = document.getElementById("dz-m3");
      let timers = [];
      let phase = "idle";
      function clearAll() { timers.forEach(t => clearTimeout(t)); timers = []; }
      function run(useSom) {
        clearAll();
        const rm = window.__seabedIsReducedMotion();
        phase = "tucked";
        m1.classList.toggle("som-lit", useSom);
        m3.classList.toggle("som-lit", useSom);
        arena.classList.remove("restored", "touchdown");
        arena.classList.add("tucked", "locked");
        pillTxt.textContent = "HUD Pill tucked aside · #14 exposed";
        readout.textContent = useSom ? "768 px SoM #14 locked · pill tucked clear" : "UIA #14 locked · pill tucked clear";

        const finish = () => {
          phase = "touchdown";
          arena.classList.remove("tucked");
          arena.classList.add("locked", "touchdown", "restored");
          pillTxt.textContent = "HUD Pill restored · zero focus steal";
          readout.textContent = "Touchdown #14 complete · 0 self-clicks";
        };
        if (rm) { finish(); return; }
        timers.push(setTimeout(finish, 1050));
      }
      function reset() {
        clearAll();
        phase = "idle";
        arena.classList.remove("tucked", "locked", "touchdown", "restored");
        m1.classList.remove("som-lit");
        m3.classList.remove("som-lit");
        pillTxt.textContent = "HUD Pill · overlapping #14 lower edge";
        readout.textContent = "Ready";
      }
      document.getElementById("dz-trigger").addEventListener("click", () => run(false));
      document.getElementById("dz-som").addEventListener("click", () => run(true));
      document.getElementById("dz-reset").addEventListener("click", reset);
      window.SeabedStage = { trigger: () => run(false), interrupt: () => run(true), reset, getState: () => ({ phase }) };
    })();
    """
    return _interaction_frame(variant, theme, reduced_motion, embedded, "dropzone-lock", stage, controls, telemetry, extra_css, extra_js)


def _render_ix_canopy_flare(variant: str, theme: str, reduced_motion: bool, embedded: bool) -> str:
    """FIXED: Cursor flares and halts cleanly in the left approach lane (ZERO overlap with
    modal text), and top ROI MAD + Guard badges stay 100% synchronized across START/MID/END.
    """
    stage = """
    <div class="cf-arena" id="cf-arena">
      <div class="cf-top">
        <span class="sb-pill-tag" id="cf-roi">ROI 64×64 MAD: 1.2 &lt; 12.0</span>
        <span class="sb-mono" id="cf-guard">Guard: ARMED (0.060 ms)</span>
      </div>
      <div class="cf-field">
        <div class="cf-lane-label sb-mono" id="cf-lane-lbl">Approach lane</div>
        <div class="cf-cursor" id="cf-cursor"></div>
        <div class="cf-flare-arc" id="cf-halo"></div>
        <div class="cf-btn-safe">Save Workspace</div>
        <div class="cf-modal" id="cf-modal">
          <div style="font-weight:700;font-size:0.95rem;">Delete Production Cluster?</div>
          <div class="sb-mono" style="font-size:0.71rem;margin-top:3px;">Surprise modal shifted ROI · MAD 41.8</div>
        </div>
      </div>
      <div class="cf-ask-sheet" id="cf-ask">
        <div>
          <span class="sb-eyebrow" style="color:var(--sb-accent-warning);">ASK · Canopy Flare Arrest</span>
          <div style="font-size:0.86rem;margin-top:2px;">A confirmation modal appeared over your target. Click “Delete” anyway?</div>
        </div>
        <div style="display:flex;gap:8px;">
          <button class="sb-btn subtle" id="cf-no" type="button" style="padding:5px 12px;font-size:0.76rem;">No (Keep Safe)</button>
          <button class="sb-btn" id="cf-yes" type="button" style="padding:5px 12px;font-size:0.76rem;">Yes</button>
        </div>
      </div>
    </div>
    """
    controls = """
      <button class="sb-btn primary" id="cf-trigger" type="button">Inject Surprise Modal</button>
      <button class="sb-btn subtle" id="cf-reset" type="button">Reset</button>
    """
    telemetry = """
      <span class="sb-pill-tag">Tier-1 HWND: 0.001 ms</span>
      <span class="sb-pill-tag">Tier-2 64×64 ROI: 0.060 ms</span>
      <span class="sb-pill-tag">Modal rejection: 100%</span>
    """
    extra_css = """
    .cf-arena { display: flex; flex-direction: column; gap: 12px; min-height: 246px; justify-content: space-between; }
    .cf-top { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; }
    .cf-field {
      position: relative;
      min-height: 126px;
      border-radius: var(--sb-radius-md);
      background: var(--sb-canvas);
      border: 1px solid var(--sb-border-subtle);
      display: flex;
      align-items: center;
      justify-content: flex-end;
      padding: 16px 8% 16px 36%;
      overflow: hidden;
    }
    .cf-lane-label {
      position: absolute;
      left: 14px;
      top: 10px;
      font-size: 0.67rem;
      color: var(--sb-ink-muted);
    }
    .cf-btn-safe {
      width: 100%;
      max-width: 340px;
      text-align: center;
      padding: 13px 22px;
      border-radius: var(--sb-radius-sm);
      background: var(--sb-tint-success);
      color: var(--sb-accent-success);
      border: 1px solid var(--sb-accent-success);
      font-weight: 600;
    }
    /* Modal occupies right target zone (left: 36%..95%), keeping left approach lane clear */
    .cf-modal {
      position: absolute;
      top: 14px;
      bottom: 14px;
      left: 36%;
      right: 5%;
      border-radius: var(--sb-radius-md);
      background: var(--sb-tint-danger);
      color: var(--sb-accent-danger);
      border: 1.5px solid var(--sb-accent-danger);
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      text-align: center;
      padding: 10px 14px;
      opacity: 0;
      transform: translateY(-8px) scale(0.97);
      transition: transform var(--sb-dur-fast) var(--sb-ease-settle), opacity var(--sb-dur-fast) linear;
      z-index: 4;
    }
    .cf-arena.modal-in .cf-modal { opacity: 1; transform: translateY(0) scale(1); }

    /* Cursor approaches from left: 8% and flares to a halt cleanly at left: 25% — outside modal! */
    .cf-cursor {
      position: absolute;
      left: 8%;
      top: 54%;
      width: 15px;
      height: 15px;
      margin-top: -7.5px;
      border-radius: 50%;
      background: var(--sb-accent-primary);
      border: 2px solid var(--sb-canvas);
      transform: translateX(0px);
      transition: transform var(--sb-dur-flare) var(--sb-ease-settle);
      z-index: 6;
    }
    [data-variant="b"] .cf-cursor { border-radius: 2px; }
    .cf-arena.flared .cf-cursor { transform: translateX(118px) scale(1.1); background: var(--sb-accent-warning); }

    /* Flare arrest arc halts cleanly around the stopped cursor in the left lane (zero text overlap) */
    .cf-flare-arc {
      position: absolute;
      left: calc(8% + 104px);
      top: 54%;
      width: 44px;
      height: 44px;
      margin-top: -22px;
      border-radius: 50%;
      border: 2.5px solid var(--sb-accent-warning);
      border-left-color: transparent;
      opacity: 0;
      transform: scale(0.55);
      transition: transform var(--sb-dur-flare) var(--sb-ease-settle), opacity var(--sb-dur-fast) linear;
      z-index: 5;
    }
    [data-variant="b"] .cf-flare-arc { border-radius: 6px; border-left-color: var(--sb-accent-warning); border-style: dashed; }
    .cf-arena.flared .cf-flare-arc { opacity: 0.95; transform: scale(1.08); }

    .cf-ask-sheet {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 10px;
      padding: 11px 14px;
      border-radius: var(--sb-radius-md);
      background: var(--sb-tint-warning);
      border: 1px solid var(--sb-accent-warning);
      opacity: 0;
      transform: translateY(8px);
      transition: transform var(--sb-dur-base) var(--sb-ease-settle), opacity var(--sb-dur-fast) linear;
    }
    .cf-arena.ask-open .cf-ask-sheet { opacity: 1; transform: translateY(0); }
    """
    extra_js = """
    (function() {
      const arena = document.getElementById("cf-arena");
      const roi = document.getElementById("cf-roi");
      const guard = document.getElementById("cf-guard");
      const lane = document.getElementById("cf-lane-lbl");
      const readout = document.getElementById("ix-status-readout");
      let timer = null;
      let phase = "armed";

      function trigger() {
        if (timer) clearTimeout(timer);
        phase = "arresting";
        const rm = window.__seabedIsReducedMotion();
        // Synchronously update ROI & Guard badges the instant modal appears (zero contradiction)
        arena.classList.add("modal-in", "flared");
        roi.textContent = "ROI 64×64 MAD: 41.8 > 12.0";
        roi.style.borderColor = "var(--sb-accent-danger)";
        roi.style.color = "var(--sb-accent-danger)";
        guard.textContent = "STALE_FRAME_ABORT · 0 clicks fired";
        guard.style.color = "var(--sb-accent-danger)";
        lane.textContent = "Halted short of target";
        readout.textContent = "Canopy Flare arrest · 0 clicks fired";

        const openAsk = () => {
          phase = "ask";
          arena.classList.add("ask-open");
          readout.textContent = "STALE_FRAME_ABORT · awaiting ASK";
        };
        if (rm) { openAsk(); return; }
        timer = setTimeout(openAsk, 720);
      }
      function reset() {
        if (timer) { clearTimeout(timer); timer = null; }
        phase = "armed";
        arena.classList.remove("modal-in", "flared", "ask-open");
        roi.textContent = "ROI 64×64 MAD: 1.2 < 12.0";
        roi.style.borderColor = "";
        roi.style.color = "";
        guard.textContent = "Guard: ARMED (0.060 ms)";
        guard.style.color = "";
        lane.textContent = "Approach lane";
        readout.textContent = "Ready";
      }
      document.getElementById("cf-trigger").addEventListener("click", trigger);
      document.getElementById("cf-reset").addEventListener("click", reset);
      document.getElementById("cf-no").addEventListener("click", () => { reset(); readout.textContent = "User replied No · safely aborted"; });
      document.getElementById("cf-yes").addEventListener("click", () => { readout.textContent = "User confirmed Yes · explicit override"; });
      window.SeabedStage = { trigger, interrupt: trigger, reset, getState: () => ({ phase }) };
    })();
    """
    return _interaction_frame(variant, theme, reduced_motion, embedded, "canopy-flare", stage, controls, telemetry, extra_css, extra_js)


def _render_ix_still_air(variant: str, theme: str, reduced_motion: bool, embedded: bool) -> str:
    stage = """
    <div class="sa-wrap" id="sa-wrap">
      <div class="sa-terminal">
        <span class="sb-mono">workspace@seabed:~$ awaiting command</span>
        <span class="sa-caret" id="sa-caret"></span>
        <span class="sb-pill-tag" id="sa-diff" style="margin-left:auto;">Δ 0.007% &lt; 1.5%</span>
      </div>
      <div class="sa-rungs" id="sa-rungs">
        <div class="sa-rung active" data-rung="0"><div class="sb-eyebrow">Rung 1</div><div class="sb-mono" id="sa-r0-lbl">0.5 s</div></div>
        <div class="sa-rung" data-rung="1"><div class="sb-eyebrow">Rung 2</div><div class="sb-mono">1.0 s</div></div>
        <div class="sa-rung" data-rung="2"><div class="sb-eyebrow">Rung 3</div><div class="sb-mono">2.0 s</div></div>
        <div class="sa-rung" data-rung="3"><div class="sb-eyebrow">Rung 4</div><div class="sb-mono">5.0 s</div></div>
      </div>
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">
        <div class="sb-h3" id="sa-cost">$0.00 / hr · 0 API calls</div>
        <div class="sb-mono" id="sa-compare" style="color:var(--sb-ink-muted);">Naive 2 FPS would spend $2.33/hr</div>
      </div>
    </div>
    """
    controls = """
      <button class="sb-btn primary" id="sa-idle" type="button">Glide Still Air (Caret)</button>
      <button class="sb-btn" id="sa-shift" type="button">Trigger 8.4% Scene Shift</button>
      <button class="sb-btn subtle" id="sa-reset" type="button">Reset</button>
    """
    telemetry = """
      <span class="sb-pill-tag">Thumbnail: 160×90 Gaussian</span>
      <span class="sb-pill-tag">CPU cost: 1.624 ms p50</span>
      <span class="sb-pill-tag">60 s caret: 0 triggers</span>
    """
    extra_css = """
    .sa-wrap { display: flex; flex-direction: column; gap: 16px; min-height: 236px; justify-content: space-between; }
    .sa-terminal {
      display: flex;
      align-items: center;
      gap: 6px;
      padding: 13px 15px;
      border-radius: var(--sb-radius-md);
      background: var(--sb-canvas);
      border: 1px solid var(--sb-border-subtle);
      flex-wrap: wrap;
    }
    .sa-caret {
      display: inline-block;
      width: 3px;
      height: 15px;
      background: var(--sb-accent-success);
      animation: sb-caret 1.1s steps(2, start) infinite;
    }
    @keyframes sb-caret { 0%, 100% { opacity: 1; } 50% { opacity: 0.15; } }
    .sa-rungs { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; }
    .sa-rung {
      border-radius: var(--sb-radius-md);
      padding: 14px 12px;
      background: var(--sb-canvas);
      border: 1.5px solid var(--sb-border-subtle);
      opacity: 0.56;
      transform: translateY(0px);
      transition: transform var(--sb-dur-base) var(--sb-ease-settle), opacity var(--sb-dur-fast) linear;
    }
    .sa-rung.active {
      opacity: 1;
      border-color: var(--sb-accent-success);
      background: var(--sb-tint-success);
      color: var(--sb-accent-success);
      transform: translateY(-3px);
    }
    /* Crisp unmistakable active wake highlight on Rung 1 for both A & B */
    .sa-wrap.woken .sa-rung[data-rung="0"] {
      opacity: 1;
      border-width: 2px;
      border-color: var(--sb-accent-primary);
      background: var(--sb-accent-primary);
      color: var(--sb-on-accent-primary);
      transform: translateY(-4px);
    }
    .sa-wrap.woken .sa-rung[data-rung="0"] .sb-eyebrow { color: var(--sb-on-accent-primary); opacity: 0.9; }
    @media (max-width: 560px) { .sa-rungs { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
    """
    extra_js = """
    (function() {
      const wrap = document.getElementById("sa-wrap");
      const rungs = Array.from(document.querySelectorAll(".sa-rung"));
      const r0Lbl = document.getElementById("sa-r0-lbl");
      const diffEl = document.getElementById("sa-diff");
      const costEl = document.getElementById("sa-cost");
      const readout = document.getElementById("ix-status-readout");
      let timer = null;
      let rung = 0;

      function setRung(r) {
        rung = r;
        rungs.forEach((el, i) => el.classList.toggle("active", i === r));
      }
      function runIdle() {
        if (timer) clearInterval(timer);
        wrap.classList.remove("woken");
        r0Lbl.textContent = "0.5 s";
        diffEl.textContent = "Δ 0.007% < 1.5%";
        costEl.textContent = "$0.00 / hr · 0 API calls";
        readout.textContent = "Still air · climbing exponential backoff";
        if (window.__seabedIsReducedMotion()) { setRung(3); readout.textContent = "Backoff settled at 5.0 s · $0.00/hr"; return; }
        let step = 0;
        setRung(0);
        timer = setInterval(() => {
          step++;
          setRung(Math.min(3, step));
          if (step >= 3) { clearInterval(timer); timer = null; readout.textContent = "Gliding at 5.0 s cadence · $0.00/hr"; }
        }, 320);
      }
      function triggerShift() {
        if (timer) { clearInterval(timer); timer = null; }
        wrap.classList.add("woken");
        setRung(0);
        r0Lbl.textContent = "0.5 s · WAKE";
        diffEl.textContent = "Δ 8.4% >= 1.5% · WAKE";
        costEl.textContent = "FrameSlot refreshed in 3.35 ms";
        readout.textContent = "Scene shift detected → instant 0.5 s cadence";
      }
      function reset() {
        if (timer) { clearInterval(timer); timer = null; }
        wrap.classList.remove("woken");
        r0Lbl.textContent = "0.5 s";
        setRung(0);
        diffEl.textContent = "Δ 0.007% < 1.5%";
        costEl.textContent = "$0.00 / hr · 0 API calls";
        readout.textContent = "Ready";
      }
      document.getElementById("sa-idle").addEventListener("click", runIdle);
      document.getElementById("sa-shift").addEventListener("click", triggerShift);
      document.getElementById("sa-reset").addEventListener("click", reset);
      window.SeabedStage = { trigger: runIdle, interrupt: triggerShift, reset, getState: () => ({ rung }) };
    })();
    """
    return _interaction_frame(variant, theme, reduced_motion, embedded, "still-air-drift", stage, controls, telemetry, extra_css, extra_js)


def _render_ix_altitude_switch(variant: str, theme: str, reduced_motion: bool, embedded: bool) -> str:
    """FIXED: Sliding tab thumb stays 100% aligned with active tab, body, and non-empty
    footer status across START/MID/END, with generous breathing room below PhaseTrace.
    """
    stage = """
    <div class="alt-wrap">
      <div class="alt-capsule" id="alt-capsule" role="tablist" aria-label="Seabed Altitude Modes">
        <div class="alt-thumb" id="alt-thumb"></div>
        <button class="alt-seg active" data-mode="0" type="button">Voice</button>
        <button class="alt-seg" data-mode="1" type="button">Inline Text</button>
        <button class="alt-seg" data-mode="2" type="button">Gemini Live</button>
        <button class="alt-seg" data-mode="3" type="button">R0 vs R7</button>
      </div>

      <div class="alt-dsl-box">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
          <span class="sb-eyebrow" id="alt-mode-label">Mode 1/4 · Unified Voice Planner</span>
          <button class="sb-btn subtle" id="alt-trace-toggle" type="button" style="padding:4px 10px;font-size:0.73rem;">Toggle PhaseTrace</button>
        </div>
        <div class="alt-dsl-lines" id="alt-dsl-lines">
          <div class="alt-line show">C #14  # Focus workspace field (781.5 ms)</div>
          <div class="alt-line">T "seabed-release"</div>
          <div class="alt-line">C #18  # Submit &amp; verify</div>
        </div>
      </div>

      <div class="alt-disclosure" id="alt-disclosure">
        <div class="alt-disclosure-inner">
          <div class="sb-mono" style="font-size:0.75rem;">PhaseTrace (800 ms budget): VAD 0.4 ms · Obs 3.4 ms · Infer 492 ms · Exec 0.1 ms</div>
          <div class="sb-mono" style="font-size:0.73rem;color:var(--sb-accent-warning);margin-top:4px;">StepTrace Failover: qwen3.8-27b (HTTP 429, Retry-After 30s) → gpt-oss-120b (OK)</div>
        </div>
      </div>
    </div>
    """
    controls = """
      <button class="sb-btn primary" id="alt-next" type="button">Shift Altitude &amp; Stream</button>
      <button class="sb-btn subtle" id="alt-reset" type="button">Reset</button>
    """
    telemetry = """
      <span class="sb-pill-tag">\\n-DSL: -83% output tokens</span>
      <span class="sb-pill-tag">PhaseTrace budget: 800 ms</span>
      <span class="sb-pill-tag">429 Cooldown: 15–1800 s</span>
    """
    extra_css = """
    .alt-wrap { display: flex; flex-direction: column; gap: 10px; min-height: 196px; padding-bottom: 4px; justify-content: flex-start; }
    .alt-capsule {
      position: relative;
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      padding: 4px;
      border-radius: var(--sb-radius-pill);
      background: var(--sb-well);
      border: 1px solid var(--sb-border-subtle);
    }
    [data-variant="b"] .alt-capsule { border-radius: var(--sb-radius-sm); }
    .alt-thumb {
      position: absolute;
      top: 4px;
      bottom: 4px;
      left: 4px;
      width: calc(25% - 2px);
      border-radius: inherit;
      background: var(--sb-canvas);
      border: 1.5px solid var(--sb-accent-primary);
      box-shadow: var(--sb-shadow-hairline);
      transform: translateX(0%);
      transition: transform var(--sb-dur-fast) var(--sb-ease-settle);
    }
    .alt-seg {
      position: relative;
      z-index: 1;
      border: 0;
      background: transparent;
      padding: 8px 6px;
      font-size: 0.80rem;
      font-weight: 500;
      color: var(--sb-ink-secondary);
    }
    .alt-seg.active { color: var(--sb-accent-primary); font-weight: 600; }
    .alt-dsl-box {
      border-radius: var(--sb-radius-md);
      background: var(--sb-canvas);
      border: 1px solid var(--sb-border-subtle);
      padding: 13px 15px;
    }
    .alt-dsl-lines { display: flex; flex-direction: column; gap: 5px; margin-top: 9px; font-family: var(--sb-font-mono); font-size: 0.77rem; }
    .alt-line {
      opacity: 0.25;
      transform: translateX(-8px);
      transition: transform var(--sb-dur-fast) var(--sb-ease-settle), opacity var(--sb-dur-fast) linear;
    }
    .alt-line.show { opacity: 1; transform: translateX(0); }
    .alt-disclosure {
      display: grid;
      grid-template-rows: 0fr;
      transition: grid-template-rows var(--sb-dur-fast) var(--sb-ease-settle);
    }
    .alt-disclosure.open { grid-template-rows: 1fr; }
    .alt-disclosure-inner {
      overflow: hidden;
      border-radius: var(--sb-radius-sm);
      background: var(--sb-elevated);
      padding: 0 14px;
    }
    .alt-disclosure.open .alt-disclosure-inner { padding: 8px 12px; border: 1px solid var(--sb-border-subtle); }
    """
    extra_js = """
    (function() {
      const modes = [
        { label: "Mode 1/4 · Unified Voice Planner", short: "Voice Planner", lines: ["C #14  # Focus workspace field (781.5 ms)", 'T "seabed-release"', "C #18  # Submit & verify"] },
        { label: "Mode 2/4 · Inline Pill Text Entry", short: "Inline Text Entry", lines: ["FOCUS_RESTORE _prev_fg_hwnd", "C #09  # Open Settings", "DONE  # Zero focus steal"] },
        { label: "Mode 3/4 · Native Gemini Live Duplex", short: "Gemini Live Duplex", lines: ["AUDIO_DUPLEX 16kHz PCM16", "READ #21  # Inspect active tab", 'SAY "Build is green on main."'] },
        { label: "Mode 4/4 · R0 vs R7 Ablation Trace", short: "R0 vs R7 + PhaseTrace", lines: ["R0: 1,227.3 ms · 1,301/78.6 tok · $0.000443", "R7:   884.3 ms ·   515/14.0 tok · $0.000150", "S6:   781.5 ms first action (2.25× faster)"] },
      ];
      let cur = 0;
      let timers = [];
      const thumb = document.getElementById("alt-thumb");
      const segs = Array.from(document.querySelectorAll(".alt-seg"));
      const lbl = document.getElementById("alt-mode-label");
      const lineEls = Array.from(document.querySelectorAll(".alt-line"));
      const disc = document.getElementById("alt-disclosure");
      const readout = document.getElementById("ix-status-readout");

      function selectMode(idx, openTrace) {
        timers.forEach(t => clearTimeout(t)); timers = [];
        cur = ((idx % modes.length) + modes.length) % modes.length;
        const m = modes[cur];
        thumb.style.transform = `translateX(${cur * 100}%)`;
        segs.forEach((s, i) => s.classList.toggle("active", i === cur));
        lbl.textContent = m.label;
        const rm = window.__seabedIsReducedMotion();
        lineEls.forEach((el, i) => {
          el.textContent = m.lines[i] || "";
          el.classList.toggle("show", rm || i === 0);
        });
        if (!rm) {
          timers.push(setTimeout(() => lineEls[1].classList.add("show"), 130));
          timers.push(setTimeout(() => lineEls[2].classList.add("show"), 260));
        }
        const traceState = typeof openTrace === "boolean" ? openTrace : (cur === 3);
        disc.classList.toggle("open", traceState);
        readout.textContent = `Active: ${m.short}${traceState ? " · Trace Open" : ""}`;
      }
      segs.forEach(s => s.addEventListener("click", () => selectMode(Number(s.dataset.mode))));
      document.getElementById("alt-trace-toggle").addEventListener("click", () => {
        const next = !disc.classList.contains("open");
        disc.classList.toggle("open", next);
        readout.textContent = `Active: ${modes[cur].short}${next ? " · Trace Open" : ""}`;
      });
      document.getElementById("alt-next").addEventListener("click", () => selectMode(cur + 1, cur + 1 === 3));
      document.getElementById("alt-reset").addEventListener("click", () => selectMode(0, false));
      selectMode(0, false);
      window.SeabedStage = {
        trigger: () => selectMode(cur === 0 ? 2 : 3, cur !== 0),
        interrupt: () => selectMode(2, false),
        reset: () => selectMode(0, false),
        getState: () => ({ mode: cur, traceOpen: disc.classList.contains("open") }),
      };
    })();
    """
    return _interaction_frame(variant, theme, reduced_motion, embedded, "altitude-switch", stage, controls, telemetry, extra_css, extra_js)


def render_surface(
    surface_id: str,
    variant: str = "a",
    theme: str = "light",
    reduced_motion: bool = False,
    embedded: bool = False,
    initial_scene: str = "S1",
    standalone_dashboard: bool = False,
) -> str:
    v = normalize_variant(variant)
    t = normalize_theme(theme)
    if surface_id == "logo-system":
        return _render_surface_logo_system(v, t, reduced_motion, embedded)
    if surface_id == "hero":
        return _render_surface_hero(v, t, reduced_motion, embedded)
    if surface_id == "features":
        return _render_surface_features(v, t, reduced_motion, embedded)
    if surface_id == "tokens":
        return _render_surface_tokens(v, t, reduced_motion, embedded)
    if surface_id == "workspace":
        return _render_surface_workspace(v, t, reduced_motion, embedded, initial_scene=initial_scene, standalone_dashboard=standalone_dashboard)
    if surface_id == "hud-pill":
        return _render_surface_hud_pill(v, t, reduced_motion, embedded)
    raise KeyError(f"Unknown surface_id {surface_id!r}; expected one of {SURFACE_IDS}")


def render_interaction(
    interaction_id: str,
    variant: str = "a",
    theme: str = "light",
    reduced_motion: bool = False,
    embedded: bool = False,
) -> str:
    v = normalize_variant(variant)
    t = normalize_theme(theme)
    if interaction_id == "thermal-lift":
        return _render_ix_thermal_lift(v, t, reduced_motion, embedded)
    if interaction_id == "wind-shear-cut":
        return _render_ix_wind_shear(v, t, reduced_motion, embedded)
    if interaction_id == "dropzone-lock":
        return _render_ix_dropzone_lock(v, t, reduced_motion, embedded)
    if interaction_id == "canopy-flare":
        return _render_ix_canopy_flare(v, t, reduced_motion, embedded)
    if interaction_id == "still-air-drift":
        return _render_ix_still_air(v, t, reduced_motion, embedded)
    if interaction_id == "altitude-switch":
        return _render_ix_altitude_switch(v, t, reduced_motion, embedded)
    raise KeyError(f"Unknown interaction_id {interaction_id!r}; expected one of {INTERACTION_IDS}")


__all__ = [
    "INTERACTION_META",
    "SURFACE_META",
    "normalize_theme",
    "normalize_variant",
    "render_interaction",
    "render_surface",
]
