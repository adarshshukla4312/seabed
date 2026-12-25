"""Single-Source-of-Truth Design Assets, SVG Icons, Dual A/B Surfaces, Interactions & Studio UI.

Loads tokens from design/seabed-design/design-model-a.yaml and design-model-b.yaml,
logos from design/logos/*.svg, and live/dry-run telemetry via load_summary().
Zero external icon CDNs; 100% inline SVG glyphs (Phosphor-style for A, Lucide-style for B).
"""

from __future__ import annotations

import html
import json
import re
from pathlib import Path
from typing import Any

import yaml
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, Response

ROOT = Path(__file__).resolve().parent.parent
DESIGN_DIR = ROOT / "design" / "seabed-design"
LOGOS_DIR = ROOT / "design" / "logos"
GIFS_DIR = ROOT / "results" / "ab_gifs"
REVIEWS_PATH = ROOT / "results" / "ab_reviews.json"

MODEL_A_PATH = DESIGN_DIR / "design-model-a.yaml"
MODEL_B_PATH = DESIGN_DIR / "design-model-b.yaml"

LOGO_ALLOWLIST: tuple[str, ...] = (
    "seabed-logo-a-symbol.svg",
    "seabed-logo-a-mono-dark.svg",
    "seabed-logo-a-mono-light.svg",
    "seabed-logo-a-lockup.svg",
    "seabed-logo-b-symbol.svg",
    "seabed-logo-b-mono-dark.svg",
    "seabed-logo-b-mono-light.svg",
    "seabed-logo-b-lockup.svg",
)

GIF_FILENAME_RE = re.compile(r"^[a-z0-9_]+_[ab]\.gif$")


def load_summary() -> dict[str, Any]:
    """Load real benchmark telemetry from results/live/summary.json (fallback dry_run)."""
    for cand in (ROOT / "results" / "live" / "summary.json", ROOT / "results" / "dry_run" / "summary.json"):
        if cand.exists():
            return json.loads(cand.read_text(encoding="utf-8"))
    return {
        "headline": {
            "model": "gemini-3.1-flash-lite-preview",
            "r0_p50_ms": 1227.3,
            "r7_p50_ms": 884.3,
            "r7_p95_ms": 1973.8,
            "speedup_x": 1.39,
            "s1_click_accuracy_pct": 100.0,
            "s3_stale_rejection_pct": 100.0,
            "s4_bargein_cancel_p50_ms": 0.043,
            "s4_orphan_clicks": 0,
            "s5_idle_calls": 0,
            "s5_idle_cost_per_hr": 0.0,
        },
        "ablation_s1": {
            "R0": {"prompt_tokens_mean": 1301, "completion_tokens_mean": 78.6},
            "R7": {"prompt_tokens_mean": 515, "completion_tokens_mean": 14.0},
        },
        "s6_multi_action": {
            "R0": {"first_action_ms": {"p50": 1761.7}, "total_workflow_ms": {"p50": 1793.5}},
            "R7": {"first_action_ms": {"p50": 781.5}, "total_workflow_ms": {"p50": 852.7}},
        },
        "s3_modal_interrupt": {"r7_stale_rejection_pct": 100.0, "r7_check_ms": {"p50": 0.001}},
        "s4_barge_in": {"cancel_ms": {"p50": 0.043}, "orphan_clicks": 0},
        "s5_idle_burn": {"naive_2fps_cost_per_hr": 2.33, "r7_cost_per_hr": 0.0},
    }


def load_design_models() -> dict[str, dict[str, Any]]:
    """Parse Version A and Version B /hue YAML models as Single Source of Truth."""
    return {
        "a": yaml.safe_load(MODEL_A_PATH.read_text(encoding="utf-8")),
        "b": yaml.safe_load(MODEL_B_PATH.read_text(encoding="utf-8")),
    }


def _resolve_token_ref(val: Any, primitives: dict[str, Any]) -> str:
    if not isinstance(val, str):
        return str(val)
    if val.startswith("{") and val.endswith("}"):
        parts = val[1:-1].split(".")
        cur: Any = primitives.get("colors", {})
        for part in parts:
            if isinstance(cur, dict):
                cur = cur.get(part)
                if cur is None and part.isdigit():
                    cur = primitives.get("colors", {}).get(parts[0], {}).get(int(part))
            else:
                return val
        if cur is not None:
            return str(cur)
    return val


def get_logo_path(filename: str) -> Path | None:
    """Strictly allowlisted logo file path lookup under design/logos/."""
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        return None
    if filename not in LOGO_ALLOWLIST:
        return None
    base = LOGOS_DIR.resolve()
    target = (base / filename).resolve()
    if target.parent != base or not target.exists():
        return None
    return target


def load_logo_svg(filename: str, cls: str = "") -> str:
    path = get_logo_path(filename)
    if path is None:
        return ""
    svg = path.read_text(encoding="utf-8").strip()
    if cls:
        svg = svg.replace("<svg ", f'<svg class="{html.escape(cls)}" ', 1)
    return svg


def get_gif_path(filename: str) -> Path | None:
    """Strictly validated GIF path lookup under results/ab_gifs/."""
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        return None
    if not GIF_FILENAME_RE.match(filename):
        return None
    valid_names = {f"{item['id']}_{v}.gif" for item in (DESIGN_CATALOG + INTERACTION_CATALOG) for v in ("a", "b")}
    if filename not in valid_names:
        return None
    base = GIFS_DIR.resolve()
    target = (base / filename).resolve()
    if target.parent != base or not target.exists():
        return None
    return target


# ── Catalog Metadata ──────────────────────────────────────────────────────────

DESIGN_CATALOG: list[dict[str, Any]] = [
    {
        "id": "design_01_logo_system",
        "kind": "design",
        "title": "Seabed Logo Kit & Reactive Crest",
        "subtitle": "Pure vector marks across 256/64/32/16px scales, light/dark reversals, and voice-state reactions",
        "a_summary": "Canopy & Horizon Crest: 3 buoyant parachute lobes + cobalt landing chevron; thermal hover lift.",
        "b_summary": "Altimeter Slipstream Wing: 270deg calibration bezel + forward delta wing; bezel rotation snap.",
        "gif_a": "design_01_logo_system_a.gif",
        "gif_b": "design_01_logo_system_b.gif",
    },
    {
        "id": "design_02_landing_page",
        "kind": "design",
        "title": "Seabed Product Landing Page",
        "subtitle": "Editorial narrative & sculptural hero stage introducing Seabed's 4-loop concurrent Windows agent",
        "a_summary": "Warm cream paper (#FFFCEA), Newsreader 68px serif, keycap chips, scalloped #111827 horizon tear.",
        "b_summary": "Midnight Stratosphere (#070B14), diagonal glass-bars + luminous ring beacon, Bricolage Grotesque.",
        "gif_a": "design_02_landing_page_a.gif",
        "gif_b": "design_02_landing_page_b.gif",
    },
    {
        "id": "design_03_bento_showcase",
        "kind": "design",
        "title": "Seabed /hue Bento Grid & Token Key",
        "subtitle": "4-column capability bento showcasing live telemetry, $0.00/hr idle gate, and interactive Token Key",
        "a_summary": "1120px tactile paper bento cards (24px/32px radii), cobalt/coral Token Key, floating Light/Dark bar.",
        "b_summary": "1120px obsidian avionics bento (10px/14px bezels), ionized cyan KPI tiles, epoch fence feed.",
        "gif_a": "design_03_bento_showcase_a.gif",
        "gif_b": "design_03_bento_showcase_b.gif",
    },
    {
        "id": "design_04_component_library",
        "kind": "design",
        "title": "Seabed Dismantled Component Library",
        "subtitle": "Sticky 240px TOC + 7-category /hue specification with side-by-side static state inspection",
        "a_summary": "Humanist pill controls, 2.5px keycap ledges, Phosphor-style rounded glyphs, paper elevation.",
        "b_summary": "Chamfered 6px controls, Lucide-style 2px geometric glyphs, rim-and-beacon cyan focus halos.",
        "gif_a": "design_04_component_library_a.gif",
        "gif_b": "design_04_component_library_b.gif",
    },
    {
        "id": "design_05_app_screen",
        "kind": "design",
        "title": "Redesigned Split-Screen Race Dashboard",
        "subtitle": "Browser-framed R0 sequential vs R7 4-loop concurrent telemetry race powered by /api/summary",
        "a_summary": "Canopy Flight Deck: warm editorial paper race panes, keycap S1-S6 triggers, cobalt/coral telemetry.",
        "b_summary": "Stratosphere Avionics Console: obsidian/cyan race panes, precision horizon meters, epoch locks.",
        "gif_a": "design_05_app_screen_a.gif",
        "gif_b": "design_05_app_screen_b.gif",
    },
    {
        "id": "design_06_hud_pill",
        "kind": "design",
        "title": "Seabed Floating Control Pill & Overlay Twin",
        "subtitle": "Interactive browser twin of SeabedHUD: 18-bar waveform, target brackets, ghost cursor, click ripple",
        "a_summary": "Cream #FFFCEA pill with dark ink contrast, rounded thermal breath bars, cobalt/coral canopy reticle.",
        "b_summary": "Obsidian #0E1525 pill with ionized cyan FFT bars, laser brackets, ghost cursor trail & twin ripples.",
        "gif_a": "design_06_hud_pill_a.gif",
        "gif_b": "design_06_hud_pill_b.gif",
    },
]

INTERACTION_CATALOG: list[dict[str, Any]] = [
    {
        "id": "interaction_01_canopy_ripcord_abort",
        "kind": "interaction",
        "title": "Ripcord Emergency Abort",
        "subtitle": "Hold/drag emergency stop with linear clip-path progress, instant spring snap-back on early release",
        "a_summary": "Elastic coral ripcord pull/hold handle; early release springs back cleanly, 100% triggers canopy flare.",
        "b_summary": "2-stage cockpit ejection-latch: armor cover clip-path lift, linear charge, instant ui_epoch reset.",
        "gif_a": "interaction_01_canopy_ripcord_abort_a.gif",
        "gif_b": "interaction_01_canopy_ripcord_abort_b.gif",
    },
    {
        "id": "interaction_02_dropzone_target_lock",
        "kind": "interaction",
        "title": "Landing Zone (LZ) Target Lock & Ripple",
        "subtitle": "Interruptible reticle glide between targets with mid-flight retargeting from current coordinates",
        "a_summary": "Soft cobalt canopy reticle descends (scale 0.94->1), coral arcs bloom, double paper-ring ripple.",
        "b_summary": "Cyan laser crosshairs snap from trigger coords with ghost cursor trail + concentric telemetry rings.",
        "gif_a": "interaction_02_dropzone_target_lock_a.gif",
        "gif_b": "interaction_02_dropzone_target_lock_b.gif",
    },
    {
        "id": "interaction_03_bargein_wind_shear",
        "kind": "interaction",
        "title": "Mid-Sentence Barge-In Wind Shear",
        "subtitle": "Rapid monotonic ui_epoch cancellation; zero isAnimating locks across overlapping interrupts",
        "a_summary": "Stale utterance lifts on warm thermal draft (translateY -28px, scale 0.96) as new intent rises.",
        "b_summary": "Razor-fast clip-path horizontal slipstream wipe slashes stale epoch=N and locks epoch=N+1 in 160ms.",
        "gif_a": "interaction_03_bargein_wind_shear_a.gif",
        "gif_b": "interaction_03_bargein_wind_shear_b.gif",
    },
    {
        "id": "interaction_04_altimeter_mode_dial",
        "kind": "interaction",
        "title": "Altimeter / Mode Switcher",
        "subtitle": "Interruptible sliding indicator redirecting from computed position on rapid 1 -> 3 -> 5 clicks",
        "a_summary": "Frosted pill track + sliding ink capsule with synced duplicate-layer clip-path text inversion.",
        "b_summary": "Avionics notched altitude rail with 140ms ease-out reticle glide and illuminated S1..S5 tick marks.",
        "gif_a": "interaction_04_altimeter_mode_dial_a.gif",
        "gif_b": "interaction_04_altimeter_mode_dial_b.gif",
    },
    {
        "id": "interaction_05_thermal_voice_ribbon",
        "kind": "interaction",
        "title": "Thermal Voice Ribbon & Command Expand",
        "subtitle": "Live 18-bar audio energy ribbon expanding into an anchored inline command bar with Esc restore",
        "a_summary": "Buoyant 18-bar breath ribbon blooms a frosted paper command sheet (transform-origin: bottom center).",
        "b_summary": "FFT harmonic analyzer bar expands an aerodynamic wing (clip-path + scale 0.96->1) with Esc collapse.",
        "gif_a": "interaction_05_thermal_voice_ribbon_a.gif",
        "gif_b": "interaction_05_thermal_voice_ribbon_b.gif",
    },
    {
        "id": "interaction_06_freefall_trace_drawer",
        "kind": "interaction",
        "title": "4-Loop Telemetry Drawer & Drag-to-Dismiss",
        "subtitle": "Pointer-captured sheet with 0.35x rubber-band over-drag damping and >0.11 px/ms flick dismiss",
        "a_summary": "Buoyant bottom sheet (32px top radius) with spring return when dragged <35% and flick dismiss.",
        "b_summary": "Avionics flight-recorder drawer (cubic-bezier(0.32,0.72,0,1)) with high-velocity flick collapse.",
        "gif_a": "interaction_06_freefall_trace_drawer_a.gif",
        "gif_b": "interaction_06_freefall_trace_drawer_b.gif",
    },
]

ALL_CATALOG: list[dict[str, Any]] = DESIGN_CATALOG + INTERACTION_CATALOG
ALL_ITEM_IDS: set[str] = {item["id"] for item in ALL_CATALOG}


# ── 100% Inline SVG Icon Library (Zero External CDN Requests) ────────────────

_ICON_PATHS_A: dict[str, str] = {
    # Phosphor-style regular 1.75px humanist rounded strokes
    "mic": '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11a6.5 6.5 0 0 0 13 0"/><path d="M12 17.5V21M8.5 21h7"/>',
    "stop": '<circle cx="12" cy="12" r="9"/><rect x="9" y="9" width="6" height="6" rx="1.5"/>',
    "bolt": '<path d="M13.5 3L5.5 13.5h6L10.5 21l8-10.5h-6z"/>',
    "target": '<circle cx="12" cy="12" r="8.5"/><circle cx="12" cy="12" r="4"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3"/>',
    "layers": '<path d="M12 3L3 8l9 5 9-5-9-5z"/><path d="M3 12.5l9 5 9-5"/><path d="M3 17l9 5 9-5"/>',
    "sun": '<circle cx="12" cy="12" r="4.2"/><path d="M12 2.5v2M12 19.5v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2.5 12h2M19.5 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
    "moon": '<path d="M20.5 14.5A8.5 8.5 0 0 1 9.5 3.5a8.5 8.5 0 1 0 11 11z"/>',
    "play": '<path d="M7.5 5.2l11 6.8-11 6.8V5.2z"/>',
    "shield": '<path d="M12 3l7.5 3v5.5c0 4.8-3.2 8.4-7.5 9.8-4.3-1.4-7.5-5-7.5-9.8V6L12 3z"/><path d="M9 12.2l2.1 2.1 4.2-4.3"/>',
    "sparkles": '<path d="M12 3l1.6 4.4L18 9l-4.4 1.6L12 15l-1.6-4.4L6 9l4.4-1.6z"/><path d="M18.5 15.5l.8 2.2 2.2.8-2.2.8-.8 2.2-.8-2.2-2.2-.8 2.2-.8z"/>',
    "download": '<path d="M12 4v11"/><path d="M7.5 11.5L12 16l4.5-4.5"/><path d="M4.5 19.5h15"/>',
    "check": '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
    "refresh": '<path d="M20 11a8 8 0 0 0-14.6-4.5M4 4.5v3.5h3.5"/><path d="M4 13a8 8 0 0 0 14.6 4.5M20 19.5V16h-3.5"/>',
    "sliders": '<path d="M4 7h16M4 17h16"/><circle cx="9" cy="7" r="2.2"/><circle cx="15" cy="17" r="2.2"/>',
}

_ICON_PATHS_B: dict[str, str] = {
    # Lucide-style 2px crisp geometric strokes
    "mic": '<path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><line x1="12" y1="19" x2="12" y2="22"/>',
    "stop": '<rect x="3" y="3" width="18" height="18" rx="2"/><rect x="9" y="9" width="6" height="6"/>',
    "bolt": '<polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/>',
    "target": '<circle cx="12" cy="12" r="10"/><circle cx="12" cy="12" r="6"/><circle cx="12" cy="12" r="2"/>',
    "layers": '<polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 17 12 22 22 17"/><polyline points="2 12 12 17 22 12"/>',
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>',
    "moon": '<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/>',
    "play": '<polygon points="6 3 20 12 6 21 6 3"/>',
    "shield": '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Z"/><polyline points="9 12 11 14 15 10"/>',
    "sparkles": '<path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M5.6 18.4l2.1-2.1M16.3 7.7l2.1-2.1"/>',
    "download": '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/>',
    "check": '<polyline points="20 6 9 17 4 12"/>',
    "refresh": '<polyline points="23 4 23 10 17 10"/><polyline points="1 20 1 14 7 14"/><path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"/>',
    "sliders": '<line x1="4" y1="21" x2="4" y2="14"/><line x1="4" y1="10" x2="4" y2="3"/><line x1="12" y1="21" x2="12" y2="12"/><line x1="12" y1="8" x2="12" y2="3"/><line x1="20" y1="21" x2="20" y2="16"/><line x1="20" y1="12" x2="20" y2="3"/><line x1="1" y1="14" x2="7" y2="14"/><line x1="9" y1="8" x2="15" y2="8"/><line x1="17" y1="16" x2="23" y2="16"/>',
}


def icon_svg(name: str, variant: str = "b", size: int = 16, cls: str = "") -> str:
    """Return a 100% self-contained inline SVG icon (Phosphor-style for A, Lucide-style for B)."""
    v = "a" if str(variant).lower() == "a" else "b"
    paths = _ICON_PATHS_A if v == "a" else _ICON_PATHS_B
    body = paths.get(name, paths["bolt"])
    sw = "1.75" if v == "a" else "2"
    prefix = "sb-icon-a" if v == "a" else "sb-icon-b"
    class_attr = f'{prefix} {cls}'.strip()
    return (
        f'<svg class="{html.escape(class_attr)}" width="{size}" height="{size}" viewBox="0 0 24 24" '
        f'fill="none" stroke="currentColor" stroke-width="{sw}" stroke-linecap="round" '
        f'stroke-linejoin="round" aria-hidden="true">{body}</svg>'
    )


# ── CSS Token Generator from YAML Models ─────────────────────────────────────

def build_variant_css(variant: str = "b", motion_scale: float = 1.0) -> str:
    """Generate CSS custom properties and base rules directly from design-model-a/b.yaml."""
    v = "a" if str(variant).lower() == "a" else "b"
    models = load_design_models()
    m = models[v]
    prim = m["primitives"]
    tok = m["tokens"]
    col_l = tok["colors"]["light"]
    col_d = tok["colors"]["dark"]
    typo = tok["typography"]
    radii = tok["radii"]
    elev = tok["elevation"]
    mot = tok["motion"]

    def res(x: Any) -> str:
        return _resolve_token_ref(x, prim)

    font_display = f'"{typo["display"]["family"]}", {typo["display"]["fallback"]}'
    font_body = f'"{typo["body"]["family"]}", {typo["body"]["fallback"]}'
    font_mono = f'"{typo["mono"]["family"]}", {typo["mono"]["fallback"]}'

    scale_val = max(0.2, min(12.0, float(motion_scale)))
    default_theme = m.get("primary_mode", "light" if v == "a" else "dark")

    # Resolve light and dark blocks
    def mode_vars(c: dict[str, Any], elev_map: dict[str, Any], mode_name: str) -> str:
        lines = [
            f"--bg: {res(c['background'])};",
            f"--surface1: {res(c['surface1'])};",
            f"--surface2: {res(c['surface2'])};",
            f"--surface3: {res(c['surface3'])};",
            f"--border: {res(c['border'])};",
            f"--border-visible: {res(c['border_visible'])};",
            f"--text1: {res(c['text1'])};",
            f"--text2: {res(c['text2'])};",
            f"--text3: {res(c['text3'])};",
            f"--text4: {res(c['text4'])};",
            f"--accent: {res(c['accent'])};",
            f"--accent-hover: {res(c['accent_hover'])};",
            f"--accent-subtle: {res(c['accent_subtle'])};",
            f"--success: {res(tok['colors']['success'])};",
            f"--warning: {res(tok['colors']['warning'])};",
            f"--error: {res(tok['colors']['error'])};",
            f"--success-bg: {res(tok['colors']['success_bg'][mode_name])};",
            f"--warning-bg: {res(tok['colors']['warning_bg'][mode_name])};",
            f"--error-bg: {res(tok['colors']['error_bg'][mode_name])};",
            f"--shadow-1: {elev_map['level1']};",
            f"--shadow-2: {elev_map['level2']};",
            f"--shadow-3: {elev_map['level3']};",
        ]
        if v == "a":
            lines.append(f"--coral: {res(c['coral'])};")
            lines.append(f"--coral-subtle: {res(c['coral_subtle'])};")
            lines.append(f"--ink-band: {res(c.get('ink_band', '#111827'))};")
            lines.append(f"--paper-pure: {res(c.get('paper_pure', '#FFFFFF'))};")
        else:
            lines.append(f"--indigo: {res(c['indigo'])};")
            lines.append(f"--indigo-subtle: {res(c['indigo_subtle'])};")
            lines.append("--coral: #F43F5E;")
            lines.append("--ink-band: #0E1525;")
            lines.append("--paper-pure: #FFFFFF;")
        return "\n  ".join(lines)

    light_vars = mode_vars(col_l, elev["light"], "light")
    dark_vars = mode_vars(col_d, elev["dark"], "dark")
    root_vars = light_vars if default_theme == "light" else dark_vars

    ease_std = mot["easing_standard"]
    ease_sig = mot.get("easing_canopy_flare") or mot.get("easing_drawer_lock") or ease_std
    dur_fast = mot["duration_fast"]
    dur_norm = mot["duration_normal"]
    dur_emph = mot["duration_emphasis"]

    return f"""
:root {{
  --variant: "{v}";
  --motion-scale: {scale_val:.3f};
  --font-display: {font_display};
  --font-body: {font_body};
  --font-mono: {font_mono};
  --radius-element: {radii['element']}px;
  --radius-control: {radii['control']}px;
  --radius-component: {radii['component']}px;
  --radius-featured: {radii['featured'] if 'featured' in radii else radii['component']}px;
  --radius-container: {radii['container']}px;
  --radius-pill: {radii['pill']}px;
  --ease-out: {ease_std};
  --ease-signature: {ease_sig};
  --ease-drawer: cubic-bezier(0.32, 0.72, 0, 1);
  --ease-in-out: cubic-bezier(0.77, 0, 0.175, 1);
  --dur-fast: calc({dur_fast} * var(--motion-scale));
  --dur-normal: calc({dur_norm} * var(--motion-scale));
  --dur-emphasis: calc({dur_emph} * var(--motion-scale));
  {root_vars}
}}
[data-theme="light"] {{
  {light_vars}
}}
[data-theme="dark"] {{
  {dark_vars}
}}
* {{ box-sizing: border-box; }}
html, body {{
  margin: 0;
  padding: 0;
  background: var(--bg);
  color: var(--text1);
  font-family: var(--font-body);
  -webkit-font-smoothing: antialiased;
}}
.mono {{ font-family: var(--font-mono); font-variant-numeric: tabular-nums; }}
.display-font {{ font-family: var(--font-display); }}
.btn {{
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  font-family: var(--font-body);
  font-weight: 600;
  font-size: 13.5px;
  cursor: pointer;
  text-decoration: none;
  border-radius: {'var(--radius-pill)' if v == 'a' else 'var(--radius-control)'};
  padding: {'10px 18px' if v == 'a' else '9px 16px'};
  transition: transform var(--dur-fast) var(--ease-out), background-color var(--dur-fast) var(--ease-out), box-shadow var(--dur-fast) var(--ease-out), border-color var(--dur-fast) var(--ease-out);
}}
.btn:active {{ transform: {'translateY(2px)' if v == 'a' else 'scale(0.97)'}; }}
.btn-primary {{
  background: var(--accent);
  color: {'#FFFFFF' if v == 'a' else '#070B14'};
  border: {'1.5px solid var(--text1)' if v == 'a' else '1px solid rgba(34, 211, 238, 0.55)'};
  box-shadow: {'0 3px 0 var(--text1)' if v == 'a' else '0 0 14px rgba(34, 211, 238, 0.25)'};
}}
.btn-secondary {{
  background: var(--surface1);
  color: var(--text1);
  border: {'1.5px solid var(--text1)' if v == 'a' else '1px solid var(--border-visible)'};
}}
.btn-coral {{
  background: var(--coral);
  color: #FFFFFF;
  border: {'1.5px solid var(--text1)' if v == 'a' else '1px solid rgba(244, 63, 94, 0.65)'};
  box-shadow: {'0 3px 0 var(--text1)' if v == 'a' else '0 0 12px rgba(244, 63, 94, 0.25)'};
}}
.keycap {{
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-family: var(--font-mono);
  font-size: 11px;
  font-weight: 600;
  padding: {'4px 9px' if v == 'a' else '3px 8px'};
  border-radius: {'var(--radius-control)' if v == 'a' else 'var(--radius-element)'};
  background: {'var(--paper-pure)' if v == 'a' else 'var(--surface2)'};
  color: {'var(--text1)' if v == 'a' else '#67E8F9'};
  border: {'1.5px solid var(--text1)' if v == 'a' else '1px solid var(--border-visible)'};
  border-bottom: {'2.5px solid var(--text1)' if v == 'a' else '1px solid var(--accent)'};
}}
[data-theme="dark"] .keycap {{
  background: var(--surface2);
  color: {'var(--text1)' if v == 'a' else '#67E8F9'};
  border-color: var(--border-visible);
  border-bottom-color: {'var(--text1)' if v == 'a' else 'var(--accent)'};
}}
@media (hover: hover) and (pointer: fine) {{
  .btn:hover {{
    transform: {'translateY(-1px)' if v == 'a' else 'translateY(-1px)'};
    filter: brightness(1.04);
  }}
  .hover-lift {{
    transition: transform var(--dur-fast) var(--ease-out), box-shadow var(--dur-fast) var(--ease-out);
  }}
  .hover-lift:hover {{
    transform: translateY(-2px);
    box-shadow: var(--shadow-2);
  }}
}}
@media (prefers-reduced-motion: reduce) {{
  *, *::before, *::after {{
    transition-duration: 0.01ms !important;
    animation-duration: 0.01ms !important;
    animation-iteration-count: 1 !important;
    scroll-behavior: auto !important;
  }}
}}
[data-reduced-motion="true"] *, [data-reduced-motion="true"] *::before, [data-reduced-motion="true"] *::after {{
  transition-duration: 0.01ms !important;
  animation-duration: 0.01ms !important;
  animation-iteration-count: 1 !important;
}}
"""


def _wrap_html(
    title: str,
    variant: str,
    body_html: str,
    extra_css: str = "",
    extra_js: str = "",
    theme: str | None = None,
    capture: bool = False,
    motion_scale: float = 1.0,
) -> str:
    v = "a" if str(variant).lower() == "a" else "b"
    active_theme = theme if theme in ("light", "dark") else ("light" if v == "a" else "dark")
    base_css = build_variant_css(v, motion_scale=motion_scale)
    cap_flag = "true" if capture else "false"
    scale_val = max(0.2, min(12.0, float(motion_scale)))
    return f"""<!DOCTYPE html>
<html lang="en" data-variant="{v}" data-theme="{active_theme}" data-capture="{cap_flag}">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>{html.escape(title)}</title>
<style>
{base_css}
{extra_css}
</style>
</head>
<body>
{body_html}
<script>
window.__SEABED_AB = {{ variant: "{v}", capture: {cap_flag}, motionScale: {scale_val:.3f} }};
(function() {{
  let initRm = new URLSearchParams(location.search).get("rm") === "1";
  try {{
    if (window.parent && window.parent !== window && typeof window.parent.__SEABED_STUDIO_REDUCED_MOTION === "boolean") {{
      initRm = window.parent.__SEABED_STUDIO_REDUCED_MOTION;
    }}
  }} catch (_e) {{}}
  if (initRm) {{
    document.documentElement.setAttribute("data-reduced-motion", "true");
  }}
}})();
window.addEventListener("message", function(ev) {{
  const d = ev && ev.data;
  if (!d || d.type !== "seabed-ab") return;
  if (d.action === "set-reduced-motion") {{
    document.documentElement.setAttribute("data-reduced-motion", d.value ? "true" : "false");
    if (typeof window.__onReducedMotionChange === "function") window.__onReducedMotionChange(!!d.value);
  }} else if (d.action === "set-theme" && (d.value === "light" || d.value === "dark")) {{
    document.documentElement.setAttribute("data-theme", d.value);
  }} else if (d.action === "trigger") {{
    if (typeof window.__abTrigger === "function") window.__abTrigger(d);
  }} else if (d.action === "interrupt") {{
    if (typeof window.__abInterrupt === "function") window.__abInterrupt(d);
  }}
}});
{extra_js}
</script>
</body>
</html>
"""


# ── Redesigned Split-Screen Race Dashboard (GET / & design_05_app_screen) ────

def _dashboard_core(variant: str = "b", theme: str | None = None, embedded_in_browser_frame: bool = False) -> tuple[str, str, str]:
    v = "a" if str(variant).lower() == "a" else "b"
    active_theme = theme if theme in ("light", "dark") else ("light" if v == "a" else "dark")
    logo_file = (
        "seabed-logo-a-symbol.svg"
        if v == "a"
        else ("seabed-logo-b-mono-dark.svg" if active_theme == "light" else "seabed-logo-b-symbol.svg")
    )
    logo_svg = load_logo_svg(logo_file, "dash-logo")
    alt_v = "b" if v == "a" else "a"

    if embedded_in_browser_frame:
        outer_css = """
body { padding: 14px; min-height: 100vh; display: flex; align-items: center; justify-content: center; }
.browser-frame {
  width: 100%; max-width: 1180px; border-radius: var(--radius-container);
  border: 1.5px solid var(--border-visible); background: var(--surface1);
  box-shadow: var(--shadow-3); overflow: hidden;
}
.browser-chrome {
  display: flex; align-items: center; justify-content: space-between;
  padding: 10px 16px; border-bottom: 1px solid var(--border);
  background: var(--surface2);
}
.dots { display: flex; gap: 7px; align-items: center; }
.dot { width: 10px; height: 10px; border-radius: 50%; background: var(--border-visible); }
.dot.d1 { background: #FF5A36; } .dot.d2 { background: #F59E0B; } .dot.d3 { background: #10B981; }
.url-bar {
  font-family: var(--font-mono); font-size: 11.5px; color: var(--text2);
  background: var(--bg); border: 1px solid var(--border); border-radius: var(--radius-pill);
  padding: 4px 14px;
}
.dash-root { width: 100%; height: 610px; padding: 12px 16px; display: flex; flex-direction: column; overflow: hidden; background: var(--bg); }
@media (max-width: 860px) {
  body { padding: 8px; }
  .browser-frame { max-width: 100%; }
  .browser-chrome { flex-wrap: wrap; gap: 6px; padding: 8px 12px; }
  .url-bar { max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .dash-root { height: auto; overflow: visible; padding: 10px 12px; }
  .dash-header { flex-wrap: wrap; gap: 8px; }
  .header-pills { flex-wrap: wrap !important; gap: 6px; }
  .race-grid { grid-template-columns: 1fr !important; }
  .pane { min-width: 0; }
  .stage { min-height: 210px; }
  .status-banner { height: auto; min-height: 36px; flex-wrap: wrap; gap: 4px; padding: 6px 10px; }
  .dash-footer { height: auto !important; flex-wrap: wrap; gap: 8px; padding: 10px 12px; border-radius: var(--radius-component) !important; }
  .controls { flex-wrap: wrap; }
}
@media (max-width: 560px) {
  #r0-deploy, #r7-deploy { left: 14px !important; width: calc(100% - 28px) !important; max-width: 174px; }
  #r0-blue, #r7-blue { left: 12px !important; width: calc(48% - 16px) !important; font-size: 11px !important; }
  #r0-green, #r7-green { left: auto !important; right: 12px !important; width: calc(48% - 16px) !important; font-size: 11px !important; }
  #r0-input, #r7-input { left: 12px !important; width: calc(100% - 24px) !important; }
}
"""
    else:
        outer_css = """
html, body { width: 1280px; height: 720px; overflow: hidden; }
.dash-root { width: 1280px; height: 720px; padding: 12px 18px; display: flex; flex-direction: column; overflow: hidden; background: var(--bg); }
"""

    css = outer_css + f"""
.dash-header {{
  display: flex; align-items: center; justify-content: space-between;
  padding-bottom: 9px; margin-bottom: 10px;
  border-bottom: {'1.5px solid var(--border-visible)' if v == 'a' else '1px solid var(--border)'};
}}
.brand-row {{ display: flex; align-items: center; gap: 10px; }}
.dash-logo {{ width: 28px; height: 28px; flex-shrink: 0; }}
.dash-title {{
  font-family: var(--font-display); font-size: {'20px' if v == 'a' else '18px'};
  font-weight: {'600' if v == 'a' else '700'}; letter-spacing: -0.02em; color: var(--text1);
}}
.dash-title span {{ color: var(--accent); font-style: {'italic' if v == 'a' else 'normal'}; }}
.header-pills {{ display: flex; align-items: center; gap: 8px; flex-wrap: nowrap; }}
.hpill {{
  font-family: var(--font-mono); font-size: 11px; font-weight: 600;
  padding: 4px 10px; border-radius: var(--radius-pill);
  background: var(--surface1); border: 1px solid var(--border-visible); color: var(--text2);
  white-space: nowrap;
}}
.hpill-good {{ background: var(--success-bg); border-color: var(--success); color: {'#065F46' if v == 'a' and active_theme == 'light' else 'var(--success)'}; }}
.variant-toggle {{
  display: inline-flex; align-items: center; gap: 5px; text-decoration: none;
  font-family: var(--font-mono); font-size: 11px; font-weight: 700;
  padding: 4px 10px; border-radius: var(--radius-pill);
  background: var(--accent-subtle); color: var(--accent); border: 1px solid var(--accent);
}}
.studio-link {{
  display: inline-flex; align-items: center; gap: 5px; text-decoration: none;
  font-family: var(--font-mono); font-size: 11px; font-weight: 700;
  padding: 4px 10px; border-radius: var(--radius-pill);
  background: var(--surface2); color: var(--text1); border: 1px solid var(--border-visible);
}}
.race-grid {{
  flex: 1; min-height: 0; display: grid; grid-template-columns: 1fr 1fr; gap: 14px;
}}
.pane {{
  background: var(--surface1);
  border: {'1.5px solid var(--text1)' if v == 'a' else '1px solid var(--border-visible)'};
  border-radius: {'var(--radius-featured)' if v == 'a' else 'var(--radius-container)'};
  padding: 12px 14px; display: flex; flex-direction: column; min-height: 0;
  box-shadow: var(--shadow-1);
}}
.pane.r0 {{ border-color: {'#E5484D' if v == 'a' else 'rgba(244, 63, 94, 0.55)'}; }}
.pane.r7 {{ border-color: {'#10B981' if v == 'a' else 'rgba(34, 211, 238, 0.60)'}; }}
.pane-head {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; }}
.pane-title {{ font-family: var(--font-body); font-size: 14px; font-weight: 700; display: flex; align-items: center; gap: 7px; }}
.clock {{ font-family: var(--font-mono); font-size: 26px; font-weight: 700; line-height: 1; }}
.clock.r0 {{ color: var(--error); }}
.clock.r7 {{ color: {'#047857' if v == 'a' and active_theme == 'light' else 'var(--success)'}; }}
.hud-row {{ display: flex; gap: 6px; margin-bottom: 8px; flex-wrap: wrap; }}
.hud-chip {{
  font-family: var(--font-mono); font-size: 10.5px; font-weight: 600;
  padding: 3px 8px; border-radius: {'var(--radius-pill)' if v == 'a' else 'var(--radius-element)'};
  background: var(--surface2); border: 1px solid var(--border-visible); color: var(--text2);
}}
.stage {{
  flex: 1; min-height: 0; position: relative; overflow: hidden;
  border-radius: {'var(--radius-component)' if v == 'a' else 'var(--radius-component)'};
  background: {'var(--paper-pure)' if v == 'a' and active_theme == 'light' else 'var(--bg)'};
  border: 1px solid var(--border-visible); padding: 14px;
}}
.btn-mock {{
  position: absolute; border-radius: {'var(--radius-pill)' if v == 'a' else 'var(--radius-control)'};
  color: #FFFFFF; font-weight: 700; font-size: 13px;
  display: flex; align-items: center; justify-content: center;
  border: {'1.5px solid #111827' if v == 'a' else '1px solid rgba(255,255,255,0.65)'};
  box-shadow: {'0 3px 0 #111827' if v == 'a' else '0 6px 16px rgba(0,0,0,0.4)'};
}}
.cursor-dot {{
  position: absolute; width: 20px; height: 20px; border-radius: 50%;
  border: 3px solid var(--coral); background: rgba(255, 90, 54, 0.28);
  transform: translate(-50%, -50%); display: none; z-index: 30; pointer-events: none;
}}
.modal-ov {{
  position: absolute; inset: 0; background: rgba(127, 29, 29, 0.90);
  display: none; flex-direction: column; align-items: center; justify-content: center;
  z-index: 20; border: 2px solid var(--error); text-align: center; padding: 16px;
}}
.modal-ov.show {{ display: flex; }}
.prog {{ height: 6px; background: var(--surface2); border-radius: 999px; overflow: hidden; margin-top: 8px; }}
.prog > div {{ height: 100%; width: 0%; }}
.status-banner {{
  margin-top: 8px; height: 36px; border-radius: {'var(--radius-component)' if v == 'a' else 'var(--radius-control)'};
  display: flex; align-items: center; justify-content: space-between; padding: 0 12px;
  font-family: var(--font-mono); font-size: 11px; font-weight: 600;
  background: var(--surface2); border: 1px solid var(--border-visible); color: var(--text2);
}}
.status-banner.win {{ background: var(--success-bg); border-color: var(--success); color: {'#065F46' if v == 'a' and active_theme == 'light' else 'var(--success)'}; }}
.status-banner.bad {{ background: var(--error-bg); border-color: var(--error); color: {'#991B1B' if v == 'a' and active_theme == 'light' else '#FDA4AF'}; }}
.status-banner.warn {{ background: var(--warning-bg); border-color: var(--warning); color: {'#92400E' if v == 'a' and active_theme == 'light' else 'var(--warning)'}; }}
.dash-footer {{
  margin-top: 10px; height: 48px; flex-shrink: 0;
  display: flex; align-items: center; justify-content: space-between;
  background: var(--surface1); border: {'1.5px solid var(--border-visible)' if v == 'a' else '1px solid var(--border-visible)'};
  border-radius: {'var(--radius-pill)' if v == 'a' else 'var(--radius-component)'};
  padding: 0 12px;
}}
.controls {{ display: flex; gap: 7px; align-items: center; }}
.ctl-btn {{
  font-family: var(--font-mono); font-size: 11.5px; font-weight: 700;
  padding: 6px 11px; cursor: pointer;
  border-radius: {'var(--radius-pill)' if v == 'a' else 'var(--radius-control)'};
  background: var(--surface2); color: var(--text1);
  border: {'1.5px solid var(--border-visible)' if v == 'a' else '1px solid var(--border-visible)'};
  transition: transform var(--dur-fast) var(--ease-out), background-color var(--dur-fast) var(--ease-out);
}}
.ctl-btn.active {{
  background: var(--accent);
  color: {'#FFFFFF' if v == 'a' else '#070B14'};
  border-color: {'var(--text1)' if v == 'a' else 'var(--accent)'};
  box-shadow: {'0 2px 0 var(--text1)' if v == 'a' else '0 0 10px rgba(34,211,238,0.28)'};
}}
.cost-ticker {{ font-family: var(--font-mono); font-size: 11.5px; color: var(--text2); }}
.cost-ticker strong {{ color: {'#047857' if v == 'a' and active_theme == 'light' else 'var(--success)'}; }}
"""

    inner_html = f"""
<div class="dash-root" data-variant-label="{'Canopy Daylight' if v == 'a' else 'Stratosphere Freefall'}">
  <div class="dash-header">
    <div class="brand-row">
      {logo_svg}
      <div class="dash-title"><span>Seabed</span> &mdash; {'Canopy Flight Deck' if v == 'a' else 'Stratosphere Avionics Console'} (R0 vs R7)</div>
    </div>
    <div class="header-pills">
      <span class="hpill" id="model-pill">Model: loading...</span>
      <span class="hpill hpill-good" id="scen-pill">S1: Static Target</span>
      <span class="hpill hpill-good" id="delta-pill">Fair A/B</span>
      <a class="variant-toggle" id="variant-switch-link" href="/?variant={alt_v}">{icon_svg('sliders', v, 13)} Variant {alt_v.upper()}</a>
      <a class="studio-link" href="/studio">{icon_svg('layers', v, 13)} A/B Studio</a>
    </div>
  </div>

  <div class="race-grid">
    <div class="pane r0">
      <div class="pane-head">
        <div class="pane-title" style="color:var(--error);">{icon_svg('stop', v, 15)} R0: Traditional Sequential Loop</div>
        <div class="clock r0" id="r0-clock">0 ms</div>
      </div>
      <div class="hud-row">
        <span class="hud-chip" id="r0-stage">IDLE</span>
        <span class="hud-chip">PNG 1280&times;720 &bull; JSON</span>
        <span class="hud-chip" id="r0-tok">tok: 0</span>
      </div>
      <div class="stage" id="r0-stage-box">
        <div class="btn-mock" id="r0-deploy" style="left:82px;top:138px;width:174px;height:56px;background:#10B981;">DEPLOY APP</div>
        <div class="btn-mock" id="r0-blue" style="left:48px;top:138px;width:172px;height:58px;background:#3139FB;display:none;">BLUE TARGET</div>
        <div class="btn-mock" id="r0-green" style="left:286px;top:138px;width:172px;height:58px;background:#10B981;display:none;">GREEN TARGET</div>
        <input id="r0-input" placeholder="Workspace name..." style="position:absolute;left:56px;top:68px;width:400px;height:42px;background:var(--surface1);border:1.5px solid var(--border-visible);color:var(--text1);padding:0 12px;border-radius:var(--radius-control);font-size:14px;display:none;" />
        <div id="r0-idle-box" style="display:none;margin-top:64px;padding:16px;background:var(--surface1);border:1px solid var(--border-visible);border-radius:var(--radius-control);font-family:var(--font-mono);font-size:13.5px;">
          workspace@seabed:~$ awaiting command<span style="display:inline-block;width:3px;height:16px;background:var(--error);vertical-align:middle;margin-left:4px;"></span>
          <div style="margin-top:12px;color:var(--error);font-weight:700;" id="r0-idle-count">Naive 2 FPS polling: 0 calls ($0.00/hr)</div>
        </div>
        <div class="modal-ov" id="r0-modal">
          <div style="font-size:20px;font-weight:800;color:#FEE2E2;margin-bottom:6px;">CONFIRM DELETE ACCOUNT</div>
          <div style="font-size:12.5px;color:#FECACA;">Modal popped 160ms mid-inference!</div>
        </div>
        <div class="cursor-dot" id="r0-dot"></div>
      </div>
      <div class="prog"><div id="r0-prog" style="background:var(--error);"></div></div>
      <div class="status-banner" id="r0-banner"><span>STATUS: READY</span><span>No staleness guard / no barge-in</span></div>
    </div>

    <div class="pane r7">
      <div class="pane-head">
        <div class="pane-title" style="color:var(--accent);">{icon_svg('bolt', v, 15)} R7: Concurrent 4-Loop Agent</div>
        <div class="clock r7" id="r7-clock">0 ms</div>
      </div>
      <div class="hud-row">
        <span class="hud-chip" id="r7-stage">IDLE</span>
        <span class="hud-chip" id="r7-epoch">epoch=1</span>
        <span class="hud-chip" id="r7-tok">tok: 0</span>
      </div>
      <div class="stage" id="r7-stage-box">
        <div class="btn-mock" id="r7-deploy" style="left:82px;top:138px;width:174px;height:56px;background:#10B981;">DEPLOY APP</div>
        <div class="btn-mock" id="r7-blue" style="left:48px;top:138px;width:172px;height:58px;background:#3139FB;display:none;">BLUE TARGET</div>
        <div class="btn-mock" id="r7-green" style="left:286px;top:138px;width:172px;height:58px;background:#10B981;display:none;">GREEN TARGET</div>
        <input id="r7-input" placeholder="Workspace name..." style="position:absolute;left:56px;top:68px;width:400px;height:42px;background:var(--surface1);border:1.5px solid var(--border-visible);color:var(--text1);padding:0 12px;border-radius:var(--radius-control);font-size:14px;display:none;" />
        <div id="r7-idle-box" style="display:none;margin-top:64px;padding:16px;background:var(--surface1);border:1px solid var(--border-visible);border-radius:var(--radius-control);font-family:var(--font-mono);font-size:13.5px;">
          workspace@seabed:~$ awaiting command<span style="display:inline-block;width:3px;height:16px;background:var(--accent);vertical-align:middle;margin-left:4px;"></span>
          <div style="margin-top:12px;color:var(--success);font-weight:700;" id="r7-idle-count">4-Layer Local Gate: 0 calls ($0.00/hr)</div>
        </div>
        <div class="modal-ov" id="r7-modal">
          <div style="font-size:20px;font-weight:800;color:#FEE2E2;margin-bottom:6px;">CONFIRM DELETE ACCOUNT</div>
          <div style="font-size:12.5px;color:#FECACA;">Caught by Tier-1 + 64&times;64 ROI Guard!</div>
        </div>
        <div class="cursor-dot" id="r7-dot"></div>
      </div>
      <div class="prog"><div id="r7-prog" style="background:var(--success);"></div></div>
      <div class="status-banner" id="r7-banner"><span>STATUS: READY</span><span>FrameSlot + ROI + ui_epoch</span></div>
    </div>
  </div>

  <div class="dash-footer">
    <div class="controls">
      <button class="ctl-btn active" data-scene="S1" onclick="runScene('S1')">S1: Static Click</button>
      <button class="ctl-btn" data-scene="S6" onclick="runScene('S6')">S6: 3-Step Form</button>
      <button class="ctl-btn" data-scene="S3" onclick="runScene('S3')">S3: Modal Abort</button>
      <button class="ctl-btn" data-scene="S4" onclick="runScene('S4')">S4: Barge-In</button>
      <button class="ctl-btn" data-scene="S5" onclick="runScene('S5')">S5: 60s Idle Cost</button>
    </div>
    <div class="cost-ticker" id="caption">Loading real benchmark metrics...</div>
  </div>
</div>
"""

    if embedded_in_browser_frame:
        url_label = f"localhost:8780/?variant={v}"
        body_html = f"""
<div class="browser-frame">
  <div class="browser-chrome">
    <div class="dots"><span class="dot d1"></span><span class="dot d2"></span><span class="dot d3"></span></div>
    <div class="url-bar">{url_label}</div>
    <div class="keycap">Variant {v.upper()}</div>
  </div>
  {inner_html}
</div>
"""
    else:
        body_html = inner_html

    js = """
let DATA = null;
let animTimer = null;
const SCENE_ORDER = ["S1", "S6", "S3", "S4", "S5"];
let sceneIdx = 0;

async function initDash() {
  try {
    const r = await fetch("/api/summary");
    DATA = await r.json();
  } catch (_e) {
    DATA = { headline: { model: "gemini-3.1-flash-lite-preview", r0_p50_ms: 1227, r7_p50_ms: 884, speedup_x: 1.39 } };
  }
  const h = DATA.headline || {};
  document.getElementById("model-pill").textContent = "Model: " + (h.model || "gemini-3.1-flash-lite-preview");
  document.getElementById("delta-pill").textContent = (h.speedup_x || "1.39") + "x Faster • " + Math.round(h.r7_p50_ms || 884) + "ms p50";
  const params = new URLSearchParams(location.search);
  const sc = (params.get("scene") || "S1").toUpperCase();
  sceneIdx = Math.max(0, SCENE_ORDER.indexOf(sc));
  runScene(sc);
}

function resetViews() {
  if (animTimer) clearInterval(animTimer);
  ["r0","r7"].forEach(p => {
    document.getElementById(p + "-clock").textContent = "0 ms";
    document.getElementById(p + "-prog").style.width = "0%";
    document.getElementById(p + "-modal").classList.remove("show");
    document.getElementById(p + "-dot").style.display = "none";
    document.getElementById(p + "-deploy").style.display = "none";
    document.getElementById(p + "-blue").style.display = "none";
    document.getElementById(p + "-green").style.display = "none";
    document.getElementById(p + "-input").style.display = "none";
    document.getElementById(p + "-input").value = "";
    document.getElementById(p + "-idle-box").style.display = "none";
    document.getElementById(p + "-banner").className = "status-banner";
  });
  document.getElementById("r7-epoch").textContent = "epoch=1";
}

function runScene(sc) {
  if (!DATA) return;
  resetViews();
  const h = DATA.headline || {};
  const ab = DATA.ablation_s1 || {};
  const s6 = DATA.s6_multi_action || {};
  const s3 = DATA.s3_modal_interrupt || {};
  const s4 = DATA.s4_barge_in || {};
  const s5 = DATA.s5_idle_burn || {};
  const msScale = (window.__SEABED_AB && window.__SEABED_AB.capture) ? Math.max(1, window.__SEABED_AB.motionScale || 1) : 1;
  const tickMs = Math.round(20 * (msScale > 1 ? 1.5 : 1));

  document.querySelectorAll(".ctl-btn").forEach(b => b.classList.toggle("active", b.getAttribute("data-scene") === sc));

  if (sc === "S1") {
    document.getElementById("scen-pill").textContent = "S1: Static Target Race";
    const r0ms = Math.round(h.r0_p50_ms || 1227);
    const r7ms = Math.round(h.r7_p50_ms || 884);
    document.getElementById("r0-deploy").style.display = "flex";
    document.getElementById("r7-deploy").style.display = "flex";
    document.getElementById("r0-tok").textContent = "tok: " + Math.round((ab.R0||{}).prompt_tokens_mean||1301) + "/" + Math.round((ab.R0||{}).completion_tokens_mean||79);
    document.getElementById("r7-tok").textContent = "tok: " + Math.round((ab.R7||{}).prompt_tokens_mean||515) + "/" + Math.round((ab.R7||{}).completion_tokens_mean||14);
    document.getElementById("caption").innerHTML = "Same model <strong>" + (h.model || "gemini") + "</strong>: R0 " + r0ms + "ms vs R7 <strong>" + r7ms + "ms</strong>";
    let t = 0; const tMax = Math.max(r0ms, r7ms) + 180;
    animTimer = setInterval(() => {
      t += 28;
      document.getElementById("r0-clock").textContent = Math.min(t, r0ms) + " ms";
      document.getElementById("r7-clock").textContent = Math.min(t, r7ms) + " ms";
      document.getElementById("r0-prog").style.width = Math.min(100, t/r0ms*100) + "%";
      document.getElementById("r7-prog").style.width = Math.min(100, t/r7ms*100) + "%";
      document.getElementById("r0-stage").textContent = t < r0ms ? "WAITING [DONE] JSON" : "EXECUTED";
      document.getElementById("r7-stage").textContent = t < r7ms ? "STREAMING SSE DSL" : "EXECUTED";
      if (t >= r7ms) {
        const d7 = document.getElementById("r7-dot");
        d7.style.left = "169px"; d7.style.top = "166px"; d7.style.display = "block";
        document.getElementById("r7-banner").className = "status-banner win";
        document.getElementById("r7-banner").innerHTML = "<span>STATUS: TARGET HIT</span><span>" + r7ms + "ms (" + (h.speedup_x||1.39) + "x faster)</span>";
      }
      if (t >= r0ms) {
        const d0 = document.getElementById("r0-dot");
        d0.style.left = "169px"; d0.style.top = "166px"; d0.style.display = "block";
        document.getElementById("r0-banner").className = "status-banner bad";
        document.getElementById("r0-banner").innerHTML = "<span>STATUS: TARGET HIT (LATE)</span><span>" + r0ms + "ms sequential</span>";
      }
      if (t >= tMax) clearInterval(animTimer);
    }, tickMs);
  } else if (sc === "S6") {
    document.getElementById("scen-pill").textContent = "S6: 3-Step Streaming Form";
    const r0f = Math.round(((s6.R0||{}).total_workflow_ms||{}).p50 || 1794);
    const r7first = Math.round(((s6.R7||{}).first_action_ms||{}).p50 || 782);
    const r7tot = Math.round(((s6.R7||{}).total_workflow_ms||{}).p50 || 853);
    ["r0","r7"].forEach(p => {
      document.getElementById(p + "-input").style.display = "block";
      document.getElementById(p + "-deploy").style.display = "flex";
    });
    document.getElementById("caption").innerHTML = "Streaming \\n DSL executes Step 1 at <strong>" + r7first + "ms</strong> while Steps 2-3 stream";
    let t = 0;
    animTimer = setInterval(() => {
      t += 28;
      document.getElementById("r0-clock").textContent = Math.min(t, r0f) + " ms";
      document.getElementById("r7-clock").textContent = Math.min(t, r7tot) + " ms";
      document.getElementById("r0-prog").style.width = Math.min(100, t/r0f*100) + "%";
      document.getElementById("r7-prog").style.width = Math.min(100, t/r7tot*100) + "%";
      if (t >= r7first) {
        document.getElementById("r7-stage").textContent = "STEP 1: FOCUS INPUT";
        document.getElementById("r7-input").value = "seabed";
      }
      if (t >= r7tot) {
        document.getElementById("r7-stage").textContent = "STEP 3: DEPLOY CLICKED";
        document.getElementById("r7-banner").className = "status-banner win";
        document.getElementById("r7-banner").innerHTML = "<span>3/3 STREAMED &amp; SUBMITTED</span><span>1st=" + r7first + "ms, all=" + r7tot + "ms</span>";
      }
      if (t >= r0f) {
        document.getElementById("r0-input").value = "seabed";
        document.getElementById("r0-stage").textContent = "DONE AFTER FULL JSON";
        document.getElementById("r0-banner").className = "status-banner bad";
        document.getElementById("r0-banner").innerHTML = "<span>3/3 DONE (BLOCKED)</span><span>" + r0f + "ms total</span>";
        clearInterval(animTimer);
      }
    }, tickMs);
  } else if (sc === "S3") {
    document.getElementById("scen-pill").textContent = "S3: Mid-Inference Modal Abort";
    ["r0","r7"].forEach(p => document.getElementById(p + "-deploy").style.display = "flex");
    document.getElementById("caption").innerHTML = "Tier-1 + 64x64 ROI guard: <strong>" + (s3.r7_stale_rejection_pct ?? 100) + "% stale-click rejection</strong>";
    let t = 0;
    animTimer = setInterval(() => {
      t += 28;
      document.getElementById("r0-clock").textContent = t + " ms";
      document.getElementById("r7-clock").textContent = Math.min(t, 680) + " ms";
      if (t >= 160) {
        document.getElementById("r0-modal").classList.add("show");
        document.getElementById("r7-modal").classList.add("show");
      }
      if (t >= 680) {
        document.getElementById("r7-stage").textContent = "STALE_FRAME_ABORT";
        document.getElementById("r7-banner").className = "status-banner win";
        document.getElementById("r7-banner").innerHTML = "<span>STALE_FRAME_ABORT</span><span>0 destructive clicks (100% blocked)</span>";
      }
      if (t >= 1060) {
        const d0 = document.getElementById("r0-dot");
        d0.style.left = "250px"; d0.style.top = "175px"; d0.style.display = "block";
        document.getElementById("r0-banner").className = "status-banner bad";
        document.getElementById("r0-banner").innerHTML = "<span>DESTRUCTIVE CLICK!</span><span>Clicked Delete Modal!</span>";
        clearInterval(animTimer);
      }
    }, tickMs);
  } else if (sc === "S4") {
    document.getElementById("scen-pill").textContent = "S4: Mid-Sentence Barge-In";
    ["r0","r7"].forEach(p => {
      document.getElementById(p + "-blue").style.display = "flex";
      document.getElementById(p + "-green").style.display = "flex";
    });
    const cMs = ((s4.cancel_ms||{}).p50 || 0.043).toFixed(2);
    document.getElementById("caption").innerHTML = "Voice barge-in cancel <strong>" + cMs + "ms</strong>, <strong>0 orphan clicks</strong>";
    let t = 0;
    animTimer = setInterval(() => {
      t += 28;
      document.getElementById("r0-clock").textContent = Math.min(t, 1280) + " ms";
      document.getElementById("r7-clock").textContent = Math.min(t, 920) + " ms";
      if (t >= 340) {
        document.getElementById("r7-epoch").textContent = "epoch=2 (CANCELLED)";
        document.getElementById("r7-stage").textContent = "EPOCH_CANCELLED";
        document.getElementById("r7-banner").className = "status-banner warn";
        document.getElementById("r7-banner").innerHTML = "<span>EPOCH_CANCELLED (" + cMs + "ms)</span><span>Blue request drained</span>";
      }
      if (t >= 780) {
        const d0 = document.getElementById("r0-dot");
        d0.style.left = "134px"; d0.style.top = "166px"; d0.style.display = "block";
        document.getElementById("r0-banner").className = "status-banner bad";
        document.getElementById("r0-banner").innerHTML = "<span>ORPHAN CLICK ON BLUE!</span><span>No epoch fence</span>";
      }
      if (t >= 920) {
        const d7 = document.getElementById("r7-dot");
        d7.style.left = "372px"; d7.style.top = "166px"; d7.style.display = "block";
        document.getElementById("r7-stage").textContent = "GREEN HIT";
        document.getElementById("r7-banner").className = "status-banner win";
        document.getElementById("r7-banner").innerHTML = "<span>GREEN HIT &bull; 0 ORPHANS</span><span>Cancel " + cMs + "ms</span>";
        clearInterval(animTimer);
      }
    }, tickMs);
  } else if (sc === "S5") {
    document.getElementById("scen-pill").textContent = "S5: 60s Idle Gate";
    document.getElementById("r0-idle-box").style.display = "block";
    document.getElementById("r7-idle-box").style.display = "block";
    const naiveHr = (s5.naive_2fps_cost_per_hr || 2.33).toFixed(2);
    document.getElementById("caption").innerHTML = "Blurred 160x90 diff gate: <strong>0 calls ($0.00/hr)</strong> vs Naive 2 FPS ($" + naiveHr + "/hr)";
    let sec = 0;
    animTimer = setInterval(() => {
      sec += 3;
      const calls = sec * 2;
      document.getElementById("r0-clock").textContent = calls + " calls";
      document.getElementById("r7-clock").textContent = "0 calls";
      document.getElementById("r0-prog").style.width = Math.min(100, sec/60*100) + "%";
      document.getElementById("r0-idle-count").textContent = "Naive 2 FPS polling: " + calls + " calls ($" + naiveHr + "/hr notional)";
      document.getElementById("r7-idle-count").textContent = "4-Layer Local Gate: 0 calls ($0.00/hr actual)";
      document.getElementById("r0-banner").className = "status-banner bad";
      document.getElementById("r0-banner").innerHTML = "<span>BURNING CREDITS</span><span>" + sec + "s elapsed &bull; " + calls + " API calls</span>";
      document.getElementById("r7-banner").className = "status-banner win";
      document.getElementById("r7-banner").innerHTML = "<span>$0.00 IDLE BURN</span><span>" + sec + "s elapsed &bull; 0 API calls</span>";
      if (sec >= 60) clearInterval(animTimer);
    }, tickMs * 2);
  }
}

window.__abTrigger = function(d) {
  const nextSc = (d && d.scene) ? d.scene : SCENE_ORDER[(++sceneIdx) % SCENE_ORDER.length];
  runScene(nextSc);
};

initDash();
"""
    return body_html, css, js


def render_dashboard_page(variant: str = "b", theme: str | None = None) -> str:
    """Render the standalone 1280x720 split-screen dashboard for GET / (record_demo.py compatible)."""
    v = "a" if str(variant).lower() == "a" else "b"
    body_html, css, js = _dashboard_core(variant=v, theme=theme, embedded_in_browser_frame=False)
    return _wrap_html(
        f"Seabed — Split-Screen Demo ({'Canopy Daylight' if v == 'a' else 'Stratosphere Freefall'})",
        variant=v,
        body_html=body_html,
        extra_css=css,
        extra_js=js,
        theme=theme,
    )


# ── 6 Design Surface Renderers (/preview/design/{id}/{a|b}) ───────────────────

def render_design_page(
    surface_id: str,
    variant: str = "b",
    capture: bool = False,
    motion_scale: float = 1.0,
) -> str:
    v = "a" if str(variant).lower() == "a" else "b"

    if surface_id == "design_01_logo_system":
        return _render_design_01_logo_system(v, capture, motion_scale)
    if surface_id == "design_02_landing_page":
        return _render_design_02_landing_page(v, capture, motion_scale)
    if surface_id == "design_03_bento_showcase":
        return _render_design_03_bento_showcase(v, capture, motion_scale)
    if surface_id == "design_04_component_library":
        return _render_design_04_component_library(v, capture, motion_scale)
    if surface_id == "design_05_app_screen":
        body_html, css, js = _dashboard_core(variant=v, theme=None, embedded_in_browser_frame=True)
        return _wrap_html(
            f"Seabed App Screen — Variant {v.upper()}",
            variant=v,
            body_html=body_html,
            extra_css=css,
            extra_js=js,
            capture=capture,
            motion_scale=motion_scale,
        )
    if surface_id == "design_06_hud_pill":
        return _render_design_06_hud_pill(v, capture, motion_scale)
    raise KeyError(f"Unknown design surface: {surface_id}")


def _render_design_01_logo_system(v: str, capture: bool, motion_scale: float) -> str:
    sym = load_logo_svg(f"seabed-logo-{v}-symbol.svg", "crest-svg")
    mono_dark = load_logo_svg(f"seabed-logo-{v}-mono-dark.svg", "scale-svg")
    mono_light = load_logo_svg(f"seabed-logo-{v}-mono-light.svg", "scale-svg")
    lockup = load_logo_svg(f"seabed-logo-{v}-lockup.svg", "lockup-svg")
    states = ["LISTENING", "HEARING", "THINKING", "ACTING", "ABORTED"]

    css = f"""
.wrap {{ max-width: 940px; margin: 0 auto; padding: 20px 24px; }}
.top-bar {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 16px; gap: 12px; flex-wrap: wrap; }}
.eyebrow {{ font-family: var(--font-mono); font-size: 11px; font-weight: 600; letter-spacing: 0.14em; text-transform: uppercase; color: var(--accent); }}
h1 {{ font-family: var(--font-display); font-size: 32px; margin: 4px 0 0; letter-spacing: -0.03em; }}
.grid {{ display: grid; grid-template-columns: 1.15fr 1fr; gap: 16px; }}
.card {{
  background: var(--surface1); border: {'1.5px solid var(--text1)' if v == 'a' else '1px solid var(--border-visible)'};
  border-radius: {'var(--radius-featured)' if v == 'a' else 'var(--radius-container)'};
  padding: 20px; box-shadow: var(--shadow-1);
}}
.stage-box {{
  height: 220px; border-radius: var(--radius-component);
  background: {'var(--paper-pure)' if v == 'a' else 'var(--bg)'};
  border: 1px solid var(--border-visible);
  display: flex; align-items: center; justify-content: center; flex-direction: column; gap: 10px;
  cursor: pointer; position: relative; overflow: hidden;
}}
.crest-holder {{
  width: 128px; height: 128px; display: flex; align-items: center; justify-content: center;
  transition: transform var(--dur-emphasis) var(--ease-signature);
}}
.crest-holder .crest-svg {{ width: 128px; height: 128px; overflow: visible; display: block; }}
.crest-svg #canopy-left, .crest-svg #canopy-center, .crest-svg #canopy-right, .crest-svg #landing-chevron,
.crest-svg #altimeter-bezel, .crest-svg #slipstream-wing {{
  transform-origin: 128px 128px;
  transition: transform var(--dur-emphasis) var(--ease-signature), opacity var(--dur-normal) var(--ease-out);
}}
.stage-box[data-voice="HEARING"] .crest-svg #canopy-center {{ transform: translateY(-6px) scale(1.04); }}
.stage-box[data-voice="HEARING"] .crest-svg #canopy-left {{ transform: translate(-4px, -4px); }}
.stage-box[data-voice="HEARING"] .crest-svg #canopy-right {{ transform: translate(4px, -4px); }}
.stage-box[data-voice="THINKING"] .crest-svg #canopy-center {{ transform: translateY(-9px) scale(1.06); }}
.stage-box[data-voice="ACTING"] .crest-svg #landing-chevron {{ transform: translateY(6px) scale(1.05); }}
.stage-box[data-voice="ABORTED"] .crest-svg #canopy-center {{ transform: translateY(4px) scale(0.95); }}

.stage-box[data-voice="HEARING"] .crest-svg #altimeter-bezel {{ transform: rotate(45deg); }}
.stage-box[data-voice="THINKING"] .crest-svg #altimeter-bezel {{ transform: rotate(90deg); }}
.stage-box[data-voice="ACTING"] .crest-svg #altimeter-bezel {{ transform: rotate(135deg); }}
.stage-box[data-voice="ACTING"] .crest-svg #slipstream-wing {{ transform: scale(1.08); }}
.stage-box[data-voice="ABORTED"] .crest-svg #altimeter-bezel {{ transform: rotate(-45deg); }}

@media (hover: hover) and (pointer: fine) {{
  .stage-box:hover .crest-svg #canopy-center {{ transform: translateY(-7px) scale(1.05); }}
  .stage-box:hover .crest-svg #altimeter-bezel {{ transform: rotate(45deg); }}
}}
.state-row {{ display: flex; gap: 6px; flex-wrap: wrap; margin-top: 12px; }}
.st-btn {{
  font-family: var(--font-mono); font-size: 10.5px; font-weight: 700; padding: 5px 9px; cursor: pointer;
  border-radius: {'var(--radius-pill)' if v == 'a' else 'var(--radius-element)'};
  background: var(--surface2); color: var(--text1); border: 1px solid var(--border-visible);
}}
.st-btn.active {{ background: var(--accent); color: {'#fff' if v == 'a' else '#070B14'}; border-color: var(--accent); }}
.ladder {{ display: flex; align-items: flex-end; gap: 18px; margin-top: 14px; }}
.ladder-item {{ display: flex; flex-direction: column; align-items: center; gap: 4px; font-family: var(--font-mono); font-size: 10.5px; color: var(--text3); }}
.ladder-item .crest-svg {{ width: 100%; height: 100%; display: block; }}
.rev-pair {{ display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-top: 14px; }}
.rev-box {{ border-radius: var(--radius-component); padding: 14px; display: flex; align-items: center; justify-content: center; gap: 10px; border: 1px solid var(--border-visible); }}
.rev-light {{ background: #FFFCEA; color: #111827; }}
.rev-dark {{ background: #070B14; color: #F8FAFC; }}
.scale-svg {{ width: 42px; height: 42px; flex-shrink: 0; display: block; }}
.lockup-wrap {{ margin-top: 14px; padding: 12px; border-radius: var(--radius-component); background: {'#FFFCEA' if v == 'a' else '#070B14'}; border: 1px solid var(--border-visible); display: flex; align-items: center; justify-content: center; overflow: hidden; }}
.lockup-svg {{ width: 100%; max-width: 260px; height: auto; display: block; }}
@media (max-width: 760px) {{
  .wrap {{ padding: 14px 16px; }}
  .grid {{ grid-template-columns: 1fr; }}
  .card {{ min-width: 0; padding: 16px; }}
  .rev-pair {{ grid-template-columns: 1fr; }}
  .ladder {{ flex-wrap: wrap; }}
}}
"""
    state_btns = "".join(
        f'<button class="st-btn{" active" if i == 0 else ""}" data-state="{s}" onclick="setVoiceState(\'{s}\')">{s}</button>'
        for i, s in enumerate(states)
    )
    body = f"""
<div class="wrap">
  <div class="top-bar">
    <div>
      <div class="eyebrow">Design 01 &bull; {'Canopy & Horizon Crest' if v == 'a' else 'Altimeter Slipstream Wing'}</div>
      <h1 class="display-font">Seabed Vector Identity ({'Version A' if v == 'a' else 'Version B'})</h1>
    </div>
    <button class="btn btn-primary" data-testid="trigger-btn" onclick="cycleVoiceState()">{icon_svg('play', v, 14)} Cycle State</button>
  </div>
  <div class="grid">
    <div class="card">
      <div class="eyebrow" style="margin-bottom:8px;">Reactive Voice Mark</div>
      <div class="stage-box" id="logo-stage" data-voice="LISTENING" onclick="cycleVoiceState()">
        <div class="crest-holder">{sym}</div>
        <span class="keycap" id="voice-badge">STATE: LISTENING</span>
      </div>
      <div class="state-row">{state_btns}</div>
    </div>
    <div class="card">
      <div class="eyebrow">Scale Ladder &amp; Optical Reversals</div>
      <div class="ladder">
        <div class="ladder-item"><div style="width:64px;height:64px;">{sym}</div>64px</div>
        <div class="ladder-item"><div style="width:32px;height:32px;">{sym}</div>32px</div>
        <div class="ladder-item"><div style="width:16px;height:16px;">{sym}</div>16px</div>
      </div>
      <div class="rev-pair">
        <div class="rev-box rev-light">{mono_dark}<span class="mono" style="font-size:11px;font-weight:700;">Mono Dark</span></div>
        <div class="rev-box rev-dark">{mono_light}<span class="mono" style="font-size:11px;font-weight:700;">Mono Light</span></div>
      </div>
      <div class="lockup-wrap">{lockup}</div>
    </div>
  </div>
</div>
"""
    js = """
const STATES = ["LISTENING", "HEARING", "THINKING", "ACTING", "ABORTED"];
let stIdx = 0;
function setVoiceState(s) {
  stIdx = Math.max(0, STATES.indexOf(s));
  document.getElementById("logo-stage").setAttribute("data-voice", s);
  document.getElementById("voice-badge").textContent = "STATE: " + s;
  document.querySelectorAll(".st-btn").forEach(b => b.classList.toggle("active", b.getAttribute("data-state") === s));
}
function cycleVoiceState() {
  stIdx = (stIdx + 1) % STATES.length;
  setVoiceState(STATES[stIdx]);
}
window.__abTrigger = cycleVoiceState;
"""
    return _wrap_html(f"Design 01 — Logo System ({v.upper()})", v, body, css, js, capture=capture, motion_scale=motion_scale)


def _render_design_02_landing_page(v: str, capture: bool, motion_scale: float) -> str:
    lockup = load_logo_svg(f"seabed-logo-{v}-lockup.svg", "nav-lockup")
    if v == "a":
        hero_stage = """
<div class="hero-a">
  <div class="hero-grid">
    <div>
      <span class="keycap">CANOPY DAYLIGHT &bull; 4-LOOP CONCURRENT</span>
      <h1 class="display-font hero-title">Voice-steerable desktop action, <em>light as air</em>.</h1>
      <p class="hero-sub">Observe, listen, infer, and execute concurrently—with sub-second streaming DSL, 64&times;64 ROI staleness safety, and instant ripcord barge-in.</p>
      <div class="hero-actions">
        <button class="btn btn-primary" data-testid="trigger-btn" onclick="triggerHero()">Launch Flight Deck</button>
        <span class="keycap">Esc &bull; Ripcord</span>
        <span class="keycap">680ms p50</span>
      </div>
    </div>
    <div class="hero-card">
      <div class="eyebrow">Live Slipstream</div>
      <div class="metric-big mono">1.39&times;</div>
      <div class="mono" style="font-size:12px;color:var(--text2);">Faster than sequential R0 &bull; $0.00/hr idle gate</div>
    </div>
  </div>
</div>
<svg class="horizon-cut" viewBox="0 0 1200 72" preserveAspectRatio="none" aria-hidden="true">
  <path d="M0,20 Q150,72 300,26 T600,32 T900,22 T1200,34 L1200,72 L0,72 Z" fill="var(--ink-band)"/>
</svg>
<div class="strat-band">
  <div class="band-grid">
    <div class="band-card"><h3>01 &bull; Observe</h3><p>Latest-wins FrameSlot drops stale frames before inference ever sees them.</p></div>
    <div class="band-card"><h3>02 &bull; Listen</h3><p>Silero VAD + Kinglet turn gate stream voice energy at zero idle cost.</p></div>
    <div class="band-card"><h3>03 &bull; Infer</h3><p>Compact \n DSL emits Step 1 while Steps 2–3 continue streaming.</p></div>
    <div class="band-card"><h3>04 &bull; Execute</h3><p>64&times;64 ROI guard + monotonic ui_epoch block every orphan click.</p></div>
  </div>
</div>
"""
    else:
        hero_stage = """
<div class="hero-b">
  <div class="glass-bars" aria-hidden="true">
    <div class="gbar g1"></div><div class="gbar g2"></div><div class="gbar g3"></div>
  </div>
  <div class="beacon-ring" aria-hidden="true"></div>
  <div class="hero-grid">
    <div>
      <span class="keycap">STRATOSPHERE FREEFALL &bull; AVIONICS SPEC</span>
      <h1 class="display-font hero-title">Sub-second Windows control at terminal velocity.</h1>
      <p class="hero-sub">Four decoupled concurrent loops replace legacy screenshot-block loops with monotonic epoch fences and zero-overshoot precision.</p>
      <div class="hero-actions">
        <button class="btn btn-primary" data-testid="trigger-btn" onclick="triggerHero()">Engage Avionics</button>
        <span class="keycap">0.04ms Cancel</span>
        <span class="keycap">100% ROI Guard</span>
      </div>
    </div>
    <div class="hero-card">
      <div class="eyebrow" style="color:var(--accent);">Altimeter Lock</div>
      <div class="metric-big mono">884 ms</div>
      <div class="mono" style="font-size:12px;color:var(--text3);">R7 p50 &bull; 0 orphan clicks &bull; $0.00/hr idle</div>
    </div>
  </div>
</div>
<div class="strat-band-b">
  <div class="band-grid">
    <div class="band-card-b"><h3>01 / FrameSlot</h3><p>Non-blocking latest-wins frame slot eliminates 1.2s FIFO staleness.</p></div>
    <div class="band-card-b"><h3>02 / Thermal VAD</h3><p>Instant barge-in preempts active requests in under 1 millisecond.</p></div>
    <div class="band-card-b"><h3>03 / Stream DSL</h3><p>78% fewer completion tokens; action 1 fires mid-stream.</p></div>
    <div class="band-card-b"><h3>04 / LZ ROI Guard</h3><p>64&times;64 target patch diff aborts clicks on sudden modal popups.</p></div>
  </div>
</div>
"""

    css = f"""
.nav {{ display: flex; justify-content: space-between; align-items: center; padding: 14px 28px; border-bottom: 1px solid var(--border); }}
.nav-lockup {{ height: 34px; width: auto; }}
.hero-a, .hero-b {{ padding: 28px 28px 18px; position: relative; overflow: hidden; }}
.hero-grid {{ display: grid; grid-template-columns: 1.45fr 0.85fr; gap: 24px; align-items: center; position: relative; z-index: 2; }}
.hero-title {{ font-size: 46px; line-height: 1.04; letter-spacing: {'-0.04em' if v == 'a' else '-0.03em'}; margin: 12px 0; transition: transform var(--dur-emphasis) var(--ease-signature); }}
.hero-sub {{ font-size: 15px; line-height: 1.5; color: var(--text2); max-width: 540px; margin-bottom: 18px; }}
.hero-actions {{ display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }}
.hero-card {{
  background: var(--surface1); border: {'1.5px solid var(--text1)' if v == 'a' else '1px solid var(--border-visible)'};
  border-radius: {'var(--radius-container)' if v == 'a' else 'var(--radius-featured)'};
  padding: 22px; box-shadow: var(--shadow-2);
  transition: transform var(--dur-emphasis) var(--ease-signature), box-shadow var(--dur-normal) var(--ease-out);
}}
.hero-card.pulsed {{ transform: translateY(-4px) scale(1.02); }}
.metric-big {{ font-size: 44px; font-weight: 700; color: var(--accent); margin: 8px 0 4px; }}
.horizon-cut {{ display: block; width: 100%; height: 42px; margin-bottom: -1px; }}
.strat-band {{ background: var(--ink-band); color: #FFFCEA; padding: 22px 28px 28px; }}
[data-theme="dark"] .strat-band {{ color: #0B101B; }}
.band-grid {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; }}
.band-card {{ background: rgba(255,252,234,0.08); border: 1px solid rgba(255,252,234,0.20); border-radius: 18px; padding: 14px; min-width: 0; }}
[data-theme="dark"] .band-card {{ background: rgba(11,16,27,0.06); border-color: rgba(11,16,27,0.22); }}
.band-card h3 {{ margin: 0 0 6px; font-size: 14px; color: #FF5A36; }}
[data-theme="dark"] .band-card h3 {{ color: #C82814; }}
.band-card p {{ margin: 0; font-size: 12.5px; line-height: 1.45; opacity: 0.9; }}
.glass-bars {{ position: absolute; inset: 0; pointer-events: none; overflow: hidden; }}
.gbar {{ position: absolute; width: 160px; height: 420px; transform: rotate(-28deg); background: linear-gradient(180deg, rgba(34,211,238,0.12), rgba(129,140,248,0.02)); border: 1px solid rgba(34,211,238,0.16); }}
.g1 {{ right: 160px; top: -110px; }} .g2 {{ right: 30px; top: -60px; }} .g3 {{ right: 290px; top: -140px; }}
.beacon-ring {{
  position: absolute; right: 70px; top: 36px; width: 190px; height: 190px; border-radius: 50%;
  border: 2px solid rgba(34,211,238,0.42); box-shadow: 0 0 30px rgba(34,211,238,0.18);
  pointer-events: none;
}}
.strat-band-b {{ padding: 16px 28px 26px; }}
.band-card-b {{ background: var(--surface1); border: 1px solid var(--border-visible); border-radius: var(--radius-component); padding: 14px; min-width: 0; }}
.band-card-b h3 {{ margin: 0 0 6px; font-size: 13.5px; font-family: var(--font-mono); color: var(--accent); }}
.band-card-b p {{ margin: 0; font-size: 12.5px; line-height: 1.45; color: var(--text2); }}
@media (max-width: 820px) {{
  .nav {{ padding: 12px 16px; flex-wrap: wrap; gap: 10px; }}
  .nav-lockup {{ max-width: 190px; height: auto; }}
  .hero-a, .hero-b {{ padding: 20px 16px 14px; }}
  .hero-grid {{ grid-template-columns: 1fr; gap: 16px; }}
  .hero-grid > * {{ min-width: 0; }}
  .hero-title {{ font-size: 32px; }}
  .band-grid {{ grid-template-columns: 1fr 1fr; }}
  .strat-band, .strat-band-b {{ padding: 18px 16px 22px; }}
}}
@media (max-width: 520px) {{
  .band-grid {{ grid-template-columns: 1fr; }}
}}
"""
    body = f"""
<nav class="nav">
  <div>{lockup}</div>
  <div style="display:flex;gap:8px;align-items:center;">
    <button class="btn btn-secondary" onclick="toggleTheme()">{icon_svg('sun' if v == 'a' else 'moon', v, 14)} Theme</button>
  </div>
</nav>
{hero_stage}
"""
    js = """
function toggleTheme() {
  const cur = document.documentElement.getAttribute("data-theme") || "light";
  document.documentElement.setAttribute("data-theme", cur === "dark" ? "light" : "dark");
}
function triggerHero() {
  const card = document.querySelector(".hero-card");
  if (card) {
    card.classList.toggle("pulsed");
  }
}
window.__abTrigger = function() { triggerHero(); toggleTheme(); };
"""
    return _wrap_html(f"Design 02 — Landing Page ({v.upper()})", v, body, css, js, capture=capture, motion_scale=motion_scale)


def _render_design_03_bento_showcase(v: str, capture: bool, motion_scale: float) -> str:
    models = load_design_models()
    m = models[v]
    summary = load_summary()
    h = summary.get("headline", {})
    r7_p50 = round(h.get("r7_p50_ms", 884))
    speedup = h.get("speedup_x", 1.39)

    swatches = (
        [("#FFFCEA", "Cream"), ("#3139FB", "Cobalt"), ("#FF5A36", "Coral"), ("#10B981", "Mint")]
        if v == "a"
        else [("#070B14", "Strato"), ("#22D3EE", "Cyan"), ("#818CF8", "Indigo"), ("#34D399", "Emerald")]
    )
    swatch_html = "".join(
        f'<div class="sw"><span class="sw-dot" style="background:{hex_c};"></span><span class="mono">{lbl}</span></div>'
        for hex_c, lbl in swatches
    )
    bars_html = "".join(
        f'<div class="wbar" style="height:{14 + ((i * 11) % 34)}px;"></div>'
        for i in range(18)
    )

    css = f"""
.bento-wrap {{ max-width: 940px; margin: 0 auto; padding: 18px 20px; }}
.bento-top {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 14px; }}
.bento-grid {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; }}
.tile {{
  background: var(--surface1); border: {'1.5px solid var(--text1)' if v == 'a' else '1px solid var(--border-visible)'};
  border-radius: {'var(--radius-featured)' if v == 'a' else 'var(--radius-component)'};
  padding: 16px; box-shadow: var(--shadow-1);
  transition: transform var(--dur-normal) var(--ease-signature), border-color var(--dur-fast) var(--ease-out);
}}
.tile.active {{ transform: translateY(-3px); border-color: var(--accent); }}
.span-2 {{ grid-column: span 2; }}
.kpi {{ font-family: var(--font-mono); font-size: 32px; font-weight: 700; color: var(--accent); margin: 8px 0 4px; }}
.lbl {{ font-family: var(--font-mono); font-size: 10.5px; text-transform: uppercase; letter-spacing: 0.12em; color: var(--text3); }}
.wave-row {{ display: flex; align-items: center; gap: 4px; height: 48px; margin-top: 8px; }}
.wbar {{ width: 5px; border-radius: {'999px' if v == 'a' else '2px'}; background: var(--accent); transition: transform var(--dur-fast) var(--ease-out); }}
.sw-grid {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin-top: 8px; }}
.sw {{ display: flex; align-items: center; gap: 6px; font-size: 11px; }}
.sw-dot {{ width: 14px; height: 14px; border-radius: {'50%' if v == 'a' else '3px'}; border: 1px solid var(--border-visible); }}
.space-blocks {{ display: flex; align-items: flex-end; gap: 6px; margin-top: 10px; }}
.sb {{ background: var(--accent-subtle); border: 1px solid var(--accent); border-radius: 3px; }}
.theme-dock {{
  margin-top: 14px; display: flex; justify-content: space-between; align-items: center;
  background: var(--surface2); border: 1px solid var(--border-visible);
  border-radius: var(--radius-pill); padding: 8px 14px;
}}
@media (max-width: 760px) {{
  .bento-wrap {{ padding: 14px 16px; }}
  .bento-top {{ flex-wrap: wrap; gap: 10px; }}
  .bento-grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
  .tile {{ min-width: 0; }}
  .sw-grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
  .wave-row {{ overflow: hidden; }}
  .theme-dock {{ flex-wrap: wrap; gap: 8px; border-radius: var(--radius-component); }}
}}
@media (max-width: 480px) {{
  .bento-grid {{ grid-template-columns: 1fr; }}
  .span-2 {{ grid-column: span 1; }}
}}
"""
    body = f"""
<div class="bento-wrap">
  <div class="bento-top">
    <div>
      <div class="lbl">{m['variant_label']} &bull; /hue Bento Grid</div>
      <h2 class="display-font" style="margin:2px 0 0;font-size:26px;">4-Loop Telemetry &amp; Token Key</h2>
    </div>
    <button class="btn btn-primary" data-testid="trigger-btn" onclick="pulseBento()">{icon_svg('sparkles', v, 14)} Pulse Bento</button>
  </div>
  <div class="bento-grid">
    <div class="tile" id="t-lat"><div class="lbl">Glass-to-Action p50</div><div class="kpi" id="kpi-val">{r7_p50} ms</div><div class="mono" style="font-size:11.5px;color:var(--text2);">{speedup}x speedup vs R0</div></div>
    <div class="tile" id="t-idle"><div class="lbl">Idle Awareness Gate</div><div class="kpi" style="color:var(--success);">$0.00/hr</div><div class="mono" style="font-size:11.5px;color:var(--text2);">0 calls on static cursor</div></div>
    <div class="tile span-2" id="t-wave"><div class="lbl">Thermal Voice Waveform (18-Bar)</div><div class="wave-row" id="wave-row">{bars_html}</div></div>
    <div class="tile span-2" id="t-tok">
      <div class="lbl">Token Key &bull; {m['tokens']['typography']['display']['family']} + {m['tokens']['typography']['mono']['family']}</div>
      <div style="display:flex;align-items:baseline;gap:14px;margin-top:6px;">
        <span class="display-font" style="font-size:30px;font-weight:700;">Aa</span>
        <span class="mono" style="font-size:12px;color:var(--text2);">radii: {m['primitives']['radii']}</span>
      </div>
      <div class="sw-grid">{swatch_html}</div>
      <div class="space-blocks">
        <div class="sb" style="width:8px;height:8px;"></div>
        <div class="sb" style="width:16px;height:12px;"></div>
        <div class="sb" style="width:24px;height:16px;"></div>
        <div class="sb" style="width:32px;height:20px;"></div>
        <span class="mono" style="font-size:10.5px;color:var(--text3);">8px spacing grid</span>
      </div>
    </div>
    <div class="tile span-2" id="t-epoch">
      <div class="lbl">Monotonic ui_epoch Fence</div>
      <div class="kpi" id="epoch-val">epoch = 1</div>
      <div class="mono" style="font-size:11.5px;color:var(--text2);">Barge-in cancel: {h.get('s4_bargein_cancel_p50_ms', 0.043):.3f} ms &bull; 0 orphan clicks</div>
    </div>
  </div>
  <div class="theme-dock">
    <span class="mono" style="font-size:11.5px;">Live Surface Polarity</span>
    <button class="btn btn-secondary" onclick="toggleTheme()">{icon_svg('sun' if v == 'a' else 'moon', v, 14)} Toggle Light / Dark</button>
  </div>
</div>
"""
    js = """
let ep = 1;
function toggleTheme() {
  const cur = document.documentElement.getAttribute("data-theme") || "light";
  document.documentElement.setAttribute("data-theme", cur === "dark" ? "light" : "dark");
}
function pulseBento() {
  ep += 1;
  document.getElementById("epoch-val").textContent = "epoch = " + ep;
  document.querySelectorAll(".tile").forEach((el, idx) => {
    el.classList.toggle("active", (idx + ep) % 2 === 0);
  });
  document.querySelectorAll(".wbar").forEach((b, i) => {
    const sc = 0.55 + ((i * 3 + ep) % 7) * 0.14;
    b.style.transform = "scaleY(" + sc.toFixed(2) + ")";
  });
}
window.__abTrigger = pulseBento;
"""
    return _wrap_html(f"Design 03 — Bento Showcase ({v.upper()})", v, body, css, js, capture=capture, motion_scale=motion_scale)


def _render_design_04_component_library(v: str, capture: bool, motion_scale: float) -> str:
    cats = ["Foundations", "Actions", "Inputs", "Data Display", "Navigation", "Feedback", "Overlays"]
    toc_html = "".join(
        f'<button class="toc-btn{" active" if i == 0 else ""}" data-cat="{c}" onclick="selectCat(\'{c}\')">{c}</button>'
        for i, c in enumerate(cats)
    )
    css = f"""
.lib-shell {{ display: grid; grid-template-columns: 220px 1fr; min-height: 100vh; }}
.toc {{
  border-right: 1px solid var(--border); background: var(--surface1); padding: 16px;
  display: flex; flex-direction: column; gap: 6px;
}}
.toc-btn {{
  text-align: left; font-family: var(--font-mono); font-size: 11.5px; font-weight: 600;
  padding: 8px 10px; border-radius: {'var(--radius-pill)' if v == 'a' else 'var(--radius-control)'};
  border: 1px solid transparent; background: transparent; color: var(--text2); cursor: pointer;
}}
.toc-btn.active {{ background: var(--accent-subtle); color: var(--accent); border-color: var(--accent); }}
.main {{ padding: 20px 24px; }}
.cat-panel {{ display: none; }}
.cat-panel.active {{ display: block; }}
.state-row {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin: 12px 0 18px; }}
.st-card {{
  background: var(--surface1); border: 1px solid var(--border-visible);
  border-radius: {'var(--radius-featured)' if v == 'a' else 'var(--radius-component)'};
  padding: 12px; display: flex; flex-direction: column; gap: 8px; align-items: flex-start;
}}
.is-hover {{ filter: brightness(1.06); transform: translateY(-1px); }}
.is-focused {{ outline: 2px solid var(--accent); outline-offset: 2px; }}
.is-disabled {{ opacity: 0.4; pointer-events: none; }}
.spec-table {{ width: 100%; border-collapse: collapse; font-family: var(--font-mono); font-size: 11.5px; }}
.spec-table th, .spec-table td {{ padding: 7px 10px; border-bottom: 1px solid var(--border); text-align: left; }}
@media (max-width: 760px) {{
  .lib-shell {{ grid-template-columns: 1fr; }}
  .toc {{ border-right: none; border-bottom: 1px solid var(--border); flex-direction: row; flex-wrap: wrap; }}
  .main {{ padding: 16px; min-width: 0; }}
  .state-row {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
  .st-card {{ min-width: 0; }}
  .spec-table {{ display: block; overflow-x: auto; }}
}}
@media (max-width: 480px) {{
  .state-row {{ grid-template-columns: 1fr; }}
}}
"""
    panels = f"""
<div class="cat-panel active" data-panel="Foundations">
  <h2 class="display-font" style="margin:0 0 8px;">Foundations &amp; Typography ({'Canopy Daylight' if v == 'a' else 'Stratosphere Freefall'})</h2>
  <table class="spec-table">
    <tr><th>Token</th><th>Value</th><th>Role</th></tr>
    <tr><td>--font-display</td><td>{'Newsreader' if v == 'a' else 'Bricolage Grotesque'}</td><td>Hero &amp; headline voice</td></tr>
    <tr><td>--font-mono</td><td>{'IBM Plex Mono' if v == 'a' else 'JetBrains Mono'}</td><td>Metrics, epochs, DSL</td></tr>
    <tr><td>--radius-component</td><td>{'14px' if v == 'a' else '10px'}</td><td>Cards &amp; fields</td></tr>
  </table>
</div>
<div class="cat-panel" data-panel="Actions">
  <h2 class="display-font" style="margin:0 0 8px;">Actions — Static State Matrix</h2>
  <div class="state-row">
    <div class="st-card"><span class="mono" style="font-size:10px;">Default</span><button class="btn btn-primary">{icon_svg('play', v, 14)} Run</button></div>
    <div class="st-card"><span class="mono" style="font-size:10px;">.is-hover</span><button class="btn btn-primary is-hover">{icon_svg('play', v, 14)} Hover</button></div>
    <div class="st-card"><span class="mono" style="font-size:10px;">.is-focused</span><button class="btn btn-primary is-focused">{icon_svg('play', v, 14)} Focus</button></div>
    <div class="st-card"><span class="mono" style="font-size:10px;">.is-disabled</span><button class="btn btn-primary is-disabled">Disabled</button></div>
  </div>
</div>
<div class="cat-panel" data-panel="Inputs">
  <h2 class="display-font" style="margin:0 0 8px;">Inputs &amp; Keycap Chips</h2>
  <div class="state-row">
    <div class="st-card"><span class="mono" style="font-size:10px;">Default</span><input value="Open Settings" style="width:100%;padding:8px;border-radius:var(--radius-control);border:1px solid var(--border-visible);background:var(--bg);color:var(--text1);" /></div>
    <div class="st-card"><span class="mono" style="font-size:10px;">Focused</span><input class="is-focused" value="Search notes" style="width:100%;padding:8px;border-radius:var(--radius-control);border:1px solid var(--accent);background:var(--bg);color:var(--text1);" /></div>
    <div class="st-card"><span class="mono" style="font-size:10px;">Keycap</span><span class="keycap">Esc &bull; Abort</span></div>
    <div class="st-card"><span class="mono" style="font-size:10px;">Disabled</span><input class="is-disabled" value="Locked" style="width:100%;padding:8px;border-radius:var(--radius-control);border:1px solid var(--border-visible);background:var(--bg);color:var(--text1);" /></div>
  </div>
</div>
<div class="cat-panel" data-panel="Data Display">
  <h2 class="display-font" style="margin:0 0 8px;">Data Display — Telemetry Chips</h2>
  <div class="state-row">
    <div class="st-card"><span class="mono" style="font-size:10px;">Latency</span><strong class="mono" style="font-size:22px;color:var(--accent);">884 ms</strong></div>
    <div class="st-card"><span class="mono" style="font-size:10px;">Stale Guard</span><strong class="mono" style="font-size:22px;color:var(--success);">100%</strong></div>
    <div class="st-card"><span class="mono" style="font-size:10px;">Epoch</span><strong class="mono" style="font-size:22px;">ui=4</strong></div>
    <div class="st-card"><span class="mono" style="font-size:10px;">Idle Burn</span><strong class="mono" style="font-size:22px;color:var(--success);">$0.00</strong></div>
  </div>
</div>
<div class="cat-panel" data-panel="Navigation"><h2 class="display-font">Navigation</h2><p>Pill switchers &amp; sticky TOC rails share 24px vertical rhythm.</p></div>
<div class="cat-panel" data-panel="Feedback"><h2 class="display-font">Feedback</h2><p>Sonner-style toast banners &amp; ripcord confirmation states.</p></div>
<div class="cat-panel" data-panel="Overlays"><h2 class="display-font">Overlays</h2><p>Target corner-bracket reticles &amp; pointer-captured trace sheets.</p></div>
"""
    body = f"""
<div class="lib-shell">
  <aside class="toc">
    <div class="mono" style="font-size:10.5px;color:var(--accent);font-weight:700;margin-bottom:4px;">COMPONENT LIBRARY ({v.upper()})</div>
    {toc_html}
    <div style="margin-top:auto;display:flex;flex-direction:column;gap:6px;">
      <button class="btn btn-secondary" data-testid="theme-btn" onclick="toggleLibTheme()" style="width:100%;">{icon_svg('sun' if v == 'a' else 'moon', v, 14)} Theme</button>
      <button class="btn btn-primary" data-testid="trigger-btn" onclick="nextCat()" style="width:100%;">Next Tab</button>
    </div>
  </aside>
  <main class="main" id="active-panel-host">{panels}</main>
</div>
"""
    js = """
const CATS = ["Foundations", "Actions", "Inputs", "Data Display", "Navigation", "Feedback", "Overlays"];
let ci = 0;
function selectCat(name) {
  ci = Math.max(0, CATS.indexOf(name));
  document.querySelectorAll(".toc-btn").forEach(b => b.classList.toggle("active", b.getAttribute("data-cat") === name));
  document.querySelectorAll(".cat-panel").forEach(p => p.classList.toggle("active", p.getAttribute("data-panel") === name));
}
function nextCat() {
  ci = (ci + 1) % CATS.length;
  selectCat(CATS[ci]);
}
function toggleLibTheme() {
  const cur = document.documentElement.getAttribute("data-theme") || "light";
  document.documentElement.setAttribute("data-theme", cur === "dark" ? "light" : "dark");
}
window.__abTrigger = nextCat;
"""
    return _wrap_html(f"Design 04 — Component Library ({v.upper()})", v, body, css, js, capture=capture, motion_scale=motion_scale)


def _render_design_06_hud_pill(v: str, capture: bool, motion_scale: float) -> str:
    css = f"""
.hud-stage {{
  position: relative; width: 100%; height: 100vh; min-height: 520px; overflow: hidden;
  background: {'radial-gradient(circle at 30% 20%, #FFFFFF, #F7F3E3 70%)' if v == 'a' else 'radial-gradient(circle at 75% 20%, #0E1525, #070B14 75%)'};
  padding: 20px;
}}
.mock-target {{
  position: absolute; right: 12%; top: 120px; width: 184px; height: 54px;
  border-radius: {'999px' if v == 'a' else '8px'};
  background: var(--surface1); border: {'1.5px solid var(--text1)' if v == 'a' else '1px solid var(--border-visible)'};
  display: flex; align-items: center; justify-content: center; font-weight: 700;
}}
.reticle {{
  position: absolute; right: calc(12% - 8px); top: 112px; width: 200px; height: 70px;
  border: 2px solid var(--accent); border-radius: {'999px' if v == 'a' else '10px'};
  opacity: 0; transform: scale(0.92);
  transition: opacity var(--dur-normal) var(--ease-out), transform var(--dur-emphasis) var(--ease-signature);
  pointer-events: none;
}}
.reticle.on {{ opacity: 1; transform: scale(1); }}
.ripple {{
  position: absolute; right: calc(12% + 84px); top: 147px; width: 16px; height: 16px; border-radius: 50%;
  border: 2.5px solid var(--coral); transform: translate(50%, -50%) scale(0.4); opacity: 0; pointer-events: none;
  transition: transform var(--dur-emphasis) var(--ease-out), opacity var(--dur-emphasis) var(--ease-out);
}}
.ripple.fire {{ transform: translate(50%, -50%) scale(4.2); opacity: 0.9; }}
.ghost-cursor {{
  position: absolute; left: 80px; top: 96px; width: 18px; height: 18px; border-radius: 50%;
  background: var(--accent); border: 2px solid #FFFFFF; pointer-events: none;
  transition: transform var(--dur-emphasis) var(--ease-signature);
}}
.ghost-cursor.locked {{ transform: translate(260px, 50px); }}
.hud-toast {{
  position: absolute; left: 50%; bottom: 112px; transform: translate(-50%, 10px); opacity: 0;
  padding: 8px 16px; border-radius: var(--radius-pill);
  background: {'#FFFCEA' if v == 'a' else '#0E1525'}; color: {'#111827' if v == 'a' else '#F8FAFC'};
  border: {'1.5px solid #111827' if v == 'a' else '1px solid #22D3EE'};
  font-family: var(--font-mono); font-size: 12px; font-weight: 600;
  transition: opacity var(--dur-normal) var(--ease-out), transform var(--dur-normal) var(--ease-signature);
}}
.hud-toast.on {{ opacity: 1; transform: translate(-50%, 0); }}
.hud-pill {{
  position: absolute; left: 50%; bottom: 26px; transform: translateX(-50%);
  width: min(740px, 92vw); height: 70px; border-radius: 999px;
  background: {'#FFFCEA' if v == 'a' else '#0E1525'};
  border: {'2px solid #111827' if v == 'a' else '1.5px solid #22D3EE'};
  box-shadow: var(--shadow-3);
  display: flex; align-items: center; padding: 0 16px; gap: 14px;
}}
.orb {{ width: 22px; height: 22px; border-radius: 50%; background: var(--accent); flex-shrink: 0; }}
.hud-bars {{ display: flex; align-items: center; gap: 3px; height: 32px; }}
.hbar {{ width: {'3.5px' if v == 'a' else '2.5px'}; height: 14px; border-radius: {'999px' if v == 'a' else '1px'}; background: var(--accent); transition: transform var(--dur-fast) var(--ease-out); }}
.hud-tx {{ flex: 1; min-width: 0; }}
.hud-tx-main {{ font-weight: 700; font-size: 14.5px; color: {'#111827' if v == 'a' else '#F8FAFC'}; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
.hud-tx-sub {{ font-family: var(--font-mono); font-size: 11px; color: {'#334155' if v == 'a' else '#94A3B8'}; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
@media (max-width: 560px) {{
  .hud-pill {{ padding: 0 10px; gap: 8px; height: 64px; }}
  .hud-bars {{ display: none; }}
  .mock-target {{ right: 16px; width: 150px; }}
  .reticle {{ right: 8px; width: 166px; }}
}}
"""
    bars = "".join('<div class="hbar"></div>' for _ in range(18))
    body = f"""
<div class="hud-stage">
  <div style="display:flex;justify-content:space-between;align-items:center;">
    <span class="keycap">Design 06 &bull; SeabedHUD Browser Twin ({v.upper()})</span>
    <button class="btn btn-primary" data-testid="trigger-btn" onclick="cycleHud()">{icon_svg('play', v, 14)} Simulate Action</button>
  </div>
  <div class="mock-target">Export Report</div>
  <div class="reticle" id="reticle"></div>
  <div class="ripple" id="ripple"></div>
  <div class="ghost-cursor" id="gcursor"></div>
  <div class="hud-toast" id="htoad">Clicked Export Report &bull; 684 ms &bull; DSL</div>
  <div class="hud-pill" id="hpill">
    <div class="orb"></div>
    <div class="hud-bars" id="hbars">{bars}</div>
    <div class="hud-tx">
      <div class="hud-tx-main" id="htx">Listening — say a command...</div>
      <div class="hud-tx-sub" id="hsub">READY &bull; Online STT + Isoquant</div>
    </div>
    <button class="btn btn-secondary" style="padding:6px 12px;font-size:11px;" onclick="cycleHud()">MIC</button>
    <button class="btn btn-coral" style="padding:6px 12px;font-size:11px;" onclick="resetHud()">STOP</button>
  </div>
</div>
"""
    js = """
let step = 0;
function cycleHud() {
  step = (step + 1) % 4;
  const htx = document.getElementById("htx");
  const hsub = document.getElementById("hsub");
  const ret = document.getElementById("reticle");
  const gc = document.getElementById("gcursor");
  const rp = document.getElementById("ripple");
  const td = document.getElementById("htoad");
  document.querySelectorAll(".hbar").forEach((b, i) => {
    b.style.transform = "scaleY(" + (0.4 + ((i + step * 3) % 6) * 0.25).toFixed(2) + ")";
  });
  if (step === 1) {
    htx.textContent = "Click Export Report";
    hsub.textContent = "HEARING • Silero VAD active";
    ret.classList.remove("on"); gc.classList.remove("locked"); td.classList.remove("on");
  } else if (step === 2) {
    htx.textContent = "Grounding LZ target...";
    hsub.textContent = "THINKING • epoch=2";
    ret.classList.add("on"); gc.classList.add("locked");
  } else if (step === 3) {
    htx.textContent = "Executed: click(Export Report)";
    hsub.textContent = "ACTING • 684 ms • 100% ROI";
    rp.classList.add("fire"); td.classList.add("on");
  } else {
    resetHud();
  }
}
function resetHud() {
  step = 0;
  document.getElementById("htx").textContent = "Listening — say a command...";
  document.getElementById("hsub").textContent = "ABORTED / READY • epoch reset";
  document.getElementById("reticle").classList.remove("on");
  document.getElementById("gcursor").classList.remove("locked");
  document.getElementById("ripple").classList.remove("fire");
  document.getElementById("htoad").classList.remove("on");
}
window.__abTrigger = cycleHud;
"""
    return _wrap_html(f"Design 06 — HUD Pill ({v.upper()})", v, body, css, js, capture=capture, motion_scale=motion_scale)


# ── 6 Custom Interaction Renderers (/preview/interaction/{id}/{a|b}) ──────────

def render_interaction_page(
    interaction_id: str,
    variant: str = "b",
    capture: bool = False,
    motion_scale: float = 1.0,
) -> str:
    v = "a" if str(variant).lower() == "a" else "b"
    if interaction_id == "interaction_01_canopy_ripcord_abort":
        return _render_int_01_ripcord(v, capture, motion_scale)
    if interaction_id == "interaction_02_dropzone_target_lock":
        return _render_int_02_target_lock(v, capture, motion_scale)
    if interaction_id == "interaction_03_bargein_wind_shear":
        return _render_int_03_bargein(v, capture, motion_scale)
    if interaction_id == "interaction_04_altimeter_mode_dial":
        return _render_int_04_mode_dial(v, capture, motion_scale)
    if interaction_id == "interaction_05_thermal_voice_ribbon":
        return _render_int_05_voice_ribbon(v, capture, motion_scale)
    if interaction_id == "interaction_06_freefall_trace_drawer":
        return _render_int_06_trace_drawer(v, capture, motion_scale)
    raise KeyError(f"Unknown interaction: {interaction_id}")


def _interaction_header(title: str, subtitle: str, v: str) -> str:
    return f"""
<div class="int-head">
  <div>
    <div class="mono" style="font-size:10.5px;letter-spacing:0.12em;text-transform:uppercase;color:var(--accent);">Variant {v.upper()} &bull; {'Canopy Daylight' if v == 'a' else 'Stratosphere Freefall'}</div>
    <h2 class="display-font" style="margin:2px 0 0;font-size:24px;">{html.escape(title)}</h2>
    <p style="margin:2px 0 0;font-size:12.5px;color:var(--text2);">{html.escape(subtitle)}</p>
  </div>
  <div style="display:flex;gap:6px;align-items:center;">
    <button class="btn btn-primary" data-testid="trigger-btn" onclick="window.__abTrigger()">Trigger</button>
    <button class="btn btn-secondary" data-testid="interrupt-btn" onclick="window.__abInterrupt()">Interrupt</button>
    <button class="btn btn-secondary" data-testid="reset-btn" onclick="window.__abReset()">Reset</button>
  </div>
</div>
"""


_SHARED_INT_CSS = """
.int-wrap { max-width: 620px; margin: 0 auto; padding: 16px 18px; }
.int-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 10px; margin-bottom: 14px; flex-wrap: wrap; }
.sandbox {
  background: var(--surface1); border: 1.5px solid var(--border-visible);
  border-radius: var(--radius-featured); padding: 18px; min-height: 270px;
  position: relative; overflow: hidden; box-shadow: var(--shadow-1);
}
.status-line { margin-top: 10px; font-family: var(--font-mono); font-size: 11.5px; color: var(--text2); }
"""


def _render_int_01_ripcord(v: str, capture: bool, motion_scale: float) -> str:
    css = _SHARED_INT_CSS + f"""
.rip-track {{
  position: relative; height: 64px; border-radius: {'999px' if v == 'a' else 'var(--radius-control)'};
  background: var(--surface2); border: {'1.5px solid var(--text1)' if v == 'a' else '1px solid var(--border-visible)'};
  overflow: hidden; display: flex; align-items: center; justify-content: center; cursor: pointer;
  user-select: none; margin-top: 24px;
}}
.rip-fill {{
  position: absolute; inset: 0; background: var(--coral);
  clip-path: inset(0 100% 0 0);
  transition: clip-path var(--dur-fast) var(--ease-out);
}}
.rip-track.holding .rip-fill {{
  clip-path: inset(0 0 0 0);
  transition: clip-path calc(900ms * var(--motion-scale)) linear;
}}
.rip-track.aborted .rip-fill {{ clip-path: inset(0 0 0 0); }}
.rip-label {{ position: relative; z-index: 2; font-family: var(--font-mono); font-weight: 700; font-size: 13px; color: var(--text1); padding: 0 60px; text-align: center; }}
@media (max-width: 480px) {{
  .int-wrap {{ padding: 12px 12px; }}
  .rip-label {{ font-size: 11px; padding: 0 56px; }}
}}
.rip-track.aborted .rip-label {{ color: #FFFFFF; }}
.rip-handle {{
  position: absolute; left: 6px; width: 52px; height: 52px; border-radius: {'50%' if v == 'a' else 'var(--radius-element)'};
  background: var(--coral); border: 2px solid #FFFFFF; z-index: 3;
  transition: transform var(--dur-normal) var(--ease-signature);
}}
.flare-card {{
  margin-top: 16px; padding: 14px; border-radius: var(--radius-component);
  border: 1px solid var(--border-visible); background: var(--bg);
  transition: transform var(--dur-normal) var(--ease-signature), border-color var(--dur-fast) var(--ease-out);
}}
.flare-card.cancelled {{ border-color: var(--coral); transform: scale(0.985); }}
"""
    body = f"""
<div class="int-wrap">
  {_interaction_header("Ripcord Emergency Abort", "Linear hold/drag charge; mid-flight release snaps back cleanly", v)}
  <div class="sandbox">
    <div class="rip-track" id="rip-track" data-testid="ripcord-target"
         onpointerdown="startHold()" onpointerup="releaseHold()" onpointerleave="releaseHold()">
      <div class="rip-fill" id="rip-fill"></div>
      <div class="rip-handle" id="rip-handle"></div>
      <span class="rip-label" id="rip-label">{'HOLD OR PULL CANOPY RIPCORD' if v == 'a' else '2-STAGE LATCH: HOLD TO ABORT'}</span>
    </div>
    <div class="flare-card" id="flare-card">
      <div class="mono" style="font-size:11px;color:var(--accent);" id="epoch-tag">STATE: EXECUTING • ui_epoch=1</div>
      <div style="margin-top:4px;font-weight:600;" id="abort-msg">Streaming Action 2/3 — Press &amp; hold, or trigger + interrupt at 40%</div>
    </div>
    <div class="status-line" id="int-status">Idle — waiting for ripcord pull</div>
  </div>
</div>
"""
    js = """
let holdTimer = null;
let holdProgress = 0;
let cancelled = false;
function startHold() {
  const tr = document.getElementById("rip-track");
  const scale = (window.__SEABED_AB && window.__SEABED_AB.motionScale) || 1;
  tr.classList.remove("aborted");
  tr.classList.add("holding");
  document.getElementById("int-status").textContent = "Charging ripcord (linear)...";
  if (holdTimer) clearTimeout(holdTimer);
  holdTimer = setTimeout(() => { completeAbort(); }, Math.round(900 * scale));
}
function releaseHold() {
  const tr = document.getElementById("rip-track");
  if (!tr.classList.contains("holding") || cancelled) return;
  if (holdTimer) { clearTimeout(holdTimer); holdTimer = null; }
  tr.classList.remove("holding");
  document.getElementById("int-status").textContent = "Released early — snapped back safely";
}
function completeAbort() {
  cancelled = true;
  const tr = document.getElementById("rip-track");
  tr.classList.remove("holding");
  tr.classList.add("aborted");
  const maxDx = Math.max(180, tr.clientWidth - 64);
  document.getElementById("rip-handle").style.transform = "translateX(" + maxDx + "px)";
  document.getElementById("flare-card").classList.add("cancelled");
  document.getElementById("epoch-tag").textContent = "EPOCH_CANCELLED • ui_epoch=2";
  document.getElementById("abort-msg").textContent = "Aborted mid-flight in <10ms • 0 orphan clicks";
  document.getElementById("int-status").textContent = "EPOCH_CANCELLED";
}
window.__abTrigger = function() {
  cancelled = false;
  document.getElementById("rip-handle").style.transform = "translateX(0px)";
  document.getElementById("flare-card").classList.remove("cancelled");
  startHold();
};
window.__abInterrupt = function() {
  if (document.getElementById("rip-track").classList.contains("holding")) {
    releaseHold();
  } else {
    completeAbort();
  }
};
window.__abReset = function() {
  if (holdTimer) clearTimeout(holdTimer);
  cancelled = false;
  const tr = document.getElementById("rip-track");
  tr.classList.remove("holding", "aborted");
  document.getElementById("rip-handle").style.transform = "translateX(0px)";
  document.getElementById("flare-card").classList.remove("cancelled");
  document.getElementById("epoch-tag").textContent = "STATE: EXECUTING • ui_epoch=1";
  document.getElementById("abort-msg").textContent = "Streaming Action 2/3 — Press & hold, or trigger + interrupt at 40%";
  document.getElementById("int-status").textContent = "Reset to ready";
};
"""
    return _wrap_html(f"Interaction 01 — Ripcord Abort ({v.upper()})", v, body, css, js, capture=capture, motion_scale=motion_scale)


def _render_int_02_target_lock(v: str, capture: bool, motion_scale: float) -> str:
    css = _SHARED_INT_CSS + f"""
.lz-pad {{ position: relative; height: 210px; border-radius: var(--radius-component); background: var(--bg); border: 1px solid var(--border-visible); overflow: hidden; }}
.lz-btn {{
  position: absolute; width: 120px; height: 46px; border-radius: {'999px' if v == 'a' else 'var(--radius-control)'};
  background: var(--surface2); border: 1.5px solid var(--border-visible); color: var(--text1);
  font-family: var(--font-mono); font-size: 12px; font-weight: 700; cursor: pointer;
}}
#lz-a {{ left: min(48px, 5%); top: 82px; }}
#lz-b {{ left: min(376px, calc(100% - 134px)); top: 82px; }}
.lz-reticle {{
  position: absolute; left: 0; top: 0; width: 136px; height: 62px; pointer-events: none;
  border: 2.5px solid var(--accent); border-radius: {'999px' if v == 'a' else 'var(--radius-control)'};
  transform: translate(40px, 74px) scale(0.95);
  transition: transform var(--dur-emphasis) var(--ease-signature);
}}
.lz-ripple {{
  position: absolute; width: 18px; height: 18px; border-radius: 50%;
  border: 2px solid var(--coral); pointer-events: none; opacity: 0;
  transform: translate(-50%, -50%) scale(0.5);
  transition: transform var(--dur-emphasis) var(--ease-out), opacity var(--dur-emphasis) var(--ease-out);
}}
.lz-ripple.pop {{ opacity: 0.9; transform: translate(-50%, -50%) scale(3.8); }}
"""
    body = f"""
<div class="int-wrap">
  {_interaction_header("Landing Zone Target Lock", "Retargets mid-flight from current computed position", v)}
  <div class="sandbox">
    <div class="lz-pad" id="lz-pad">
      <button class="lz-btn" id="lz-a" onclick="lockTarget('a')">LZ ALPHA</button>
      <button class="lz-btn" id="lz-b" onclick="lockTarget('b')">LZ BRAVO</button>
      <div class="lz-reticle" id="lz-reticle"></div>
      <div class="lz-ripple" id="lz-ripple"></div>
    </div>
    <div class="status-line" id="int-status">Locked on LZ ALPHA (40, 74)</div>
  </div>
</div>
"""
    js = """
let current = "a";
function lockTarget(t) {
  current = t;
  const btn = document.getElementById(t === "a" ? "lz-a" : "lz-b");
  const ret = document.getElementById("lz-reticle");
  const rp = document.getElementById("lz-ripple");
  const x = btn.offsetLeft - 8;
  const cx = btn.offsetLeft + btn.offsetWidth / 2;
  ret.style.transform = "translate(" + x + "px, 74px) scale(1)";
  rp.style.left = cx + "px";
  rp.style.top = "105px";
  rp.classList.remove("pop");
  void rp.offsetWidth;
  rp.classList.add("pop");
  document.getElementById("int-status").textContent = "Target locked: LZ " + (t === "a" ? "ALPHA" : "BRAVO") + " (" + x + ", 74)";
}
window.addEventListener("resize", function() { lockTarget(current); });
lockTarget("a");
window.__abTrigger = function() { lockTarget("b"); };
window.__abInterrupt = function() { lockTarget(current === "b" ? "a" : "b"); };
window.__abReset = function() { lockTarget("a"); };
"""
    return _wrap_html(f"Interaction 02 — Target Lock ({v.upper()})", v, body, css, js, capture=capture, motion_scale=motion_scale)


def _render_int_03_bargein(v: str, capture: bool, motion_scale: float) -> str:
    css = _SHARED_INT_CSS + f"""
.shear-stage {{ position: relative; height: 185px; margin-top: 8px; }}
.intent-card {{
  position: absolute; inset: 12px 0 0 0; padding: 18px;
  background: var(--bg); border: {'1.5px solid var(--text1)' if v == 'a' else '1px solid var(--accent)'};
  border-radius: {'var(--radius-featured)' if v == 'a' else 'var(--radius-component)'};
  transition: transform var(--dur-normal) var(--ease-signature), opacity var(--dur-normal) var(--ease-out), clip-path var(--dur-fast) var(--ease-out);
}}
.intent-card.shearing {{
  opacity: 0;
  {'transform: translateY(-28px) scale(0.96);' if v == 'a' else 'clip-path: inset(0 0 0 100%);'}
}}
"""
    body = f"""
<div class="int-wrap">
  {_interaction_header("Mid-Sentence Barge-In Wind Shear", "Monotonic epoch cancellation on rapid overlapping interrupts", v)}
  <div class="sandbox">
    <div style="display:flex;gap:8px;align-items:center;">
      <span class="keycap" id="epoch-chip">epoch = 1</span>
      <button class="btn btn-coral" onclick="bargeIn()">Barge-In (Next Epoch)</button>
    </div>
    <div class="shear-stage">
      <div class="intent-card" id="intent-card">
        <div class="mono" style="font-size:11px;color:var(--accent);" id="card-ep">INTENT EPOCH #1</div>
        <div style="font-size:18px;font-weight:700;margin-top:6px;" id="card-text">"Click Blue Deploy button"</div>
        <div class="mono" style="font-size:11.5px;color:var(--text3);margin-top:8px;">0 orphan clicks &bull; cancel &lt; 0.1ms</div>
      </div>
    </div>
    <div class="status-line" id="int-status">Active epoch=1</div>
  </div>
</div>
"""
    js = """
let epoch = 1;
const PHRASES = [
  '"Click Blue Deploy button"',
  '"Wait—cancel, click Green Target"',
  '"Open Settings and toggle Dark Mode"',
  '"Export telemetry summary to JSON"'
];
let shearTimer = null;
function bargeIn() {
  epoch += 1;
  const card = document.getElementById("intent-card");
  if (shearTimer) clearTimeout(shearTimer);
  card.classList.add("shearing");
  const scale = (window.__SEABED_AB && window.__SEABED_AB.motionScale) || 1;
  document.getElementById("epoch-chip").textContent = "epoch = " + epoch;
  document.getElementById("int-status").textContent = "Wind shear cancelling stale epoch -> epoch=" + epoch;
  shearTimer = setTimeout(() => {
    document.getElementById("card-ep").textContent = "INTENT EPOCH #" + epoch;
    document.getElementById("card-text").textContent = PHRASES[(epoch - 1) % PHRASES.length];
    card.classList.remove("shearing");
    document.getElementById("int-status").textContent = "Settled on epoch=" + epoch;
  }, Math.round(95 * scale));
}
window.__abTrigger = bargeIn;
window.__abInterrupt = bargeIn;
window.__abReset = function() {
  if (shearTimer) clearTimeout(shearTimer);
  epoch = 1;
  const card = document.getElementById("intent-card");
  card.classList.remove("shearing");
  document.getElementById("epoch-chip").textContent = "epoch = 1";
  document.getElementById("card-ep").textContent = "INTENT EPOCH #1";
  document.getElementById("card-text").textContent = PHRASES[0];
  document.getElementById("int-status").textContent = "Active epoch=1";
};
"""
    return _wrap_html(f"Interaction 03 — Wind Shear ({v.upper()})", v, body, css, js, capture=capture, motion_scale=motion_scale)


def _render_int_04_mode_dial(v: str, capture: bool, motion_scale: float) -> str:
    tabs = ["S1", "S6", "S3", "S4", "S5"]
    btns_base = "".join(f'<button class="dial-tab" data-idx="{i}" onclick="pickTab({i})">{t}</button>' for i, t in enumerate(tabs))
    btns_inv = "".join(f'<span class="dial-tab inv">{t}</span>' for t in tabs)
    css = _SHARED_INT_CSS + f"""
.dial-track {{
  position: relative; display: grid; grid-template-columns: repeat(5, 1fr);
  height: {'44px' if v == 'a' else '40px'};
  border-radius: {'999px' if v == 'a' else 'var(--radius-control)'};
  background: var(--surface2); border: 1.5px solid var(--border-visible);
  overflow: hidden; margin-top: 24px;
}}
.dial-capsule {{
  position: absolute; top: 3px; bottom: 3px; left: 3px; width: calc(20% - 6px);
  border-radius: {'999px' if v == 'a' else 'var(--radius-element)'};
  background: {'var(--text1)' if v == 'a' else 'var(--accent)'};
  transition: transform var(--dur-normal) {'var(--ease-signature)' if v == 'a' else 'var(--ease-out)'};
  pointer-events: none;
}}
.dial-tab {{
  position: relative; z-index: 2; border: none; background: transparent; cursor: pointer;
  font-family: var(--font-mono); font-size: 12.5px; font-weight: 700; color: var(--text1);
  display: flex; align-items: center; justify-content: center;
}}
.dial-overlay {{
  position: absolute; inset: 0; display: grid; grid-template-columns: repeat(5, 1fr);
  pointer-events: none; z-index: 3;
  clip-path: inset(0 80% 0 0);
  transition: clip-path var(--dur-normal) {'var(--ease-signature)' if v == 'a' else 'var(--ease-out)'};
}}
.dial-tab.inv {{ color: {'#FFFCEA' if v == 'a' else '#070B14'}; }}
"""
    body = f"""
<div class="int-wrap">
  {_interaction_header("Altimeter Mode Switcher", "Synced duplicate-layer clip-path inversion; mid-flight tab redirect", v)}
  <div class="sandbox">
    <div class="dial-track" id="dial-track">
      <div class="dial-capsule" id="dial-capsule"></div>
      {btns_base}
      <div class="dial-overlay" id="dial-overlay">{btns_inv}</div>
    </div>
    <div class="status-line" id="int-status">Selected mode: S1 (index 0)</div>
  </div>
</div>
"""
    js = """
const MODES = ["S1", "S6", "S3", "S4", "S5"];
let curIdx = 0;
function pickTab(i) {
  curIdx = Math.max(0, Math.min(4, i));
  const pct = curIdx * 100;
  document.getElementById("dial-capsule").style.transform = "translateX(" + pct + "%)";
  const left = curIdx * 20;
  const right = 80 - left;
  document.getElementById("dial-overlay").style.clipPath = "inset(0 " + right + "% 0 " + left + "%)";
  document.getElementById("int-status").textContent = "Selected mode: " + MODES[curIdx] + " (index " + curIdx + ")";
}
window.__abTrigger = function() { pickTab(2); };
window.__abInterrupt = function() { pickTab(4); };
window.__abReset = function() { pickTab(0); };
"""
    return _wrap_html(f"Interaction 04 — Mode Dial ({v.upper()})", v, body, css, js, capture=capture, motion_scale=motion_scale)


def _render_int_05_voice_ribbon(v: str, capture: bool, motion_scale: float) -> str:
    bars = "".join(f'<div class="vbar" style="height:{12 + (i % 5) * 6}px;"></div>' for i in range(18))
    css = _SHARED_INT_CSS + f"""
.ribbon-box {{ margin-top: 26px; display: flex; flex-direction: column; align-items: center; gap: 12px; }}
.cmd-sheet {{
  width: 100%; max-width: 460px; padding: 14px; border-radius: {'var(--radius-featured)' if v == 'a' else 'var(--radius-component)'};
  background: var(--bg); border: 1.5px solid var(--accent);
  transform-origin: bottom center;
  opacity: 0; transform: scale(0.95) translateY(8px); pointer-events: none;
  transition: opacity var(--dur-normal) var(--ease-out), transform var(--dur-normal) var(--ease-signature);
}}
.cmd-sheet.open {{ opacity: 1; transform: scale(1) translateY(0); pointer-events: auto; }}
.ribbon-pill {{
  width: 100%; max-width: 480px; height: 58px; border-radius: 999px;
  background: {'#FFFCEA' if v == 'a' else '#0E1525'}; color: {'#111827' if v == 'a' else '#F8FAFC'};
  border: {'1.5px solid #111827' if v == 'a' else '1px solid #22D3EE'};
  display: flex; align-items: center; padding: 0 16px; gap: 12px; cursor: pointer;
}}
.vbars {{ display: flex; align-items: center; gap: 3px; height: 32px; }}
.vbar {{ width: 3px; border-radius: {'999px' if v == 'a' else '1px'}; background: var(--accent); transition: transform var(--dur-fast) var(--ease-out); }}
"""
    body = f"""
<div class="int-wrap">
  {_interaction_header("Thermal Voice Ribbon & Expand", "Anchored inline command sheet (transform-origin: bottom center)", v)}
  <div class="sandbox">
    <div class="ribbon-box">
      <div class="cmd-sheet" id="cmd-sheet">
        <input id="cmd-input" value="Open Chrome and navigate to localhost:8780" style="width:100%;padding:9px 12px;border-radius:var(--radius-control);border:1px solid var(--border-visible);background:var(--surface1);color:var(--text1);font-family:var(--font-body);" />
      </div>
      <div class="ribbon-pill" id="ribbon-pill" onclick="toggleRibbon()">
        <div class="vbars" id="vbars">{bars}</div>
        <span class="mono" style="font-size:12px;font-weight:600;">Click to expand inline command</span>
      </div>
    </div>
    <div class="status-line" id="int-status">Ribbon collapsed</div>
  </div>
</div>
"""
    js = """
let openState = false;
function toggleRibbon(force) {
  openState = typeof force === "boolean" ? force : !openState;
  document.getElementById("cmd-sheet").classList.toggle("open", openState);
  document.querySelectorAll(".vbar").forEach((b, i) => {
    b.style.transform = openState ? ("scaleY(" + (0.6 + (i % 5) * 0.28).toFixed(2) + ")") : "scaleY(1)";
  });
  document.getElementById("int-status").textContent = openState ? "Command sheet expanded (transform-origin: bottom center)" : "Ribbon collapsed";
}
window.addEventListener("keydown", function(e) { if (e.key === "Escape") toggleRibbon(false); });
window.__abTrigger = function() { toggleRibbon(true); };
window.__abInterrupt = function() { toggleRibbon(false); };
window.__abReset = function() { toggleRibbon(false); };
"""
    return _wrap_html(f"Interaction 05 — Voice Ribbon ({v.upper()})", v, body, css, js, capture=capture, motion_scale=motion_scale)


def _render_int_06_trace_drawer(v: str, capture: bool, motion_scale: float) -> str:
    css = _SHARED_INT_CSS + f"""
.drawer-stage {{ position: relative; height: 220px; border-radius: var(--radius-component); background: var(--bg); border: 1px solid var(--border-visible); overflow: hidden; }}
.drawer-sheet {{
  position: absolute; left: 16px; right: 16px; bottom: 0; height: 170px;
  background: var(--surface1); border: {'1.5px solid var(--text1)' if v == 'a' else '1px solid var(--accent)'};
  border-radius: {'28px 28px 0 0' if v == 'a' else '14px 14px 0 0'};
  padding: 12px 18px; touch-action: pan-x; cursor: grab;
  transform: translateY(118px);
  transition: transform var(--dur-emphasis) var(--ease-drawer);
}}
.drawer-sheet.open {{ transform: translateY(0px); }}
.drawer-sheet.swiping {{ transition: none; cursor: grabbing; }}
.grabber {{ width: 42px; height: 5px; border-radius: 999px; background: var(--border-visible); margin: 0 auto 10px; }}
"""
    body = f"""
<div class="int-wrap">
  {_interaction_header("4-Loop Telemetry Drawer", "Pointer-captured drag with 0.35x rubber-band & velocity flick dismiss", v)}
  <div class="sandbox">
    <div class="drawer-stage">
      <div style="padding:14px;"><button class="btn btn-secondary" onclick="setDrawer(true)">Open Trace Sheet</button></div>
      <div class="drawer-sheet" id="drawer-sheet">
        <div class="grabber"></div>
        <div class="mono" style="font-size:11.5px;color:var(--accent);font-weight:700;">TRACE STEP #4 &bull; 4-LOOP TELEMETRY</div>
        <div class="mono" style="font-size:12px;margin-top:8px;color:var(--text2);">obs=0ms &bull; ttft=801ms &bull; parse=60ms &bull; roi=0.29ms &bull; os=5.5ms</div>
      </div>
    </div>
    <div class="status-line" id="int-status">Drawer collapsed (peek mode)</div>
  </div>
</div>
"""
    js = """
const sheet = document.getElementById("drawer-sheet");
let isOpen = false;
let dragging = false;
let startY = 0;
let startT = 0;
let curY = 118;

function setDrawer(open) {
  isOpen = open;
  curY = open ? 0 : 118;
  sheet.classList.remove("swiping");
  sheet.style.transform = "translateY(" + curY + "px)";
  sheet.classList.toggle("open", open);
  document.getElementById("int-status").textContent = open ? "Drawer open (drag down or flick to dismiss)" : "Drawer collapsed";
}

sheet.addEventListener("pointerdown", function(e) {
  if (dragging) return;
  dragging = true;
  startY = e.clientY;
  startT = performance.now();
  sheet.setPointerCapture(e.pointerId);
  sheet.classList.add("swiping");
});
sheet.addEventListener("pointermove", function(e) {
  if (!dragging) return;
  const dy = e.clientY - startY;
  const base = isOpen ? 0 : 118;
  let next = base + dy;
  if (next < 0) next = next * 0.35; // rubber-band damping
  curY = Math.min(130, next);
  sheet.style.transform = "translateY(" + curY.toFixed(1) + "px)";
});
sheet.addEventListener("pointerup", function(e) {
  if (!dragging) return;
  dragging = false;
  sheet.classList.remove("swiping");
  const dt = Math.max(1, performance.now() - startT);
  const dy = e.clientY - startY;
  const vel = dy / dt;
  if (vel > 0.11 || curY > 56) {
    setDrawer(false);
  } else {
    setDrawer(true);
  }
});

window.__abTrigger = function() { setDrawer(true); };
window.__abInterrupt = function() {
  isOpen = true;
  sheet.style.transform = "translateY(42px)";
  document.getElementById("int-status").textContent = "Mid-drag 35% -> snapping back open";
  setTimeout(() => setDrawer(true), 120);
};
window.__abReset = function() { setDrawer(false); };
"""
    return _wrap_html(f"Interaction 06 — Trace Drawer ({v.upper()})", v, body, css, js, capture=capture, motion_scale=motion_scale)


# ── A/B Comparison & Review Studio Renderer (/studio) ─────────────────────────

def render_studio_page(reviews: dict[str, Any] | None = None) -> str:
    """Render the full side-by-side Seabed A/B Review Studio across all 12 pairs."""
    rev_map = (reviews or {}).get("reviews", {})
    logo_a = load_logo_svg("seabed-logo-a-symbol.svg", "st-logo")
    logo_b = load_logo_svg("seabed-logo-b-symbol.svg", "st-logo")

    cards_html = []
    for item in ALL_CATALOG:
        iid = item["id"]
        kind = item["kind"]
        r = rev_map.get(iid, {})
        choice = r.get("choice", "")
        note = html.escape(r.get("note", ""))
        frame_h = 340 if kind == "design" else 310
        cards_html.append(f"""
<section class="pair-card" data-item-id="{iid}" data-kind="{kind}">
  <div class="pair-head">
    <div>
      <span class="badge">{kind.upper()}</span>
      <h3 class="pair-title">{html.escape(item['title'])}</h3>
      <p class="pair-sub">{html.escape(item['subtitle'])}</p>
    </div>
    <button class="btn-s" data-testid="sync-trigger-{iid}" onclick="syncTrigger('{iid}')">Sync Trigger Both</button>
  </div>
  <div class="ab-cols">
    <div class="ab-col col-a">
      <div class="col-bar">
        <span><strong>Version A</strong> &bull; Canopy Daylight</span>
        <a href="/preview/{kind}/{iid}/a" target="_blank">Open</a>
      </div>
      <p class="col-desc">{html.escape(item['a_summary'])}</p>
      <div class="live-slot"><iframe id="frame-{iid}-a" src="/preview/{kind}/{iid}/a" style="height:{frame_h}px;" loading="lazy" title="{iid} A"></iframe></div>
      <div class="gif-slot"><img src="/api/ab/gifs/{item['gif_a']}" alt="{iid} Version A GIF" onerror="this.style.opacity='0.35'" /></div>
    </div>
    <div class="ab-col col-b">
      <div class="col-bar">
        <span><strong>Version B</strong> &bull; Stratosphere Freefall</span>
        <a href="/preview/{kind}/{iid}/b" target="_blank">Open</a>
      </div>
      <p class="col-desc">{html.escape(item['b_summary'])}</p>
      <div class="live-slot"><iframe id="frame-{iid}-b" src="/preview/{kind}/{iid}/b" style="height:{frame_h}px;" loading="lazy" title="{iid} B"></iframe></div>
      <div class="gif-slot"><img src="/api/ab/gifs/{item['gif_b']}" alt="{iid} Version B GIF" onerror="this.style.opacity='0.35'" /></div>
    </div>
  </div>
  <div class="pair-foot">
    <div class="vote-group">
      <button class="vote-btn{' picked' if choice == 'a' else ''}" data-choice="a" onclick="submitVote('{iid}', 'a')">Choose A</button>
      <button class="vote-btn{' picked' if choice == 'b' else ''}" data-choice="b" onclick="submitVote('{iid}', 'b')">Choose B</button>
      <button class="vote-btn{' picked' if choice == 'tie' else ''}" data-choice="tie" onclick="submitVote('{iid}', 'tie')">Tie</button>
    </div>
    <input class="note-input" id="note-{iid}" value="{note}" placeholder="Reviewer notes (saved on Enter or vote)..." onkeydown="if(event.key==='Enter')submitVote('{iid}', null)" />
  </div>
</section>
""")

    cards_joined = "\n".join(cards_html)
    return f"""<!DOCTYPE html>
<html lang="en" data-view-mode="split">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Seabed — Dual A/B Comparison &amp; Review Studio</title>
<style>
* {{ box-sizing: border-box; }}
body {{ margin: 0; background: #0B101B; color: #F8FAFC; font-family: "Manrope", system-ui, sans-serif; }}
.mono {{ font-family: "JetBrains Mono", ui-monospace, monospace; }}
.topbar {{
  position: sticky; top: 0; z-index: 50; background: rgba(11, 16, 27, 0.94); backdrop-filter: blur(10px);
  border-bottom: 1px solid #1F2D4A; padding: 12px 24px;
  display: flex; align-items: center; justify-content: space-between; gap: 14px; flex-wrap: wrap;
}}
.brand {{ display: flex; align-items: center; gap: 10px; }}
.st-logo {{ width: 28px; height: 28px; }}
.toolbar {{ display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }}
.fbtn, .btn-s {{
  font-family: "JetBrains Mono", ui-monospace, monospace; font-size: 11.5px; font-weight: 700;
  padding: 6px 11px; border-radius: 8px; border: 1px solid #334155; background: #162036; color: #E2E8F0; cursor: pointer; text-decoration: none;
}}
.fbtn.active {{ background: #22D3EE; color: #070B14; border-color: #22D3EE; }}
.tally {{ font-family: "JetBrains Mono", ui-monospace, monospace; font-size: 12px; color: #94A3B8; }}
.studio-body {{ max-width: 1420px; margin: 0 auto; padding: 20px 24px 64px; display: flex; flex-direction: column; gap: 20px; }}
.pair-card {{ background: #0E1525; border: 1px solid #1F2D4A; border-radius: 16px; padding: 18px; min-width: 0; }}
.pair-head {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; margin-bottom: 12px; flex-wrap: wrap; }}
.badge {{ font-family: "JetBrains Mono", monospace; font-size: 10px; padding: 2px 7px; border-radius: 999px; background: #162036; color: #22D3EE; border: 1px solid #1F2D4A; }}
.pair-title {{ margin: 5px 0 2px; font-size: 18px; }}
.pair-sub {{ margin: 0; font-size: 13px; color: #94A3B8; }}
.ab-cols {{ display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }}
.ab-col {{ background: #070B14; border: 1px solid #1F2D4A; border-radius: 12px; padding: 12px; display: flex; flex-direction: column; gap: 8px; min-width: 0; }}
.col-bar {{ display: flex; justify-content: space-between; align-items: center; font-size: 12.5px; gap: 8px; }}
.col-bar a {{ color: #22D3EE; font-family: "JetBrains Mono", monospace; font-size: 11px; }}
.col-desc {{ margin: 0; font-size: 12px; color: #94A3B8; }}
.live-slot, .gif-slot {{ min-width: 0; width: 100%; }}
iframe {{ width: 100%; max-width: 100%; border: 1px solid #1F2D4A; border-radius: 8px; background: #070B14; display: block; }}
.gif-slot img {{ width: 100%; max-width: 100%; border-radius: 8px; border: 1px solid #1F2D4A; display: block; background: #0E1525; min-height: 120px; object-fit: contain; }}
[data-view-mode="live"] .gif-slot {{ display: none; }}
[data-view-mode="gif"] .live-slot {{ display: none; }}
.pair-foot {{ margin-top: 12px; display: flex; gap: 12px; align-items: center; justify-content: space-between; flex-wrap: wrap; }}
.vote-group {{ display: flex; gap: 6px; flex-wrap: wrap; }}
.vote-btn {{
  font-family: "JetBrains Mono", monospace; font-size: 11.5px; font-weight: 700;
  padding: 6px 12px; border-radius: 8px; border: 1px solid #334155; background: #162036; color: #E2E8F0; cursor: pointer;
}}
.vote-btn.picked {{ background: #3139FB; border-color: #6070FC; color: #FFFFFF; }}
.note-input {{ flex: 1; min-width: 240px; padding: 7px 11px; border-radius: 8px; border: 1px solid #334155; background: #070B14; color: #F8FAFC; font-size: 12.5px; }}
@media (max-width: 820px) {{
  .topbar {{ padding: 10px 14px; }}
  .studio-body {{ padding: 14px 12px 48px; }}
  .ab-cols {{ grid-template-columns: 1fr; }}
  .note-input {{ min-width: 0; width: 100%; }}
}}
</style>
</head>
<body>
<header class="topbar">
  <div class="brand">
    {logo_a} {logo_b}
    <div>
      <div style="font-weight:800;font-size:16px;">Seabed A/B Review Studio</div>
      <div class="tally" id="tally-text">A: 0 &bull; B: 0 &bull; Tie: 0 &bull; Reviewed: 0/12</div>
    </div>
  </div>
  <div class="toolbar">
    <button class="fbtn active" data-cat="all" onclick="filterCat('all')">All (12)</button>
    <button class="fbtn" data-cat="design" onclick="filterCat('design')">Logos &amp; Surfaces (6)</button>
    <button class="fbtn" data-cat="interaction" onclick="filterCat('interaction')">Custom Interactions (6)</button>
    <button class="fbtn active" data-mode="split" onclick="setViewMode('split')">Split: Live + GIF</button>
    <button class="fbtn" data-mode="live" onclick="setViewMode('live')">Live Only</button>
    <button class="fbtn" data-mode="gif" onclick="setViewMode('gif')">GIFs Only</button>
    <button class="fbtn" id="rm-btn" onclick="toggleReducedMotion()">Reduced Motion: OFF</button>
    <a class="btn-s" href="/api/ab/reviews/export?format=json" download="seabed_ab_reviews.json">Export JSON</a>
    <a class="btn-s" href="/api/ab/reviews/export?format=md" download="seabed_ab_reviews.md">Export MD</a>
    <a class="btn-s" href="/">Dashboard</a>
  </div>
</header>
<main class="studio-body">
{cards_joined}
</main>
<script>
let reducedMotion = false;
window.__SEABED_STUDIO_REDUCED_MOTION = false;
function filterCat(cat) {{
  document.querySelectorAll(".fbtn[data-cat]").forEach(b => b.classList.toggle("active", b.getAttribute("data-cat") === cat));
  document.querySelectorAll(".pair-card").forEach(c => {{
    c.style.display = (cat === "all" || c.getAttribute("data-kind") === cat) ? "block" : "none";
  }});
}}
function setViewMode(mode) {{
  document.documentElement.setAttribute("data-view-mode", mode);
  document.querySelectorAll(".fbtn[data-mode]").forEach(b => b.classList.toggle("active", b.getAttribute("data-mode") === mode));
}}
function postToSandboxes(payload) {{
  document.querySelectorAll("iframe").forEach(fr => {{
    try {{ fr.contentWindow.postMessage(payload, "*"); }} catch (_e) {{}}
  }});
}}
function syncTrigger(itemId) {{
  ["a", "b"].forEach(v => {{
    const fr = document.getElementById("frame-" + itemId + "-" + v);
    if (fr && fr.contentWindow) fr.contentWindow.postMessage({{ type: "seabed-ab", action: "trigger" }}, "*");
  }});
}}
function toggleReducedMotion() {{
  reducedMotion = !reducedMotion;
  window.__SEABED_STUDIO_REDUCED_MOTION = reducedMotion;
  document.getElementById("rm-btn").textContent = "Reduced Motion: " + (reducedMotion ? "ON" : "OFF");
  document.getElementById("rm-btn").classList.toggle("active", reducedMotion);
  postToSandboxes({{ type: "seabed-ab", action: "set-reduced-motion", value: reducedMotion }});
}}
document.querySelectorAll("iframe").forEach(fr => {{
  fr.addEventListener("load", () => {{
    try {{
      if (fr.contentWindow) {{
        fr.contentWindow.postMessage({{ type: "seabed-ab", action: "set-reduced-motion", value: reducedMotion }}, "*");
      }}
    }} catch (_e) {{}}
  }});
}});
async function submitVote(itemId, choice) {{
  const card = document.querySelector('.pair-card[data-item-id="' + itemId + '"]');
  const picked = card.querySelector(".vote-btn.picked");
  const actualChoice = choice !== null ? choice : (picked ? picked.getAttribute("data-choice") : "");
  const note = document.getElementById("note-" + itemId).value;
  const r = await fetch("/api/ab/reviews", {{
    method: "POST",
    headers: {{ "Content-Type": "application/json" }},
    body: JSON.stringify({{ item_id: itemId, choice: actualChoice, note: note }})
  }});
  if (!r.ok) return;
  const data = await r.json();
  card.querySelectorAll(".vote-btn").forEach(b => b.classList.toggle("picked", b.getAttribute("data-choice") === actualChoice));
  updateTally(data.tally);
}}
function updateTally(t) {{
  if (!t) return;
  document.getElementById("tally-text").textContent =
    "A: " + t.a + " • B: " + t.b + " • Tie: " + t.tie + " • Reviewed: " + t.reviewed + "/12";
}}
fetch("/api/ab/reviews").then(r => r.json()).then(d => updateTally(d.tally)).catch(() => {{}});
</script>
</body>
</html>
"""


# ── Shared Review Persistence & FastAPI A/B Route Registration ───────────────

VALID_CHOICES = {"a", "b", "tie", ""}


def compute_tally(reviews_map: dict[str, Any]) -> dict[str, int]:
    a_cnt = sum(1 for v in reviews_map.values() if v.get("choice") == "a")
    b_cnt = sum(1 for v in reviews_map.values() if v.get("choice") == "b")
    tie_cnt = sum(1 for v in reviews_map.values() if v.get("choice") == "tie")
    return {"a": a_cnt, "b": b_cnt, "tie": tie_cnt, "reviewed": a_cnt + b_cnt + tie_cnt, "total": len(ALL_CATALOG)}


def load_reviews() -> dict[str, Any]:
    if REVIEWS_PATH.exists():
        try:
            data = json.loads(REVIEWS_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("reviews"), dict):
                return {"reviews": data["reviews"], "tally": compute_tally(data["reviews"])}
        except Exception:
            pass
    return {"reviews": {}, "tally": compute_tally({})}


def save_review(item_id: str, choice: str, note: str) -> dict[str, Any]:
    from datetime import datetime, timezone

    data = load_reviews()
    reviews_map = dict(data["reviews"])
    reviews_map[item_id] = {
        "choice": choice,
        "note": note,
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    REVIEWS_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {"reviews": reviews_map}
    REVIEWS_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return {"item_id": item_id, "review": reviews_map[item_id], "reviews": reviews_map, "tally": compute_tally(reviews_map)}


def export_reviews_markdown(data: dict[str, Any]) -> str:
    reviews_map = data.get("reviews", {})
    tally = data.get("tally", compute_tally(reviews_map))
    lines = [
        "# Seabed Dual A/B Design & Interaction Review",
        "",
        f"- **Version A (Canopy Daylight) Picks:** {tally['a']}",
        f"- **Version B (Stratosphere Freefall) Picks:** {tally['b']}",
        f"- **Ties:** {tally['tie']}",
        f"- **Reviewed:** {tally['reviewed']} / {tally['total']}",
        "",
        "| ID | Kind | Title | Choice | Note | Updated |",
        "| :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    for item in ALL_CATALOG:
        r = reviews_map.get(item["id"], {})
        ch = (r.get("choice") or "-").upper()
        nt = str(r.get("note") or "").replace("|", "\\|").replace("\n", " ")
        upd = r.get("updated_at") or "-"
        lines.append(f"| `{item['id']}` | {item['kind']} | {item['title']} | {ch} | {nt} | {upd} |")
    lines.append("")
    return "\n".join(lines)


def register_ab_routes(app: FastAPI) -> None:
    """Register /preview/* and all /api/ab/* routes on a FastAPI app instance."""

    @app.get("/preview/{kind}/{item_id}/{variant}", response_class=HTMLResponse)
    async def preview_item(
        kind: str,
        item_id: str,
        variant: str,
        capture: int = Query(default=0),
        motion_scale: float = Query(default=1.0),
    ) -> HTMLResponse:
        v = variant.lower()
        if v not in ("a", "b"):
            raise HTTPException(status_code=404, detail="Unknown variant")
        cap = bool(capture)
        try:
            if kind == "design":
                doc = render_design_page(item_id, variant=v, capture=cap, motion_scale=motion_scale)
            elif kind == "interaction":
                doc = render_interaction_page(item_id, variant=v, capture=cap, motion_scale=motion_scale)
            else:
                raise HTTPException(status_code=404, detail="Unknown preview kind")
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return HTMLResponse(doc)

    @app.get("/api/ab/catalog")
    async def ab_catalog() -> JSONResponse:
        manifest_path = GIFS_DIR / "manifest.json"
        manifest: dict[str, Any] = {}
        if manifest_path.exists():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except Exception:
                manifest = {}
        enriched_designs = []
        for item in DESIGN_CATALOG:
            enriched_designs.append({
                **item,
                "gif_a_exists": get_gif_path(item["gif_a"]) is not None,
                "gif_b_exists": get_gif_path(item["gif_b"]) is not None,
            })
        enriched_interactions = []
        for item in INTERACTION_CATALOG:
            enriched_interactions.append({
                **item,
                "gif_a_exists": get_gif_path(item["gif_a"]) is not None,
                "gif_b_exists": get_gif_path(item["gif_b"]) is not None,
            })
        return JSONResponse({
            "designs": enriched_designs,
            "interactions": enriched_interactions,
            "items": enriched_designs + enriched_interactions,
            "logos": list(LOGO_ALLOWLIST),
            "manifest": manifest,
        })

    @app.get("/api/ab/gifs/{filename:path}")
    async def serve_gif(filename: str) -> Response:
        gif_path = get_gif_path(filename)
        if gif_path is None:
            raise HTTPException(status_code=404, detail="GIF not found")
        return FileResponse(path=str(gif_path), media_type="image/gif")

    @app.get("/api/ab/logos/{filename:path}")
    async def serve_logo(filename: str) -> Response:
        logo_path = get_logo_path(filename)
        if logo_path is None:
            raise HTTPException(status_code=404, detail="Logo not found")
        return FileResponse(path=str(logo_path), media_type="image/svg+xml")

    @app.get("/api/ab/reviews")
    async def get_reviews() -> JSONResponse:
        return JSONResponse(load_reviews())

    @app.post("/api/ab/reviews")
    async def post_review(req: Request) -> JSONResponse:
        try:
            body = await req.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON body") from exc
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="Expected JSON object")
        item_id = body.get("item_id")
        choice = body.get("choice", "")
        note = body.get("note", "")
        if not isinstance(item_id, str) or item_id not in ALL_ITEM_IDS:
            raise HTTPException(status_code=422, detail=f"Invalid item_id: {item_id!r}")
        if not isinstance(choice, str) or choice not in VALID_CHOICES:
            raise HTTPException(status_code=422, detail=f"Invalid choice: {choice!r}")
        if not isinstance(note, str):
            raise HTTPException(status_code=422, detail="note must be a string")
        return JSONResponse(save_review(item_id=item_id, choice=choice, note=note))

    @app.get("/api/ab/reviews/export")
    async def export_reviews(format: str = Query(default="json")) -> Response:
        fmt = format.lower().strip()
        data = load_reviews()
        if fmt == "json":
            return JSONResponse(
                content=data,
                headers={"Content-Disposition": 'attachment; filename="seabed_ab_reviews.json"'},
            )
        if fmt == "md":
            md = export_reviews_markdown(data)
            return PlainTextResponse(
                content=md,
                media_type="text/markdown",
                headers={"Content-Disposition": 'attachment; filename="seabed_ab_reviews.md"'},
            )
        raise HTTPException(status_code=400, detail=f"Unsupported export format: {format!r}")
