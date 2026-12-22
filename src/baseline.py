"""R0 Traditional Sequential Baseline agent.

Clean, idiomatic sequential loop with ZERO artificial sleeps:
  1. Capture full-resolution PNG screenshot
  2. Open fresh HTTP connection & send verbose JSON prompt
  3. Wait for complete non-streaming response
  4. json.loads() all actions
  5. Execute actions sequentially
"""

from __future__ import annotations

import math
from typing import Any

from src.config import AblationConfig, ProviderConfig
from src.dsl import parse_json_actions
from src.executor import PlaywrightExecutor
from src.llm_client import UnifiedVLMClient
from src.perception import PlaywrightCaptureBackend
from src.telemetry import TraceContext, now_ns, ns_to_ms


class TraditionalBaselineAgent:
    """R0: Idiomatic sequential capture -> send -> wait -> parse -> execute agent."""

    def __init__(self, provider_cfg: ProviderConfig, capture: PlaywrightCaptureBackend, executor: PlaywrightExecutor) -> None:
        self.ablation = AblationConfig.for_rung("R0")
        self.provider_cfg = provider_cfg
        self.capture = capture
        self.executor = executor
        self.client = UnifiedVLMClient(provider_cfg, self.ablation)

    async def run_once(
        self,
        instruction: str,
        trial_id: str,
        scenario: str,
        seed: int = 42,
        target_rect: dict[str, Any] | None = None,
        on_req_sent: Any = None,
    ) -> TraceContext:
        tr = TraceContext(
            trial_id=trial_id,
            rung="R0",
            scenario=scenario,
            model=self.provider_cfg.resolved_model(),
            provider=self.provider_cfg.provider,
            seed=seed,
        )
        tr.t_trigger_ns = now_ns()

        # 1. Capture full-resolution PNG (sequentially on critical path)
        tr.t_capture_start_ns = now_ns()
        snap = await self.capture.grab_frame(frame_id=1, fmt="png")
        tr.t_capture_end_ns = now_ns()
        tr.frame_seq = snap.frame_id
        img_b64, nbytes, _ = snap.get_png_b64()
        tr.t_encode_end_ns = now_ns()
        tr.payload_bytes = nbytes
        tr.frame_age_ms = snap.age_ms()

        # 2. Fresh cold HTTP request waiting for full response
        tr.t_req_send_ns = now_ns()
        if on_req_sent is not None:
            await on_req_sent()
        m = await self.client.complete_once(instruction, img_b64, image_mime="image/png")
        tr.t_first_byte_ns = tr.t_req_send_ns + int(m.ttft_ms * 1_000_000)
        tr.t_stream_end_ns = now_ns()
        tr.raw_output = m.raw_text
        tr.prompt_tokens = m.prompt_tokens
        tr.completion_tokens = m.completion_tokens
        tr.cached_tokens = m.cached_tokens
        tr.provider_queue_ms = m.provider_queue_ms
        tr.provider_prompt_ms = m.provider_prompt_ms
        tr.provider_completion_ms = m.provider_completion_ms
        tr.cost_usd = self.provider_cfg.estimate_cost_usd(m.prompt_tokens, m.completion_tokens, m.cached_tokens)

        if m.http_status != 200:
            tr.outcome = f"http_{m.http_status}"
            tr.finalize_clocks()
            return tr

        # 3. Parse full JSON after complete response arrives
        try:
            actions = parse_json_actions(m.raw_text)
        except Exception as exc:
            tr.outcome = "parse_error"
            tr.extra["parse_error"] = str(exc)
            tr.finalize_clocks()
            return tr
        tr.t_first_cmd_ns = now_ns()

        # 4. Execute sequentially (no staleness check in R0!)
        for idx, act in enumerate(actions):
            if act.kind == "done":
                break
            if idx == 0:
                tr.t_exec_start_ns = now_ns()
            res = await self.executor.execute(act, snap.win_rect)
            tr.actions_executed += 1
            if idx == 0:
                tr.t_exec_end_ns = now_ns()
                if act.kind in ("click", "double_click", "right_click"):
                    tr.clicked_xy_px = [res.screen_x, res.screen_y]
                    if target_rect:
                        cx, cy = target_rect["cx"], target_rect["cy"]
                        tr.target_xy_px = [cx, cy]
                        tr.pixel_error_px = round(math.hypot(res.screen_x - cx, res.screen_y - cy), 2)
                        tr.click_hit = (
                            target_rect["x"] <= res.screen_x <= target_rect["x"] + target_rect["w"]
                            and target_rect["y"] <= res.screen_y <= target_rect["y"] + target_rect["h"]
                        )
            tr.step_timestamps_ms[f"step_{idx+1}_{act.kind}"] = ns_to_ms(now_ns() - tr.t_trigger_ns)

        tr.t_all_actions_done_ns = now_ns()
        tr.finalize_clocks()
        return tr
