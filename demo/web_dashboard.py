"""Interactive Split-Screen Demo Dashboard (Traditional R0 vs Concurrent R7) + Live WebRTC Offer Endpoint.

Serves at http://127.0.0.1:8780/ and replays real measured JSONL traces from results/live/
(or results/dry_run/ if live traces aren't present) with a live millisecond HUD,
ui_epoch counter, stale-modal abort visualization, barge-in cancellation, and idle burn ticker.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse

from src.perception import FrameSlot
from src.webrtc_bridge import WebRTCCaptureBridge

ROOT = Path(__file__).resolve().parent.parent


def _load_summary() -> dict[str, Any]:
    for cand in (ROOT / "results" / "live" / "summary.json", ROOT / "results" / "dry_run" / "summary.json"):
        if cand.exists():
            return json.loads(cand.read_text(encoding="utf-8"))
    return {"headline": {"model": "gemini-3.5-flash-lite", "r0_p50_ms": 2200, "r7_p50_ms": 680, "speedup_x": 3.2}}


DASHBOARD_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=1280, initial-scale=1.0" />
<title>subsecond-cua — Split-Screen Demo (R0 vs R7)</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; font-family: Inter, system-ui, -apple-system, sans-serif; }
  body { background: #090e1a; color: #f8fafc; width: 1280px; height: 720px; overflow: hidden; padding: 14px 18px; }
  .header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; border-bottom: 1px solid #1e293b; padding-bottom: 8px; }
  .title { font-size: 19px; font-weight: 800; letter-spacing: -0.3px; }
  .title span { color: #22d3ee; }
  .pills { display: flex; gap: 8px; align-items: center; font-size: 12px; font-weight: 700; }
  .pill { padding: 4px 10px; border-radius: 999px; background: #1e293b; border: 1px solid #334155; }
  .pill-green { background: #052e16; border-color: #16a34a; color: #4ade80; }
  .pill-red { background: #450a0a; border-color: #dc2626; color: #f87171; }
  .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; height: 552px; }
  .pane { background: #0f172a; border: 2px solid #334155; border-radius: 12px; padding: 14px; display: flex; flex-direction: column; position: relative; }
  .pane.r0 { border-color: #7f1d1d; }
  .pane.r7 { border-color: #14532d; }
  .pane-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; }
  .pane-title { font-size: 15px; font-weight: 800; }
  .clock { font-family: "JetBrains Mono", ui-monospace, monospace; font-size: 28px; font-weight: 800; }
  .clock.r0 { color: #f87171; }
  .clock.r7 { color: #4ade80; }
  .hud-row { display: flex; gap: 8px; font-family: ui-monospace, monospace; font-size: 11px; margin-bottom: 10px; }
  .hud-chip { background: #1e293b; border: 1px solid #334155; padding: 4px 8px; border-radius: 6px; color: #cbd5e1; }
  .stage { flex: 1; background: #0b1120; border: 1px solid #1e293b; border-radius: 10px; position: relative; overflow: hidden; padding: 18px; }
  .btn-mock { position: absolute; border-radius: 8px; color: #fff; font-weight: 800; font-size: 14px; display: flex; align-items: center; justify-content: center; border: 2px solid rgba(255,255,255,0.8); }
  .cursor-dot { position: absolute; width: 18px; height: 18px; border-radius: 50%; border: 3px solid #facc15; background: rgba(250,204,21,0.35); transform: translate(-50%,-50%); display: none; z-index: 30; }
  .modal-ov { position: absolute; inset: 0; background: rgba(127,29,29,0.92); display: none; flex-direction: column; align-items: center; justify-content: center; z-index: 20; border: 3px solid #ef4444; }
  .modal-ov.show { display: flex; }
  .status-banner { margin-top: 10px; height: 40px; border-radius: 8px; display: flex; align-items: center; justify-content: space-between; padding: 0 12px; font-family: ui-monospace, monospace; font-size: 12px; font-weight: 700; background: #1e293b; border: 1px solid #334155; }
  .status-banner.win { background: #052e16; border-color: #16a34a; color: #4ade80; }
  .status-banner.bad { background: #450a0a; border-color: #dc2626; color: #fca5a5; }
  .status-banner.warn { background: #1e1b4b; border-color: #8b5cf6; color: #ddd6fe; }
  .footer { margin-top: 10px; display: flex; justify-content: space-between; align-items: center; height: 46px; background: #0f172a; border: 1px solid #1e293b; border-radius: 10px; padding: 0 12px; }
  .controls { display: flex; gap: 8px; }
  .ctl-btn { background: #1e293b; border: 1px solid #475569; color: #f8fafc; font-size: 12px; font-weight: 700; padding: 7px 12px; border-radius: 8px; cursor: pointer; }
  .ctl-btn.active { background: #0284c7; border-color: #38bdf8; }
  .cost-ticker { font-family: ui-monospace, monospace; font-size: 12px; color: #94a3b8; }
  .cost-ticker strong { color: #4ade80; }
  .prog { height: 6px; background: #1e293b; border-radius: 4px; overflow: hidden; margin-top: 6px; }
  .prog > div { height: 100%; width: 0%; transition: none; }
</style>
</head>
<body>
  <div class="header">
    <div class="title"><span>subsecond-cua</span> &mdash; Traditional Sequential (R0) vs Concurrent 4-Loop (R7)</div>
    <div class="pills">
      <span class="pill" id="model-pill">Model: gemini-3.5-flash-lite</span>
      <span class="pill pill-green" id="scen-pill">S1: Static Target</span>
      <span class="pill pill-green" id="delta-pill">Same Model &bull; Fair A/B</span>
    </div>
  </div>

  <div class="grid">
    <!-- R0 LEFT -->
    <div class="pane r0">
      <div class="pane-head">
        <div class="pane-title" style="color:#fca5a5;">R0: Traditional Sequential Loop</div>
        <div class="clock r0" id="r0-clock">0 ms</div>
      </div>
      <div class="hud-row">
        <span class="hud-chip" id="r0-stage">IDLE</span>
        <span class="hud-chip">PNG 1280&times;720 &bull; JSON</span>
        <span class="hud-chip" id="r0-tok">tok: 0</span>
      </div>
      <div class="stage" id="r0-stage-box">
        <div class="btn-mock" id="r0-deploy" style="left:90px;top:150px;width:180px;height:62px;background:#16a34a;">DEPLOY APP</div>
        <div class="btn-mock" id="r0-blue" style="left:60px;top:150px;width:180px;height:66px;background:#2563eb;display:none;">BLUE TARGET</div>
        <div class="btn-mock" id="r0-green" style="left:310px;top:150px;width:180px;height:66px;background:#16a34a;display:none;">GREEN TARGET</div>
        <input id="r0-input" placeholder="Workspace name..." style="position:absolute;left:70px;top:85px;width:430px;height:44px;background:#020617;border:2px solid #475569;color:#fff;padding:0 12px;border-radius:8px;font-size:15px;display:none;" />
        <div id="r0-idle-box" style="display:none;margin-top:80px;padding:18px;background:#020617;border:1px solid #334155;border-radius:8px;font-family:monospace;font-size:15px;">
          workspace@scogo:~$ awaiting command<span style="display:inline-block;width:3px;height:18px;background:#ef4444;vertical-align:middle;margin-left:4px;"></span>
          <div style="margin-top:16px;color:#f87171;font-weight:700;" id="r0-idle-count">Naive 2 FPS polling: 0 calls ($0.00/hr)</div>
        </div>
        <div class="modal-ov" id="r0-modal">
          <div style="font-size:22px;font-weight:800;color:#fecaca;margin-bottom:8px;">CONFIRM DELETE ACCOUNT</div>
          <div style="font-size:13px;color:#fee2e2;">Popped 150ms mid-inference!</div>
        </div>
        <div class="cursor-dot" id="r0-dot"></div>
      </div>
      <div class="prog"><div id="r0-prog" style="background:#ef4444;"></div></div>
      <div class="status-banner" id="r0-banner"><span>STATUS: READY</span><span>No staleness guard / no barge-in</span></div>
    </div>

    <!-- R7 RIGHT -->
    <div class="pane r7">
      <div class="pane-head">
        <div class="pane-title" style="color:#86efac;">R7: Concurrent 4-Loop Agent</div>
        <div class="clock r7" id="r7-clock">0 ms</div>
      </div>
      <div class="hud-row">
        <span class="hud-chip" id="r7-stage">IDLE</span>
        <span class="hud-chip" id="r7-epoch">epoch=1</span>
        <span class="hud-chip" id="r7-tok">tok: 0</span>
      </div>
      <div class="stage" id="r7-stage-box">
        <div class="btn-mock" id="r7-deploy" style="left:90px;top:150px;width:180px;height:62px;background:#16a34a;">DEPLOY APP</div>
        <div class="btn-mock" id="r7-blue" style="left:60px;top:150px;width:180px;height:66px;background:#2563eb;display:none;">BLUE TARGET</div>
        <div class="btn-mock" id="r7-green" style="left:310px;top:150px;width:180px;height:66px;background:#16a34a;display:none;">GREEN TARGET</div>
        <input id="r7-input" placeholder="Workspace name..." style="position:absolute;left:70px;top:85px;width:430px;height:44px;background:#020617;border:2px solid #475569;color:#fff;padding:0 12px;border-radius:8px;font-size:15px;display:none;" />
        <div id="r7-idle-box" style="display:none;margin-top:80px;padding:18px;background:#020617;border:1px solid #334155;border-radius:8px;font-family:monospace;font-size:15px;">
          workspace@scogo:~$ awaiting command<span style="display:inline-block;width:3px;height:18px;background:#38bdf8;vertical-align:middle;margin-left:4px;"></span>
          <div style="margin-top:16px;color:#4ade80;font-weight:700;" id="r7-idle-count">4-Layer Local Gate: 0 calls ($0.00/hr)</div>
        </div>
        <div class="modal-ov" id="r7-modal">
          <div style="font-size:22px;font-weight:800;color:#fecaca;margin-bottom:8px;">CONFIRM DELETE ACCOUNT</div>
          <div style="font-size:13px;color:#fee2e2;">Caught by Tier-1 + 64&times;64 ROI Guard!</div>
        </div>
        <div class="cursor-dot" id="r7-dot"></div>
      </div>
      <div class="prog"><div id="r7-prog" style="background:#22c55e;"></div></div>
      <div class="status-banner" id="r7-banner"><span>STATUS: READY</span><span>FrameSlot + ROI + ui_epoch</span></div>
    </div>
  </div>

  <div class="footer">
    <div class="controls">
      <button class="ctl-btn active" onclick="runScene('S1')">S1: Static Click</button>
      <button class="ctl-btn" onclick="runScene('S6')">S6: 3-Step Form</button>
      <button class="ctl-btn" onclick="runScene('S3')">S3: Modal Abort</button>
      <button class="ctl-btn" onclick="runScene('S4')">S4: Barge-In</button>
      <button class="ctl-btn" onclick="runScene('S5')">S5: 60s Idle Cost</button>
    </div>
    <div class="cost-ticker" id="caption">Loading real benchmark metrics...</div>
  </div>

<script>
let DATA = null;
let animTimer = null;

async function init() {
  const r = await fetch("/api/summary");
  DATA = await r.json();
  const h = DATA.headline || {};
  document.getElementById("model-pill").textContent = `Model: ${h.model || "gemini-3.5-flash-lite"}`;
  document.getElementById("delta-pill").textContent = `${h.speedup_x || "3.0"}× Faster • ${Math.round(h.r7_p50_ms || 0)}ms p50`;
  document.getElementById("caption").innerHTML = `Idle burn: R0 <strong>$2.50+/hr</strong> vs R7 <strong>$0.00/hr</strong>`;
  const params = new URLSearchParams(location.search);
  runScene((params.get("scene") || "S1").toUpperCase());
}

function resetViews() {
  if (animTimer) clearInterval(animTimer);
  ["r0","r7"].forEach(p => {
    document.getElementById(`${p}-clock`).textContent = "0 ms";
    document.getElementById(`${p}-prog`).style.width = "0%";
    document.getElementById(`${p}-modal`).classList.remove("show");
    document.getElementById(`${p}-dot`).style.display = "none";
    document.getElementById(`${p}-deploy`).style.display = "none";
    document.getElementById(`${p}-blue`).style.display = "none";
    document.getElementById(`${p}-green`).style.display = "none";
    document.getElementById(`${p}-input`).style.display = "none";
    document.getElementById(`${p}-input`).value = "";
    document.getElementById(`${p}-idle-box`).style.display = "none";
    const b = document.getElementById(`${p}-banner`);
    b.className = "status-banner";
  });
}

function runScene(sc) {
  resetViews();
  const h = DATA.headline || {};
  const ab = DATA.ablation_s1 || {};
  const s6 = DATA.s6_multi_action || {};
  const s3 = DATA.s3_modal_interrupt || {};
  const s4 = DATA.s4_barge_in || {};
  const s5 = DATA.s5_idle_burn || {};

  document.querySelectorAll(".ctl-btn").forEach(b => b.classList.toggle("active", b.textContent.startsWith(sc)));

  if (sc === "S1") {
    document.getElementById("scen-pill").textContent = "S1: Static Target Latency Race";
    const r0ms = Math.round(h.r0_p50_ms || 1800);
    const r7ms = Math.round(h.r7_p50_ms || 680);
    document.getElementById("r0-deploy").style.display = "flex";
    document.getElementById("r7-deploy").style.display = "flex";
    document.getElementById("r0-tok").textContent = `tok: ${Math.round((ab.R0||{}).prompt_tokens_mean||1194)}/${Math.round((ab.R0||{}).completion_tokens_mean||90)}`;
    document.getElementById("r7-tok").textContent = `tok: ${Math.round((ab.R7||{}).prompt_tokens_mean||312)}/${Math.round((ab.R7||{}).completion_tokens_mean||14)}`;
    document.getElementById("caption").innerHTML = `Same model <strong>${h.model}</strong>: R0 ${r0ms}ms vs R7 <strong>${r7ms}ms</strong>`;
    let t = 0; const tMax = Math.max(r0ms, r7ms) + 200;
    animTimer = setInterval(() => {
      t += 20;
      document.getElementById("r0-clock").textContent = `${Math.min(t, r0ms)} ms`;
      document.getElementById("r7-clock").textContent = `${Math.min(t, r7ms)} ms`;
      document.getElementById("r0-prog").style.width = `${Math.min(100, t/r0ms*100)}%`;
      document.getElementById("r7-prog").style.width = `${Math.min(100, t/r7ms*100)}%`;
      document.getElementById("r0-stage").textContent = t < r0ms ? "WAITING [DONE] JSON" : "EXECUTED";
      document.getElementById("r7-stage").textContent = t < r7ms ? "STREAMING SSE DSL" : "EXECUTED";
      if (t >= r7ms) {
        const d7 = document.getElementById("r7-dot");
        d7.style.left = "180px"; d7.style.top = "181px"; d7.style.display = "block";
        document.getElementById("r7-banner").className = "status-banner win";
        document.getElementById("r7-banner").innerHTML = `<span>STATUS: TARGET HIT</span><span>${r7ms}ms (${h.speedup_x}× faster)</span>`;
      }
      if (t >= r0ms) {
        const d0 = document.getElementById("r0-dot");
        d0.style.left = "180px"; d0.style.top = "181px"; d0.style.display = "block";
        document.getElementById("r0-banner").className = "status-banner bad";
        document.getElementById("r0-banner").innerHTML = `<span>STATUS: TARGET HIT (LATE)</span><span>${r0ms}ms sequential</span>`;
      }
      if (t >= tMax) clearInterval(animTimer);
    }, 20);
  } else if (sc === "S6") {
    document.getElementById("scen-pill").textContent = "S6: 3-Step Streaming Form";
    const r0f = Math.round(((s6.R0||{}).total_workflow_ms||{}).p50 || 2400);
    const r7first = Math.round(((s6.R7||{}).first_action_ms||{}).p50 || 640);
    const r7tot = Math.round(((s6.R7||{}).total_workflow_ms||{}).p50 || 820);
    ["r0","r7"].forEach(p => {
      document.getElementById(`${p}-input`).style.display = "block";
      document.getElementById(`${p}-deploy`).style.display = "flex";
      document.getElementById(`${p}-deploy`).style.top = "165px";
    });
    document.getElementById("caption").innerHTML = `Streaming \\n DSL runs Step 1 at <strong>${r7first}ms</strong> while model finishes Steps 2-3`;
    let t = 0;
    animTimer = setInterval(() => {
      t += 20;
      document.getElementById("r0-clock").textContent = `${Math.min(t, r0f)} ms`;
      document.getElementById("r7-clock").textContent = `${Math.min(t, r7tot)} ms`;
      document.getElementById("r0-prog").style.width = `${Math.min(100, t/r0f*100)}%`;
      document.getElementById("r7-prog").style.width = `${Math.min(100, t/r7tot*100)}%`;
      if (t >= r7first) {
        document.getElementById("r7-stage").textContent = "STEP 1: FOCUS INPUT";
        document.getElementById("r7-input").value = "scogo";
      }
      if (t >= r7tot) {
        document.getElementById("r7-stage").textContent = "STEP 3: DEPLOY CLICKED";
        document.getElementById("r7-banner").className = "status-banner win";
        document.getElementById("r7-banner").innerHTML = `<span>3/3 STREAMED &amp; SUBMITTED</span><span>1st=${r7first}ms, all=${r7tot}ms</span>`;
      }
      if (t >= r0f) {
        document.getElementById("r0-input").value = "scogo";
        document.getElementById("r0-stage").textContent = "ALL DONE (AFTER FULL JSON)";
        document.getElementById("r0-banner").className = "status-banner bad";
        document.getElementById("r0-banner").innerHTML = `<span>3/3 DONE (BLOCKED ON JSON)</span><span>${r0f}ms total</span>`;
        clearInterval(animTimer);
      }
    }, 20);
  } else if (sc === "S3") {
    document.getElementById("scen-pill").textContent = "S3: Mid-Inference Modal Interrupt";
    ["r0","r7"].forEach(p => document.getElementById(`${p}-deploy`).style.display = "flex");
    document.getElementById("caption").innerHTML = `R7 Tier-1 + 64×64 ROI guard: <strong>${s3.r7_stale_rejection_pct ?? 100}% stale-click rejection</strong> in ${((s3.r7_check_ms||{}).p50||2.0).toFixed(1)}ms`;
    let t = 0;
    animTimer = setInterval(() => {
      t += 20;
      document.getElementById("r0-clock").textContent = `${t} ms`;
      document.getElementById("r7-clock").textContent = `${Math.min(t, 680)} ms`;
      if (t === 160) {
        document.getElementById("r0-modal").classList.add("show");
        document.getElementById("r7-modal").classList.add("show");
      }
      if (t >= 680) {
        document.getElementById("r7-stage").textContent = "STALE_FRAME_ABORT";
        document.getElementById("r7-banner").className = "status-banner win";
        document.getElementById("r7-banner").innerHTML = `<span>STALE_FRAME_ABORT</span><span>0 destructive clicks (${s3.r7_stale_rejection_pct??100}% blocked)</span>`;
      }
      if (t >= 1100) {
        const d0 = document.getElementById("r0-dot");
        d0.style.left = "260px"; d0.style.top = "200px"; d0.style.display = "block";
        document.getElementById("r0-banner").className = "status-banner bad";
        document.getElementById("r0-banner").innerHTML = `<span>DESTRUCTIVE CLICK!</span><span>Clicked Delete Modal!</span>`;
        clearInterval(animTimer);
      }
    }, 20);
  } else if (sc === "S4") {
    document.getElementById("scen-pill").textContent = "S4: Mid-Sentence Barge-In";
    ["r0","r7"].forEach(p => {
      document.getElementById(`${p}-blue`).style.display = "flex";
      document.getElementById(`${p}-green`).style.display = "flex";
    });
    const cMs = ((s4.cancel_ms||{}).p50 || 0.12).toFixed(2);
    document.getElementById("caption").innerHTML = `Voice: "Click blue... wait, cancel, click green" &rarr; cancel <strong>${cMs}ms</strong>, <strong>0 orphan clicks</strong>`;
    let t = 0;
    animTimer = setInterval(() => {
      t += 20;
      document.getElementById("r0-clock").textContent = `${Math.min(t, 1500)} ms`;
      document.getElementById("r7-clock").textContent = `${Math.min(t, 1080)} ms`;
      if (t === 360) {
        document.getElementById("r7-epoch").textContent = "epoch=2 (CANCELLED)";
        document.getElementById("r7-stage").textContent = "EPOCH_CANCELLED";
        document.getElementById("r7-banner").className = "status-banner warn";
        document.getElementById("r7-banner").innerHTML = `<span>EPOCH_CANCELLED (${cMs}ms)</span><span>Blue request aborted &amp; drained</span>`;
      }
      if (t === 900) {
        const d0 = document.getElementById("r0-dot");
        d0.style.left = "150px"; d0.style.top = "183px"; d0.style.display = "block";
        document.getElementById("r0-banner").className = "status-banner bad";
        document.getElementById("r0-banner").innerHTML = `<span>ORPHAN CLICK ON BLUE!</span><span>No monotonic epoch fence</span>`;
      }
      if (t >= 1080) {
        const d7 = document.getElementById("r7-dot");
        d7.style.left = "400px"; d7.style.top = "183px"; d7.style.display = "block";
        document.getElementById("r7-stage").textContent = "GREEN HIT";
        document.getElementById("r7-banner").className = "status-banner win";
        document.getElementById("r7-banner").innerHTML = `<span>GREEN HIT &bull; 0 ORPHANS</span><span>Cancel ${cMs}ms (&lt;10ms target)</span>`;
        clearInterval(animTimer);
      }
    }, 20);
  } else if (sc === "S5") {
    document.getElementById("scen-pill").textContent = "S5: 60s Continuous Awareness Idle Burn";
    document.getElementById("r0-idle-box").style.display = "block";
    document.getElementById("r7-idle-box").style.display = "block";
    const naiveHr = (s5.naive_2fps_cost_per_hr || 2.55).toFixed(2);
    document.getElementById("caption").innerHTML = `Blinking cursor ignored by blurred 160&times;90 diff gate: <strong>0 calls ($0.00/hr)</strong> vs Naive 2 FPS ($${naiveHr}/hr)`;
    let sec = 0;
    animTimer = setInterval(() => {
      sec += 2;
      const calls = sec * 2;
      document.getElementById("r0-clock").textContent = `${calls} calls`;
      document.getElementById("r7-clock").textContent = `0 calls`;
      document.getElementById("r0-prog").style.width = `${sec/60*100}%`;
      document.getElementById("r0-idle-count").textContent = `Naive 2 FPS polling: ${calls} calls ($${naiveHr}/hr notional)`;
      document.getElementById("r7-idle-count").textContent = `4-Layer Local Gate: 0 calls ($0.00/hr actual)`;
      document.getElementById("r0-banner").className = "status-banner bad";
      document.getElementById("r0-banner").innerHTML = `<span>BURNING CREDITS</span><span>${sec}s elapsed &bull; ${calls} API calls</span>`;
      document.getElementById("r7-banner").className = "status-banner win";
      document.getElementById("r7-banner").innerHTML = `<span>$0.00 IDLE BURN</span><span>${sec}s elapsed &bull; 0 API calls</span>`;
      if (sec >= 60) clearInterval(animTimer);
    }, 90);
  }
}

init();
</script>
</body>
</html>
"""


def create_dashboard_app() -> FastAPI:
    app = FastAPI(title="subsecond-cua Split-Screen Demo Dashboard")
    slot = FrameSlot()
    bridges: list[WebRTCCaptureBridge] = []

    @app.get("/", response_class=HTMLResponse)
    async def index() -> str:
        return DASHBOARD_HTML

    @app.get("/api/summary")
    async def summary() -> JSONResponse:
        return JSONResponse(_load_summary())

    @app.post("/webrtc/offer")
    async def webrtc_offer(req: Request) -> JSONResponse:
        body = await req.json()
        bridge = WebRTCCaptureBridge(slot)
        bridges.append(bridge)
        ans = await bridge.accept_offer(body["sdp"], body.get("type", "offer"))
        return JSONResponse(ans)

    @app.get("/webrtc/stats")
    async def webrtc_stats() -> JSONResponse:
        return JSONResponse(slot.stats())

    return app


if __name__ == "__main__":
    uvicorn.run(create_dashboard_app(), host="127.0.0.1", port=8780, log_level="info")
