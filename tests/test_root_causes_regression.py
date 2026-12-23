"""Offline regression tests covering general architectural root causes found in live sessions.

Runs in <1s with zero network calls and zero STT quota usage.
"""

from __future__ import annotations

import asyncio
import time
import unittest
from unittest.mock import MagicMock

from src.audio_bargein import EnergyVADGate, GroqWhisperSTT, should_rescue_loud_bargein
from src.config import ProviderConfig
from src.dsl import ParsedAction
from src.general_planner import (
    GeneralPlanner,
    TaskState,
    _RepeatGuard,
    _StepOutcome,
    _requires_click_confirmation,
    redact_secrets_for_speech,
)
from src.os_state import OSStateSnapshot, UIElement, is_modal_elements


def _el(
    idx: int,
    name: str,
    control_type: str = "Button",
    is_chrome: bool = False,
    cx: int = 500,
    cy: int = 500,
    value: str = "",
) -> UIElement:
    return UIElement(
        idx=idx,
        control_type=control_type,
        name=name,
        value=value,
        rect=(cx - 40, cy - 16, cx + 40, cy + 16),
        cx=cx,
        cy=cy,
        is_chrome=is_chrome,
    )


def _make_planner(exec_ok: bool = True) -> GeneralPlanner:
    agent = MagicMock()
    agent.provider_cfg = ProviderConfig.from_env(provider_override="isoquant")
    agent.client = MagicMock()
    agent.client.record_action_text = MagicMock()
    agent.client._action_history = []
    agent.state.latest_frame.get = MagicMock(return_value=None)

    os_slot = MagicMock()
    app_index = MagicMock()
    app_index.installed_names = MagicMock(return_value=["Notepad", "Calculator"])

    executor = MagicMock()

    async def _exec(act: ParsedAction, _rect: tuple[int, int, int, int]):
        return MagicMock(ok=exec_ok, error="" if exec_ok else "mock_err")

    executor.execute = _exec
    return GeneralPlanner(agent=agent, os_slot=os_slot, app_index=app_index, executor=executor)


class TestModalChromeSuppression(unittest.TestCase):
    def test_modal_suppresses_chrome_tabs(self) -> None:
        snap = OSStateSnapshot(
            ts_mono_ns=time.perf_counter_ns(),
            win_title="API keys - Brave",
            win_rect=(0, 0, 1920, 1080),
            has_document=True,
            content_count=2,
            chrome_count=3,
            elements=[
                _el(1, "Close dialog", cx=1200, cy=450),
                _el(2, "Revoke key", cx=1150, cy=650),
                _el(3, "console.isoquant.com - Network error", "TabItem", is_chrome=True, cx=300, cy=30),
                _el(4, "Isoquant Console", "TabItem", is_chrome=True, cx=600, cy=30),
                _el(5, "Close", "Button", is_chrome=True, cx=1880, cy=25),
            ],
        )
        self.assertTrue(snap.is_modal())
        prompt = snap.format_for_prompt(installed_apps=[])
        self.assertIn("Close dialog", prompt)
        self.assertIn("Revoke key", prompt)
        self.assertNotIn("console.isoquant.com", prompt)
        self.assertNotIn("Isoquant Console", prompt)
        self.assertIn("suppressed during dialog", prompt)

    def test_normal_page_keeps_chrome(self) -> None:
        snap = OSStateSnapshot(
            ts_mono_ns=time.perf_counter_ns(),
            win_title="Example - Brave",
            win_rect=(0, 0, 1920, 1080),
            has_document=True,
            content_count=10,
            chrome_count=1,
            elements=[_el(i, f"Item {i}") for i in range(1, 10)]
            + [_el(10, "Cancel"), _el(11, "New Tab", is_chrome=True)],
        )
        self.assertFalse(is_modal_elements(snap.elements))
        prompt = snap.format_for_prompt(installed_apps=[])
        self.assertIn("New Tab", prompt)

    def test_network_error_page_not_treated_as_modal(self) -> None:
        elems = [
            _el(1, "Reload"),
            _el(2, "console.isoquant.com - Network error", "TabItem", is_chrome=True),
        ]
        self.assertFalse(is_modal_elements(elems))


class TestConfirmationAndSafety(unittest.TestCase):
    def test_asks_once_even_when_delete_in_goal(self) -> None:
        self.assertEqual(_requires_click_confirmation("Delete", "Delete the API key"), "delete")
        self.assertEqual(_requires_click_confirmation("Revoke Development", "Delete both keys"), "revoke")
        self.assertIsNone(
            _requires_click_confirmation("Revoke key", "Delete both keys", destructive_approved=True)
        )

    def test_confirmation_promotes_once_across_trigger_and_modal(self) -> None:
        planner = _make_planner()
        snap_list = OSStateSnapshot(
            ts_mono_ns=time.perf_counter_ns(),
            win_title="Console - Brave",
            win_rect=(0, 0, 1000, 1000),
            elements=[_el(7, "Revoke Development", cx=900, cy=420)],
        )
        task = TaskState(goal="Delete both development keys")
        out1 = _StepOutcome()
        asyncio.run(
            planner._execute_one_action(
                ParsedAction(kind="click", element_id=7, raw="C #7"),
                snap_list,
                snap_list.win_rect,
                task.goal,
                task,
                _RepeatGuard(),
                out1,
                dry_run=False,
            )
        )
        self.assertTrue(out1.saw_ask)
        self.assertTrue(task.awaiting_destructive_confirm)
        self.assertEqual(out1.actions_executed, 0)

        # User replies "Yes" -> LLM proceeds to click Revoke Development
        out2 = _StepOutcome()
        asyncio.run(
            planner._execute_one_action(
                ParsedAction(kind="click", element_id=7, raw="C #7"),
                snap_list,
                snap_list.win_rect,
                "Yes",
                task,
                _RepeatGuard(),
                out2,
                dry_run=False,
            )
        )
        self.assertFalse(out2.saw_ask)
        self.assertTrue(task.destructive_approved)
        self.assertEqual(out2.actions_executed, 1)

        # Inner modal "Revoke key" executes immediately without nagging a second time
        snap_modal = OSStateSnapshot(
            ts_mono_ns=time.perf_counter_ns(),
            win_title="Console - Brave",
            win_rect=(0, 0, 1000, 1000),
            elements=[_el(3, "Revoke key", cx=600, cy=600)],
        )
        out3 = _StepOutcome()
        asyncio.run(
            planner._execute_one_action(
                ParsedAction(kind="click", element_id=3, raw="C #3"),
                snap_modal,
                snap_modal.win_rect,
                "Yes",
                task,
                _RepeatGuard(),
                out3,
                dry_run=False,
            )
        )
        self.assertFalse(out3.saw_ask)
        self.assertEqual(out3.actions_executed, 1)

    def test_secret_redaction_for_speech(self) -> None:
        raw_aq = "API key copied: " + "AQ." + "TEST_DUMMY_KEY_0000000000000000_Mv9Q"
        raw_sk = "Key sk-proj1234567890abcdef1234 ready"
        red_aq = redact_secrets_for_speech(raw_aq)
        red_sk = redact_secrets_for_speech(raw_sk)
        self.assertNotIn("TEST_DUMMY_KEY", red_aq)
        self.assertIn("Mv9Q", red_aq)
        self.assertNotIn("1234567890abcdef", red_sk)
        self.assertIn("1234", red_sk)


class TestTaskLoopGuardsAndMemory(unittest.TestCase):
    def test_duplicate_say_breaks_loop(self) -> None:
        planner = _make_planner()
        snap = OSStateSnapshot(ts_mono_ns=time.perf_counter_ns(), win_title="Page", win_rect=(0, 0, 1000, 1000))
        task = TaskState(goal="Why did you say that?")
        msg = "I only opened the menu; I never confirmed a deletion."

        out1 = _StepOutcome()
        asyncio.run(
            planner._execute_one_action(
                ParsedAction(kind="say", text=msg, raw=f"SAY {msg}"),
                snap, snap.win_rect, task.goal, task, _RepeatGuard(), out1, dry_run=False,
            )
        )
        self.assertEqual(len(out1.spoken_parts), 1)
        self.assertTrue(any(h.startswith("SAY ") for h in task.history))

        out2 = _StepOutcome()
        asyncio.run(
            planner._execute_one_action(
                ParsedAction(kind="say", text=msg, raw=f"SAY {msg}"),
                snap, snap.win_rect, task.goal, task, _RepeatGuard(), out2, dry_run=False,
            )
        )
        self.assertTrue(out2.duplicate_blocked)
        self.assertTrue(out2.saw_done)
        self.assertEqual(len(out2.spoken_parts), 0)

    def test_duplicate_click_blocks_stuck_reload_allows_state_change(self) -> None:
        planner = _make_planner()
        snap = OSStateSnapshot(
            ts_mono_ns=time.perf_counter_ns(),
            win_title="console.isoquant.com - Brave",
            win_rect=(0, 0, 1000, 1000),
            elements=[_el(1, "Reload")],
        )
        task = TaskState(goal="Delete keys")
        out1 = _StepOutcome()
        asyncio.run(
            planner._execute_one_action(
                ParsedAction(kind="click", element_id=1, raw="C #1"),
                snap, snap.win_rect, task.goal, task, _RepeatGuard(), out1, dry_run=False,
            )
        )
        self.assertEqual(out1.actions_executed, 1)

        task.stuck_count = 1
        out2 = _StepOutcome()
        asyncio.run(
            planner._execute_one_action(
                ParsedAction(kind="click", element_id=1, raw="C #1"),
                snap, snap.win_rect, task.goal, task, _RepeatGuard(), out2, dry_run=False,
            )
        )
        self.assertTrue(out2.duplicate_blocked)
        self.assertEqual(out2.actions_executed, 0)

        # Different page signature resets comparison and permits clicking again
        snap2 = OSStateSnapshot(
            ts_mono_ns=time.perf_counter_ns(),
            win_title="console.isoquant.com - Brave",
            win_rect=(0, 0, 1000, 1000),
            elements=[_el(1, "Reload"), _el(2, "Retry now")],
        )
        out3 = _StepOutcome()
        asyncio.run(
            planner._execute_one_action(
                ParsedAction(kind="click", element_id=1, raw="C #1"),
                snap2, snap2.win_rect, task.goal, task, _RepeatGuard(), out3, dry_run=False,
            )
        )
        self.assertFalse(out3.duplicate_blocked)
        self.assertEqual(out3.actions_executed, 1)

    def test_milestones_preserve_delete_over_trailing_click(self) -> None:
        task = TaskState(goal="Delete API key")
        for m in ("Click View more actions", "Click Delete key", "Click Delete", "Click Cancel", "Click View more actions", "Click Copy", "Click Back"):
            task.add_milestone(m)
        joined = " -> ".join(task.milestones)
        self.assertIn("Click Delete", joined)

    def test_smart_settle_waits_for_spa_content(self) -> None:
        planner = _make_planner()
        calls = {"n": 0}

        async def _refresh(_skip):
            calls["n"] += 1
            if calls["n"] == 1:
                return OSStateSnapshot(ts_mono_ns=time.perf_counter_ns(), win_title="Google AI Studio - Brave", content_count=0, elements=[])
            return OSStateSnapshot(
                ts_mono_ns=time.perf_counter_ns(),
                win_title="API keys | Google AI Studio - Brave",
                content_count=6,
                elements=[_el(i, f"Btn {i}") for i in range(1, 7)],
            )

        planner.os_slot.refresh = _refresh
        cur, _settle_ms, _obs_ms = asyncio.run(planner._smart_settle(0.05, "Old - Brave", launched_url=True))
        self.assertEqual(calls["n"], 2)
        self.assertIsNotNone(cur)
        self.assertGreaterEqual(cur.content_count, 4)

    def test_focus_key_sets_settle_and_blocks_repeat_alt_tab(self) -> None:
        planner = _make_planner()
        snap = OSStateSnapshot(
            ts_mono_ns=time.perf_counter_ns(),
            win_title="IDE",
            hwnd=100,
            win_rect=(0, 0, 1000, 1000),
            content_count=1,
            elements=[_el(1, "Editor")],
        )
        task = TaskState(goal="Switch back to notepad.", initial_hwnd=100)
        out1 = _StepOutcome()
        asyncio.run(
            planner._execute_one_action(
                ParsedAction(kind="key", key="alt+tab", raw="K alt+tab"),
                snap, snap.win_rect, task.goal, task, _RepeatGuard(), out1, dry_run=False,
            )
        )
        self.assertGreaterEqual(out1.settle_s, 0.35)
        self.assertEqual(out1.actions_executed, 1)

        task.stuck_count = 1
        out2 = _StepOutcome()
        asyncio.run(
            planner._execute_one_action(
                ParsedAction(kind="key", key="alt+tab", raw="K alt+tab"),
                snap, snap.win_rect, task.goal, task, _RepeatGuard(), out2, dry_run=False,
            )
        )
        self.assertTrue(out2.duplicate_blocked)
        self.assertEqual(out2.actions_executed, 0)
        self.assertIn("WIN", task.scratchpad)

    def test_close_all_window_change_stops_loop_and_alt_f4_guards_new_hwnd(self) -> None:
        planner = _make_planner()
        snap_dialog = OSStateSnapshot(
            ts_mono_ns=time.perf_counter_ns(),
            win_title="",
            hwnd=200,
            win_rect=(0, 0, 1000, 1000),
            elements=[_el(2, "Close all")],
        )
        snap_ide = OSStateSnapshot(
            ts_mono_ns=time.perf_counter_ns(),
            win_title="Test IDE",
            hwnd=100,
            win_rect=(0, 0, 1000, 1000),
            elements=[_el(2, "Toggle Sidebar")],
        )

        async def _refresh(_skip):
            return snap_ide

        planner.os_slot.refresh = _refresh
        task = TaskState(goal="Do it.", step=1, initial_hwnd=200)
        first = _StepOutcome(provider="isoquant", model="deepseek-v4.1-flash")
        asyncio.run(
            planner._execute_one_action(
                ParsedAction(kind="click", element_id=2, raw="C #2"),
                snap_dialog, snap_dialog.win_rect, task.goal, task, _RepeatGuard(), first, dry_run=False,
            )
        )
        self.assertTrue(first.closed_window_action)
        first.saw_next = True
        planner._run_semantic_step = MagicMock(side_effect=AssertionError("Must not act on revealed window!"))
        res = asyncio.run(
            planner._continue_task_loop(
                "Do it.", task, snap_dialog, time.perf_counter_ns(), time.perf_counter_ns(), 0.0, 0.0, first, dry_run=False,
            )
        )
        self.assertEqual(res.outcome, "ok")
        self.assertEqual(res.steps_executed, 1)

        # Also verify K alt+f4 against a different hwnd pauses with ASK
        task2 = TaskState(goal="Do it.", initial_hwnd=200)
        out_f4 = _StepOutcome()
        asyncio.run(
            planner._execute_one_action(
                ParsedAction(kind="key", key="alt+f4", raw="K alt+f4"),
                snap_ide, snap_ide.win_rect, task2.goal, task2, _RepeatGuard(), out_f4, dry_run=False,
            )
        )
        self.assertTrue(out_f4.saw_ask)
        self.assertIn("Test IDE", out_f4.ask_question)

    def test_empty_next_terminates_after_two_steps(self) -> None:
        planner = _make_planner()
        snap = OSStateSnapshot(
            ts_mono_ns=time.perf_counter_ns(),
            win_title="IDE",
            hwnd=100,
            win_rect=(0, 0, 1000, 1000),
            content_count=1,
            elements=[_el(1, "Editor")],
        )

        async def _refresh(_skip):
            return snap

        async def _fake_step(*_a, **_kw):
            return _StepOutcome(saw_next=True, provider="isoquant", model="deepseek-v4.1-flash")

        planner.os_slot.refresh = _refresh
        planner._run_semantic_step = _fake_step
        task = TaskState(goal="Okay, good now.", step=1, initial_hwnd=100)
        first = _StepOutcome(saw_next=True, provider="isoquant", model="deepseek-v4.1-flash")
        res = asyncio.run(
            planner._continue_task_loop(
                "Okay, good now.", task, snap, time.perf_counter_ns(), time.perf_counter_ns(), 0.0, 0.0, first, dry_run=False,
            )
        )
        self.assertEqual(res.steps_executed, 2)

    def test_cancelled_result_preserves_failover_provider(self) -> None:
        planner = _make_planner()
        task = TaskState(goal="Switch back", step=2)
        out = _StepOutcome(cancelled=True, provider="isoquant", model="deepseek-v4.1-flash")
        res = planner._result_from_step(
            out, None, task, time.perf_counter_ns(), time.perf_counter_ns(),
            0.0, 0.0, (0, 0, 0, 0.0), 0, 0.0, 0.0, 0, 0.0, 0.0, "", "",
        )
        self.assertEqual(res.mode, "cancelled")
        self.assertEqual(res.provider, "isoquant")
        self.assertEqual(res.model, "deepseek-v4.1-flash")


class TestVADAndSTTBias(unittest.TestCase):
    def test_non_english_hallucination_rejected_on_english_stt(self) -> None:
        stt = GroqWhisperSTT(api_key="test", language="en")
        stt.prompt = "Seabed desktop voice assistant."
        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.json = MagicMock(return_value={"text": "Pjóðustef.", "segments": [{"no_speech_prob": 0.0, "avg_logprob": -0.49}]})
        fake_client = MagicMock()
        fake_client.post = MagicMock(return_value=fake_resp)
        stt._client = fake_client
        import numpy as np
        with self.assertRaises(RuntimeError):
            stt.transcribe(np.zeros(1600, dtype=np.float32))

    def test_loud_monosyllable_yes_rescued_quiet_noise_blocked(self) -> None:
        vad = EnergyVADGate(threshold=0.004, min_speech_ms=250.0, min_voiced_chunks=6)
        # Real clip_008_rejected_noise.wav metrics ("Yes")
        vad.last_utterance_dur_ms = 224.0
        vad.last_utterance_voiced_chunks = 7
        vad.last_utterance_metrics = {
            "start_thresh": 0.014,
            "speech_rms_ema": 0.06974,
            "mean_sb_rms": 0.09148,
            "median_sb_ratio": 0.756,
            "median_sb_flat": 0.008,
        }
        self.assertTrue(vad.is_last_utterance_valid())

        # Real clip_003_rejected_noise.wav metrics (quiet noise)
        vad.last_utterance_dur_ms = 160.0
        vad.last_utterance_voiced_chunks = 3
        vad.last_utterance_metrics = {
            "start_thresh": 0.004,
            "speech_rms_ema": 0.0,
            "mean_sb_rms": 0.00433,
            "median_sb_ratio": 0.588,
            "median_sb_flat": 0.0,
        }
        self.assertFalse(vad.is_last_utterance_valid())

    def test_loud_bargein_rescue_separates_speech_from_chatter(self) -> None:
        # Real clip_012 (loud short utterance while busy)
        self.assertTrue(
            should_rescue_loud_bargein({
                "voiced_chunks": 6,
                "bargein_thresh": 0.03488,
                "mean_sb_rms": 0.06474,
                "median_sb_rms": 0.04291,
                "median_sb_ratio": 0.768,
                "median_sb_flat": 0.003,
            })
        )
        # Real clip_013 (quieter chatter while busy)
        self.assertFalse(
            should_rescue_loud_bargein({
                "voiced_chunks": 9,
                "bargein_thresh": 0.03488,
                "mean_sb_rms": 0.02562,
                "median_sb_rms": 0.02328,
                "median_sb_ratio": 0.731,
                "median_sb_flat": 0.002,
            })
        )

    def test_stt_context_prompt_includes_dynamic_ui_labels(self) -> None:
        stt = GroqWhisperSTT(api_key="test")
        stt.set_context_prompt(
            ["Notepad", "Brave"],
            active_window_title="API keys | Google AI Studio - Brave",
            ui_labels=["Revoke Development", "Delete key", "Cancel"],
        )
        self.assertIn("Seabed", stt.prompt)
        self.assertIn("Studio", stt.prompt)
        self.assertIn("Revoke", stt.prompt)
        self.assertIn("Delete", stt.prompt)
        self.assertIn("Cancel", stt.prompt)

    def test_keep_thresh_and_foreground_gate_block_distant_chatter(self) -> None:
        vad = EnergyVADGate(threshold=0.004, min_speech_ms=250.0, min_voiced_chunks=6)
        vad.record_accepted_utterance(0.056)
        st, kt, _bi = vad.thresholds()
        self.assertGreaterEqual(kt, st * 0.54)

        # Distant Hindi chatter ("Haan" -> 'Hva?') blocked even before EMA warms up
        vad.last_utterance_dur_ms = 480.0
        vad.last_utterance_voiced_chunks = 10
        vad.last_utterance_metrics = {
            "start_thresh": 0.006,
            "speech_rms_ema": 0.0241,
            "mean_sb_rms": 0.0148,
            "max_sb_rms": 0.0335,
            "median_sb_ratio": 0.99,
            "median_sb_flat": 0.008,
        }
        self.assertFalse(vad.is_last_utterance_valid())

        # Quiet real "Notepad" (clip_005) and "Stop" (clip_012) preserved
        vad.last_utterance_metrics = {
            "start_thresh": 0.004,
            "speech_rms_ema": 0.0,
            "mean_sb_rms": 0.0241,
            "max_sb_rms": 0.0416,
            "median_sb_ratio": 0.908,
            "median_sb_flat": 0.002,
        }
        self.assertTrue(vad.is_last_utterance_valid())

        vad.last_utterance_metrics = {
            "start_thresh": 0.006,
            "speech_rms_ema": 0.0241,
            "mean_sb_rms": 0.0139,
            "max_sb_rms": 0.0579,
            "median_sb_ratio": 0.962,
            "median_sb_flat": 0.035,
        }
        self.assertTrue(vad.is_last_utterance_valid())

    def test_installed_names_keeps_notepad_before_admin_tools(self) -> None:
        from src.os_state import WindowsAppIndex
        idx = WindowsAppIndex(preload_async=False)
        idx._apps = {
            "component services": ("Component Services", "1"),
            "defragment and optimize drives": ("Defragment and Optimize Drives", "2"),
            "disk cleanup": ("Disk Cleanup", "3"),
            "antigravity": ("Antigravity", "4"),
            "brave": ("Brave", "5"),
            "notepad": ("Notepad", "6"),
            "spotify": ("Spotify", "7"),
        }
        idx._loaded.set()
        names = idx.installed_names(max_items=4)
        self.assertIn("Notepad", names)
        self.assertNotIn("Disk Cleanup", names)

    def test_gemini_transcribe_stt_parses_steps_and_vocab(self) -> None:
        from src.audio_bargein import GeminiTranscribeSTT
        import numpy as np

        stt = GeminiTranscribeSTT(api_key="test", language="en-IN")
        stt.set_context_prompt(["Notepad", "Calculator"], active_window_title="API keys - Brave", ui_labels=["Revoke key", "Cancel"])
        self.assertIn("Seabed", stt.custom_vocabulary)
        self.assertIn("Notepad", stt.custom_vocabulary)
        self.assertIn("Revoke", stt.custom_vocabulary)

        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.json = MagicMock(return_value={
            "steps": [{"type": "model_output", "content": [{"type": "text", "text": "Close this tab."}]}]
        })
        fake_client = MagicMock()
        fake_client.post = MagicMock(return_value=fake_resp)
        stt._client = fake_client
        tx, _ms = stt.transcribe(np.zeros(1600, dtype=np.float32))
        self.assertEqual(tx, "Close this tab.")

    def test_gemini_live_stt_turn_isolation_and_cleaning(self) -> None:
        from src.audio_bargein import (
            GeminiLiveSTT,
            _clean_stt_text,
            _float32_to_normalized_pcm16_bytes,
            _float32_to_pcm16_bytes,
        )
        import numpy as np

        self.assertEqual(_clean_stt_text(". Close this tab."), "Close this tab.")
        self.assertEqual(_clean_stt_text("  -- Open Notepad"), "Open Notepad")
        pcm = _float32_to_pcm16_bytes(np.array([0.0, 1.0, -1.0], dtype=np.float32))
        self.assertEqual(len(pcm), 6)
        quiet = np.array([0.0, 0.05, -0.05], dtype=np.float32)
        raw_s16 = np.frombuffer(_float32_to_pcm16_bytes(quiet), dtype="<i2")
        norm_s16 = np.frombuffer(_float32_to_normalized_pcm16_bytes(quiet), dtype="<i2")
        self.assertLess(int(np.max(np.abs(raw_s16))), 2000)
        self.assertGreater(int(np.max(np.abs(norm_s16))), 15000)

        interims: list[str] = []
        stt = GeminiLiveSTT(api_key="test", on_interim=interims.append)
        # Simulate turn 1 discarded + turn 2 active: stale fragments from turn 1 must never fire on_interim
        stt._pending_turn_ids = [1, 2]
        stt._discard_turn_ids = {1}
        stt._in_turn = True
        stt._handle_interim_text("Surfer.")
        stt._handle_final_fragment("Surfer.")
        self.assertEqual(interims, [])
        self.assertNotIn(1, stt._turn_parts)
        stt._handle_turn_complete()  # pops turn 1

        loop = asyncio.new_event_loop()
        try:
            fut = loop.create_future()
            stt._turn_futures[2] = fut
            stt._handle_interim_text(". Close this")
            stt._handle_final_fragment(". Close this tab.")
            stt._handle_turn_complete()
            self.assertEqual(interims, ["Close this"])
            self.assertEqual(fut.result(), "Close this tab.")
        finally:
            loop.close()

    def test_mark_cooldown_parses_groq_429_body_duration(self) -> None:
        planner = _make_planner()
        planner._mark_cooldown(
            "groq",
            "qwen/qwen3.8-27b",
            retry_after_s=0.0,
            error_text='{"error":{"message":"Rate limit reached. Please try again in 4h12m3.5s."}}',
        )
        rem = planner._model_cooldown[("groq", "qwen/qwen3.8-27b")] - time.monotonic()
        self.assertGreater(rem, 1700.0)
        self.assertLessEqual(rem, 1805.0)

    def test_gemini_live_stt_cancel_resets_session_instead_of_wedging(self) -> None:
        from src.audio_bargein import GeminiLiveSTT

        stt = GeminiLiveSTT(api_key="test")
        stt._turn_seq = 1
        stt._pending_turn_ids = [1]
        stt._in_turn = True
        fake_cm = MagicMock()

        async def _aexit(*_a):
            return None

        fake_cm.__aexit__ = _aexit
        stt._cm = fake_cm
        stt._session = MagicMock()

        asyncio.run(stt.cancel_utterance(1))
        self.assertIsNone(stt._session)
        self.assertEqual(stt._pending_turn_ids, [])
        self.assertFalse(stt._in_turn)

    def test_energy_vad_init_and_current_voiced_chunks(self) -> None:
        import numpy as np

        vad = EnergyVADGate()
        vad.process_chunk(np.zeros(512, dtype=np.float32))
        self.assertEqual(vad.current_voiced_chunks, 0)

    def test_sticky_vision_skips_look_bounce_on_unchanged_canvas_window(self) -> None:
        planner = _make_planner()
        snap = OSStateSnapshot(
            ts_mono_ns=time.perf_counter_ns(),
            hwnd=123,
            win_title="Subway Surfers - Brave",
            win_rect=(0, 0, 1920, 1080),
            content_count=20,
            elements=[_el(i, f"Item {i}") for i in range(1, 10)],
        )

        async def _refresh(_skip):
            return snap

        planner.os_slot.refresh = _refresh
        phases: list[str] = []

        async def _fake_vis(*_a, **_kw):
            phases.append("vision")
            if len(phases) >= 2:
                return _StepOutcome(actions_executed=1, used_vision=True, saw_done=True)
            return _StepOutcome(actions_executed=1, used_vision=True, saw_next=True, settle_s=0.05)

        async def _fake_sem(*_a, **_kw):
            phases.append("semantic")
            return _StepOutcome(actions_executed=0, need_vision=True)

        planner._run_vision_step = _fake_vis
        planner._run_semantic_step = _fake_sem
        task = TaskState(goal="play game", step=1)
        first = _StepOutcome(actions_executed=1, used_vision=True, saw_next=True, settle_s=0.05)
        res = asyncio.run(
            planner._continue_task_loop(
                "play game", task, snap, time.perf_counter_ns(), time.perf_counter_ns(), 0.0, 0.0, first, True
            )
        )
        self.assertEqual(res.outcome, "ok")
        self.assertEqual(phases, ["vision", "vision"])


    def test_dsl_accepts_optional_colon_after_keyword_commands(self) -> None:
        from src.dsl import parse_dsl_line

        a = parse_dsl_line("SAY: You're right, opening it now.")
        self.assertIsNotNone(a)
        self.assertEqual(a.kind, "say")
        self.assertEqual(a.text, "You're right, opening it now.")
        b = parse_dsl_line("FOCUS: Antigravity")
        self.assertIsNotNone(b)
        self.assertEqual(b.kind, "focus")
        self.assertEqual(b.text, "Antigravity")
        c = parse_dsl_line(r"CLIP line1\n\nline2")
        self.assertIsNotNone(c)
        self.assertEqual(c.text, "line1\n\nline2")

    def test_bargein_pre_action_clauses_merge_and_dedup_system_notes(self) -> None:
        planner = _make_planner()
        t1 = planner._init_task_for_command("Copy the post.")
        self.assertEqual(t1.goal, "Copy the post.")
        planner.save_interrupted_task()
        t2 = planner._init_task_for_command("and paste it in Antigravity.")
        self.assertIn("Copy the post.", t2.goal)
        self.assertIn("and paste it in Antigravity.", t2.goal)

        t2.add_note("SYSTEM", "Same warning")
        t2.add_note("SYSTEM", "Same warning")
        self.assertEqual(t2.scratchpad.count("Same warning"), 1)
        t2.add_note("READ", "A" * 1500)
        self.assertIn("A" * 1500, t2.scratchpad)

    def test_duplicate_focus_and_win_guards(self) -> None:
        planner = _make_planner()
        planner.executor.is_dry_run = False
        snap = OSStateSnapshot(
            ts_mono_ns=time.perf_counter_ns(),
            hwnd=55,
            win_title="Post | LinkedIn - Brave",
            win_rect=(0, 0, 1920, 1080),
            content_count=10,
            elements=[_el(1, "Like")],
        )
        task = TaskState(goal="copy post")
        out = _StepOutcome()
        guard = _RepeatGuard()
        handled, _ = asyncio.run(
            planner._execute_one_action(
                ParsedAction(kind="focus", text="Post | LinkedIn - Brave", raw="FOCUS Post | LinkedIn - Brave"),
                snap, (0, 0, 1920, 1080), "copy post", task, guard, out, dry_run=False,
            )
        )
        self.assertTrue(handled)
        self.assertTrue(out.duplicate_blocked)
        self.assertIn("Already focused", task.scratchpad)

    def test_steer_active_task_preserves_gathered_context(self) -> None:
        planner = _make_planner()
        task = planner._init_task_for_command("Copy this post.")
        task.add_note("READ", "Full LinkedIn post text here")
        task.add_history("READ (26 chars)")
        planner.steer_active_task("and paste it in Antigravity.", kind="continue")
        t2 = planner._init_task_for_command("and paste it in Antigravity.")
        self.assertIn("Copy this post.", t2.goal)
        self.assertIn("and paste it in Antigravity.", t2.goal)
        self.assertIn("Full LinkedIn post text here", t2.scratchpad)

    def test_turn_classifier_parses_decisions_response(self) -> None:
        from src.turn_classifier import TurnClassifier

        clf = TurnClassifier(api_key="test")
        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.json = MagicMock(return_value={"answers": {"turn": {"choice": "hold", "confidence": 0.99}}})
        fake_client = MagicMock()

        async def _post(*_a, **_kw):
            return fake_resp

        fake_client.post = _post
        clf._client = fake_client
        choice, conf, _ms = asyncio.run(clf.classify_eot("I want you to"))
        self.assertEqual(choice, "hold")
        self.assertAlmostEqual(conf, 0.99)

        fake_resp.json = MagicMock(return_value={"answers": {"intent": {"choice": "steer", "confidence": 0.93}}})
        intent, iconf, _ms = asyncio.run(clf.classify_bargein("Copy post", "This is not the whole post"))
        self.assertEqual(intent, "steer")
        self.assertAlmostEqual(iconf, 0.93)


if __name__ == "__main__":
    unittest.main()
