"""Seabed Side-by-Side A/B Review Studio.

Run standalone on http://127.0.0.1:8781/studio via `python -m demo.ab_studio`
or access mounted at `/studio` inside `demo/web_dashboard.py`.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from demo.design_surfaces import (
    INTERACTION_META,
    SURFACE_META,
    normalize_theme,
    normalize_variant,
    render_interaction,
    render_surface,
)
from design.seabed_tokens import INTERACTION_IDS, SURFACE_IDS, load_tokens

ROOT = Path(__file__).resolve().parent.parent
DESIGN_DIR = ROOT / "design"
GIFS_DIR = ROOT / "results" / "ab_gifs"
DEFAULT_VOTES_PATH = ROOT / "results" / "ab_votes.json"

ALL_REVIEW_ITEMS: list[dict[str, str]] = [
    {"key": f"surface:{sid}", "kind": "surface", "id": sid, **SURFACE_META[sid]}
    for sid in SURFACE_IDS
] + [
    {"key": f"interaction:{iid}", "kind": "interaction", "id": iid, **INTERACTION_META[iid]}
    for iid in INTERACTION_IDS
]
VALID_ITEM_KEYS: set[str] = {item["key"] for item in ALL_REVIEW_ITEMS}


def _load_votes(votes_path: Path) -> dict[str, Any]:
    if votes_path.exists():
        try:
            data = json.loads(votes_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("votes"), dict):
                return data
        except Exception:
            pass
    return {"product": "Seabed", "updated_at": None, "votes": {}}


def _save_votes(votes_path: Path, payload: dict[str, Any]) -> None:
    votes_path.parent.mkdir(parents=True, exist_ok=True)
    votes_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _load_gif_manifest() -> dict[str, Any]:
    manifest_path = GIFS_DIR / "manifest.json"
    if manifest_path.exists():
        try:
            return json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"items": [], "count": 0}


def _format_votes_markdown(votes_doc: dict[str, Any]) -> str:
    votes = votes_doc.get("votes", {})
    counts = {"a": 0, "b": 0, "tie": 0}
    lines = [
        "# Seabed A/B Design Review Scorecard",
        "",
        "- **Version A:** Alabaster & Canopy Flare (Fraunces + Plus Jakarta Sans + Warm Alabaster)",
        "- **Version B:** Limestone & Wind-Shear (Bricolage Grotesque + DM Sans + Honed Limestone)",
        "",
        "| Item | Category | Winner | Notes |",
        "|---|---|---|---|",
    ]
    for item in ALL_REVIEW_ITEMS:
        entry = votes.get(item["key"], {})
        choice = str(entry.get("choice", "")).lower()
        if choice in counts:
            counts[choice] += 1
        label = {"a": "Version A", "b": "Version B", "tie": "Tie"}.get(choice, "Undecided")
        note = str(entry.get("note", "")).replace("|", "\\|").strip()
        lines.append(f"| {item['title']} | {item['kind'].title()} | {label} | {note} |")

    decided = counts["a"] + counts["b"] + counts["tie"]
    lines.extend(
        [
            "",
            f"**Summary:** {decided}/{len(ALL_REVIEW_ITEMS)} decided — "
            f"Version A: {counts['a']} · Version B: {counts['b']} · Tie: {counts['tie']}",
            "",
        ]
    )
    return "\n".join(lines)


def _render_studio_html(initial_item: str = "surface:hero") -> str:
    spec_a = load_tokens("a")
    spec_b = load_tokens("b")
    items_json = json.dumps(ALL_REVIEW_ITEMS)
    safe_init = initial_item if initial_item in VALID_ITEM_KEYS else "surface:hero"
    return f"""<!DOCTYPE html>
<html lang="en" data-variant="a" data-theme="light">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Seabed — A/B Design &amp; Kinetic Review Studio</title>
<link rel="stylesheet" href="/design/tokens_a.css" />
<link rel="stylesheet" href="/design/tokens_b.css" />
<style>
  *, *::before, *::after {{ box-sizing: border-box; }}
  html, body {{
    margin: 0;
    padding: 0;
    min-height: 100%;
    background:
      radial-gradient(90% 70% at 10% 5%, #EFE6D8 0%, rgba(239,230,216,0) 60%),
      radial-gradient(80% 70% at 92% 10%, #E1ECE8 0%, rgba(225,236,232,0) 58%),
      #F2EFE9;
    background-attachment: fixed;
    color: #1C1917;
    font-family: 'Plus Jakarta Sans', 'Segoe UI', system-ui, sans-serif;
    overflow-x: hidden;
  }}
  button, input {{ font: inherit; color: inherit; }}
  button {{ cursor: pointer; }}
  button:focus-visible, input:focus-visible {{ outline: 2px solid #1C1917; outline-offset: 2px; }}

  .studio-wrap {{
    min-height: 100vh;
    padding: 10px;
  }}
  .studio-shell {{
    max-width: 1620px;
    margin: 0 auto;
    display: grid;
    grid-template-columns: 248px minmax(0, 1fr);
    gap: 10px;
    padding: 10px;
    border-radius: 24px;
    background: rgba(238, 235, 229, 0.90);
    border: 1px solid #D7D0C5;
    box-shadow: 0 2px 14px rgba(28, 25, 23, 0.06);
    min-height: calc(100vh - 20px);
  }}
  .studio-rail {{
    display: flex;
    flex-direction: column;
    gap: 10px;
    padding: 6px 4px;
    min-width: 0;
  }}
  .rail-head {{
    padding: 4px 8px 10px;
    border-bottom: 1px solid #D8D1C6;
  }}
  .rail-title {{
    font-family: 'Fraunces', Georgia, serif;
    font-size: 1.26rem;
    font-weight: 500;
    letter-spacing: -0.03em;
    margin: 0;
  }}
  .rail-sub {{
    font-family: 'IBM Plex Mono', ui-monospace, monospace;
    font-size: 0.68rem;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: #5B554E;
    margin-top: 3px;
  }}
  .rail-section-label {{
    font-family: 'IBM Plex Mono', ui-monospace, monospace;
    font-size: 0.66rem;
    letter-spacing: 0.13em;
    text-transform: uppercase;
    color: #5B554E;
    padding: 3px 8px 2px;
  }}
  .rail-list {{
    display: flex;
    flex-direction: column;
    gap: 2px;
  }}
  .rail-item {{
    width: 100%;
    text-align: left;
    border: 1px solid transparent;
    background: transparent;
    padding: 6px 8px;
    border-radius: 8px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
    font-size: 0.80rem;
    color: #4A443E;
  }}
  .rail-item:hover {{ background: rgba(255, 253, 249, 0.72); color: #1C1917; }}
  .rail-item.active {{
    background: #FFFDF9;
    color: #1C1917;
    border-color: #D4CCC0;
    font-weight: 600;
    box-shadow: 0 1px 4px rgba(28, 25, 23, 0.06);
  }}
  .vote-pill {{
    font-family: 'IBM Plex Mono', ui-monospace, monospace;
    font-size: 0.65rem;
    padding: 2px 6px;
    border-radius: 999px;
    border: 1px solid #D4CCC0;
    background: #EFEAE1;
    color: #5A534B;
    flex-shrink: 0;
  }}
  .vote-pill.v-a {{ background: #F8E8DF; border-color: #A14023; color: #A14023; }}
  .vote-pill.v-b {{ background: #DCECE9; border-color: #1D5754; color: #1D5754; }}
  .vote-pill.v-tie {{ background: #E2ECF4; border-color: #2B4F6B; color: #2B4F6B; }}

  .studio-canvas {{
    background: #FFFDF9;
    border-radius: 16px;
    border: 1px solid #DCD5C9;
    padding: 14px 16px;
    display: flex;
    flex-direction: column;
    gap: 12px;
    min-width: 0;
  }}
  .studio-toolbar {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
    padding-bottom: 10px;
    border-bottom: 1px solid #E5DFD4;
  }}
  .toolbar-cluster {{
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
  }}
  .st-btn {{
    padding: 6px 11px;
    border-radius: 999px;
    border: 1px solid #C8BFB3;
    background: #FAF8F4;
    color: #1C1917;
    font-size: 0.77rem;
    font-weight: 500;
    white-space: nowrap;
  }}
  .st-btn:hover {{ background: #EFECE5; }}
  .st-btn.active {{ background: #1C1917; color: #FAF6EE; border-color: #1C1917; }}
  .st-btn.neutral-primary {{ background: #262320; color: #FAF6EE; border-color: #262320; }}
  .st-btn.neutral-primary:hover {{ background: #383430; }}
  .st-btn.accent-a {{ background: #A14023; color: #FFFDF9; border-color: #A14023; }}
  .st-btn.accent-b {{ background: #1D5754; color: #FAFCFB; border-color: #1D5754; }}

  .item-banner {{
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    gap: 12px;
    flex-wrap: wrap;
  }}
  .item-title {{
    font-family: 'Fraunces', Georgia, serif;
    font-size: 1.32rem;
    font-weight: 500;
    margin: 2px 0 0;
    letter-spacing: -0.028em;
  }}

  .compare-grid {{
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 12px;
    flex: 1;
    min-height: 490px;
  }}
  .compare-grid.stacked {{
    grid-template-columns: 1fr;
  }}
  .variant-col {{
    display: flex;
    flex-direction: column;
    border-radius: 14px;
    border: 1px solid #DAD3C7;
    background: #F6F2EA;
    overflow: hidden;
    min-width: 0;
  }}
  .variant-col.col-b {{ background: #EDF2F0; border-color: #C7D4D0; }}
  .col-head {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 8px;
    padding: 8px 12px;
    border-bottom: 1px solid rgba(0, 0, 0, 0.08);
    font-size: 0.78rem;
  }}
  /* Scaled-to-fit desktop preview container so full compositions never clip */
  .col-frame-wrap {{
    flex: 1;
    position: relative;
    min-height: 440px;
    overflow: hidden;
    background: transparent;
  }}
  .col-frame-wrap.native-scroll {{
    overflow: auto;
  }}
  .col-frame-wrap iframe {{
    position: absolute;
    top: 0;
    left: 0;
    border: 0;
    display: block;
    transform-origin: top left;
  }}
  .col-frame-wrap.native-scroll iframe {{
    position: static;
    width: 100%;
    height: 100%;
    min-height: 520px;
    transform: none !important;
  }}
  .gif-stage {{
    display: none;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    padding: 12px;
    gap: 8px;
    min-height: 440px;
  }}
  .gif-stage img {{
    width: 100%;
    height: auto;
    border-radius: 10px;
    border: 1px solid rgba(0, 0, 0, 0.12);
    display: block;
  }}
  .gif-meta {{
    font-family: 'IBM Plex Mono', ui-monospace, monospace;
    font-size: 0.71rem;
    color: #4D4842;
  }}

  .vote-bar {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 8px;
    padding: 10px 12px;
    border-radius: 12px;
    background: #F4F1EA;
    border: 1px solid #DCD5C9;
  }}
  .vote-note {{
    flex: 1;
    min-width: 180px;
    padding: 6px 10px;
    border-radius: 8px;
    border: 1px solid #C6BDB1;
    background: #FFFDF9;
    font-size: 0.80rem;
  }}
  .tally-bar {{
    margin-top: auto;
    padding: 10px;
    border-radius: 12px;
    background: #FFFDF9;
    border: 1px solid #DCD5C9;
    font-family: 'IBM Plex Mono', ui-monospace, monospace;
    font-size: 0.71rem;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }}
  .utility-grid {{
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 6px;
  }}
  .utility-grid a {{
    text-decoration: none;
    text-align: center;
    padding: 5px 6px;
    font-size: 0.70rem;
  }}
  .utility-grid a.full-span {{
    grid-column: 1 / -1;
  }}
  @media (max-width: 1040px) {{
    .studio-shell {{ grid-template-columns: 1fr; }}
    .compare-grid {{ grid-template-columns: 1fr; }}
  }}
</style>
</head>
<body>
<div class="studio-wrap">
  <div class="studio-shell">
    <aside class="studio-rail">
      <div class="rail-head">
        <h1 class="rail-title">Seabed A/B Studio</h1>
        <div class="rail-sub">Dual Design &amp; Kinetic Review</div>
      </div>

      <div>
        <div class="rail-section-label">6 Design Surfaces</div>
        <div class="rail-list" id="rail-surfaces"></div>
      </div>

      <div>
        <div class="rail-section-label">6 Kinetic Interactions</div>
        <div class="rail-list" id="rail-interactions"></div>
      </div>

      <div class="tally-bar">
        <div id="tally-summary">0 / 12 reviewed</div>
        <div class="utility-grid">
          <a class="st-btn" href="/api/votes/export?format=json" target="_blank">Export JSON</a>
          <a class="st-btn" href="/api/votes/export?format=md" target="_blank">Export MD</a>
          <a class="st-btn full-span" href="/?variant=b">Open Live Dashboard (Version B) →</a>
        </div>
      </div>
    </aside>

    <section class="studio-canvas">
      <div class="studio-toolbar">
        <div class="toolbar-cluster">
          <button class="st-btn active" id="mode-live" type="button">Live Interactive</button>
          <button class="st-btn" id="mode-gif" type="button">Animated GIFs</button>
          <button class="st-btn neutral-primary" id="sync-trigger" type="button">Sync Trigger A + B</button>
          <button class="st-btn" id="sync-interrupt" type="button">Interrupt Mid-Flight</button>
          <button class="st-btn" id="sync-reset" type="button">Reset Both</button>
        </div>
        <div class="toolbar-cluster">
          <button class="st-btn" id="toggle-fit" type="button">View: Fit Frame</button>
          <button class="st-btn" id="toggle-theme" type="button">Theme: Light</button>
          <button class="st-btn" id="toggle-rm" type="button">Reduced Motion: Off</button>
        </div>
      </div>

      <div class="item-banner">
        <div>
          <div class="rail-sub" id="active-eyebrow">Surface</div>
          <h2 class="item-title" id="active-title">Hero &amp; Landing Surface</h2>
        </div>
        <div style="font-size:0.82rem;color:#524C46;max-width:58ch;" id="active-summary"></div>
      </div>

      <div class="compare-grid" id="compare-grid">
        <div class="variant-col col-a">
          <div class="col-head">
            <strong>Version A · {spec_a["meta"]["codename"]}</strong>
            <a id="open-a" href="#" target="_blank" style="font-size:0.73rem;color:#A14023;">Open full ↗</a>
          </div>
          <div class="col-frame-wrap" id="live-wrap-a">
            <iframe id="frame-a" title="Version A preview"></iframe>
          </div>
          <div class="gif-stage" id="gif-wrap-a">
            <img id="gif-img-a" alt="Version A animated GIF preview" />
            <div class="gif-meta" id="gif-meta-a">Loading GIF metadata…</div>
          </div>
        </div>

        <div class="variant-col col-b">
          <div class="col-head">
            <strong>Version B · {spec_b["meta"]["codename"]}</strong>
            <a id="open-b" href="#" target="_blank" style="font-size:0.73rem;color:#1D5754;">Open full ↗</a>
          </div>
          <div class="col-frame-wrap" id="live-wrap-b">
            <iframe id="frame-b" title="Version B preview"></iframe>
          </div>
          <div class="gif-stage" id="gif-wrap-b">
            <img id="gif-img-b" alt="Version B animated GIF preview" />
            <div class="gif-meta" id="gif-meta-b">Loading GIF metadata…</div>
          </div>
        </div>
      </div>

      <div class="vote-bar">
        <div class="toolbar-cluster">
          <button class="st-btn" id="vote-a" type="button">Pick Version A</button>
          <button class="st-btn" id="vote-tie" type="button">Tie</button>
          <button class="st-btn" id="vote-b" type="button">Pick Version B</button>
        </div>
        <input class="vote-note" id="vote-note" placeholder="Optional critique note for this pair…" />
        <button class="st-btn" id="save-note" type="button">Save Note</button>
        <span class="rail-sub" id="vote-saved-msg" style="margin:0;"></span>
      </div>
    </section>
  </div>
</div>

<script>
const ITEMS = {items_json};
let activeKey = "{safe_init}";
let viewMode = "live";
let fitMode = "fit"; // "fit" | "native"
let theme = "light";
let reducedMotion = false;
let votesMap = {{}};
let gifIndex = {{}};

const frameA = document.getElementById("frame-a");
const frameB = document.getElementById("frame-b");
const wrapA = document.getElementById("live-wrap-a");
const wrapB = document.getElementById("live-wrap-b");

function layoutIframes() {{
  const item = ITEMS.find(i => i.key === activeKey) || ITEMS[0];
  const virtualW = item.kind === "surface" ? 1140 : 940;
  const virtualH = item.kind === "surface" ? 760 : 590;
  [[wrapA, frameA], [wrapB, frameB]].forEach(([wrap, fr]) => {{
    if (!wrap || !fr) return;
    if (fitMode === "native") {{
      wrap.classList.add("native-scroll");
      fr.style.width = "100%";
      fr.style.height = "100%";
      fr.style.transform = "none";
      return;
    }}
    wrap.classList.remove("native-scroll");
    const rect = wrap.getBoundingClientRect();
    if (rect.width < 40 || rect.height < 40) return;
    const scale = Math.min(rect.width / virtualW, rect.height / virtualH, 1.0);
    const scaledH = Math.max(rect.height / scale, virtualH);
    fr.style.width = `${{virtualW}}px`;
    fr.style.height = `${{Math.round(scaledH)}}px`;
    fr.style.transform = `scale(${{scale.toFixed(4)}})`;
  }});
}}

if (window.ResizeObserver) {{
  const ro = new ResizeObserver(layoutIframes);
  ro.observe(wrapA);
  ro.observe(wrapB);
}}
window.addEventListener("resize", layoutIframes);

function buildUrl(item, variant, embedded) {{
  const base = item.kind === "surface" ? `/surface/${{item.id}}` : `/interaction/${{item.id}}`;
  const qs = new URLSearchParams({{
    variant,
    theme,
    reduced_motion: reducedMotion ? "1" : "0",
    embedded: embedded ? "1" : "0",
  }});
  return `${{base}}?${{qs.toString()}}`;
}}

function broadcast(cmd, value) {{
  [frameA, frameB].forEach(fr => {{
    try {{
      if (fr && fr.contentWindow) {{
        fr.contentWindow.postMessage({{ ns: "seabed-studio", cmd, value }}, "*");
      }}
    }} catch (_e) {{}}
  }});
}}

function renderRail() {{
  const surfEl = document.getElementById("rail-surfaces");
  const ixEl = document.getElementById("rail-interactions");
  surfEl.innerHTML = "";
  ixEl.innerHTML = "";
  let aCount = 0, bCount = 0, tieCount = 0;

  ITEMS.forEach(item => {{
    const v = (votesMap[item.key] || {{}}).choice || "";
    if (v === "a") aCount++;
    else if (v === "b") bCount++;
    else if (v === "tie") tieCount++;

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "rail-item" + (item.key === activeKey ? " active" : "");
    btn.dataset.itemKey = item.key;
    const pillCls = v ? `vote-pill v-${{v}}` : "vote-pill";
    const pillTxt = v ? v.toUpperCase() : "—";
    btn.innerHTML = `<span>${{item.title}}</span><span class="${{pillCls}}">${{pillTxt}}</span>`;
    btn.addEventListener("click", () => selectItem(item.key));
    (item.kind === "surface" ? surfEl : ixEl).appendChild(btn);
  }});
  const decided = aCount + bCount + tieCount;
  document.getElementById("tally-summary").textContent = `${{decided}}/${{ITEMS.length}} reviewed · A:${{aCount}} B:${{bCount}} Tie:${{tieCount}}`;
}}

function syncVoteButtons() {{
  const cur = votesMap[activeKey] || {{}};
  const ch = cur.choice || "";
  document.getElementById("vote-a").className = "st-btn" + (ch === "a" ? " accent-a" : "");
  document.getElementById("vote-b").className = "st-btn" + (ch === "b" ? " accent-b" : "");
  document.getElementById("vote-tie").className = "st-btn" + (ch === "tie" ? " active" : "");
  document.getElementById("vote-note").value = cur.note || "";
}}

function updateGifPanels(item) {{
  ["a", "b"].forEach(v => {{
    const key = `${{item.kind}}_${{item.id}}_${{v}}`;
    const meta = gifIndex[key];
    const img = document.getElementById(`gif-img-${{v}}`);
    const metaEl = document.getElementById(`gif-meta-${{v}}`);
    if (meta) {{
      img.src = `/results/ab_gifs/${{meta.filename}}`;
      img.style.display = "block";
      metaEl.textContent = `${{meta.filename}} · ${{meta.width}}×${{meta.height}} · ${{meta.frame_count}} frames · ${{meta.duration_s}}s · ${{(meta.size_bytes / 1024).toFixed(0)}} KB`;
    }} else {{
      img.removeAttribute("src");
      img.style.display = "none";
      metaEl.textContent = "Run `python -m demo.record_ab_gifs` to generate animated GIFs.";
    }}
  }});
}}

function selectItem(key) {{
  activeKey = key;
  const item = ITEMS.find(i => i.key === key) || ITEMS[0];
  document.getElementById("active-eyebrow").textContent = item.eyebrow;
  document.getElementById("active-title").textContent = item.title;
  document.getElementById("active-summary").textContent = item.summary;
  frameA.src = buildUrl(item, "a", true);
  frameB.src = buildUrl(item, "b", true);
  document.getElementById("open-a").href = buildUrl(item, "a", false);
  document.getElementById("open-b").href = buildUrl(item, "b", false);
  updateGifPanels(item);
  renderRail();
  syncVoteButtons();
  requestAnimationFrame(layoutIframes);
}}

function setViewMode(mode) {{
  viewMode = mode;
  document.getElementById("mode-live").classList.toggle("active", mode === "live");
  document.getElementById("mode-gif").classList.toggle("active", mode === "gif");
  ["a", "b"].forEach(v => {{
    document.getElementById(`live-wrap-${{v}}`).style.display = mode === "live" ? "block" : "none";
    document.getElementById(`gif-wrap-${{v}}`).style.display = mode === "gif" ? "flex" : "none";
  }});
  if (mode === "live") requestAnimationFrame(layoutIframes);
}}

async function persistVote(choice) {{
  const note = document.getElementById("vote-note").value.trim();
  const payload = {{ item_key: activeKey, choice: choice || (votesMap[activeKey] || {{}}).choice || "tie", note }};
  const r = await fetch("/api/votes", {{
    method: "POST",
    headers: {{ "Content-Type": "application/json" }},
    body: JSON.stringify(payload),
  }});
  const data = await r.json();
  votesMap = data.votes || {{}};
  renderRail();
  syncVoteButtons();
  const msg = document.getElementById("vote-saved-msg");
  msg.textContent = "Saved";
  setTimeout(() => {{ msg.textContent = ""; }}, 1400);
}}

document.getElementById("mode-live").addEventListener("click", () => setViewMode("live"));
document.getElementById("mode-gif").addEventListener("click", () => setViewMode("gif"));
document.getElementById("sync-trigger").addEventListener("click", () => broadcast("trigger"));
document.getElementById("sync-interrupt").addEventListener("click", () => broadcast("interrupt"));
document.getElementById("sync-reset").addEventListener("click", () => broadcast("reset"));
document.getElementById("toggle-fit").addEventListener("click", () => {{
  fitMode = fitMode === "fit" ? "native" : "fit";
  document.getElementById("toggle-fit").textContent = fitMode === "fit" ? "View: Fit Frame" : "View: 1:1 Scroll";
  layoutIframes();
}});
document.getElementById("toggle-theme").addEventListener("click", () => {{
  theme = theme === "light" ? "dark" : "light";
  document.getElementById("toggle-theme").textContent = `Theme: ${{theme === "dark" ? "Dark" : "Light"}}`;
  broadcast("theme", theme);
}});
document.getElementById("toggle-rm").addEventListener("click", () => {{
  reducedMotion = !reducedMotion;
  document.getElementById("toggle-rm").textContent = `Reduced Motion: ${{reducedMotion ? "On" : "Off"}}`;
  document.getElementById("toggle-rm").classList.toggle("active", reducedMotion);
  broadcast("reducedMotion", reducedMotion);
}});
document.getElementById("vote-a").addEventListener("click", () => persistVote("a"));
document.getElementById("vote-b").addEventListener("click", () => persistVote("b"));
document.getElementById("vote-tie").addEventListener("click", () => persistVote("tie"));
document.getElementById("save-note").addEventListener("click", () => persistVote(null));

async function boot() {{
  try {{
    const [vr, mr] = await Promise.all([fetch("/api/votes"), fetch("/api/design/manifest")]);
    const vd = await vr.json();
    votesMap = vd.votes || {{}};
    const md = await mr.json();
    ((md.gifs || {{}}).items || []).forEach(g => {{
      gifIndex[`${{g.kind}}_${{g.id}}_${{g.variant}}`] = g;
    }});
  }} catch (_e) {{}}
  selectItem(activeKey);
}}
boot();
</script>
</body>
</html>
"""


def mount_studio_routes(app: FastAPI, votes_path: Path | None = None) -> None:
    """Mount A/B Review Studio, design surfaces, interactions, voting APIs, and static assets onto ``app``."""
    vpath = votes_path or DEFAULT_VOTES_PATH

    if DESIGN_DIR.exists() and not any(getattr(r, "path", None) == "/design" for r in app.routes):
        app.mount("/design", StaticFiles(directory=str(DESIGN_DIR)), name="design-assets")
    GIFS_DIR.mkdir(parents=True, exist_ok=True)
    if not any(getattr(r, "path", None) == "/results/ab_gifs" for r in app.routes):
        app.mount("/results/ab_gifs", StaticFiles(directory=str(GIFS_DIR)), name="ab-gifs")

    @app.get("/studio", response_class=HTMLResponse)
    async def studio_index(item: str = Query(default="surface:hero")) -> HTMLResponse:
        return HTMLResponse(_render_studio_html(initial_item=item))

    @app.get("/surface/{surface_id}", response_class=HTMLResponse)
    async def surface_view(
        surface_id: str,
        variant: str = Query(default="a"),
        theme: str = Query(default="light"),
        reduced_motion: int = Query(default=0),
        embedded: int = Query(default=0),
        scene: str = Query(default="S1"),
    ) -> HTMLResponse:
        if surface_id not in SURFACE_IDS:
            raise HTTPException(status_code=404, detail=f"Unknown surface: {surface_id}")
        return HTMLResponse(
            render_surface(
                surface_id,
                variant=normalize_variant(variant),
                theme=normalize_theme(theme),
                reduced_motion=bool(reduced_motion),
                embedded=bool(embedded),
                initial_scene=scene.upper(),
            )
        )

    @app.get("/interaction/{interaction_id}", response_class=HTMLResponse)
    async def interaction_view(
        interaction_id: str,
        variant: str = Query(default="a"),
        theme: str = Query(default="light"),
        reduced_motion: int = Query(default=0),
        embedded: int = Query(default=0),
    ) -> HTMLResponse:
        if interaction_id not in INTERACTION_IDS:
            raise HTTPException(status_code=404, detail=f"Unknown interaction: {interaction_id}")
        return HTMLResponse(
            render_interaction(
                interaction_id,
                variant=normalize_variant(variant),
                theme=normalize_theme(theme),
                reduced_motion=bool(reduced_motion),
                embedded=bool(embedded),
            )
        )

    @app.get("/api/votes")
    async def get_votes() -> JSONResponse:
        return JSONResponse(_load_votes(vpath))

    @app.post("/api/votes")
    async def post_vote(req: Request) -> JSONResponse:
        body = await req.json()
        item_key = str(body.get("item_key", "")).strip()
        choice = str(body.get("choice", "")).strip().lower()
        note = str(body.get("note", "")).strip()[:400]
        if item_key not in VALID_ITEM_KEYS:
            raise HTTPException(status_code=400, detail=f"Invalid item_key: {item_key}")
        if choice not in ("a", "b", "tie"):
            raise HTTPException(status_code=400, detail="choice must be 'a', 'b', or 'tie'")
        doc = _load_votes(vpath)
        doc["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        doc["votes"][item_key] = {"choice": choice, "note": note, "updated_at": doc["updated_at"]}
        _save_votes(vpath, doc)
        return JSONResponse(doc)

    @app.get("/api/votes/export")
    async def export_votes(format: str = Query(default="json")):  # noqa: A002
        doc = _load_votes(vpath)
        fmt = format.strip().lower()
        if fmt in ("md", "markdown"):
            return PlainTextResponse(
                _format_votes_markdown(doc),
                media_type="text/markdown; charset=utf-8",
                headers={"Content-Disposition": 'inline; filename="seabed-ab-review.md"'},
            )
        return JSONResponse(doc)

    @app.get("/api/design/manifest")
    async def design_manifest() -> JSONResponse:
        return JSONResponse(
            {
                "product": "Seabed",
                "variants": {
                    "a": load_tokens("a")["meta"],
                    "b": load_tokens("b")["meta"],
                },
                "surfaces": list(SURFACE_IDS),
                "interactions": list(INTERACTION_IDS),
                "gifs": _load_gif_manifest(),
            }
        )


def create_studio_app(votes_path: Path | None = None) -> FastAPI:
    app = FastAPI(title="Seabed A/B Design Review Studio")
    mount_studio_routes(app, votes_path=votes_path)

    @app.get("/", response_class=HTMLResponse)
    async def root_redirect(item: str = Query(default="surface:hero")) -> HTMLResponse:
        return HTMLResponse(_render_studio_html(initial_item=item))

    return app


if __name__ == "__main__":
    uvicorn.run(create_studio_app(), host="127.0.0.1", port=8781, log_level="info")
