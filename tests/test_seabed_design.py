"""Automated verification suite for the Seabed dual A/B brand & UI redesign.

Covers:
1. Design philosophy & machine-readable token integrity (WCAG AA + A/B distinctness)
2. Pure-<path> vector logo suite validity (zero <text>/<tspan>, distinct A vs B)
3. Strict naming invariant (0 occurrences of forbidden term in src/)
4. Native HUD backward compatibility & WCAG 2.1 AA contrast for variant="a"|"b"
5. FastAPI dashboard & A/B Review Studio HTTP contracts + vote persistence/export
6. Headless Playwright rendering (zero console/page/asset errors, desktop & mobile
   overflow checks, interaction state mutation, mid-flight interrupt, reduced-motion)
7. Recorded animated GIF showcase verification (24 GIFs, real inter-frame motion)
"""

from __future__ import annotations

import json
import socket
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pytest
import uvicorn
from fastapi.testclient import TestClient
from PIL import Image
from playwright.sync_api import sync_playwright

from demo.ab_studio import create_studio_app
from demo.web_dashboard import create_dashboard_app
from design.seabed_tokens import (
    FONTS_DIR,
    HUD_CHROMA_KEY,
    HUD_STATE_KEYS,
    INTERACTION_IDS,
    SURFACE_IDS,
    contrast_ratio,
    load_tokens,
    validate_pair_distinctness,
    validate_token_spec,
)
from src.seabed_hud import STATE_COLORS, SeabedHUD, get_hud_theme

ROOT = Path(__file__).resolve().parent.parent
DESIGN_DIR = ROOT / "design"
LOGOS_DIR = DESIGN_DIR / "logos"
GIFS_DIR = ROOT / "results" / "ab_gifs"
FORBIDDEN_SRC_TERM = "sky" + "dive"


# ---------------------------------------------------------------------------
# 1. Design Philosophy & Token Integrity
# ---------------------------------------------------------------------------

def test_design_philosophy_and_token_specs_valid() -> None:
    phil = DESIGN_DIR / "DESIGN_PHILOSOPHY.md"
    assert phil.exists(), "design/DESIGN_PHILOSOPHY.md missing"
    assert phil.stat().st_size > 8000, "DESIGN_PHILOSOPHY.md appears unexpectedly short"

    spec_a = load_tokens("a")
    spec_b = load_tokens("b")
    assert validate_token_spec(spec_a) == []
    assert validate_token_spec(spec_b) == []
    assert validate_pair_distinctness(spec_a, spec_b) == []

    for v, spec in (("a", spec_a), ("b", spec_b)):
        css_file = DESIGN_DIR / f"tokens_{v}.css"
        assert css_file.exists()
        for face in spec["typography"]["font_faces"]:
            assert (FONTS_DIR / face["filename"]).exists(), f"Missing local OFL font {face['filename']}"


# ---------------------------------------------------------------------------
# 2. Pure-<path> Original Vector Logo Suite
# ---------------------------------------------------------------------------

def test_vector_logos_pure_path_and_distinct() -> None:
    expected = [
        f"seabed-{v}-{kind}.svg"
        for v in ("a", "b")
        for kind in ("symbol", "symbol-dark", "mono-dark", "mono-light", "lockup", "lockup-light")
    ]
    paths_by_symbol: dict[str, list[str]] = {}
    for name in expected:
        svg_path = LOGOS_DIR / name
        assert svg_path.exists(), f"Missing logo SVG: {name}"
        tree = ET.parse(svg_path)
        root = tree.getroot()
        tags = [el.tag.split("}")[-1] for el in root.iter()]
        assert "text" not in tags, f"Forbidden <text> in {name}"
        assert "tspan" not in tags, f"Forbidden <tspan> in {name}"
        assert "image" not in tags, f"Forbidden <image> in {name}"
        assert set(tags) == {"svg", "path"}, f"Non-path elements in {name}: {set(tags)}"
        d_values = [el.attrib.get("d", "").strip() for el in root.iter() if el.tag.endswith("path")]
        assert len(d_values) >= 3 and all(len(d) > 12 for d in d_values)
        if name.endswith("-symbol.svg"):
            paths_by_symbol[name] = d_values

    assert paths_by_symbol["seabed-a-symbol.svg"] != paths_by_symbol["seabed-b-symbol.svg"]


# ---------------------------------------------------------------------------
# 3. Strict Naming Invariant (0 occurrences in src/)
# ---------------------------------------------------------------------------

def test_zero_forbidden_term_in_src() -> None:
    hits: list[str] = []
    for py_file in (ROOT / "src").rglob("*.py"):
        text = py_file.read_text(encoding="utf-8", errors="ignore").lower()
        if FORBIDDEN_SRC_TERM in text:
            hits.append(str(py_file.relative_to(ROOT)))
    assert hits == [], f"Forbidden legacy term found in src/: {hits}"


# ---------------------------------------------------------------------------
# 4. Native HUD Backward Compatibility & WCAG AA Contrast
# ---------------------------------------------------------------------------

def test_hud_variant_backward_compatibility_and_wcag_aa() -> None:
    # Legacy default remains backward-compatible
    legacy_hud = SeabedHUD()
    assert legacy_hud.variant is None
    assert legacy_hud.theme["pill_bg"] == "#0A0F1C"
    assert legacy_hud.theme["states"]["LISTENING"]["accent"] == STATE_COLORS["LISTENING"]

    with pytest.raises(ValueError):
        get_hud_theme("unknown")

    for v in ("a", "b"):
        hud = SeabedHUD(variant=v)
        assert hud.variant == v
        th = hud.theme
        pill_bg = th["pill_bg"]
        assert pill_bg.upper() != HUD_CHROMA_KEY

        # Primary, secondary, and muted text on pill background meet WCAG AA (>= 4.5:1)
        assert contrast_ratio(th["text_primary"], pill_bg) >= 4.5
        assert contrast_ratio(th["text_secondary"], pill_bg) >= 4.5
        assert contrast_ratio(th["text_muted"], pill_bg) >= 4.5

        # All 7 runtime states meet AA badge contrast (>= 4.5:1) and non-text UI contrast (>= 3.0:1)
        for st in HUD_STATE_KEYS:
            st_pal = th["states"][st]
            assert contrast_ratio(st_pal["badge_fg"], pill_bg) >= 4.5, f"{v} {st} badge_fg < 4.5"
            assert contrast_ratio(st_pal["accent"], pill_bg) >= 3.0, f"{v} {st} accent < 3.0"
            assert contrast_ratio(st_pal["dot"], pill_bg) >= 3.0, f"{v} {st} dot < 3.0"

        # Buttons meet AA text contrast
        for btn_key in ("btn_mic", "btn_mic_muted", "btn_settings", "btn_stop", "btn_close"):
            btn = th[btn_key]
            assert contrast_ratio(btn["fg"], btn["bg"]) >= 4.5, f"{v} {btn_key} fg/bg < 4.5"

        # Overlay response/toast/labels meet AA text contrast
        ov = th["overlay"]
        assert contrast_ratio(ov["response_fg"], ov["response_bg"]) >= 4.5
        assert contrast_ratio(ov["toast_fg"], ov["toast_bg"]) >= 4.5
        assert contrast_ratio(ov["target_label_fg"], ov["target_label_bg"]) >= 4.5
        for rk in ("ASK", "STOP", "SAY"):
            assert contrast_ratio(ov["response_kinds"][rk], ov["response_bg"]) >= 4.5

        # Settings dialog meets AA text contrast
        stg = th["settings"]
        assert contrast_ratio(stg["fg"], stg["bg"]) >= 4.5
        assert contrast_ratio(stg["primary_btn_fg"], stg["primary_btn_bg"]) >= 4.5

    # Runtime switching works cleanly without Tk running
    hud_switch = SeabedHUD(variant="a")
    hud_switch.set_variant("b")
    assert hud_switch.variant == "b"
    assert hud_switch.theme["mode"] == "dark"
    hud_switch.set_variant(None)
    assert hud_switch.variant is None
    assert hud_switch.theme["pill_bg"] == "#0A0F1C"


# ---------------------------------------------------------------------------
# 5. FastAPI Dashboard & A/B Studio HTTP Contracts
# ---------------------------------------------------------------------------

def test_dashboard_and_studio_api_contracts(tmp_path: Path) -> None:
    votes_file = tmp_path / "ab_votes.json"
    app = create_dashboard_app(votes_path=votes_file)
    client = TestClient(app)

    # Default dashboard route serves Version B ("Limestone & Wind-Shear")
    r_default = client.get("/")
    assert r_default.status_code == 200
    assert 'data-variant="b"' in r_default.text

    # Dashboard preserved endpoints + explicit variant switching
    for v in ("a", "b"):
        r = client.get(f"/?variant={v}&theme=light")
        assert r.status_code == 200
        assert f'data-variant="{v}"' in r.text

    assert client.get("/api/summary").status_code == 200
    stats = client.get("/webrtc/stats")
    assert stats.status_code == 200
    assert isinstance(stats.json(), dict)

    # Studio mounted at /studio + standalone app
    r_studio = client.get("/studio")
    assert r_studio.status_code == 200
    assert "Seabed A/B Studio" in r_studio.text

    studio_standalone = TestClient(create_studio_app(votes_path=tmp_path / "votes_standalone.json"))
    assert studio_standalone.get("/").status_code == 200

    # All 6 surfaces x 2 + all 6 interactions x 2
    for sid in SURFACE_IDS:
        for v in ("a", "b"):
            rs = client.get(f"/surface/{sid}?variant={v}")
            assert rs.status_code == 200
            assert f'data-variant="{v}"' in rs.text

    for iid in INTERACTION_IDS:
        for v in ("a", "b"):
            ri = client.get(f"/interaction/{iid}?variant={v}")
            assert ri.status_code == 200
            assert f'data-interaction="{iid}"' in ri.text

    # Static assets
    assert client.get("/design/tokens_a.css").status_code == 200
    assert client.get("/design/tokens_b.css").status_code == 200
    assert client.get("/design/logos/seabed-a-symbol.svg").status_code == 200
    assert client.get("/design/logos/seabed-b-symbol.svg").status_code == 200

    # Voting persistence & JSON/MD export
    assert client.post("/api/votes", json={"item_key": "invalid", "choice": "a"}).status_code == 400
    assert client.post("/api/votes", json={"item_key": "surface:hero", "choice": "z"}).status_code == 400

    r_post = client.post(
        "/api/votes",
        json={"item_key": "surface:hero", "choice": "a", "note": "Warm paper grain reads effortlessly"},
    )
    assert r_post.status_code == 200
    assert votes_file.exists()

    r_get = client.get("/api/votes")
    assert r_get.status_code == 200
    assert r_get.json()["votes"]["surface:hero"]["choice"] == "a"

    r_exp_json = client.get("/api/votes/export?format=json")
    assert r_exp_json.status_code == 200
    assert r_exp_json.json()["votes"]["surface:hero"]["note"] == "Warm paper grain reads effortlessly"

    r_exp_md = client.get("/api/votes/export?format=md")
    assert r_exp_md.status_code == 200
    assert "Seabed A/B Design Review Scorecard" in r_exp_md.text
    assert "Version A" in r_exp_md.text


# ---------------------------------------------------------------------------
# 6. Headless Playwright Render, Overflow, Interaction & Reduced-Motion Checks
# ---------------------------------------------------------------------------

def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def live_base_url(tmp_path_factory: pytest.TempPathFactory) -> str:
    votes_path = tmp_path_factory.mktemp("studio_pw") / "votes.json"
    port = _free_port()
    app = create_dashboard_app(votes_path=votes_path)
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10.0
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True


def test_playwright_surfaces_studio_and_interactions(live_base_url: str) -> None:
    console_errors: list[str] = []
    page_errors: list[str] = []
    failed_assets: list[str] = []

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1280, "height": 760})
        page = context.new_page()

        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
        page.on("pageerror", lambda exc: page_errors.append(str(exc)))
        page.on("response", lambda res: failed_assets.append(f"{res.status} {res.url}") if res.status >= 400 else None)

        # Studio loads cleanly with zero errors
        page.goto(f"{live_base_url}/studio", wait_until="networkidle")
        assert page.locator("#frame-a").count() == 1
        assert page.locator("#frame-b").count() == 1
        overflow_studio = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
        assert overflow_studio <= 1, f"Studio horizontal overflow: {overflow_studio}px"

        # All 6 surfaces (A & B) desktop + representative mobile overflow checks
        for sid in SURFACE_IDS:
            for v in ("a", "b"):
                page.set_viewport_size({"width": 1280, "height": 760})
                page.goto(f"{live_base_url}/surface/{sid}?variant={v}", wait_until="networkidle")
                ov = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
                assert ov <= 1, f"Desktop overflow on surface {sid} ({v}): {ov}px"

                if sid in ("hero", "workspace", "hud-pill", "logo-system"):
                    page.set_viewport_size({"width": 375, "height": 812})
                    page.wait_for_timeout(40)
                    ov_m = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
                    assert ov_m <= 1, f"Mobile 375px overflow on surface {sid} ({v}): {ov_m}px"

        # All 6 interactions (A & B): state mutation + mid-flight interrupt + reduced motion
        page.set_viewport_size({"width": 1280, "height": 760})
        for iid in INTERACTION_IDS:
            for v in ("a", "b"):
                page.goto(f"{live_base_url}/interaction/{iid}?variant={v}", wait_until="networkidle")
                before = page.evaluate("() => ({ st: window.SeabedStage.getState(), txt: document.getElementById('ix-status-readout').textContent })")
                page.evaluate("() => window.SeabedStage.trigger()")
                page.wait_for_timeout(120)
                after = page.evaluate("() => ({ st: window.SeabedStage.getState(), txt: document.getElementById('ix-status-readout').textContent })")
                assert after != before, f"Interaction {iid} ({v}) did not mutate on trigger"
                page.evaluate("() => window.SeabedStage.interrupt()")
                page.wait_for_timeout(40)
                page.evaluate("() => window.SeabedStage.reset()")

            # Reduced motion check (one per interaction)
            page.emulate_media(reduced_motion="reduce")
            page.goto(f"{live_base_url}/interaction/{iid}?variant=a&reduced_motion=1", wait_until="networkidle")
            assert page.evaluate("() => document.documentElement.getAttribute('data-reduced-motion') === 'true'")
            assert page.evaluate("() => window.__seabedIsReducedMotion() === true")
            page.evaluate("() => window.SeabedStage.trigger()")
            page.emulate_media(reduced_motion="no-preference")

        browser.close()

    assert console_errors == [], f"Console errors: {console_errors}"
    assert page_errors == [], f"Page errors: {page_errors}"
    assert failed_assets == [], f"Failed local assets: {failed_assets}"


# ---------------------------------------------------------------------------
# 7. Animated GIF Showcase Verification
# ---------------------------------------------------------------------------

def test_recorded_ab_gifs_animated_and_complete() -> None:
    manifest_path = GIFS_DIR / "manifest.json"
    assert manifest_path.exists(), "results/ab_gifs/manifest.json missing — run demo/record_ab_gifs.py"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    items = manifest.get("items", [])
    expected_files = {
        f"surface_{sid}_{v}.gif" for sid in SURFACE_IDS for v in ("a", "b")
    } | {
        f"interaction_{iid}_{v}.gif" for iid in INTERACTION_IDS for v in ("a", "b")
    }
    found_files = {it["filename"] for it in items}
    assert expected_files == found_files, f"Missing GIFs: {expected_files - found_files}"
    assert manifest.get("all_motion_verified") is True

    for it in items:
        gif_path = GIFS_DIR / it["filename"]
        assert gif_path.exists() and gif_path.stat().st_size > 10_000
        assert it["motion_verified"] is True
        assert it["frame_count"] >= 12
        assert it["duration_s"] >= 0.8

        # Direct Pillow verification on start vs mid frame
        with Image.open(gif_path) as im:
            n = getattr(im, "n_frames", 1)
            assert n >= 12
            im.seek(0)
            f0 = np.asarray(im.convert("RGB"), dtype=np.float32)
            max_delta = 0.0
            for probe in (n // 3, n // 2, (2 * n) // 3, n - 1):
                im.seek(probe)
                fp = np.asarray(im.convert("RGB"), dtype=np.float32)
                max_delta = max(max_delta, float(np.mean(np.abs(fp - f0))))
            assert max_delta > 0.35, f"GIF {it['filename']} appears static (max_delta={max_delta:.3f})"
