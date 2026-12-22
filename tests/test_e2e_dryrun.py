"""End-to-end integration tests running R0 and R7 against local testbed + MockVLMServer."""

from __future__ import annotations

import pytest
from playwright.async_api import async_playwright

from benchmark.collector import CollectorServer
from benchmark.mock_vlm import MockVLMServer
from src.audio_bargein import SpeechEvent
from src.baseline import TraditionalBaselineAgent
from src.concurrent_agent import ConcurrentAgent
from src.config import AblationConfig, ProviderConfig
from src.executor import PlaywrightExecutor
from src.perception import PlaywrightCaptureBackend
from src.telemetry import now_ns


@pytest.mark.asyncio
async def test_e2e_r7_s1_s3_s4_s5_s6() -> None:
    col = CollectorServer(port=8768).start()
    mock = MockVLMServer(port=8772, fast_mode=True).start()
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--disable-gpu"])
            page = await browser.new_page(viewport={"width": 1280, "height": 720})
            cdp = await page.context.new_cdp_session(page)
            cap = PlaywrightCaptureBackend(page, cdp=cdp)
            exe = PlaywrightExecutor(page)
            prov = ProviderConfig.from_env("mock", mock_url=mock.base_url)

            # S1: R7 hits exact target
            await page.goto(f"{col.base_url}/?scenario=S1&seed=42")
            st = await page.evaluate("() => window.__TESTBED_API__.getState()")
            deploy = st["targets"]["DEPLOY_APP"]
            mock.set_targets({"DEPLOY_APP": (deploy["nx"], deploy["ny"])})
            agent = ConcurrentAgent(prov, AblationConfig.for_rung("R7"), cap, exe)
            await agent.start()
            pre, _ = await agent.observe_once()
            tr1 = await agent.run_trial("Click the DEPLOY APP button.", "t-s1", "S1", target_rect=deploy, pre_observed=pre)
            assert tr1.outcome == "ok" and tr1.click_hit is True and tr1.pixel_error_px <= 2.0

            # S3: Mid-inference modal popup -> 100% stale abort!
            await page.goto(f"{col.base_url}/?scenario=S3&seed=42")
            st3 = await page.evaluate("() => window.__TESTBED_API__.getState()")
            dep3 = st3["targets"]["DEPLOY_APP"]
            mock.set_targets({"DEPLOY_APP": (dep3["nx"], dep3["ny"])})
            pre3, _ = await agent.observe_once()

            async def _pop_modal() -> None:
                await page.evaluate("() => window.__TESTBED_API__.triggerModal(0)")

            tr3 = await agent.run_trial("Click DEPLOY APP", "t-s3", "S3", target_rect=dep3, pre_observed=pre3, on_req_sent=_pop_modal)
            assert tr3.stale_aborted is True and tr3.outcome == "stale_abort" and tr3.actions_executed == 0

            # S4: Mid-sentence barge-in -> <10ms cancel, 0 orphan clicks, hits GREEN!
            await page.goto(f"{col.base_url}/?scenario=S4&seed=42")
            st4 = await page.evaluate("() => window.__TESTBED_API__.getState()")
            mock.set_targets({
                "BLUE_BUTTON": (st4["targets"]["BLUE_BUTTON"]["nx"], st4["targets"]["BLUE_BUTTON"]["ny"]),
                "GREEN_BUTTON": (st4["targets"]["GREEN_BUTTON"]["nx"], st4["targets"]["GREEN_BUTTON"]["ny"]),
            })
            tr4 = await agent.run_bargein_trial(
                [
                    SpeechEvent(kind="partial", text="Click the blue button", ts_mono_ns=now_ns()),
                    SpeechEvent(kind="final", text="Click the blue button wait cancel click the green button", ts_mono_ns=now_ns(), latency_ms=12.0),
                ],
                trial_id="t-s4",
                target_green_rect=st4["targets"]["GREEN_BUTTON"],
            )
            assert tr4.bargein_cancel_ms < 10.0
            assert tr4.orphan_clicks == 0
            assert tr4.click_hit is True

            # S5: Idle blinking cursor -> 0 LLM calls!
            await page.goto(f"{col.base_url}/?scenario=S5&seed=42")
            idle = await agent.run_idle_monitor(duration_s=2.0)
            assert idle["llm_calls"] == 0 and idle["diff_triggers"] == 0

            # S6: 3-step form streaming execution
            await page.goto(f"{col.base_url}/?scenario=S6&seed=42")
            st6 = await page.evaluate("() => window.__TESTBED_API__.getState()")
            mock.set_targets({
                "WORKSPACE_INPUT": (st6["targets"]["WORKSPACE_INPUT"]["nx"], st6["targets"]["WORKSPACE_INPUT"]["ny"]),
                "DEPLOY_APP": (st6["targets"]["DEPLOY_APP"]["nx"], st6["targets"]["DEPLOY_APP"]["ny"]),
            })
            pre6, _ = await agent.observe_once()
            tr6 = await agent.run_trial("Click workspace input, type scogo, and click DEPLOY APP.", "t-s6", "S6", pre_observed=pre6)
            assert tr6.actions_executed == 3
            val = await page.input_value("#workspace-input")
            assert val == "scogo"

            # R0 baseline smoke check
            base = TraditionalBaselineAgent(prov, cap, exe)
            await page.goto(f"{col.base_url}/?scenario=S1&seed=42")
            st_r0 = await page.evaluate("() => window.__TESTBED_API__.getState()")
            mock.set_targets({"DEPLOY_APP": (st_r0["targets"]["DEPLOY_APP"]["nx"], st_r0["targets"]["DEPLOY_APP"]["ny"])})
            tr0 = await base.run_once("Click DEPLOY APP", "t-r0", "S1", target_rect=st_r0["targets"]["DEPLOY_APP"])
            assert tr0.outcome == "ok" and tr0.click_hit is True

            await agent.close()
            await browser.close()
    finally:
        mock.stop()
        col.stop()
