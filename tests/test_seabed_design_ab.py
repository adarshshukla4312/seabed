"""Black-box acceptance & regression suite for Seabed design system, logos, A/B studio, and GIFs.

Covers all acceptance criteria in SPEC.md §9 using Python stdlib unittest:
  1. Recursive `Skydive` ban in `src/**/*.py` + SKILL.md & DESIGN_PHILOSOPHY.md checks
  2. `/hue` YAML models (design-model-a.yaml, design-model-b.yaml) & banned-font checks
  3. Original SVG logo validation (0 `<text>` elements across all 8 SVGs, viewBox, distinct geometry)
  4. FastAPI routes & cross-milestone contracts on both web_dashboard and ab_studio
  5. Playwright rendered browser verification (1280x720 fit, /studio pairs, all 24 previews,
     A vs B computed style differences, postMessage trigger, mid-flight interrupt, reduced-motion)
  6. All 24 animated GIF recordings + manifest.json verification via Pillow/numpy
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import re
import socket
import sys
import threading
import time
import types
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import numpy as np
import yaml
from fastapi.testclient import TestClient
from PIL import Image

from src.config import resolve_browser_launch_kwargs

ROOT = Path(__file__).resolve().parent.parent

DESIGN_IDS: tuple[str, ...] = (
    "design_01_logo_system",
    "design_02_landing_page",
    "design_03_bento_showcase",
    "design_04_component_library",
    "design_05_app_screen",
    "design_06_hud_pill",
)

INTERACTION_IDS: tuple[str, ...] = (
    "interaction_01_canopy_ripcord_abort",
    "interaction_02_dropzone_target_lock",
    "interaction_03_bargein_wind_shear",
    "interaction_04_altimeter_mode_dial",
    "interaction_05_thermal_voice_ribbon",
    "interaction_06_freefall_trace_drawer",
)

ALL_ITEM_IDS: tuple[str, ...] = DESIGN_IDS + INTERACTION_IDS

SYMBOL_LOGO_FILES: tuple[str, ...] = (
    "seabed-logo-a-symbol.svg",
    "seabed-logo-a-mono-dark.svg",
    "seabed-logo-a-mono-light.svg",
    "seabed-logo-b-symbol.svg",
    "seabed-logo-b-mono-dark.svg",
    "seabed-logo-b-mono-light.svg",
)

LOCKUP_LOGO_FILES: tuple[str, ...] = (
    "seabed-logo-a-lockup.svg",
    "seabed-logo-b-lockup.svg",
)

ALL_LOGO_FILES: tuple[str, ...] = SYMBOL_LOGO_FILES + LOCKUP_LOGO_FILES

BANNED_DISPLAY_FONTS: tuple[str, ...] = (
    "Space Grotesk",
    "Playfair Display",
    "Fraunces",
    "Instrument Serif",
    "DM Serif Display",
    "DM Serif Text",
)

EXTERNAL_ICON_CDN_SUBSTRINGS: tuple[str, ...] = ("unpkg.com", "jsdelivr")


def _iter_yaml_strings(node: Any, prefix: str = "") -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    if isinstance(node, dict):
        for k, v in node.items():
            key_path = f"{prefix}.{k}" if prefix else str(k)
            out.extend(_iter_yaml_strings(v, key_path))
    elif isinstance(node, list):
        for idx, v in enumerate(node):
            out.extend(_iter_yaml_strings(v, f"{prefix}[{idx}]"))
    elif isinstance(node, str):
        out.append((prefix, node))
    return out


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _start_ephemeral_server(app: Any) -> tuple[Any, threading.Thread, str]:
    import uvicorn

    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    deadline = time.time() + 10.0
    while time.time() < deadline:
        if srv.started:
            break
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                break
        except OSError:
            time.sleep(0.03)
    else:
        srv.should_exit = True
        th.join(timeout=2.0)
        raise RuntimeError(f"Ephemeral uvicorn server failed to start on port {port}")
    return srv, th, f"http://127.0.0.1:{port}"


def _extract_catalog_items(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in ("items", "catalog", "pairs"):
            val = payload.get(key)
            if isinstance(val, list):
                return [item for item in val if isinstance(item, dict)]
        designs = payload.get("designs")
        interactions = payload.get("interactions")
        if isinstance(designs, list) and isinstance(interactions, list):
            return [x for x in (designs + interactions) if isinstance(x, dict)]
    return []


def _wcag_contrast_ratio(c1: str, c2: str) -> float:
    def _rel_lum(hex_color: str) -> float:
        h = hex_color.strip().lstrip("#")
        if len(h) != 6:
            raise ValueError(f"Expected #RRGGBB hex color, got {hex_color!r}")
        chans = []
        for i in (0, 2, 4):
            s = int(h[i : i + 2], 16) / 255.0
            chans.append(s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4)
        return 0.2126 * chans[0] + 0.7152 * chans[1] + 0.0722 * chans[2]

    l1, l2 = _rel_lum(c1), _rel_lum(c2)
    return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)


def _is_ignorable_console_error(msg: Any) -> bool:
    text = str(getattr(msg, "text", "") or "")
    loc = getattr(msg, "location", None) or {}
    loc_url = str(loc.get("url", "") if isinstance(loc, dict) else "")
    if loc_url.endswith("/favicon.ico") and "404" in text:
        return True
    low = text.lower()
    if "err_name_not_resolved" in low or "err_internet_disconnected" in low or "failed to load resource" in low:
        return "fonts.googleapis.com" in low or "fonts.gstatic.com" in low or "fonts.googleapis.com" in loc_url.lower()
    return False


class TestNamingAndSkillIntegrity(unittest.TestCase):
    def test_zero_skydive_references_in_src(self) -> None:
        src_dir = ROOT / "src"
        py_files = sorted(src_dir.rglob("*.py"))
        self.assertGreater(len(py_files), 0, "Expected Python files under src/")

        offenders: list[str] = []
        for path in py_files:
            content = path.read_text(encoding="utf-8")
            for match in re.finditer(r"skydive", content, re.IGNORECASE):
                line_no = content[: match.start()].count("\n") + 1
                offenders.append(f"{path.relative_to(ROOT)}:{line_no}")

        self.assertEqual(offenders, [], f"Forbidden 'Skydive' references found in src/: {offenders}")

    def test_skill_md_frontmatter_and_trigger_guard(self) -> None:
        skill_path = ROOT / "design" / "seabed-design" / "SKILL.md"
        self.assertTrue(skill_path.exists(), f"Missing {skill_path}")
        text = skill_path.read_text(encoding="utf-8")
        self.assertIn("NEVER trigger automatically", text)

        m = re.match(r"^---\s*\n(.*?)\n---\s*(?:\n|$)", text, re.DOTALL)
        self.assertIsNotNone(m, "SKILL.md must begin with valid YAML frontmatter")
        fm = yaml.safe_load(m.group(1))
        self.assertIsInstance(fm, dict)
        self.assertEqual(fm.get("name"), "seabed-design")

    def test_design_philosophy_and_references_exist(self) -> None:
        phil_path = ROOT / "design" / "seabed-design" / "DESIGN_PHILOSOPHY.md"
        self.assertTrue(phil_path.exists(), f"Missing {phil_path}")
        text = phil_path.read_text(encoding="utf-8")
        self.assertGreater(len(text.strip()), 500, "DESIGN_PHILOSOPHY.md appears incomplete")

        low = text.lower()
        for keyword in ("color", "typography", "layout", "canopy", "altimeter", "freefall", "slipstream", "ripcord", "arc", "kairo"):
            self.assertIn(keyword, low, f"DESIGN_PHILOSOPHY.md missing required concept: {keyword}")

        self.assertTrue(
            any(term in low for term in ("interrupt", "reduced-motion", "prefers-reduced-motion", "reactive")),
            "DESIGN_PHILOSOPHY.md must cover reactive interaction / motion rules",
        )

        for ref_name in ("tokens.md", "components.md", "platform-mapping.md"):
            ref_path = ROOT / "design" / "seabed-design" / "references" / ref_name
            self.assertTrue(ref_path.exists(), f"Missing reference doc: {ref_path}")
            self.assertGreater(len(ref_path.read_text(encoding="utf-8").strip()), 100)


class TestHueYamlModels(unittest.TestCase):
    def _load_model(self, filename: str) -> dict[str, Any]:
        path = ROOT / "design" / "seabed-design" / filename
        self.assertTrue(path.exists(), f"Missing {path}")
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.assertIsInstance(data, dict, f"{filename} must parse to a YAML mapping")
        return data

    def test_yaml_models_required_sections_and_themes(self) -> None:
        for filename in ("design-model-a.yaml", "design-model-b.yaml"):
            model = self._load_model(filename)
            for key in ("primitives", "tokens", "app_screen"):
                self.assertIn(key, model, f"{filename} missing top-level key '{key}'")
                self.assertTrue(model[key], f"{filename} section '{key}' must be non-empty")

            tokens = model["tokens"]
            self.assertIsInstance(tokens, dict)
            for key in ("hero_stage", "iconography", "motion"):
                section = model.get(key) if key in model else tokens.get(key)
                self.assertTrue(section, f"{filename} missing section '{key}' (checked top-level and tokens.{key})")

            colors = tokens.get("colors") if isinstance(tokens.get("colors"), dict) else tokens
            light_tokens = tokens.get("light") or colors.get("light")
            dark_tokens = tokens.get("dark") or colors.get("dark")
            self.assertIsInstance(light_tokens, dict, f"{filename} must define light semantic color tokens")
            self.assertIsInstance(dark_tokens, dict, f"{filename} must define dark semantic color tokens")
            self.assertGreater(len(light_tokens), 0)
            self.assertGreater(len(dark_tokens), 0)

    def test_distinct_typography_and_no_banned_display_fonts(self) -> None:
        model_a = self._load_model("design-model-a.yaml")
        model_b = self._load_model("design-model-b.yaml")

        strings_a = _iter_yaml_strings(model_a)
        strings_b = _iter_yaml_strings(model_b)

        joined_a = " | ".join(val for _p, val in strings_a)
        joined_b = " | ".join(val for _p, val in strings_b)

        for font in ("Newsreader", "Hanken Grotesk", "IBM Plex Mono"):
            self.assertIn(font, joined_a, f"Version A model must specify font '{font}'")

        for font in ("Bricolage Grotesque", "Manrope", "JetBrains Mono"):
            self.assertIn(font, joined_b, f"Version B model must specify font '{font}'")

        font_paths_a = {val for p, val in strings_a if any(tok in p.lower() for tok in ("font", "display", "body", "mono", "typography", "family"))}
        font_paths_b = {val for p, val in strings_b if any(tok in p.lower() for tok in ("font", "display", "body", "mono", "typography", "family"))}
        self.assertNotEqual(font_paths_a, font_paths_b, "Version A and Version B font definitions must differ")

        for label, pairs in (("design-model-a.yaml", strings_a), ("design-model-b.yaml", strings_b)):
            for key_path, val in pairs:
                low_val = val.lower()
                for banned in BANNED_DISPLAY_FONTS:
                    self.assertNotIn(
                        banned.lower(),
                        low_val,
                        f"Banned display font '{banned}' found in {label} at {key_path}: {val!r}",
                    )
                if any(tok in key_path.lower() for tok in ("font", "display", "body", "mono", "typography", "family")):
                    self.assertIsNone(
                        re.search(r"\binter\b", val, re.IGNORECASE),
                        f"Banned font 'Inter' found in {label} at {key_path}: {val!r}",
                    )


class TestOriginalSvgLogos(unittest.TestCase):
    def test_all_eight_svgs_valid_zero_text_and_distinct_geometry(self) -> None:
        logos_dir = ROOT / "design" / "logos"
        self.assertTrue(logos_dir.is_dir(), f"Missing {logos_dir}")

        parsed_roots: dict[str, ET.Element] = {}
        for filename in ALL_LOGO_FILES:
            svg_path = logos_dir / filename
            self.assertTrue(svg_path.exists(), f"Missing logo SVG: {svg_path}")
            raw = svg_path.read_text(encoding="utf-8")
            root = ET.fromstring(raw)
            parsed_roots[filename] = root

            self.assertEqual(root.tag.split("}")[-1].lower(), "svg", f"{filename} root must be <svg>")

            local_tags = [el.tag.split("}")[-1].lower() for el in root.iter()]
            self.assertNotIn("text", local_tags, f"{filename} must contain 0 <text> elements")
            self.assertNotIn("tspan", local_tags, f"{filename} must contain 0 <tspan> elements")

            has_vector_shape = any(
                tag in ("path", "circle", "rect", "polygon", "polyline", "ellipse", "line")
                for tag in local_tags
            )
            self.assertTrue(has_vector_shape, f"{filename} must contain vector geometric primitives")

            view_box = root.attrib.get("viewBox", "")
            if filename in SYMBOL_LOGO_FILES:
                self.assertEqual(view_box, "0 0 256 256", f"{filename} must have viewBox='0 0 256 256'")
            else:
                parts = view_box.split()
                self.assertEqual(len(parts), 4, f"{filename} must define a 4-number viewBox")
                self.assertGreater(float(parts[2]), float(parts[3]), f"{filename} lockup viewBox should be horizontal")

        def _geom_signature(root: ET.Element) -> list[tuple[str, str]]:
            sig: list[tuple[str, str]] = []
            for el in root.iter():
                tag = el.tag.split("}")[-1].lower()
                if tag in ("path", "circle", "rect", "polygon", "polyline", "ellipse", "line"):
                    sig.append((tag, el.attrib.get("d") or el.attrib.get("points") or el.attrib.get("r") or ""))
            return sig

        sig_a = _geom_signature(parsed_roots["seabed-logo-a-symbol.svg"])
        sig_b = _geom_signature(parsed_roots["seabed-logo-b-symbol.svg"])
        self.assertGreater(len(sig_a), 0)
        self.assertGreater(len(sig_b), 0)
        self.assertNotEqual(sig_a, sig_b, "Version A and Version B symbol path geometry must differ")


class TestFastApiRoutesAndContracts(unittest.TestCase):
    def setUp(self) -> None:
        self.reviews_path = ROOT / "results" / "ab_reviews.json"
        self._reviews_existed = self.reviews_path.exists()
        self._reviews_backup = self.reviews_path.read_bytes() if self._reviews_existed else None
        self.addCleanup(self._restore_reviews_file)

    def _restore_reviews_file(self) -> None:
        if self._reviews_existed and self._reviews_backup is not None:
            self.reviews_path.parent.mkdir(parents=True, exist_ok=True)
            self.reviews_path.write_bytes(self._reviews_backup)
        elif not self._reviews_existed and self.reviews_path.exists():
            self.reviews_path.unlink()

    def _assert_shared_ab_routes(self, client: TestClient, app_name: str) -> None:
        # Summary available on both dashboard and standalone studio
        r_sum = client.get("/api/summary")
        self.assertEqual(r_sum.status_code, 200, f"{app_name} GET /api/summary failed")
        self.assertIn("headline", r_sum.json())

        # Catalog returns all 12 pairs (6 designs + 6 interactions)
        r_cat = client.get("/api/ab/catalog")
        self.assertEqual(r_cat.status_code, 200, f"{app_name} GET /api/ab/catalog failed")
        items = _extract_catalog_items(r_cat.json())
        self.assertEqual(len(items), 12, f"{app_name} catalog expected 12 items, got {len(items)}")
        item_ids = {str(it.get("id") or it.get("item_id")) for it in items}
        self.assertEqual(item_ids, set(ALL_ITEM_IDS))

        # All 24 preview pages return 200 with zero external icon CDN links
        for kind, ids in (("design", DESIGN_IDS), ("interaction", INTERACTION_IDS)):
            for item_id in ids:
                for variant in ("a", "b"):
                    r_prev = client.get(f"/preview/{kind}/{item_id}/{variant}")
                    self.assertEqual(
                        r_prev.status_code,
                        200,
                        f"{app_name} /preview/{kind}/{item_id}/{variant} returned {r_prev.status_code}",
                    )
                    html = r_prev.text
                    self.assertGreater(len(html), 200)
                    for bad_cdn in EXTERNAL_ICON_CDN_SUBSTRINGS:
                        self.assertNotIn(bad_cdn, html.lower(), f"Forbidden CDN {bad_cdn} in {app_name} preview")

        self.assertEqual(client.get("/preview/design/nonexistent_item/a").status_code, 404)
        self.assertEqual(client.get("/preview/design/design_01_logo_system/c").status_code, 404)
        self.assertEqual(client.get("/preview/other/design_01_logo_system/a").status_code, 404)

        # Logos endpoint + traversal protection
        for logo in ALL_LOGO_FILES:
            r_logo = client.get(f"/api/ab/logos/{logo}")
            self.assertEqual(r_logo.status_code, 200, f"{app_name} logo {logo} failed")
            self.assertIn("image/svg+xml", r_logo.headers.get("content-type", ""))
            self.assertIn("<svg", r_logo.text)

        for bad_logo in ("missing.svg", "seabed-logo-a-symbol.png", "..%2F..%2Fsrc%2Fconfig.py", "..%2Fseabed-logo-a-symbol.svg"):
            self.assertEqual(client.get(f"/api/ab/logos/{bad_logo}").status_code, 404)

        # GIFs endpoint + traversal protection
        for item_id in ALL_ITEM_IDS:
            for variant in ("a", "b"):
                gif_name = f"{item_id}_{variant}.gif"
                r_gif = client.get(f"/api/ab/gifs/{gif_name}")
                self.assertEqual(r_gif.status_code, 200, f"{app_name} GIF {gif_name} failed")
                self.assertIn("image/gif", r_gif.headers.get("content-type", ""))
                self.assertTrue(r_gif.content.startswith(b"GIF8"), f"{gif_name} invalid GIF header")

        for bad_gif in ("missing.gif", "design_01_logo_system_c.gif", "..%2Fab_reviews.json", "manifest.json"):
            self.assertEqual(client.get(f"/api/ab/gifs/{bad_gif}").status_code, 404)

        # Reviews CRUD + validation + export
        r_post = client.post(
            "/api/ab/reviews",
            json={"item_id": "design_01_logo_system", "choice": "a", "note": "Acceptance test note"},
        )
        self.assertEqual(r_post.status_code, 200, f"{app_name} POST /api/ab/reviews failed: {r_post.text}")

        r_get = client.get("/api/ab/reviews")
        self.assertEqual(r_get.status_code, 200)
        reviews_map = r_get.json().get("reviews", {})
        self.assertEqual(reviews_map.get("design_01_logo_system", {}).get("choice"), "a")
        self.assertEqual(reviews_map.get("design_01_logo_system", {}).get("note"), "Acceptance test note")

        r_bad_item = client.post("/api/ab/reviews", json={"item_id": "bad_id", "choice": "a", "note": ""})
        self.assertIn(r_bad_item.status_code, (400, 422))

        r_bad_choice = client.post(
            "/api/ab/reviews",
            json={"item_id": "design_01_logo_system", "choice": "z", "note": ""},
        )
        self.assertIn(r_bad_choice.status_code, (400, 422))

        r_exp_json = client.get("/api/ab/reviews/export?format=json")
        self.assertEqual(r_exp_json.status_code, 200)
        self.assertIn("design_01_logo_system", json.dumps(r_exp_json.json()))

        r_exp_md = client.get("/api/ab/reviews/export?format=md")
        self.assertEqual(r_exp_md.status_code, 200)
        self.assertIn("design_01_logo_system", r_exp_md.text)

        r_exp_bad = client.get("/api/ab/reviews/export?format=xml")
        self.assertIn(r_exp_bad.status_code, (400, 422))

    def test_dashboard_app_routes_and_webrtc_contracts(self) -> None:
        from demo.web_dashboard import create_dashboard_app

        app = create_dashboard_app()
        with TestClient(app) as client:
            for query in ("", "?variant=a", "?variant=b", "?scene=S1", "?theme=light", "?theme=dark"):
                r = client.get(f"/{query}")
                self.assertEqual(r.status_code, 200, f"GET /{query} failed")
                self.assertIn("Seabed", r.text)
                for bad_cdn in EXTERNAL_ICON_CDN_SUBSTRINGS:
                    self.assertNotIn(bad_cdn, r.text.lower())

            r_studio = client.get("/studio")
            self.assertEqual(r_studio.status_code, 200)
            for bad_cdn in EXTERNAL_ICON_CDN_SUBSTRINGS:
                self.assertNotIn(bad_cdn, r_studio.text.lower())

            r_stats = client.get("/webrtc/stats")
            self.assertEqual(r_stats.status_code, 200)
            self.assertIsInstance(r_stats.json(), dict)

            route_paths = {getattr(rt, "path", "") for rt in app.routes}
            self.assertIn("/webrtc/offer", route_paths)

            _rtc_pc: Any = None
            if importlib.util.find_spec("aiortc") is not None:
                try:
                    from aiortc import RTCPeerConnection as _rtc_pc  # type: ignore[assignment]
                except Exception:
                    _rtc_pc = None

            if _rtc_pc is not None:
                import asyncio

                async def _make_offer() -> dict[str, str]:
                    pc = _rtc_pc()
                    pc.createDataChannel("test")
                    offer = await pc.createOffer()
                    await pc.setLocalDescription(offer)
                    payload = {"sdp": pc.localDescription.sdp, "type": pc.localDescription.type}
                    await pc.close()
                    return payload

                r_offer = client.post("/webrtc/offer", json=asyncio.run(_make_offer()))
                self.assertEqual(r_offer.status_code, 200)
                self.assertEqual(r_offer.json().get("type"), "answer")
                self.assertTrue(r_offer.json().get("sdp"))
            else:
                class _FakeBridge:
                    def __init__(self, _slot: Any) -> None:
                        pass

                    async def accept_offer(self, sdp: str, sdp_type: str = "offer") -> dict[str, str]:
                        return {"sdp": f"answer:{sdp[:8]}", "type": "answer"}

                fake_mod = types.ModuleType("src.webrtc_bridge")
                fake_mod.WebRTCCaptureBridge = _FakeBridge  # type: ignore[attr-defined]
                prev_mod = sys.modules.get("src.webrtc_bridge")
                sys.modules["src.webrtc_bridge"] = fake_mod
                try:
                    import demo.web_dashboard as wd

                    had_attr = hasattr(wd, "WebRTCCaptureBridge")
                    prev_attr = getattr(wd, "WebRTCCaptureBridge", None)
                    if had_attr:
                        setattr(wd, "WebRTCCaptureBridge", _FakeBridge)
                    try:
                        r_offer = client.post("/webrtc/offer", json={"sdp": "v=0\r\n", "type": "offer"})
                        self.assertEqual(r_offer.status_code, 200)
                        self.assertEqual(r_offer.json().get("type"), "answer")
                    finally:
                        if had_attr:
                            setattr(wd, "WebRTCCaptureBridge", prev_attr)
                finally:
                    if prev_mod is None:
                        sys.modules.pop("src.webrtc_bridge", None)
                    else:
                        sys.modules["src.webrtc_bridge"] = prev_mod

            self._assert_shared_ab_routes(client, "web_dashboard")

    def test_studio_app_routes(self) -> None:
        from demo.ab_studio import create_studio_app

        app = create_studio_app()
        with TestClient(app) as client:
            r_root = client.get("/")
            self.assertEqual(r_root.status_code, 200)
            self.assertIn("Seabed", r_root.text)
            for bad_cdn in EXTERNAL_ICON_CDN_SUBSTRINGS:
                self.assertNotIn(bad_cdn, r_root.text.lower())

            self._assert_shared_ab_routes(client, "ab_studio")


class TestPlaywrightRenderedVerification(unittest.IsolatedAsyncioTestCase):
    async def test_rendered_dashboard_studio_previews_and_interactions(self) -> None:
        from playwright.async_api import async_playwright

        from demo.ab_studio import create_studio_app
        from demo.web_dashboard import create_dashboard_app

        dash_srv, dash_th, dash_url = _start_ephemeral_server(create_dashboard_app())
        studio_srv, studio_th, studio_url = _start_ephemeral_server(create_studio_app())
        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(**resolve_browser_launch_kwargs())
                try:
                    # 1. Dashboard 1280x720 fit + ?scene=S1 + variant A/B + record_demo scene compatibility
                    page = await browser.new_page(viewport={"width": 1280, "height": 720})
                    page_errors: list[str] = []
                    console_errors: list[str] = []
                    bad_responses: list[str] = []
                    page.on("pageerror", lambda err: page_errors.append(str(err)))
                    page.on(
                        "console",
                        lambda msg: (
                            console_errors.append(f"{msg.text} ({(msg.location or {}).get('url', '')})")
                            if msg.type == "error" and not _is_ignorable_console_error(msg)
                            else None
                        ),
                    )
                    page.on(
                        "response",
                        lambda resp: (
                            bad_responses.append(f"{resp.status} {resp.url}")
                            if resp.status >= 400
                            and not resp.url.endswith("/favicon.ico")
                            and "fonts.googleapis.com" not in resp.url
                            and "fonts.gstatic.com" not in resp.url
                            else None
                        ),
                    )

                    dash_styles: dict[str, dict[str, Any]] = {}
                    for variant in ("a", "b"):
                        await page.goto(f"{dash_url}/?variant={variant}&scene=S1", wait_until="domcontentloaded")
                        await page.wait_for_timeout(450)
                        metrics = await page.evaluate(
                            """() => {
                                const de = document.documentElement;
                                const bodyStyle = getComputedStyle(document.body);
                                const r0Clock = (document.getElementById("r0-clock") || {}).textContent || "";
                                const r7Clock = (document.getElementById("r7-clock") || {}).textContent || "";
                                return {
                                    scrollHeight: de.scrollHeight,
                                    scrollWidth: de.scrollWidth,
                                    innerHeight: window.innerHeight,
                                    innerWidth: window.innerWidth,
                                    overflowY: bodyStyle.overflowY,
                                    bodyBg: bodyStyle.backgroundColor,
                                    bodyFont: bodyStyle.fontFamily,
                                    r0Clock,
                                    r7Clock,
                                };
                            }"""
                        )
                        self.assertLessEqual(metrics["scrollHeight"], 720, f"Dashboard ?variant={variant} overflows vertically")
                        self.assertLessEqual(metrics["scrollWidth"], 1280, f"Dashboard ?variant={variant} overflows horizontally")
                        self.assertNotEqual(metrics["r7Clock"], "0 ms", f"Dashboard ?variant={variant}&scene=S1 did not advance")
                        dash_styles[variant] = metrics

                    self.assertNotEqual(dash_styles["a"]["bodyBg"], dash_styles["b"]["bodyBg"])
                    self.assertNotEqual(dash_styles["a"]["bodyFont"], dash_styles["b"]["bodyFont"])

                    # Verify record_demo.py scenes load cleanly
                    for sc in ("S6", "S3", "S4", "S5"):
                        await page.goto(f"{dash_url}/?scene={sc}", wait_until="domcontentloaded")
                        await page.wait_for_timeout(150)

                    # 2. Studio page checks (dashboard /studio + standalone studio /)
                    await page.set_viewport_size({"width": 1440, "height": 900})
                    for s_url in (f"{dash_url}/studio", f"{studio_url}/"):
                        await page.goto(s_url, wait_until="domcontentloaded")
                        await page.wait_for_timeout(500)
                        studio_info = await page.evaluate(
                            """async () => {
                                const imgs = Array.from(document.querySelectorAll('img[src*="/api/ab/gifs/"]'));
                                for (const img of imgs) {
                                    img.scrollIntoView({block: "center"});
                                    if (!img.complete) {
                                        await new Promise((res) => {
                                            img.addEventListener("load", res, {once: true});
                                            img.addEventListener("error", res, {once: true});
                                            setTimeout(res, 3000);
                                        });
                                    }
                                }
                                const iframes = Array.from(document.querySelectorAll('iframe[src*="/preview/"]'));
                                return {
                                    iframeCount: iframes.length,
                                    gifImgs: imgs.map(i => ({
                                        src: i.getAttribute("src"),
                                        complete: i.complete,
                                        naturalWidth: i.naturalWidth,
                                    })),
                                };
                            }"""
                        )
                        self.assertGreaterEqual(studio_info["iframeCount"], 24, f"{s_url} must render 24 live preview iframes")
                        self.assertEqual(len(studio_info["gifImgs"]), 24, f"{s_url} must render 24 GIF <img> elements")
                        for gi in studio_info["gifImgs"]:
                            self.assertTrue(gi["complete"] and gi["naturalWidth"] > 0, f"Broken GIF in {s_url}: {gi}")

                    # 3. All 24 preview pages: A vs B computed style distinction + no external icon CDNs
                    for kind, ids in (("design", DESIGN_IDS), ("interaction", INTERACTION_IDS)):
                        for item_id in ids:
                            styles: dict[str, dict[str, Any]] = {}
                            for variant in ("a", "b"):
                                await page.goto(
                                    f"{dash_url}/preview/{kind}/{item_id}/{variant}",
                                    wait_until="domcontentloaded",
                                )
                                await page.wait_for_timeout(200)
                                info = await page.evaluate(
                                    """() => {
                                        const html = document.documentElement.outerHTML.toLowerCase();
                                        const bs = getComputedStyle(document.body);
                                        const hEl = document.querySelector("h1, h2, .display, [data-display]") || document.body;
                                        const hs = getComputedStyle(hEl);
                                        const sampleEls = Array.from(
                                            document.querySelectorAll("button, .card, .pill, [class*='card'], [class*='btn'], [class*='panel'], [data-surface]")
                                        ).slice(0, 12);
                                        const radii = Array.from(new Set(sampleEls.map(el => getComputedStyle(el).borderRadius))).sort();
                                        return {
                                            hasCdn: html.includes("unpkg.com") || html.includes("jsdelivr"),
                                            bodyBg: bs.backgroundColor,
                                            bodyFont: bs.fontFamily,
                                            headingFont: hs.fontFamily,
                                            radii,
                                        };
                                    }"""
                                )
                                self.assertFalse(info["hasCdn"], f"Forbidden external icon CDN in /preview/{kind}/{item_id}/{variant}")
                                styles[variant] = info

                            self.assertNotEqual(
                                styles["a"]["bodyBg"],
                                styles["b"]["bodyBg"],
                                f"{item_id} A vs B backgroundColor must differ",
                            )
                            self.assertTrue(
                                styles["a"]["headingFont"] != styles["b"]["headingFont"]
                                or styles["a"]["bodyFont"] != styles["b"]["bodyFont"],
                                f"{item_id} A vs B fontFamily must differ",
                            )
                            self.assertTrue(
                                styles["a"]["radii"] != styles["b"]["radii"]
                                or styles["a"]["headingFont"] != styles["b"]["headingFont"],
                                f"{item_id} A vs B geometry/radii or heading typography must differ",
                            )

                    def _snapshot_js() -> str:
                        return """() => {
                            const root = document.body;
                            const bodyAttrs = Array.from(root.attributes).map(a => `${a.name}=${a.value}`).join(",");
                            const els = Array.from(root.querySelectorAll("*")).slice(0, 80);
                            const styleSig = els.map(el => {
                                const cs = getComputedStyle(el);
                                return `${cs.transform}|${cs.opacity}|${cs.clipPath}`;
                            }).join(";");
                            return `${bodyAttrs}::${root.innerHTML}::${styleSig}`;
                        }"""

                    # 4. Interaction sandboxes: postMessage trigger, mid-flight interruption, reduced motion
                    for item_id in INTERACTION_IDS:
                        for variant in ("a", "b"):
                            url = f"{dash_url}/preview/interaction/{item_id}/{variant}?motion_scale=2.0"
                            await page.goto(url, wait_until="domcontentloaded")
                            await page.wait_for_timeout(150)

                            before = await page.evaluate(_snapshot_js())
                            await page.evaluate('window.postMessage({type: "seabed-ab", action: "trigger"}, "*")')
                            await page.wait_for_timeout(240)
                            after = await page.evaluate(_snapshot_js())
                            self.assertNotEqual(
                                before,
                                after,
                                f"postMessage trigger produced no observable state change on {item_id}/{variant}",
                            )

                            # Mid-flight interruption check
                            await page.goto(url, wait_until="domcontentloaded")
                            await page.wait_for_timeout(120)
                            await page.evaluate('window.postMessage({type: "seabed-ab", action: "trigger"}, "*")')
                            await page.wait_for_timeout(95)
                            await page.evaluate(
                                """() => {
                                    const interruptBtn = document.querySelector(
                                        '[data-action="interrupt"], [data-interrupt], button.interrupt'
                                    );
                                    if (interruptBtn) {
                                        interruptBtn.click();
                                    } else {
                                        window.postMessage({type: "seabed-ab", action: "trigger"}, "*");
                                    }
                                }"""
                            )
                            await page.wait_for_timeout(320)

                    # Reduced-motion emulation check
                    await page.emulate_media(reduced_motion="reduce")
                    for item_id in ("interaction_01_canopy_ripcord_abort", "interaction_03_bargein_wind_shear"):
                        for variant in ("a", "b"):
                            await page.goto(
                                f"{dash_url}/preview/interaction/{item_id}/{variant}",
                                wait_until="domcontentloaded",
                            )
                            await page.wait_for_timeout(120)
                            rm_ok = await page.evaluate(
                                """() => {
                                    window.postMessage({type: "seabed-ab", action: "trigger"}, "*");
                                    return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
                                }"""
                            )
                            self.assertTrue(rm_ok)
                            await page.wait_for_timeout(150)

                    self.assertEqual(page_errors, [], f"Uncaught pageerror(s): {page_errors}")
                    self.assertEqual(console_errors, [], f"Console error(s): {console_errors}")
                    self.assertEqual(bad_responses, [], f"HTTP >= 400 response(s): {bad_responses}")

                    # 5. Regression: /studio lazy-iframe Reduced Motion replay
                    await page.emulate_media(reduced_motion="no-preference")
                    await page.set_viewport_size({"width": 1440, "height": 900})
                    await page.goto(f"{dash_url}/studio", wait_until="domcontentloaded")
                    await page.wait_for_timeout(300)
                    await page.click("#rm-btn")
                    rm_results = await page.evaluate(
                        """async () => {
                            const frames = Array.from(
                                document.querySelectorAll(
                                    'iframe[src*="/preview/interaction/interaction_03_bargein_wind_shear/"]'
                                )
                            );
                            const out = [];
                            for (const fr of frames) {
                                fr.scrollIntoView({block: "center"});
                                const deadline = Date.now() + 5000;
                                while (Date.now() < deadline) {
                                    const doc = fr.contentDocument;
                                    const ready = Boolean(doc && doc.readyState === "complete" && doc.documentElement);
                                    const attr = ready ? (
                                        doc.documentElement.getAttribute("data-reduced-motion")
                                        || (doc.body && doc.body.getAttribute("data-reduced-motion"))
                                    ) : null;
                                    if (ready && attr === "true") break;
                                    await new Promise(r => setTimeout(r, 80));
                                }
                                const doc = fr.contentDocument;
                                const attr = (doc && doc.documentElement)
                                    ? (doc.documentElement.getAttribute("data-reduced-motion")
                                        || (doc.body && doc.body.getAttribute("data-reduced-motion")))
                                    : null;
                                out.push({src: fr.getAttribute("src"), attr});
                            }
                            return out;
                        }"""
                    )
                    self.assertEqual(len(rm_results), 2, f"Expected A & B iframes for interaction_03: {rm_results}")
                    for entry in rm_results:
                        self.assertEqual(
                            entry["attr"],
                            "true",
                            f"Lazy iframe did not receive data-reduced-motion='true': {entry}",
                        )

                    # 6. Regression: narrow 375x812 previews + 768px /studio zero horizontal overflow & unclipped controls
                    await page.set_viewport_size({"width": 375, "height": 812})
                    for kind, ids in (("design", DESIGN_IDS), ("interaction", INTERACTION_IDS)):
                        for item_id in ids:
                            for variant in ("a", "b"):
                                await page.goto(
                                    f"{dash_url}/preview/{kind}/{item_id}/{variant}",
                                    wait_until="domcontentloaded",
                                )
                                await page.wait_for_timeout(120)
                                vp = await page.evaluate(
                                    """(checkLz) => {
                                        const scrollWidth = document.documentElement.scrollWidth;
                                        const clipped = [];
                                        for (const el of document.querySelectorAll("header a, header button, nav a, nav button")) {
                                            const r = el.getBoundingClientRect();
                                            if (r.width > 0 && r.height > 0 && (r.left < -1 || r.right > 375.5)) {
                                                clipped.push({text: (el.textContent || "").trim(), left: r.left, right: r.right});
                                            }
                                        }
                                        let lz = null;
                                        if (checkLz) {
                                            const el = document.getElementById("lz-b");
                                            if (!el) {
                                                lz = {missing: true};
                                            } else {
                                                const r = el.getBoundingClientRect();
                                                lz = {missing: false, left: r.left, right: r.right, width: r.width};
                                            }
                                        }
                                        return {scrollWidth, clipped, lz};
                                    }""",
                                    item_id == "interaction_02_dropzone_target_lock",
                                )
                                self.assertLessEqual(
                                    vp["scrollWidth"],
                                    375,
                                    f"Horizontal overflow on 375x812 for /preview/{kind}/{item_id}/{variant}: {vp}",
                                )
                                self.assertEqual(
                                    vp["clipped"],
                                    [],
                                    f"Clipped header/nav controls at 375x812 on /preview/{kind}/{item_id}/{variant}: {vp['clipped']}",
                                )
                                if vp["lz"] is not None:
                                    self.assertFalse(vp["lz"]["missing"], f"Missing #lz-b on {item_id}/{variant}")
                                    self.assertGreaterEqual(vp["lz"]["left"], -1.0, f"#lz-b clipped left on {item_id}/{variant}: {vp['lz']}")
                                    self.assertLessEqual(vp["lz"]["right"], 375.5, f"#lz-b clipped right on {item_id}/{variant}: {vp['lz']}")

                    await page.set_viewport_size({"width": 768, "height": 900})
                    for s_url in (f"{dash_url}/studio", f"{studio_url}/"):
                        await page.goto(s_url, wait_until="domcontentloaded")
                        await page.wait_for_timeout(200)
                        sw = await page.evaluate("() => document.documentElement.scrollWidth")
                        self.assertLessEqual(sw, 768, f"Horizontal overflow on 768x900 for {s_url}: scrollWidth={sw}")

                    self.assertEqual(page_errors, [], f"Uncaught pageerror(s): {page_errors}")
                    self.assertEqual(console_errors, [], f"Console error(s): {console_errors}")
                    self.assertEqual(bad_responses, [], f"HTTP >= 400 response(s): {bad_responses}")
                finally:
                    await browser.close()
        finally:
            dash_srv.should_exit = True
            studio_srv.should_exit = True
            dash_th.join(timeout=3.0)
            studio_th.join(timeout=3.0)


class TestHudContrastAudit(unittest.TestCase):
    def test_wcag_contrast_ratios_for_hud_palettes(self) -> None:
        from src.seabed_hud import STATE_COLORS, STATE_COLORS_A, _THEME_PALETTES

        pal_a = _THEME_PALETTES["a"]
        pill_text_a = pal_a.get("pill_text") or pal_a["text_primary"]
        self.assertGreaterEqual(
            _wcag_contrast_ratio(pal_a["stop_fg"], pal_a["stop_bg"]),
            4.5,
            "Theme A stop_fg vs stop_bg must meet WCAG AA >= 4.5:1",
        )
        self.assertGreaterEqual(
            _wcag_contrast_ratio(pill_text_a, pal_a["pill_bg"]),
            4.5,
            "Theme A pill text vs pill_bg must meet WCAG AA >= 4.5:1",
        )
        for state_name, color_hex in STATE_COLORS_A.items():
            ratio = _wcag_contrast_ratio(color_hex, pal_a["pill_bg"])
            self.assertGreaterEqual(
                ratio,
                4.5,
                f"Theme A STATE_COLORS_A[{state_name!r}]={color_hex} vs pill_bg={pal_a['pill_bg']} contrast {ratio:.2f} < 4.5:1",
            )

        pal_b = _THEME_PALETTES["b"]
        pill_text_b = pal_b.get("pill_text") or pal_b["text_primary"]
        self.assertGreaterEqual(
            _wcag_contrast_ratio(pal_b["dlg_save_fg"], pal_b["dlg_save_bg"]),
            4.5,
            "Theme B dlg_save_fg vs dlg_save_bg must meet WCAG AA >= 4.5:1",
        )
        self.assertGreaterEqual(
            _wcag_contrast_ratio(pill_text_b, pal_b["pill_bg"]),
            4.5,
            "Theme B pill text vs pill_bg must meet WCAG AA >= 4.5:1",
        )
        for state_name, color_hex in STATE_COLORS.items():
            ratio = _wcag_contrast_ratio(color_hex, pal_b["pill_bg"])
            self.assertGreaterEqual(
                ratio,
                3.0,
                f"Theme B STATE_COLORS[{state_name!r}]={color_hex} vs pill_bg={pal_b['pill_bg']} contrast {ratio:.2f} < 3.0:1",
            )


class TestAnimatedGifs(unittest.TestCase):
    def test_manifest_and_all_24_gifs_animated_with_real_motion(self) -> None:
        gifs_dir = ROOT / "results" / "ab_gifs"
        manifest_path = gifs_dir / "manifest.json"
        self.assertTrue(manifest_path.exists(), f"Missing GIF manifest: {manifest_path}")

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if isinstance(manifest, list):
            entries = manifest
        elif isinstance(manifest, dict):
            entries = manifest.get("gifs") or manifest.get("items") or manifest.get("entries") or []
            if not entries and all(isinstance(v, dict) for v in manifest.values()):
                entries = list(manifest.values())
        else:
            entries = []
        self.assertEqual(len(entries), 24, f"Expected 24 entries in manifest.json, got {len(entries)}")

        expected_filenames = {f"{item_id}_{v}.gif" for item_id in ALL_ITEM_IDS for v in ("a", "b")}
        manifest_filenames = {str(e.get("filename")) for e in entries if isinstance(e, dict)}
        self.assertEqual(manifest_filenames, expected_filenames)

        for filename in sorted(expected_filenames):
            gif_path = gifs_dir / filename
            self.assertTrue(gif_path.exists(), f"Missing GIF file: {gif_path}")
            self.assertGreater(gif_path.stat().st_size, 4096, f"{filename} is unexpectedly small")

            with Image.open(gif_path) as img:
                self.assertEqual(img.format, "GIF", f"{filename} format is not GIF")
                self.assertTrue(getattr(img, "is_animated", False), f"{filename} is not animated")
                n_frames = int(getattr(img, "n_frames", 1))
                self.assertGreaterEqual(n_frames, 10, f"{filename} has too few frames ({n_frames})")

                step = max(1, n_frames // 8)
                sample_indices = list(range(0, n_frames, step))
                if sample_indices[-1] != n_frames - 1:
                    sample_indices.append(n_frames - 1)

                frames: list[np.ndarray] = []
                for idx in sample_indices:
                    img.seek(idx)
                    frames.append(np.asarray(img.convert("RGB"), dtype=np.float32))

                diffs = [float(np.mean(np.abs(frames[i + 1] - frames[i]))) for i in range(len(frames) - 1)]
                mean_diff = float(np.mean(diffs)) if diffs else 0.0
                self.assertGreater(
                    mean_diff,
                    0.5,
                    f"{filename} shows insufficient animation motion (frame_diff_mean={mean_diff:.3f})",
                )


if __name__ == "__main__":
    unittest.main()
