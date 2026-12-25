"""Seabed dual A/B design token loader, WCAG 2.1 contrast engine, and spec validator.

Single source of truth shared across the desktop HUD (``src/seabed_hud.py``),
the redesigned dashboard & A/B Review Studio (``demo/``), and automated design
verification tests (``tests/``).
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

DESIGN_DIR: Path = Path(__file__).resolve().parent
FONTS_DIR: Path = DESIGN_DIR / "fonts"

SURFACE_IDS: tuple[str, ...] = (
    "logo-system",
    "hero",
    "features",
    "tokens",
    "workspace",
    "hud-pill",
)

INTERACTION_IDS: tuple[str, ...] = (
    "thermal-lift",
    "wind-shear-cut",
    "dropzone-lock",
    "canopy-flare",
    "still-air-drift",
    "altitude-switch",
)

HUD_STATE_KEYS: tuple[str, ...] = (
    "LISTENING",
    "HEARING",
    "THINKING",
    "ACTING",
    "ABORTED",
    "MUTED",
    "ERROR",
)

HUD_CHROMA_KEY: str = "#010101"

BANNED_FONTS: tuple[str, ...] = (
    "inter",
    "space grotesk",
    "playfair",
    "geist",
    "jetbrains mono",
)

BANNED_HEXES: frozenset[str] = frozenset(
    {
        # Win32 HUD chroma-key transparency color
        "#010101",
        # KAIRO obsidian & electric cobalt family
        "#0F0F0F",
        "#0007CD",
        "#638CFF",
        "#1422E8",
        "#0005A3",
        "#1A26FF",
        # Arc legacy royal blue
        "#3139FB",
        "#0047FF",
        # Legacy Seabed cyan-on-navy
        "#090E1A",
        "#0A0F1C",
        "#0F172A",
        "#22D3EE",
        "#38BDF8",
        # Generic SaaS purple-pink neon
        "#EC4899",
        "#A855F7",
        "#D946EF",
        "#FF00FF",
    }
)

_REQUIRED_TOP_LEVEL_KEYS: tuple[str, ...] = (
    "meta",
    "typography",
    "palette",
    "surfaces",
    "elevation",
    "borders",
    "radii",
    "spacing",
    "iconography",
    "motion",
    "hud",
)

_SURFACE_KEYS: tuple[str, ...] = ("ground", "rail", "canvas", "elevated", "well")
_INK_KEYS: tuple[str, ...] = ("ink_primary", "ink_secondary", "ink_muted", "ink_eyebrow")
_ACCENT_ROLES: tuple[str, ...] = ("primary", "secondary", "success", "warning", "danger")
_UI_BORDER_KEYS: tuple[str, ...] = ("border_default", "border_strong", "focus_ring")
_GRADIENT_KEYS: tuple[str, ...] = ("hero", "chrome_rail", "card_wash", "accent_band")
_MOTION_CURVE_KEYS: tuple[str, ...] = (
    "primary_settle",
    "spring_settle",
    "shear_abort",
    "ambient_drift",
    "exit",
)
_MOTION_DURATION_KEYS: tuple[str, ...] = ("micro", "fast", "base", "flare", "drift_cycle")
_HUD_BUTTON_KEYS: tuple[str, ...] = (
    "btn_mic",
    "btn_mic_muted",
    "btn_settings",
    "btn_stop",
    "btn_close",
)

_HEX6_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_HEX_FLEX_RE = re.compile(r"^#(?:[0-9A-Fa-f]{3}|[0-9A-Fa-f]{6})$")
_HEX_IN_STR_RE = re.compile(r"#[0-9A-Fa-f]{6}\b|#[0-9A-Fa-f]{3}\b")
_BANNED_FONT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (
        name,
        re.compile(r"\b" + r"\s+".join(re.escape(part) for part in name.split()) + r"\b", re.IGNORECASE),
    )
    for name in BANNED_FONTS
)
_FORBIDDEN_HUD_TERM = "sky" + "dive"


def _normalize_hex(hex_color: str) -> str:
    """Validate and normalize ``#RGB`` or ``#RRGGBB`` into uppercase ``#RRGGBB``."""
    if not isinstance(hex_color, str):
        raise ValueError(f"Expected hex color string, got {type(hex_color).__name__}")
    cleaned = hex_color.strip()
    if not _HEX_FLEX_RE.match(cleaned):
        raise ValueError(f"Invalid hex color: {hex_color!r}")
    digits = cleaned[1:]
    if len(digits) == 3:
        digits = "".join(ch * 2 for ch in digits)
    return f"#{digits.upper()}"


def _relative_luminance(hex_color: str) -> float:
    """Return WCAG 2.1 relative luminance in ``[0.0, 1.0]`` for a hex color."""
    norm = _normalize_hex(hex_color)
    r_srgb = int(norm[1:3], 16) / 255.0
    g_srgb = int(norm[3:5], 16) / 255.0
    b_srgb = int(norm[5:7], 16) / 255.0

    def _linearize(channel: float) -> float:
        if channel <= 0.04045:
            return channel / 12.92
        return ((channel + 0.055) / 1.055) ** 2.4

    return (
        0.2126 * _linearize(r_srgb)
        + 0.7152 * _linearize(g_srgb)
        + 0.0722 * _linearize(b_srgb)
    )


def contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    """Compute the exact WCAG 2.1 contrast ratio between two hex colors."""
    lum_fg = _relative_luminance(fg_hex)
    lum_bg = _relative_luminance(bg_hex)
    lighter = max(lum_fg, lum_bg)
    darker = min(lum_fg, lum_bg)
    return (lighter + 0.05) / (darker + 0.05)


def load_tokens(variant: str) -> dict[str, Any]:
    """Load and return a fresh deep copy of Version A or Version B design tokens.

    Args:
        variant: ``"a"`` or ``"b"`` (case-insensitive, surrounding whitespace ignored).

    Raises:
        ValueError: If ``variant`` is not ``"a"`` or ``"b"``.
    """
    if not isinstance(variant, str):
        raise ValueError(f"variant must be a string ('a' or 'b'), got {type(variant).__name__}")
    key = variant.strip().lower()
    if key not in {"a", "b"}:
        raise ValueError(f"Unsupported Seabed design variant: {variant!r} (expected 'a' or 'b')")
    token_path = DESIGN_DIR / f"tokens_{key}.json"
    data = json.loads(token_path.read_text(encoding="utf-8"))
    return copy.deepcopy(data)


def _is_hex6(value: Any) -> bool:
    return isinstance(value, str) and bool(_HEX6_RE.match(value))


def _check_ratio(
    errors: list[str],
    label: str,
    fg: Any,
    bg: Any,
    minimum: float,
) -> None:
    if not (_is_hex6(fg) and _is_hex6(bg)):
        errors.append(f"{label}: invalid hex pair ({fg!r} on {bg!r})")
        return
    ratio = contrast_ratio(fg, bg)
    if ratio < minimum:
        errors.append(
            f"{label}: contrast {ratio:.2f}:1 ({fg} on {bg}) is below {minimum:.2f}:1"
        )


def _iter_color_leaves(node: Any, prefix: str, skip_paths: frozenset[str] = frozenset()) -> list[tuple[str, Any]]:
    results: list[tuple[str, Any]] = []
    if prefix in skip_paths:
        return results
    if isinstance(node, dict):
        for key, value in node.items():
            child_path = f"{prefix}.{key}" if prefix else str(key)
            results.extend(_iter_color_leaves(value, child_path, skip_paths))
    elif isinstance(node, list):
        for idx, item in enumerate(node):
            results.extend(_iter_color_leaves(item, f"{prefix}[{idx}]", skip_paths))
    else:
        results.append((prefix, node))
    return results


def _extract_hex_stops(css_value: Any) -> list[str]:
    if not isinstance(css_value, str):
        return []
    stops: list[str] = []
    for match in _HEX_IN_STR_RE.findall(css_value):
        try:
            stops.append(_normalize_hex(match))
        except ValueError:
            continue
    return stops


def _check_banned_font_text(errors: list[str], location: str, text: str) -> None:
    for banned_name, pattern in _BANNED_FONT_PATTERNS:
        if pattern.search(text):
            errors.append(f"{location}: references banned font family {banned_name!r} in {text!r}")


def _validate_hex_value(errors: list[str], location: str, value: Any) -> None:
    if not _is_hex6(value):
        errors.append(f"{location}: expected #RRGGBB hex string, got {value!r}")
        return
    upper = value.upper()
    if upper == HUD_CHROMA_KEY:
        errors.append(f"{location}: uses reserved Win32 HUD chroma-key {HUD_CHROMA_KEY}")
    elif upper in BANNED_HEXES:
        errors.append(f"{location}: uses banned hex color {upper}")


def validate_token_spec(
    spec: dict[str, Any],
    *,
    verify_fonts_exist: bool = False,
) -> list[str]:
    """Validate a Seabed design token specification against all 9 contract rules.

    Returns a list of human-readable error strings (empty list iff 100% valid).
    Never raises ``KeyError`` or ``TypeError`` on malformed inputs.
    """
    errors: list[str] = []
    if not isinstance(spec, dict):
        return [f"Token spec must be a JSON object/dict, got {type(spec).__name__}"]

    # 1. Required top-level keys & meta identity
    for key in _REQUIRED_TOP_LEVEL_KEYS:
        if key not in spec:
            errors.append(f"Missing required top-level key: {key!r}")
        elif not isinstance(spec[key], dict):
            errors.append(f"Top-level key {key!r} must be a dict, got {type(spec[key]).__name__}")

    meta = spec.get("meta")
    if isinstance(meta, dict):
        if meta.get("variant") not in {"a", "b"}:
            errors.append(f"meta.variant must be 'a' or 'b', got {meta.get('variant')!r}")
        if meta.get("product") != "Seabed":
            errors.append(f"meta.product must be 'Seabed', got {meta.get('product')!r}")

    # 2. Typography & banned fonts
    typography = spec.get("typography")
    if isinstance(typography, dict):
        families = typography.get("families")
        if not isinstance(families, dict):
            errors.append("typography.families must be a dict")
        else:
            for role in ("display", "sans", "mono"):
                stack = families.get(role)
                if not isinstance(stack, str) or not stack.strip():
                    errors.append(f"typography.families.{role} must be a non-empty string")
                else:
                    _check_banned_font_text(errors, f"typography.families.{role}", stack)

        font_faces = typography.get("font_faces")
        if not isinstance(font_faces, list) or len(font_faces) == 0:
            errors.append("typography.font_faces must be a non-empty list")
        else:
            for idx, entry in enumerate(font_faces):
                loc = f"typography.font_faces[{idx}]"
                if not isinstance(entry, dict):
                    errors.append(f"{loc} must be a dict")
                    continue
                family = entry.get("family")
                if not isinstance(family, str) or not family.strip():
                    errors.append(f"{loc}.family must be a non-empty string")
                else:
                    _check_banned_font_text(errors, f"{loc}.family", family)

                filename = entry.get("filename")
                if not isinstance(filename, str) or not filename.endswith(".woff2"):
                    errors.append(f"{loc}.filename must end with '.woff2', got {filename!r}")
                elif (
                    Path(filename).name != filename
                    or "/" in filename
                    or "\\" in filename
                    or ".." in filename
                    or "\x00" in filename
                    or filename == ".woff2"
                ):
                    errors.append(
                        f"{loc}.filename must be a plain .woff2 filename without path separators or traversal, got {filename!r}"
                    )
                else:
                    url = entry.get("url")
                    expected_url = f"/design/fonts/{filename}"
                    if url != expected_url:
                        errors.append(f"{loc}.url must be {expected_url!r}, got {url!r}")
                    if verify_fonts_exist:
                        font_path = FONTS_DIR / filename
                        if not font_path.is_file():
                            errors.append(f"{loc}: local font file missing: {font_path}")
                        else:
                            raw = font_path.read_bytes()
                            if raw[:4] != b"wOF2":
                                errors.append(f"{loc}: invalid WOFF2 magic header in {filename}")
                            if len(raw) == 0:
                                errors.append(f"{loc}: empty font file {filename}")

    # 3. Recursive hex validation, #010101 ban & banned palette hexes
    palette = spec.get("palette")
    if isinstance(palette, dict):
        for path, val in _iter_color_leaves(palette, "palette"):
            _validate_hex_value(errors, path, val)

    hud = spec.get("hud")
    if isinstance(hud, dict):
        for path, val in _iter_color_leaves(hud, "hud", skip_paths=frozenset({"hud.mode"})):
            _validate_hex_value(errors, path, val)

        # 4. Zero forbidden term in hud
        try:
            hud_serialized = json.dumps(hud).lower()
        except TypeError:
            hud_serialized = str(hud).lower()
        if _FORBIDDEN_HUD_TERM in hud_serialized:
            errors.append(f"hud must not contain the forbidden term {_FORBIDDEN_HUD_TERM!r}")

    surfaces = spec.get("surfaces")
    gradients = surfaces.get("gradients") if isinstance(surfaces, dict) else None
    if isinstance(gradients, dict):
        for mode in ("light", "dark"):
            mode_grads = gradients.get(mode)
            if isinstance(mode_grads, dict):
                for gkey, gval in mode_grads.items():
                    for stop in _extract_hex_stops(gval):
                        if stop == HUD_CHROMA_KEY:
                            errors.append(
                                f"surfaces.gradients.{mode}.{gkey}: uses reserved chroma-key {HUD_CHROMA_KEY}"
                            )
                        elif stop in BANNED_HEXES:
                            errors.append(
                                f"surfaces.gradients.{mode}.{gkey}: uses banned hex color {stop}"
                            )

    elevation = spec.get("elevation")
    if isinstance(elevation, dict):
        for ekey, eval_str in elevation.items():
            for stop in _extract_hex_stops(eval_str):
                if stop == HUD_CHROMA_KEY:
                    errors.append(f"elevation.{ekey}: uses reserved chroma-key {HUD_CHROMA_KEY}")
                elif stop in BANNED_HEXES:
                    errors.append(f"elevation.{ekey}: uses banned hex color {stop}")

    # 5. palette.light & palette.dark WCAG 2.1 AA checks
    if isinstance(palette, dict):
        for mode in ("light", "dark"):
            mode_pal = palette.get(mode)
            if not isinstance(mode_pal, dict):
                errors.append(f"palette.{mode} must be a dict")
                continue

            surface_hexes: dict[str, Any] = {s: mode_pal.get(s) for s in _SURFACE_KEYS}
            grad_stops: list[tuple[str, str]] = []
            if isinstance(gradients, dict) and isinstance(gradients.get(mode), dict):
                for gkey in _GRADIENT_KEYS:
                    for stop in _extract_hex_stops(gradients[mode].get(gkey)):
                        grad_stops.append((f"gradients.{mode}.{gkey}", stop))

            text_tokens = list(_INK_KEYS) + [f"accent_{r}" for r in _ACCENT_ROLES]
            for tk in text_tokens:
                fg = mode_pal.get(tk)
                for sk, bg in surface_hexes.items():
                    _check_ratio(errors, f"palette.{mode}.{tk} on {sk}", fg, bg, 4.5)
                for gloc, stop in grad_stops:
                    _check_ratio(errors, f"palette.{mode}.{tk} on {gloc}({stop})", fg, stop, 4.5)

            _check_ratio(
                errors,
                f"palette.{mode}.on_invert on surface_invert",
                mode_pal.get("on_invert"),
                mode_pal.get("surface_invert"),
                4.5,
            )

            for role in _ACCENT_ROLES:
                _check_ratio(
                    errors,
                    f"palette.{mode}.on_accent_{role} on accent_{role}",
                    mode_pal.get(f"on_accent_{role}"),
                    mode_pal.get(f"accent_{role}"),
                    4.5,
                )
                _check_ratio(
                    errors,
                    f"palette.{mode}.accent_{role} on tint_{role}",
                    mode_pal.get(f"accent_{role}"),
                    mode_pal.get(f"tint_{role}"),
                    4.5,
                )

            _check_ratio(
                errors,
                f"palette.{mode}.key_fg on key_top",
                mode_pal.get("key_fg"),
                mode_pal.get("key_top"),
                4.5,
            )
            _check_ratio(
                errors,
                f"palette.{mode}.key_fg on key_bottom",
                mode_pal.get("key_fg"),
                mode_pal.get("key_bottom"),
                4.5,
            )

            for bk in _UI_BORDER_KEYS:
                bval = mode_pal.get(bk)
                for sk, bg in surface_hexes.items():
                    _check_ratio(errors, f"palette.{mode}.{bk} on {sk}", bval, bg, 3.0)

            canvas_hex = mode_pal.get("canvas")
            _check_ratio(
                errors,
                f"palette.{mode}.key_border on canvas",
                mode_pal.get("key_border"),
                canvas_hex,
                3.0,
            )
            _check_ratio(
                errors,
                f"palette.{mode}.key_ledge on canvas",
                mode_pal.get("key_ledge"),
                canvas_hex,
                3.0,
            )

        # 6. palette.states WCAG 2.1 AA checks
        states = palette.get("states")
        if not isinstance(states, dict):
            errors.append("palette.states must be a dict")
        else:
            for st_key in HUD_STATE_KEYS:
                st_entry = states.get(st_key)
                if not isinstance(st_entry, dict):
                    errors.append(f"palette.states.{st_key} missing or not a dict")
                    continue
                for mode in ("light", "dark"):
                    mode_pal = palette.get(mode) if isinstance(palette.get(mode), dict) else {}
                    st_mode = st_entry.get(mode)
                    if not isinstance(st_mode, dict):
                        errors.append(f"palette.states.{st_key}.{mode} missing or not a dict")
                        continue
                    for surf in ("ground", "rail", "canvas", "elevated"):
                        _check_ratio(
                            errors,
                            f"palette.states.{st_key}.{mode}.accent on {surf}",
                            st_mode.get("accent"),
                            mode_pal.get(surf),
                            4.5,
                        )
                        _check_ratio(
                            errors,
                            f"palette.states.{st_key}.{mode}.fg on {surf}",
                            st_mode.get("fg"),
                            mode_pal.get(surf),
                            4.5,
                        )
                    _check_ratio(
                        errors,
                        f"palette.states.{st_key}.{mode}.fg on bg_tint",
                        st_mode.get("fg"),
                        st_mode.get("bg_tint"),
                        4.5,
                    )
                    _check_ratio(
                        errors,
                        f"palette.states.{st_key}.{mode}.border on bg_tint",
                        st_mode.get("border"),
                        st_mode.get("bg_tint"),
                        3.0,
                    )

    # 7. hud completeness & WCAG 2.1 AA
    if isinstance(hud, dict):
        if hud.get("mode") not in {"light", "dark"}:
            errors.append(f"hud.mode must be 'light' or 'dark', got {hud.get('mode')!r}")

        pill_bg = hud.get("pill_bg")
        for key in ("text_primary", "text_secondary", "text_muted"):
            _check_ratio(errors, f"hud.{key} on pill_bg", hud.get(key), pill_bg, 4.5)
        for key in ("pill_border", "pill_divider", "waveform_muted", "input_border"):
            _check_ratio(errors, f"hud.{key} on pill_bg", hud.get(key), pill_bg, 3.0)

        input_bg = hud.get("input_bg")
        _check_ratio(errors, "hud.input_fg on input_bg", hud.get("input_fg"), input_bg, 4.5)
        _check_ratio(errors, "hud.input_border on input_bg", hud.get("input_border"), input_bg, 3.0)
        _check_ratio(errors, "hud.input_focus on input_bg", hud.get("input_focus"), input_bg, 3.0)

        for bkey in _HUD_BUTTON_KEYS:
            btn = hud.get(bkey)
            if not isinstance(btn, dict):
                errors.append(f"hud.{bkey} missing or not a dict")
                continue
            _check_ratio(errors, f"hud.{bkey}.fg on bg", btn.get("fg"), btn.get("bg"), 4.5)
            _check_ratio(errors, f"hud.{bkey}.border on pill_bg", btn.get("border"), pill_bg, 3.0)

        hud_states = hud.get("states")
        if not isinstance(hud_states, dict):
            errors.append("hud.states must be a dict")
        else:
            for st_key in HUD_STATE_KEYS:
                st = hud_states.get(st_key)
                if not isinstance(st, dict):
                    errors.append(f"hud.states.{st_key} missing or not a dict")
                    continue
                _check_ratio(errors, f"hud.states.{st_key}.accent on pill_bg", st.get("accent"), pill_bg, 4.5)
                _check_ratio(errors, f"hud.states.{st_key}.badge_fg on pill_bg", st.get("badge_fg"), pill_bg, 4.5)
                _check_ratio(errors, f"hud.states.{st_key}.dot on pill_bg", st.get("dot"), pill_bg, 3.0)
                _check_ratio(errors, f"hud.states.{st_key}.aura on pill_bg", st.get("aura"), pill_bg, 3.0)

        overlay = hud.get("overlay")
        if not isinstance(overlay, dict):
            errors.append("hud.overlay must be a dict")
        else:
            _check_ratio(
                errors,
                "hud.overlay.target_label_fg on target_label_bg",
                overlay.get("target_label_fg"),
                overlay.get("target_label_bg"),
                4.5,
            )
            _check_ratio(
                errors,
                "hud.overlay.cursor_label_fg on cursor_label_bg",
                overlay.get("cursor_label_fg"),
                overlay.get("cursor_label_bg"),
                4.5,
            )
            _check_ratio(
                errors,
                "hud.overlay.cursor_stroke on cursor_fill",
                overlay.get("cursor_stroke"),
                overlay.get("cursor_fill"),
                3.0,
            )
            _check_ratio(
                errors,
                "hud.overlay.response_fg on response_bg",
                overlay.get("response_fg"),
                overlay.get("response_bg"),
                4.5,
            )
            resp_kinds = overlay.get("response_kinds")
            if not isinstance(resp_kinds, dict):
                errors.append("hud.overlay.response_kinds must be a dict")
            else:
                for kind in ("ASK", "STOP", "SAY"):
                    _check_ratio(
                        errors,
                        f"hud.overlay.response_kinds.{kind} on response_bg",
                        resp_kinds.get(kind),
                        overlay.get("response_bg"),
                        4.5,
                    )
            _check_ratio(
                errors,
                "hud.overlay.toast_fg on toast_bg",
                overlay.get("toast_fg"),
                overlay.get("toast_bg"),
                4.5,
            )
            _check_ratio(
                errors,
                "hud.overlay.toast_border on toast_bg",
                overlay.get("toast_border"),
                overlay.get("toast_bg"),
                3.0,
            )

        settings = hud.get("settings")
        if not isinstance(settings, dict):
            errors.append("hud.settings must be a dict")
        else:
            s_bg = settings.get("bg")
            for skey in ("fg", "fg_muted", "label_fg"):
                _check_ratio(errors, f"hud.settings.{skey} on bg", settings.get(skey), s_bg, 4.5)
            _check_ratio(
                errors,
                "hud.settings.entry_fg on entry_bg",
                settings.get("entry_fg"),
                settings.get("entry_bg"),
                4.5,
            )
            _check_ratio(
                errors,
                "hud.settings.entry_border on entry_bg",
                settings.get("entry_border"),
                settings.get("entry_bg"),
                3.0,
            )
            _check_ratio(
                errors,
                "hud.settings.entry_cursor on entry_bg",
                settings.get("entry_cursor"),
                settings.get("entry_bg"),
                3.0,
            )
            _check_ratio(
                errors,
                "hud.settings.primary_btn_fg on primary_btn_bg",
                settings.get("primary_btn_fg"),
                settings.get("primary_btn_bg"),
                4.5,
            )
            _check_ratio(
                errors,
                "hud.settings.primary_btn_bg on bg",
                settings.get("primary_btn_bg"),
                s_bg,
                3.0,
            )
            _check_ratio(
                errors,
                "hud.settings.secondary_btn_fg on secondary_btn_bg",
                settings.get("secondary_btn_fg"),
                settings.get("secondary_btn_bg"),
                4.5,
            )
            _check_ratio(
                errors,
                "hud.settings.secondary_btn_border on secondary_btn_bg",
                settings.get("secondary_btn_border"),
                settings.get("secondary_btn_bg"),
                3.0,
            )

    # 8. surfaces.grain & surfaces.gradients
    if isinstance(surfaces, dict):
        grain = surfaces.get("grain")
        if not isinstance(grain, dict):
            errors.append("surfaces.grain must be a dict")
        else:
            for uri_key in ("svg_data_uri", "svg_data_uri_dark"):
                uri = grain.get(uri_key)
                if not isinstance(uri, str) or not uri.startswith("data:image/svg+xml,"):
                    errors.append(f"surfaces.grain.{uri_key} must start with 'data:image/svg+xml,'")
                elif "feTurbulence" not in uri:
                    errors.append(f"surfaces.grain.{uri_key} must contain an inline feTurbulence filter")
            for op_key in ("opacity_light", "opacity_dark"):
                op = grain.get(op_key)
                if not isinstance(op, (int, float)) or isinstance(op, bool) or not (0.02 <= float(op) <= 0.08):
                    errors.append(f"surfaces.grain.{op_key} must be within [0.02, 0.08], got {op!r}")

        if not isinstance(gradients, dict):
            errors.append("surfaces.gradients must be a dict")
        else:
            for mode in ("light", "dark"):
                mode_grads = gradients.get(mode)
                if not isinstance(mode_grads, dict):
                    errors.append(f"surfaces.gradients.{mode} must be a dict")
                    continue
                for gkey in _GRADIENT_KEYS:
                    gval = mode_grads.get(gkey)
                    if not isinstance(gval, str) or not gval.strip():
                        errors.append(f"surfaces.gradients.{mode}.{gkey} must be a non-empty string")

    # 9. motion & reduced_motion
    motion = spec.get("motion")
    if isinstance(motion, dict):
        curves = motion.get("curves")
        if not isinstance(curves, dict):
            errors.append("motion.curves must be a dict")
        else:
            for ckey in _MOTION_CURVE_KEYS:
                cval = curves.get(ckey)
                if not isinstance(cval, str) or not cval.startswith("cubic-bezier("):
                    errors.append(f"motion.curves.{ckey} must be a cubic-bezier(...) string, got {cval!r}")

        durations = motion.get("durations_ms")
        if not isinstance(durations, dict):
            errors.append("motion.durations_ms must be a dict")
        else:
            for dkey in _MOTION_DURATION_KEYS:
                dval = durations.get(dkey)
                if not isinstance(dval, (int, float)) or isinstance(dval, bool) or dval <= 0:
                    errors.append(f"motion.durations_ms.{dkey} must be > 0, got {dval!r}")

        if motion.get("interruptible") is not True:
            errors.append("motion.interruptible must be True")
        if motion.get("gpu_properties") != ["transform", "opacity"]:
            errors.append(
                f"motion.gpu_properties must equal ['transform', 'opacity'], got {motion.get('gpu_properties')!r}"
            )

        rm = motion.get("reduced_motion")
        if not isinstance(rm, dict):
            errors.append("motion.reduced_motion must be a dict")
        else:
            for flag in ("disable_transforms", "disable_continuous_loops", "preserve_state_indicators"):
                if rm.get(flag) is not True:
                    errors.append(f"motion.reduced_motion.{flag} must be True")
            t_ms = rm.get("transition_ms")
            if not isinstance(t_ms, (int, float)) or isinstance(t_ms, bool) or not (0 <= t_ms <= 100):
                errors.append(f"motion.reduced_motion.transition_ms must be in [0, 100], got {t_ms!r}")
            fade_ms = rm.get("opacity_fade_ms")
            if not isinstance(fade_ms, (int, float)) or isinstance(fade_ms, bool) or not (0 <= fade_ms <= 120):
                errors.append(f"motion.reduced_motion.opacity_fade_ms must be in [0, 120], got {fade_ms!r}")

    return errors


def _nested_get(mapping: Any, *keys: str) -> Any:
    current = mapping
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def validate_pair_distinctness(spec_a: dict[str, Any], spec_b: dict[str, Any]) -> list[str]:
    """Verify Version A and Version B are genuinely distinct across visual, typographic, textural, and kinetic dimensions."""
    errors: list[str] = []
    if not isinstance(spec_a, dict) or not isinstance(spec_b, dict):
        return ["Both spec_a and spec_b must be dicts"]

    def _require_different(label: str, path: tuple[str, ...]) -> None:
        va = _nested_get(spec_a, *path)
        vb = _nested_get(spec_b, *path)
        if va is None or vb is None:
            errors.append(f"{label}: missing value in A ({va!r}) or B ({vb!r})")
            return
        if isinstance(va, str) and isinstance(vb, str):
            same = va.strip().lower() == vb.strip().lower()
        else:
            same = va == vb
        if same:
            errors.append(f"{label}: Version A and Version B must differ (both {va!r})")

    _require_different("meta.variant", ("meta", "variant"))
    _require_different("meta.codename", ("meta", "codename"))

    for mode in ("light", "dark"):
        for token in (
            "ground",
            "rail",
            "canvas",
            "ink_primary",
            "accent_primary",
            "accent_secondary",
            "accent_success",
            "accent_warning",
            "accent_danger",
        ):
            _require_different(f"palette.{mode}.{token}", ("palette", mode, token))

    _require_different("hud.pill_bg", ("hud", "pill_bg"))
    _require_different("hud.mode", ("hud", "mode"))
    for st_key in HUD_STATE_KEYS:
        _require_different(f"hud.states.{st_key}.accent", ("hud", "states", st_key, "accent"))

    for role in ("display", "sans", "mono"):
        _require_different(f"typography.families.{role}", ("typography", "families", role))

    _require_different("radii.frame", ("radii", "frame"))
    _require_different("surfaces.grain.base_frequency", ("surfaces", "grain", "base_frequency"))
    _require_different("motion.curves.primary_settle", ("motion", "curves", "primary_settle"))
    _require_different("motion.curves.spring_settle", ("motion", "curves", "spring_settle"))

    return errors


__all__ = [
    "BANNED_FONTS",
    "BANNED_HEXES",
    "DESIGN_DIR",
    "FONTS_DIR",
    "HUD_CHROMA_KEY",
    "HUD_STATE_KEYS",
    "INTERACTION_IDS",
    "SURFACE_IDS",
    "contrast_ratio",
    "load_tokens",
    "validate_pair_distinctness",
    "validate_token_spec",
]
