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
        self.assertFalse(out.duplicate_blocked)
        self.assertEqual(out.action_statuses, ["done"])
        self.assertIn("Already focused", task.scratchpad)
        # Repeating self-FOCUS on the same window in the next step MUST trigger the duplicate guard.
        out2 = _StepOutcome()
        handled2, _ = asyncio.run(
            planner._execute_one_action(
                ParsedAction(kind="focus", text="Post | LinkedIn - Brave", raw="FOCUS Post | LinkedIn - Brave"),
                snap, (0, 0, 1920, 1080), "copy post", task, guard, out2, dry_run=False,
            )
        )
        self.assertTrue(handled2)
        self.assertTrue(out2.duplicate_blocked)
        self.assertEqual(out2.action_statuses, ["blocked"])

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

    def test_seabed_controller_init_and_max_tokens_wiring(self) -> None:
        import sys
        from unittest.mock import patch
        import src.seabed_app as sa

        with patch.object(sys, "argv", ["seabed_app", "--dry-run", "--no-record-audio", "--no-tts"]):
            args = sa._parse_args()
        hud = MagicMock()
        hud.get_own_pids = MagicMock(return_value=set())
        ctrl = sa.SeabedController(args, hud)
        self.assertEqual(ctrl.ablation.max_tokens, 512)
        self.assertEqual(ctrl.ablation.max_tokens_dsl, 512)
        self.assertEqual(ctrl.planner.agent.ablation.max_tokens, 512)

    def test_ctrl_c_reads_clipboard_and_blocks_repeat_loop(self) -> None:
        from unittest.mock import patch

        planner = _make_planner()
        planner.executor.is_dry_run = False
        snap = OSStateSnapshot(ts_mono_ns=time.perf_counter_ns(), win_title="Post - Brave", win_rect=(0, 0, 1000, 1000))
        task = TaskState(goal="Copy post content and paste in chat")
        out1 = _StepOutcome()
        with patch("src.general_planner.clipboard_get", return_value=(True, "https://example.com/post", "")):
            asyncio.run(
                planner._execute_one_action(
                    ParsedAction(kind="key", key="ctrl+c", raw="K ctrl+c"),
                    snap, snap.win_rect, task.goal, task, _RepeatGuard(), out1, dry_run=False,
                )
            )
        self.assertTrue(out1.saw_obs)
        self.assertIn("https://example.com/post", task.scratchpad)
        self.assertIn("after ctrl+c", task.scratchpad)

        # Repeating ctrl+c on unchanged state when stuck must be blocked with guidance.
        task.stuck_count = 1
        out2 = _StepOutcome()
        asyncio.run(
            planner._execute_one_action(
                ParsedAction(kind="key", key="ctrl+c", raw="K ctrl+c"),
                snap, snap.win_rect, task.goal, task, _RepeatGuard(), out2, dry_run=False,
            )
        )
        self.assertTrue(out2.duplicate_blocked)
        self.assertIn("address bar", task.scratchpad.lower())

    def test_say_question_preserves_task_goal_across_yes(self) -> None:
        planner = _make_planner()
        snap = OSStateSnapshot(ts_mono_ns=time.perf_counter_ns(), win_title="Post - Brave", win_rect=(0, 0, 1000, 1000))
        task = TaskState(goal="Copy the LinkedIn post content and paste it in chat")
        step_out = _StepOutcome(
            actions_executed=0,
            spoken_parts=["Should I paste the copied post content into chat now?"],
        )
        res = planner._result_from_step(
            step_out, snap, task,
            t0_ns=time.perf_counter_ns(), t_cmd_start_ns=time.perf_counter_ns(),
            obs_wait_ms=0.0, prompt_build_ms=0.0,
            tot_tokens=(100, 10, 0, 0.0),
            tot_actions=0, tot_exec_ms=0.0, tot_vis_ms=0.0,
            first_action_done_ns=0, first_cmd_ms=0.0, first_ttft_ms=0.0,
            first_summary="", first_clicked="",
        )
        self.assertEqual(res.outcome, "awaiting_user")
        self.assertEqual(res.mode, "ask")
        next_task = planner._init_task_for_command("Yes.")
        self.assertEqual(next_task.goal, "Copy the LinkedIn post content and paste it in chat")
        self.assertIn("paste the copied post content", next_task.pending_question)

    def test_vad_accepts_sustained_high_snr_speech_at_low_gain(self) -> None:
        vad = EnergyVADGate(threshold=0.004, min_speech_ms=250.0, min_voiced_chunks=6)
        # Matches real session 20261223_235001 clip_001: 3.8s clear speech, 33 dB SNR above 0.00025 floor.
        vad.last_utterance_dur_ms = 3808.0
        vad.last_utterance_voiced_chunks = 79
        vad.last_utterance_metrics = {
            "noise_floor": 0.00025,
            "start_thresh": 0.004,
            "speech_rms_ema": 0.0,
            "mean_sb_rms": 0.01145,
            "max_sb_rms": 0.03156,
            "median_sb_ratio": 0.80,
            "median_sb_flat": 0.004,
        }
        self.assertTrue(vad.is_last_utterance_valid())


class TestUpgrade1ContractsAndTelemetry(unittest.TestCase):
    def test_execution_result_typed_statuses_and_dry_run(self) -> None:
        from src.desktop_cli import DryRunExecutor
        from src.executor import ExecutionResult

        self.assertEqual(ExecutionResult(ok=True, exec_ms=1.0).status, "done")
        self.assertEqual(ExecutionResult(ok=False, exec_ms=1.0).status, "failed")
        self.assertEqual(ExecutionResult(ok=False, exec_ms=1.0, status="stale").status, "stale")
        res = asyncio.run(DryRunExecutor().execute(ParsedAction(kind="key", key="enter", raw="K enter"), (0, 0, 1000, 1000)))
        self.assertTrue(res.ok)
        self.assertEqual(res.status, "dry_run")

    def test_pre_click_freshness_aborts_stale_window_and_roi(self) -> None:
        import numpy as np
        from src.executor import ExecutionResult
        from src.perception import FrameSnapshot

        planner = _make_planner()
        planner.executor.is_dry_run = False
        exec_calls: list[ParsedAction] = []

        async def _fake_exec(act: ParsedAction, _rect: tuple[int, int, int, int]) -> ExecutionResult:
            exec_calls.append(act)
            return ExecutionResult(ok=True, exec_ms=0.5)

        planner.executor.execute = _fake_exec
        el = UIElement(idx=1, control_type="Button", name="Send", value="", rect=(100, 100, 200, 150), cx=150, cy=125)
        old_snap = OSStateSnapshot(ts_mono_ns=1, hwnd=101, win_title="App A", win_rect=(0, 0, 1000, 1000), elements=[el])
        new_snap = OSStateSnapshot(ts_mono_ns=2, hwnd=202, win_title="App B", win_rect=(0, 0, 1000, 1000), elements=[el])
        planner.os_slot.get = MagicMock(return_value=new_snap)
        task = TaskState(goal="Click Send")
        out1 = _StepOutcome()
        asyncio.run(
            planner._execute_one_action(
                ParsedAction(kind="click", element_id=1, raw="C #1"),
                old_snap, old_snap.win_rect, task.goal, task, _RepeatGuard(), out1, dry_run=False,
            )
        )
        self.assertEqual(exec_calls, [])
        self.assertEqual(out1.action_statuses, ["stale"])
        self.assertTrue(out1.saw_next)

        # ROI diff check on vision click with same HWND but altered pixels
        planner.os_slot.get = MagicMock(return_value=old_snap)
        black = np.zeros((1000, 1000, 3), dtype=np.uint8)
        white = np.full((1000, 1000, 3), 255, dtype=np.uint8)
        thumb_b = np.zeros((32, 32, 3), dtype=np.uint8)
        thumb_w = np.full((32, 32, 3), 255, dtype=np.uint8)
        f_old = FrameSnapshot(frame_id=1, ts_mono_ns=1, bgr_full=black, bgr_thumb=thumb_b, width=1000, height=1000, active_window_id="101", win_rect=(0, 0, 1000, 1000))
        f_new = FrameSnapshot(frame_id=2, ts_mono_ns=2, bgr_full=white, bgr_thumb=thumb_w, width=1000, height=1000, active_window_id="101", win_rect=(0, 0, 1000, 1000))
        planner.agent.state = MagicMock()
        planner.agent.state.latest_frame.get = MagicMock(return_value=f_new)
        out2 = _StepOutcome()
        asyncio.run(
            planner._execute_one_action(
                ParsedAction(kind="click", element_id=1, raw="C #1"),
                old_snap, old_snap.win_rect, task.goal, task, _RepeatGuard(), out2, dry_run=False, source_frame=f_old,
            )
        )
        self.assertEqual(exec_calls, [])
        self.assertEqual(out2.action_statuses, ["stale"])

    def test_hud_pill_hides_and_restores_around_covered_click(self) -> None:
        from src.executor import ExecutionResult

        planner = _make_planner()
        planner.executor.is_dry_run = False
        events: list[str] = []

        class _FakeHUD:
            def is_point_in_pill(self, _x: int, _y: int) -> bool:
                return True

            def set_pill_hidden(self, hidden: bool) -> bool:
                events.append("hide" if hidden else "show")
                return True

            def set_state(self, *_a, **_kw) -> None:
                pass

        async def _fake_exec(_act: ParsedAction, _rect: tuple[int, int, int, int]) -> ExecutionResult:
            events.append("click")
            return ExecutionResult(ok=True, exec_ms=0.5)

        planner.hud = _FakeHUD()
        planner.executor.execute = _fake_exec
        el = UIElement(idx=1, control_type="Edit", name="Message input", value="", rect=(400, 900, 600, 950), cx=500, cy=925)
        snap = OSStateSnapshot(ts_mono_ns=1, hwnd=101, win_title="Chat", win_rect=(0, 0, 1000, 1000), elements=[el])
        planner.os_slot.get = MagicMock(return_value=snap)
        task = TaskState(goal="Click chat box")
        out = _StepOutcome()
        asyncio.run(
            planner._execute_one_action(
                ParsedAction(kind="click", element_id=1, raw="C #1"),
                snap, snap.win_rect, task.goal, task, _RepeatGuard(), out, dry_run=False,
            )
        )
        self.assertEqual(events, ["hide", "click", "show"])
        self.assertEqual(out.action_statuses, ["done"])
        self.assertEqual(out.actions_executed, 1)

        # Fallback to blocked when HUD lacks set_pill_hidden
        class _StaticHUD:
            def is_point_in_pill(self, _x: int, _y: int) -> bool:
                return True

            def set_state(self, *_a, **_kw) -> None:
                pass

        events.clear()
        planner.hud = _StaticHUD()
        out_blk = _StepOutcome()
        asyncio.run(
            planner._execute_one_action(
                ParsedAction(kind="click", element_id=1, raw="C #1"),
                snap, snap.win_rect, task.goal, task, _RepeatGuard(), out_blk, dry_run=False,
            )
        )
        self.assertEqual(events, [])
        self.assertEqual(out_blk.action_statuses, ["blocked"])
        self.assertTrue(out_blk.saw_next)

    def test_tool_notes_added_avoids_stale_read_leak_on_win_replace(self) -> None:
        from unittest.mock import patch

        planner = _make_planner()
        snap = OSStateSnapshot(ts_mono_ns=1, hwnd=101, win_title="Post", win_rect=(0, 0, 1000, 1000))
        task = TaskState(goal="Switch to chat")
        task.add_note("READ", "Old LinkedIn post text")
        task.add_note("WINDOWS", "Old Win [old.exe]")
        out = _StepOutcome()
        with patch("src.os_state.list_open_windows_with_exe", return_value=[(202, "Chat", "chat.exe")]):
            asyncio.run(
                planner._execute_one_action(
                    ParsedAction(kind="win_list", raw="WIN"),
                    snap, snap.win_rect, task.goal, task, _RepeatGuard(), out, dry_run=False,
                )
            )
        delta = "\n".join(out.tool_notes_added)
        self.assertIn("[WINDOWS] Chat [chat.exe]", delta)
        self.assertNotIn("[READ]", delta)
        self.assertEqual(out.action_statuses, ["done"])

    def test_turn_classifier_meta_and_session_review_rendering(self) -> None:
        import tempfile
        from pathlib import Path
        from src.session_logger import PhaseTrace, SessionPhaseLogger, StepTrace, TurnDecisionTrace
        from src.session_review import format_review
        from src.turn_classifier import TurnClassifier

        clf = TurnClassifier(api_key="test")
        fake_client = MagicMock()

        async def _boom(*_a, **_kw):
            raise RuntimeError("boom timeout")

        fake_client.post = _boom
        clf._client = fake_client
        choice, conf, _ms = asyncio.run(clf.classify_eot("Open"))
        self.assertEqual((choice, conf), ("complete", 0.0))
        self.assertTrue(clf.last_meta["fail_open"])
        self.assertIn("boom timeout", clf.last_meta["error"])

        with tempfile.TemporaryDirectory() as td:
            logger = SessionPhaseLogger(log_dir=td, session_id="test_u1")
            logger.record(PhaseTrace(cmd_id=1, transcript="Open Notes", outcome="ok", e2e_from_speech_end_ms=500.0, eot_choice="complete", eot_conf=0.95, eot_ms=320.0))
            logger.record_step(StepTrace(cmd_id=1, step_idx=1, phase="semantic", provider="isoquant", model="deepseek-v4.1-flash", http_status=200, actions=["C #1"], action_statuses=["stale"], raw_output="C #1"))
            logger.record_turn_decision(TurnDecisionTrace(cmd_id=0, kind="eot", choice="hold", confidence=0.91, latency_ms=410.0, input_text="Open", disposition="hold"))
            logger.record_turn_decision(TurnDecisionTrace(cmd_id=1, kind="eot", choice="complete", confidence=0.95, latency_ms=320.0, input_text="Open Notes", disposition="join"))
            report = format_review(Path(td), "test_u1")
            self.assertIn("turn_clf:", report)
            self.assertIn("status=['stale']", report)
            self.assertIn("step1:act_stale", report)
            self.assertIn("HELD / STOP TURN DECISIONS", report)
            self.assertIn("eot->hold", report)

    def test_silero_onnx_hybrid_vad_rescues_low_gain_speech(self) -> None:
        from pathlib import Path
        from src.audio_bargein import EnergyVADGate, SileroOnnxScorer

        model_p = Path(".cache/models/silero_vad.onnx")
        vad = EnergyVADGate(threshold=0.004, min_speech_ms=250.0, min_voiced_chunks=6, use_silero=False)
        vad.last_utterance_dur_ms = 600.0
        vad.last_utterance_voiced_chunks = 10
        vad.last_utterance_metrics = {
            "noise_floor": 0.00025,
            "start_thresh": 0.004,
            "mean_sb_rms": 0.011,
            "max_sb_rms": 0.025,
            "median_sb_ratio": 0.48,
            "median_sb_flat": 0.007,
            "silero_max_prob": 0.99,
            "silero_voiced_chunks": 12,
        }
        self.assertTrue(vad.is_last_utterance_valid())
        if model_p.exists():
            sc = SileroOnnxScorer(model_path=model_p, auto_download=False)
            self.assertTrue(sc.load())
            import numpy as np
            prob = sc.score(np.zeros(512, dtype=np.float32))
            self.assertLess(prob, 0.2)

    def test_kinglet_gate_onnx_scoring_and_latency(self) -> None:
        from pathlib import Path
        from src.kinglet_gate import GateCandidate, KingletGateONNX

        if not Path(".cache/models/kinglet_gate/kinglet_gate_int8.onnx").exists():
            self.skipTest("kinglet_gate_int8.onnx not exported")
        gate = KingletGateONNX()
        self.assertTrue(gate.load())
        cands = [
            GateCandidate("app:Calculator", "app", "Calculator"),
            GateCandidate("app:Notepad", "app", "Notepad"),
            GateCandidate("el:37", "element", "Message input", app="Antigravity", detail="Edit", element_id=37),
        ]
        # Warm cache
        gate.score("warmup", cands, cache_key="t1")
        r_calc = gate.score("Open Calculator.", cands, cache_key="t1")
        r_inc = gate.score("I want you to", cands, cache_key="t1")
        self.assertIsNotNone(r_calc)
        self.assertIsNotNone(r_inc)
        assert r_calc is not None and r_inc is not None
        self.assertEqual(r_calc.top_choice, "app:Calculator")
        self.assertGreaterEqual(r_calc.best_candidate_prob, 0.85)
        self.assertLess(r_calc.latency_ms, 50.0)
        self.assertEqual(r_inc.top_choice, "@not_yet")
        self.assertGreaterEqual(r_inc.not_yet_prob, 0.85)

    def test_duplicate_edit_click_hints_type_or_paste(self) -> None:
        planner = _make_planner()
        planner.executor.is_dry_run = False
        el = UIElement(idx=37, control_type="Edit", name="Message input", value="", rect=(100, 100, 300, 140), cx=200, cy=120)
        snap = OSStateSnapshot(ts_mono_ns=1, hwnd=101, win_title="Chat", win_rect=(0, 0, 1000, 1000), elements=[el])
        task = TaskState(goal="Paste text")
        task.stuck_count = 1
        win_low = "chat"
        from src.general_planner import _snap_signature
        task.last_click_sig = (win_low, "message input", _snap_signature(snap))
        out = _StepOutcome()
        asyncio.run(
            planner._execute_one_action(
                ParsedAction(kind="click", element_id=37, raw="C #37"),
                snap, snap.win_rect, task.goal, task, _RepeatGuard(), out, dry_run=False,
            )
        )
        self.assertTrue(out.duplicate_blocked)
        self.assertEqual(out.action_statuses, ["blocked"])
        self.assertIn("ctrl+v", "\n".join(out.tool_notes_added))

    def test_kinglet_query_and_role_normalization_and_incremental_cache(self) -> None:
        from pathlib import Path
        from src.kinglet_gate import GateCandidate, KingletGateONNX, normalize_gate_query, normalize_uia_role

        self.assertEqual(normalize_gate_query("Open Notepad."), "open notepad")
        self.assertEqual(normalize_gate_query("  Close this tab, please!  "), "close this tab please")
        self.assertEqual(normalize_uia_role("ButtonControl"), "button")
        self.assertEqual(normalize_uia_role("EditControl"), "text field")
        self.assertEqual(normalize_uia_role("DocumentControl"), "document")
        if not Path(".cache/models/kinglet_gate/kinglet_gate_int8.onnx").exists():
            self.skipTest("kinglet_gate_int8.onnx not exported")
        gate = KingletGateONNX()
        self.assertTrue(gate.load())
        el_tab = UIElement(idx=1, control_type="ButtonControl", name="New Tab", value="", rect=(0, 0, 10, 10), cx=5, cy=5)
        cands = KingletGateONNX.build_candidates(
            [el_tab],
            ["Calculator", "Notepad"],
            win_title="Example - Brave",
            open_windows=[(11, "Readme.txt - Notepad", "Notepad.exe")],
        )
        r_np = gate.score("Open Notepad.", cands, cache_key="k1")
        r_tab = gate.score("Open a new tab.", cands, cache_key="k1")
        cands_no_sys = KingletGateONNX.build_candidates(
            [el_tab],
            ["Calculator", "Notepad"],
            win_title="Example - Brave",
            open_windows=[(11, "Readme.txt - Notepad", "Notepad.exe")],
            include_system=False,
        )
        r_tab_el = gate.score("Open a new tab.", cands_no_sys, cache_key="k1_nosys")
        assert r_np is not None and r_tab is not None and r_tab_el is not None
        self.assertEqual(r_np.top_choice, "app:Notepad")
        self.assertEqual(r_tab.top_choice, "sys:new_tab")
        self.assertEqual(r_tab_el.top_choice, "el:1")
        # Different cache_key with identical candidates must hit per-candidate vector cache.
        r_cached = gate.score("Open Notepad.", cands, cache_key="k2")
        assert r_cached is not None
        self.assertTrue(r_cached.screen_cached)

    def test_turn_classifier_empty_timeout_and_stop_and_answer(self) -> None:
        import httpx
        from src.turn_classifier import TurnClassifier

        clf = TurnClassifier(api_key="test")
        fake_client = MagicMock()

        async def _timeout(*_a, **_kw):
            raise httpx.ReadTimeout("")

        fake_client.post = _timeout
        clf._client = fake_client
        choice, conf, _ms = asyncio.run(clf.classify_eot("Open Notepad"))
        self.assertEqual((choice, conf), ("complete", 0.0))
        self.assertTrue(clf.last_meta["fail_open"])
        self.assertEqual(clf.last_meta["error"], "ReadTimeout")

        async def _stop_ans(*_a, **_kw):
            resp = MagicMock()
            resp.status_code = 200
            resp.json.return_value = {"answers": {"intent": {"choice": "stop_and_answer", "confidence": 0.91}}}
            return resp

        fake_client.post = _stop_ans
        bi_choice, bi_conf, _ms = asyncio.run(clf.classify_bargein("Search Tokyo", "Stop that, what did you just do?"))
        self.assertEqual(bi_choice, "stop_and_answer")
        self.assertAlmostEqual(bi_conf, 0.91, places=2)

    def test_read_window_mismatch_and_pending_question_and_recall(self) -> None:
        from unittest.mock import patch

        planner = _make_planner()
        snap = OSStateSnapshot(ts_mono_ns=1, hwnd=101, win_title="current time in Tokyo - Brave", win_rect=(0, 0, 1000, 1000))
        task = TaskState(goal="Search Tokyo time")
        task.add_milestone("Opened Google Search")
        out = _StepOutcome()
        with patch("src.os_state.extract_visible_text_with_title", return_value=("Antigravity IDE", "wrong window text")):
            asyncio.run(
                planner._execute_one_action(
                    ParsedAction(kind="read", raw="READ"),
                    snap, snap.win_rect, task.goal, task, _RepeatGuard(), out, dry_run=False,
                )
            )
        self.assertEqual(out.action_statuses, ["stale"])
        self.assertIn("Focus changed before reading", "\n".join(out.tool_notes_added))
        task.pending_question = "Should I close this tab?"
        task.updated_at = __import__("time").monotonic()
        planner._last_task = task
        self.assertTrue(planner.has_pending_question())
        self.assertIn("Opened Google Search", planner.last_run_recall())

    def test_pause_on_speech_blocks_side_effect_until_resolved(self) -> None:
        from src.executor import ExecutionResult

        planner = _make_planner()
        planner.executor.is_dry_run = False
        ran: list[str] = []

        async def _fake_exec(act: ParsedAction, _rect: tuple[int, int, int, int]) -> ExecutionResult:
            ran.append(act.text)
            return ExecutionResult(ok=True, exec_ms=0.5)

        planner.executor.execute = _fake_exec
        snap = OSStateSnapshot(ts_mono_ns=1, hwnd=101, win_title="Antigravity", win_rect=(0, 0, 1000, 1000))
        task = TaskState(goal="Search Tokyo")
        out = _StepOutcome()

        async def _run() -> None:
            planner.pause_for_speech()
            t = asyncio.create_task(
                planner._execute_one_action(
                    ParsedAction(kind="launch", text="https://www.google.com/search?q=tokyo", raw="L https://www.google.com/search?q=tokyo"),
                    snap, snap.win_rect, task.goal, task, _RepeatGuard(), out, dry_run=False,
                )
            )
            await asyncio.sleep(0.05)
            self.assertEqual(ran, [])  # Frozen during foreground speech!
            t.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await t
            planner.resume_from_speech()
            self.assertFalse(planner.is_speech_paused())

        asyncio.run(_run())
        self.assertEqual(ran, [])

    def test_build_prompt_includes_open_windows_and_topk_ranking(self) -> None:
        from unittest.mock import patch

        planner = _make_planner()
        els = [
            UIElement(idx=i, control_type="Button", name=f"Item {i}", value="", rect=(0, i * 20, 100, i * 20 + 18), cx=50, cy=i * 20 + 9)
            for i in range(1, 22)
        ]
        snap = OSStateSnapshot(ts_mono_ns=1, hwnd=101, win_title="Untitled - Notepad", win_rect=(0, 0, 1000, 1000), elements=els)
        planner.set_element_ranker(lambda _q, _s, _k: [3, 7, 19])
        with patch("src.os_state.list_open_windows_with_exe", return_value=[(202, "Brave Blog - Brave", "brave.exe"), (101, "Untitled - Notepad", "Notepad.exe")]):
            prompt = planner._build_prompt(snap, "Switch to Brave browser")
        self.assertIn("Open: Brave Blog - Brave [brave.exe]", prompt)
        self.assertIn("[3]", prompt)
        self.assertIn("[19]", prompt)
        self.assertNotIn("[12]", prompt)

    def test_win32_type_uses_clipboard_paste_and_utf16_fallback(self) -> None:
        from unittest.mock import patch
        from src.executor import Win32Executor

        ex = Win32Executor()
        long_txt = "Introducing Integration Graph"
        calls: list[tuple[str, object]] = []

        async def _fake_paste(txt: str) -> bool:
            calls.append(("paste", txt))
            return True

        async def _fake_paced(txt: str, delay_s: float = 0.008) -> None:
            calls.append(("paced", txt))

        with patch.object(ex, "_paste_text_preserving_clipboard", side_effect=_fake_paste), patch.object(
            ex, "_type_unicode_paced", side_effect=_fake_paced
        ):
            r_long = asyncio.run(ex.execute(ParsedAction(kind="type", text=long_txt, raw=f"T {long_txt}"), (0, 0, 1000, 1000)))
            r_short = asyncio.run(ex.execute(ParsedAction(kind="type", text="hello", raw="T hello"), (0, 0, 1000, 1000)))
            r_nl = asyncio.run(ex.execute(ParsedAction(kind="type", text="a\nb", raw="T a\nb"), (0, 0, 1000, 1000)))
        self.assertTrue(r_long.ok and r_short.ok and r_nl.ok)
        self.assertEqual(calls, [("paste", long_txt), ("paced", "hello"), ("paste", "a\nb")])

        units: list[int] = []
        with patch.object(ex, "_send_unicode_unit", side_effect=lambda u: units.append(u)):
            ex._send_unicode_char("🚀")
        # Non-BMP emoji must emit a UTF-16 surrogate pair (high + low).
        self.assertEqual(len(units), 2)
        self.assertTrue(0xD800 <= units[0] <= 0xDBFF)
        self.assertTrue(0xDC00 <= units[1] <= 0xDFFF)

    def test_turn_gate_not_swallowed_by_resume_from_speech(self) -> None:
        from pathlib import Path

        from pathlib import Path

        src = Path("src/seabed_app.py").read_text(encoding="utf-8")
        self.assertNotIn('elif hasattr(self.planner, "resume_from_speech"):', src)
        self.assertIn("not active_now\n                            and self._turn_gate_mode != \"off\"", src)
        self.assertIn('and "**" not in draft_src', src)

    def test_speculative_skips_cooldown_and_logs_429_trace(self) -> None:
        from unittest.mock import MagicMock

        planner = _make_planner()
        primary_prov = planner.agent.provider_cfg.provider
        primary_model = planner.agent.provider_cfg.resolved_model()
        planner._mark_cooldown(primary_prov, primary_model, retry_after_s=60.0)
        cands = planner._candidate_specs(include_primary=True, require_vision=False)
        self.assertNotEqual((cands[0][0], cands[0][1]), (primary_prov, primary_model))

        trace_logger = MagicMock()
        planner.set_step_logger(trace_logger)
        snap = OSStateSnapshot(ts_mono_ns=time.perf_counter_ns(), hwnd=1, win_title="Test", win_rect=(0, 0, 1000, 1000))
        spec = __import__("src.general_planner", fromlist=["SpeculativePlan"]).SpeculativePlan(
            draft_instruction="Open Calculator",
            snap=snap,
            desktop_rect=(0, 0, 1000, 1000),
            t_start_ns=time.perf_counter_ns(),
            provider="groq",
            model="qwen/qwen3.8-27b",
            prompt_text="Cmd: Open Calculator",
        )
        spec.metrics.http_status = 429
        spec.metrics.raw_text = "rate limit"
        spec.done_event.set()
        spec.action_available.set()

        async def _fake_exec_cmd(*_a, **_kw):
            from src.general_planner import PlanResult

            return PlanResult(mode="semantic", outcome="ok", actions_executed=1, goal="Open Calculator")

        planner.execute_command = _fake_exec_cmd
        res = asyncio.run(planner.commit_or_replan(spec, "Open Calculator", idx=1, dry_run=True))
        self.assertEqual(res.outcome, "ok")
        trace_logger.record_step.assert_called_once()
        recorded = trace_logger.record_step.call_args[0][0]
        self.assertEqual(recorded.phase, "semantic_spec")
        self.assertEqual(recorded.http_status, 429)

    def test_kinglet_system_candidates_handoff_and_safe_short_silence(self) -> None:
        from src.kinglet_gate import GateResult, KingletGateONNX

        els = [UIElement(idx=1, control_type="Button", name="Save", value="", rect=(0, 0, 50, 30), cx=25, cy=15)]
        wins = [(10, "Introducing Integration Graph - Brave", "brave.exe")]
        with_sys = KingletGateONNX.build_candidates(els, ["Notepad"], win_title="Doc - Brave", open_windows=wins, include_system=True)
        no_sys = KingletGateONNX.build_candidates(els, ["Notepad"], win_title="Doc - Brave", open_windows=wins, include_system=False)
        self.assertTrue(any(c.id == "sys:quit" for c in with_sys))
        self.assertFalse(any(c.id.startswith("sys:") for c in no_sys))
        win_c = next(c for c in with_sys if c.id == "win:brave")
        self.assertEqual(win_c.text, "brave")
        self.assertIn("Introducing Integration Graph", win_c.detail)

        ho = GateResult("@handoff", 0.96, 0.01, 0.96, 0.01, "el:1", 0.02)
        self.assertTrue(ho.is_fast_complete(prob_thresh=0.80, ny_thresh=0.18))
        self.assertFalse(ho.is_safe_short_silence())

        app_ok = GateResult("app:Calculator", 0.99, 0.0, 0.0, 0.0, "app:Calculator", 0.99)
        self.assertTrue(app_ok.is_safe_short_silence())
        close_tab = GateResult("sys:close_tab", 0.98, 0.01, 0.0, 0.0, "sys:close_tab", 0.98)
        self.assertFalse(close_tab.is_safe_short_silence())

    def test_energy_vad_dynamic_silence_chunks_resets_on_end(self) -> None:
        import numpy as np

        vad = EnergyVADGate(threshold=0.01, silence_chunks=15, use_silero=False)
        t = np.arange(512, dtype=np.float32) / 16000.0
        tone = 0.08 * np.sin(2.0 * np.pi * 600.0 * t)
        silence = np.zeros(512, dtype=np.float32)
        for _ in range(4):
            vad.process_chunk(tone)
        self.assertTrue(vad.in_speech)
        vad.dynamic_silence_chunks = 8
        edges = [vad.process_chunk(silence)[2] for _ in range(8)]
        self.assertEqual(edges[-1], "end")
        self.assertIsNone(vad.dynamic_silence_chunks)

    def test_line_parser_preserves_multiline_type_clip_and_glued_done(self) -> None:
        from src.dsl import LineParser

        p = LineParser()
        raw_t = (
            "FOCUS Notepad\n"
            "T FlashCUA Heading\n\n"
            "This post walks through seven techniques.DONE"
        )
        acts = p.feed(raw_t) + p.flush()
        self.assertEqual([a.kind for a in acts], ["focus", "type", "type", "done"])
        self.assertEqual(acts[1].text, "FlashCUA Heading")
        self.assertEqual(acts[2].text, "\n\nThis post walks through seven techniques.")

        p2 = LineParser()
        raw_c = "CLIP Heading\n\nFirst paragraph here.\nFOCUS Notepad\nK ctrl+v\nDONE"
        acts2 = p2.feed(raw_c) + p2.flush()
        self.assertEqual([a.kind for a in acts2], ["clip", "focus", "key", "done"])
        self.assertEqual(acts2[0].text, "Heading\n\nFirst paragraph here.")

    def test_launch_focuses_existing_window_and_blocks_caption_close(self) -> None:
        from unittest.mock import patch

        planner = _make_planner()
        planner.executor.is_dry_run = False
        exec_called: list[str] = []

        async def _fake_exec(act: ParsedAction, _rect: tuple[int, int, int, int]):
            from src.executor import ExecutionResult

            exec_called.append(act.raw)
            return ExecutionResult(ok=True, exec_ms=1.0)

        planner.executor.execute = _fake_exec
        el_close = UIElement(
            idx=24,
            control_type="Button",
            name="Close",
            value="",
            rect=(960, 0, 1000, 40),
            cx=980,
            cy=20,
            is_chrome=True,
        )
        snap = OSStateSnapshot(
            ts_mono_ns=time.perf_counter_ns(),
            hwnd=55,
            win_title="New Tab - Brave",
            win_rect=(0, 0, 1000, 1000),
            elements=[el_close],
        )
        planner.os_slot.get = MagicMock(return_value=snap)
        out_cap = _StepOutcome()
        task_cap = TaskState(goal="Close this tab")
        asyncio.run(
            planner._execute_one_action(
                ParsedAction(kind="click", element_id=24, raw="C #24"),
                snap, snap.win_rect, task_cap.goal, task_cap, _RepeatGuard(), out_cap, dry_run=False,
            )
        )
        self.assertEqual(out_cap.action_statuses, ["blocked"])
        self.assertEqual(exec_called, [])

        out_l = _StepOutcome()
        task_l = TaskState(goal="Switch to Brave browser.")
        with patch("src.os_state.list_open_windows_with_exe", return_value=[(77, "FlashCUA - Brave", "brave.exe")]), patch(
            "src.os_state.focus_window_by_title", return_value=(True, "FlashCUA - Brave", "")
        ) as mock_focus:
            asyncio.run(
                planner._execute_one_action(
                    ParsedAction(kind="launch", text="Brave", raw="L Brave"),
                    snap, snap.win_rect, task_l.goal, task_l, _RepeatGuard(), out_l, dry_run=False,
                )
            )
        mock_focus.assert_called_once()
        self.assertEqual(exec_called, [])
        self.assertEqual(out_l.action_statuses, ["done"])
        self.assertIn("Focused FlashCUA - Brave", out_l.first_summary)

        # Explicit "new window" request must bypass focus-reuse and launch normally.
        out_new = _StepOutcome()
        task_new = TaskState(goal="Open a new window of Brave.")
        with patch("src.os_state.list_open_windows_with_exe", return_value=[(77, "FlashCUA - Brave", "brave.exe")]), patch(
            "src.os_state.focus_window_by_title", return_value=(True, "FlashCUA - Brave", "")
        ) as mock_focus2:
            asyncio.run(
                planner._execute_one_action(
                    ParsedAction(kind="launch", text="Brave", raw="L Brave"),
                    snap, snap.win_rect, task_new.goal, task_new, _RepeatGuard(), out_new, dry_run=False,
                )
            )
        mock_focus2.assert_not_called()
        self.assertEqual(exec_called, ["L Brave"])

    def test_clip_inline_done_split_and_bare_done_retry(self) -> None:
        from src.dsl import LineParser

        p = LineParser()
        acts = p.feed("CLIP Summary text. DONE\n") + p.flush()
        self.assertEqual([a.kind for a in acts], ["clip", "done"])
        self.assertEqual(acts[0].text, "Summary text.")

        planner = _make_planner()
        snap = OSStateSnapshot(
            ts_mono_ns=time.perf_counter_ns(),
            hwnd=1,
            win_title="Blog - Brave",
            win_rect=(0, 0, 1000, 1000),
            content_count=2,
            elements=[_el(1, "Article link"), _el(2, "Next section")],
        )
        planner.os_slot.get = MagicMock(return_value=snap)
        calls: list[int] = []

        async def _fake_sem(*_a, **_kw):
            calls.append(1)
            if len(calls) == 1:
                return _StepOutcome(saw_done=True)
            return _StepOutcome(actions_executed=1, first_summary="Read screen text", saw_done=True)

        planner._run_semantic_step = _fake_sem
        res = asyncio.run(planner.execute_command("Summarize heading and write it in Notepad.", idx=1, dry_run=True))
        self.assertEqual(len(calls), 2)
        self.assertEqual(res.outcome, "ok")

    def test_drex_turn_classifier_score_p3_noul_bargein_and_guardrails(self) -> None:
        from unittest.mock import patch
        from src.turn_classifier import TurnClassifier, create_turn_classifier, is_trusted_drex_url

        # Key-leak guard: hosted key must only attach on trusted Nace hosts.
        self.assertTrue(is_trusted_drex_url("https://drex.nace.ai"))
        self.assertTrue(is_trusted_drex_url("https://console.nace.ai"))
        self.assertFalse(is_trusted_drex_url("http://127.0.0.1:8000"))
        self.assertFalse(is_trusted_drex_url("https://evil.example.com"))

        clf_custom = TurnClassifier(api_key="nace_sk_secret", provider="drex", base_url="http://127.0.0.1:8000")
        self.assertNotIn("Authorization", clf_custom._auth_headers())
        self.assertTrue(clf_custom.can_call())

        # score_p3 strategy: sends structured JSON state + 4-level readiness score, maps p_hold = 1 - P("3").
        clf = TurnClassifier(api_key="nace_sk_test", provider="drex")
        self.assertEqual(clf.model, "drex-latest")
        self.assertEqual(clf.eot_strategy, "score_p3")
        self.assertAlmostEqual(clf.default_hold_thresh, 0.70)
        self.assertIn("Authorization", clf._auth_headers())
        captured: list[dict] = []

        async def _post(url, headers=None, json=None):
            captured.append({"url": url, "headers": headers or {}, "json": json or {}})
            resp = MagicMock()
            resp.status_code = 200
            resp.headers = {}
            q_name = next(iter((json or {}).get("questions", {}).keys()))
            if q_name == "readiness":
                resp.json.return_value = {
                    "model": "drex-max-v2.5",
                    "request_id": "req_abc123",
                    "evaluation_time_ms": 24.5,
                    "usage": {"input_tokens": 220, "output_tokens": 0},
                    "answers": {
                        "readiness": {
                            "type": "score",
                            "score": 1.2,
                            "probabilities": {"0": 0.1, "1": 0.65, "2": 0.2, "3": 0.05},
                            "confidence": 0.48,
                        }
                    },
                }
            elif q_name == "complete":
                resp.json.return_value = {
                    "model": "drex-max-v2.5",
                    "request_id": "req_noul",
                    "evaluation_time_ms": 25.0,
                    "usage": {"input_tokens": 218, "output_tokens": 0},
                    "answers": {"complete": {"type": "noul", "noul": 0.92}},
                }
            else:
                resp.json.return_value = {
                    "model": "drex-max-v2.5",
                    "request_id": "req_bi",
                    "evaluation_time_ms": 26.0,
                    "usage": {"input_tokens": 210, "output_tokens": 0},
                    "answers": {"intent": {"type": "choice", "choice": "stop_and_answer", "confidence": 0.98}},
                }
            return resp

        fake_client = MagicMock()
        fake_client.post = _post
        clf._client = fake_client

        eot, conf, _ms, meta = asyncio.run(clf.classify_eot_detailed("Open"))
        self.assertEqual(eot, "hold")
        self.assertAlmostEqual(conf, 0.95, places=4)  # 1 - P("3") = 0.95, NOT 4-way avg confidence 0.48!
        self.assertAlmostEqual(meta["p_hold"], 0.95, places=4)
        self.assertEqual(meta["model"], "drex-max-v2.5")
        self.assertEqual(meta["request_id"], "req_abc123")
        self.assertAlmostEqual(meta["eval_ms"], 24.5)
        self.assertEqual(meta["input_tokens"], 220)
        self.assertTrue(captured[0]["url"].endswith("/v1/systemone"))
        self.assertIsInstance(captured[0]["json"]["state"], dict)

        # noul strategy check
        clf_noul = TurnClassifier(api_key="nace_sk_test", provider="drex", eot_strategy="noul")
        clf_noul._client = fake_client
        eot_n, conf_n, _ms_n, meta_n = asyncio.run(clf_noul.classify_eot_detailed("Open Notepad"))
        self.assertEqual(eot_n, "complete")
        self.assertAlmostEqual(conf_n, 0.92, places=4)
        self.assertAlmostEqual(meta_n["p_hold"], 0.08, places=4)

        # Barge-in check
        bi, bi_conf, _bi_ms = asyncio.run(clf.classify_bargein("Search Tokyo", "Stop, what did you do?"))
        self.assertEqual(bi, "stop_and_answer")
        self.assertAlmostEqual(bi_conf, 0.98, places=4)

        # Pinned model mismatch warning (does not raise on drex-latest)
        clf_pin = TurnClassifier(api_key="nace_sk_test", provider="drex", model="drex-max-v2")
        clf_pin._client = fake_client
        _e, _c, _m, meta_p = asyncio.run(clf_pin.classify_eot_detailed("Open"))
        self.assertTrue(meta_p.get("model_mismatch"))

        # Fail-open on HTTP 422 / 429 / 529
        for code in (422, 429, 529):
            async def _err(*_a, _code=code, **_kw):
                r = MagicMock()
                r.status_code = _code
                r.headers = {"x-request-id": f"req_{_code}"}
                return r
            clf_err = TurnClassifier(api_key="nace_sk_test", provider="drex")
            fc = MagicMock()
            fc.post = _err
            clf_err._client = fc
            ec, ec_conf, _ems, emeta = asyncio.run(clf_err.classify_eot_detailed("Open"))
            self.assertEqual((ec, ec_conf), ("complete", 0.0))
            self.assertTrue(emeta["fail_open"])
            self.assertEqual(emeta["http_status"], code)
            self.assertEqual(emeta["request_id"], f"req_{code}")

        # create_turn_classifier auto-selection prefers Drex when NACE_API_KEY is present.
        with patch.dict(
            "os.environ",
            {"NACE_API_KEY": "nace_sk_abc", "GEMINI_API_KEY": "gem_abc", "TURN_CLASSIFIER_PROVIDER": "", "TURN_CLASSIFIER_MODEL": ""},
            clear=False,
        ):
            auto_clf = create_turn_classifier("auto")
            self.assertEqual(auto_clf.provider, "drex")
            self.assertEqual(auto_clf.model, "drex-latest")
            gem_clf = create_turn_classifier("gemini")
            self.assertEqual(gem_clf.provider, "gemini")
            self.assertEqual(gem_clf.model, "gemini-decision-1")

        # Missing API key on trusted host fails open without sending.
        clf_nokey = TurnClassifier(api_key="", provider="drex")
        with patch.dict("os.environ", {"NACE_API_KEY": "", "DREX_API_KEY": ""}, clear=False):
            clf_nokey.api_key = ""
            self.assertFalse(clf_nokey.can_call())
            ec, ec_conf, _ems, emeta = asyncio.run(clf_nokey.classify_eot_detailed("Open"))
            self.assertEqual((ec, ec_conf), ("complete", 0.0))
            self.assertTrue(emeta["fail_open"])
            self.assertEqual(emeta["error"], "missing_api_key")

    def test_phase1_inline_ctrl_split_and_winop_dsl(self) -> None:
        """LineParser splits inline DONE/NEXT across non-prose commands and parses WINOP."""
        from src.dsl import LineParser

        for raw, exp_kind, exp_ctrl in (
            ("K ctrl+tab + DONE", "key", "done"),
            ("K ctrl+n NEXT", "key", "next"),
            ("FOCUS Brave | DONE", "focus", "done"),
            ("S 480 + DONE", "scroll", "done"),
            ("WINOP minimize ChatGPT + DONE", "win_op", "done"),
        ):
            p = LineParser()
            acts = p.feed(raw + "\n") + p.flush()
            self.assertEqual([a.kind for a in acts], [exp_kind, exp_ctrl], f"failed for {raw!r}")

        p2 = LineParser()
        acts2 = p2.feed("WINOP restore\nDONE\n") + p2.flush()
        self.assertEqual([a.kind for a in acts2], ["win_op", "done"])
        self.assertEqual(acts2[0].key, "restore")
        self.assertEqual(acts2[0].text, "")

        # Lowercase prose word 'next' inside an app name must NOT be stripped as control token.
        p3 = LineParser()
        acts3 = p3.feed("L App next\n") + p3.flush()
        self.assertEqual(len(acts3), 1)
        self.assertEqual(acts3[0].kind, "launch")
        self.assertEqual(acts3[0].text, "App next")

    def test_phase1_kinglet_total_complete_and_scoped_ask_bypass(self) -> None:
        """Kinglet fast-completes when total non-wait mass >= 0.95; pending ASK only bypasses <=2-word replies."""
        from src.kinglet_gate import GateResult
        from src.seabed_app import SeabedController

        split_complete = GateResult(
            top_choice="sys:new_tab",
            top_prob=0.55,
            not_yet_prob=0.02,
            handoff_prob=0.40,
            none_prob=0.03,
            best_candidate_id="sys:new_tab",
            best_candidate_prob=0.55,
        )
        self.assertTrue(split_complete.is_fast_complete(prob_thresh=0.80, ny_thresh=0.18))

        uncertain = GateResult(
            top_choice="@none",
            top_prob=0.70,
            not_yet_prob=0.24,
            handoff_prob=0.04,
            none_prob=0.70,
            best_candidate_id="",
            best_candidate_prob=0.02,
        )
        self.assertFalse(uncertain.is_fast_complete(prob_thresh=0.80, ny_thresh=0.18))

        still_waiting = GateResult(
            top_choice="@not_yet",
            top_prob=0.85,
            not_yet_prob=0.85,
            handoff_prob=0.10,
            none_prob=0.05,
            best_candidate_id="",
            best_candidate_prob=0.0,
        )
        self.assertFalse(still_waiting.is_fast_complete(prob_thresh=0.80, ny_thresh=0.18))

        ctrl = object.__new__(SeabedController)
        ctrl.planner = MagicMock()
        ctrl.planner.has_pending_question.return_value = True
        self.assertTrue(ctrl._should_bypass_eot_for_pending_question("Yes."))
        self.assertTrue(ctrl._should_bypass_eot_for_pending_question("Do it"))
        self.assertFalse(ctrl._should_bypass_eot_for_pending_question("No, no, no. I want you to close"))
        ctrl.planner.has_pending_question.return_value = False
        self.assertFalse(ctrl._should_bypass_eot_for_pending_question("Yes."))

    def test_phase1_static_apps_prefix_and_control_gate_hint(self) -> None:
        """Static Installed Apps live in system prompt ahead of volatile Win:, and Control hint scopes to step 1."""
        planner = _make_planner()
        planner.app_index.installed_names.return_value = ["Brave", "Notepad", "Calculator"]
        sys_p1 = planner._semantic_system_prompt()
        sys_p2 = planner._semantic_system_prompt()
        self.assertIn("Installed Apps: Brave, Notepad, Calculator", sys_p1)
        self.assertEqual(sys_p1, sys_p2)

        snap = OSStateSnapshot(
            ts_mono_ns=time.perf_counter_ns(),
            win_title="seabed - File Explorer",
            hwnd=555,
            win_rect=(0, 0, 1000, 1000),
            elements=[_el(1, "README.md")],
            content_count=1,
        )
        planner._pending_gate_hint = "Local gate matched sys:quit (0.999)"
        t1 = TaskState(goal="Close Seabed", step=1)
        user_p1 = planner._build_prompt(snap, "Close Seabed", task=t1)
        self.assertNotIn("Apps: Brave", user_p1)
        self.assertIn("Control hint: Local gate matched sys:quit", user_p1)

        t2 = TaskState(goal="Close Seabed", step=2)
        user_p2 = planner._build_prompt(snap, "Close Seabed", task=t2)
        self.assertNotIn("Control hint:", user_p2)

    def test_phase1_smart_settle_waits_for_app_focus_and_skips_notepad_auto_vision(self) -> None:
        """App launch waits for HWND/title change even when old window had content>=4; empty doc avoids auto_vision."""
        planner = _make_planner()
        calls = {"n": 0}

        async def _refresh(_skip):
            calls["n"] += 1
            if calls["n"] == 1:
                return OSStateSnapshot(
                    ts_mono_ns=time.perf_counter_ns(),
                    win_title="Article - Brave",
                    hwnd=100,
                    content_count=8,
                    elements=[_el(i, f"Link {i}") for i in range(1, 9)],
                )
            return OSStateSnapshot(
                ts_mono_ns=time.perf_counter_ns(),
                win_title="Untitled - Notepad",
                hwnd=200,
                has_document=True,
                content_count=0,
                elements=[],
            )

        planner.os_slot.refresh = _refresh
        cur, _settle_ms, _obs_ms = asyncio.run(
            planner._smart_settle(0.05, "Article - Brave", launched_url=False, prev_hwnd=100, launched_app=True)
        )
        self.assertEqual(calls["n"], 2)
        self.assertIsNotNone(cur)
        self.assertEqual(cur.hwnd, 200)
        self.assertEqual(cur.win_title, "Untitled - Notepad")

        # Verify empty document canvas (doc=yes, content=0) stays semantic instead of escalating to Vision!
        step1_snap = OSStateSnapshot(
            ts_mono_ns=time.perf_counter_ns(),
            win_title=".env - Notepad",
            hwnd=200,
            has_document=True,
            content_count=1,
            elements=[_el(1, "Add New Tab")],
        )
        step2_snap = OSStateSnapshot(
            ts_mono_ns=time.perf_counter_ns(),
            win_title="Untitled - Notepad",
            hwnd=200,
            has_document=True,
            content_count=0,
            elements=[],
        )
        step3_snap = OSStateSnapshot(
            ts_mono_ns=time.perf_counter_ns(),
            win_title="*Pasted Heading - Notepad",
            hwnd=200,
            has_document=True,
            content_count=0,
            elements=[],
        )
        planner.os_slot.get = MagicMock(return_value=step1_snap)
        snaps = [step2_snap, step3_snap]

        async def _seq_settle(*_a, **_kw):
            return (snaps.pop(0) if snaps else step3_snap), 10.0, 5.0

        planner._smart_settle = _seq_settle  # type: ignore[method-assign]
        vision_called = {"n": 0}

        async def _fail_vision(*_a, **_kw):
            vision_called["n"] += 1
            raise AssertionError("auto_vision should not fire on doc=yes empty Notepad")

        planner._run_vision_step = _fail_vision  # type: ignore[method-assign]

        async def _fake_stream(_sys, _usr, metrics, max_tokens=96):
            metrics.http_status = 200
            if not getattr(_fake_stream, "step", 0):
                _fake_stream.step = 1
                yield "K ctrl+v\nNEXT\n"
            else:
                yield "DONE\n"

        planner.agent.client.stream_text_fast = _fake_stream
        first_step = _StepOutcome(
            actions_executed=1,
            saw_next=True,
            settle_s=0.2,
            step_actions=["C #1"],
            first_summary="Click Add New Tab",
        )
        task = TaskState(goal="Open new tab and paste", step=1, initial_hwnd=200, prev_hwnd=200, prev_win_title=".env - Notepad")
        res = asyncio.run(
            planner._continue_task_loop(
                "Open new tab and paste",
                task,
                step1_snap,
                time.perf_counter_ns(),
                time.perf_counter_ns(),
                0.0,
                0.0,
                first_step,
                dry_run=False,
                cmd_id=1,
            )
        )
        self.assertEqual(vision_called["n"], 0)
        self.assertEqual(res.outcome, "ok")
        self.assertIn("Paste/type succeeded", task.scratchpad)

    def test_phase1_winop_and_clip_confirmation_note(self) -> None:
        """WINOP calls Win32 window_state_op cleanly, and CLIP records a confirmation note in TaskState."""
        from unittest.mock import patch

        planner = _make_planner()
        planner.executor = MagicMock(is_dry_run=False)
        snap = OSStateSnapshot(
            ts_mono_ns=time.perf_counter_ns(),
            win_title="ChatGPT",
            hwnd=300,
            win_rect=(0, 0, 1000, 1000),
            elements=[],
        )
        task = TaskState(goal="Minimize ChatGPT", step=1)
        out = _StepOutcome()
        guard = _RepeatGuard()
        with patch("src.os_state.window_state_op", return_value=(True, "ChatGPT", "")) as m_winop:
            ok, esc = asyncio.run(
                planner._execute_one_action(
                    ParsedAction(kind="win_op", key="minimize", text="ChatGPT", raw="WINOP minimize ChatGPT"),
                    snap,
                    snap.win_rect,
                    "Minimize ChatGPT",
                    task,
                    guard,
                    out,
                    dry_run=False,
                )
            )
        self.assertTrue(ok)
        self.assertFalse(esc)
        m_winop.assert_called_once_with("minimize", "ChatGPT", planner.skip_pids)
        self.assertEqual(out.actions_executed, 1)
        self.assertEqual(out.first_summary, "Minimized ChatGPT")

        task2 = TaskState(goal="Copy text", step=1)
        out2 = _StepOutcome()
        guard2 = _RepeatGuard()
        with patch("src.general_planner.clipboard_set", return_value=(True, "")):
            ok2, esc2 = asyncio.run(
                planner._execute_one_action(
                    ParsedAction(kind="clip", text="Hello seabed", raw="CLIP Hello seabed"),
                    snap,
                    snap.win_rect,
                    "Copy text",
                    task2,
                    guard2,
                    out2,
                    dry_run=False,
                )
            )
        self.assertTrue(ok2)
        self.assertFalse(esc2)
        self.assertIn("Updated clipboard (12 chars)", task2.scratchpad)

    def test_tier2_merge_read_text_prioritizes_document_body_over_nav_chrome(self) -> None:
        """Substantial DocumentControl prose appears ahead of browser header chrome without truncation starvation."""
        from src.os_state import _merge_read_text_and_doc

        nav_chunks = [(0, i * 10, f"NAV_LINK_{i}") for i in range(25)]
        doc_lines = [
            "The Integration Graph: Context Aware Intelligence",
            "Every enterprise workflow relies on structured relationships across apps, documents, and decisions.",
        ]
        merged = _merge_read_text_and_doc(nav_chunks, doc_lines, max_chars=200)
        self.assertTrue(merged.startswith("The Integration Graph:"))
        self.assertIn("structured relationships", merged)
        self.assertLessEqual(len(merged), 200)

    def test_tier2_winevent_monitor_async_wait_and_smart_settle_early_wake(self) -> None:
        """WinEventMonitor wakes OSStateSlot.wait_for_change and _smart_settle immediately on OS transitions."""
        from unittest.mock import AsyncMock
        from src.os_state import OSStateSlot, WinEventMonitor

        mon = WinEventMonitor()
        mon._active = True  # simulate active hook without installing Win32 hook in unit test
        slot = OSStateSlot(event_monitor=mon)
        planner = _make_planner()
        planner.os_slot = slot

        old_snap = OSStateSnapshot(
            ts_mono_ns=time.perf_counter_ns(),
            win_title="Brave",
            hwnd=100,
            has_document=True,
            content_count=6,
            elements=[_el(i, f"Link {i}") for i in range(1, 7)],
        )
        new_snap = OSStateSnapshot(
            ts_mono_ns=time.perf_counter_ns(),
            win_title="Untitled - Notepad",
            hwnd=200,
            has_document=True,
            content_count=0,
            elements=[],
        )

        async def _run():
            async def _fire_soon():
                await asyncio.sleep(0.03)
                mon.record_event("foreground", 200)

            slot.refresh = AsyncMock(return_value=new_snap)  # type: ignore[method-assign]
            t0 = time.perf_counter()
            asyncio.create_task(_fire_soon())
            cur, _s_ms, _o_ms = await planner._smart_settle(
                0.35, "Brave", launched_url=False, prev_hwnd=100, launched_app=True
            )
            elapsed = time.perf_counter() - t0
            return cur, elapsed

        cur, elapsed = asyncio.run(_run())
        self.assertIsNotNone(cur)
        self.assertEqual(cur.win_title, "Untitled - Notepad")
        self.assertLess(elapsed, 0.20)  # woke on WinEvent instead of sleeping full 350ms

    def test_tier2_uia_pattern_first_click_and_send_input_fallback(self) -> None:
        """Win32Executor dispatches pattern-first clicks without SendInput or pill hide, and falls back cleanly."""
        import ctypes
        from unittest.mock import patch
        from src.executor import Win32Executor
        from src.os_state import UIElement

        ex = Win32Executor()
        el = UIElement(
            idx=1,
            control_type="Button",
            name="Save",
            value="",
            rect=(10, 10, 80, 40),
            cx=45,
            cy=25,
            is_chrome=False,
            runtime_id=(42, 100, 7),
        )
        before_hits = {"n": 0}
        after_hits = {"n": 0}
        ex.set_next_target_element(el, hwnd=12345)
        ex.set_pointer_guard(
            lambda: before_hits.__setitem__("n", before_hits["n"] + 1) or True,
            lambda: after_hits.__setitem__("n", after_hits["n"] + 1),
        )
        with (
            patch("src.os_state.try_uia_click_pattern", return_value=(True, "uia_invoke", "")),
            patch.object(ctypes.windll.user32, "SetCursorPos") as m_pos,
            patch.object(ctypes.windll.user32, "mouse_event") as m_ev,
        ):
            res = asyncio.run(
                ex.execute(ParsedAction(kind="click", element_id=1, x=45, y=25, raw="C #1"), (0, 0, 1000, 1000))
            )
        self.assertTrue(res.ok)
        self.assertEqual(res.exec_via, "uia_invoke")
        self.assertEqual(before_hits["n"], 0)
        self.assertEqual(after_hits["n"], 0)
        m_pos.assert_not_called()
        m_ev.assert_not_called()

        # Fallback path when pattern lookup fails -> calls pointer guard + SendInput
        ex.set_next_target_element(el, hwnd=12345)
        ex.set_pointer_guard(
            lambda: before_hits.__setitem__("n", before_hits["n"] + 1) or True,
            lambda: after_hits.__setitem__("n", after_hits["n"] + 1),
        )
        with (
            patch("src.os_state.try_uia_click_pattern", return_value=(False, "", "unsupported")),
            patch.object(ctypes.windll.user32, "SetCursorPos") as m_pos2,
            patch.object(ctypes.windll.user32, "mouse_event") as m_ev2,
        ):
            res2 = asyncio.run(
                ex.execute(ParsedAction(kind="click", element_id=1, x=45, y=25, raw="C #1"), (0, 0, 1000, 1000))
            )
        self.assertTrue(res2.ok)
        self.assertEqual(res2.exec_via, "send_input")
        self.assertEqual(before_hits["n"], 1)
        self.assertEqual(after_hits["n"], 1)
        m_pos2.assert_called_once()
        self.assertEqual(m_ev2.call_count, 2)

    def test_tier2_focused_text_length_delta_confirms_paste_and_warns_missed_focus(self) -> None:
        """When window title stays unchanged, focused Value/TextPattern char count confirms paste or warns on no-op."""
        from unittest.mock import patch

        planner = _make_planner()
        planner.executor = MagicMock(is_dry_run=False)
        snap = OSStateSnapshot(
            ts_mono_ns=time.perf_counter_ns(),
            win_title="Document - Editor",
            hwnd=400,
            has_document=True,
            content_count=0,
            elements=[],
        )
        planner.os_slot.get = MagicMock(return_value=snap)

        async def _same_settle(*_a, **_kw):
            return snap, 5.0, 2.0

        planner._smart_settle = _same_settle  # type: ignore[method-assign]

        async def _done_stream(_sys, _usr, metrics, max_tokens=96):
            metrics.http_status = 200
            yield "DONE\n"

        planner.agent.client.stream_text_fast = _done_stream
        task = TaskState(goal="Paste note", step=1, initial_hwnd=400, prev_hwnd=400, prev_win_title="Document - Editor")
        first_step = _StepOutcome(
            actions_executed=1,
            saw_next=True,
            settle_s=0.2,
            step_actions=["K ctrl+v"],
            pre_focus_text_len=10,
            pre_focus_hwnd=400,
        )
        with patch("src.os_state.read_focused_text_length", return_value=(130, "Document")):
            asyncio.run(
                planner._continue_task_loop(
                    "Paste note", task, snap, time.perf_counter_ns(), time.perf_counter_ns(), 0.0, 0.0, first_step, False, 1
                )
            )
        self.assertIn("10 -> 130 chars, +120", task.scratchpad)

        task_noop = TaskState(goal="Paste note", step=1, initial_hwnd=400, prev_hwnd=400, prev_win_title="Document - Editor")
        with patch("src.os_state.read_focused_text_length", return_value=(10, "Document")):
            asyncio.run(
                planner._continue_task_loop(
                    "Paste note", task_noop, snap, time.perf_counter_ns(), time.perf_counter_ns(), 0.0, 0.0, first_step, False, 2
                )
            )
        self.assertIn("did NOT change focused field length", task_noop.scratchpad)

    def test_tier2_ewma_hedged_tail_race_takes_faster_prewarmed_secondary(self) -> None:
        """Stalled primary past EWMA hedge threshold races pre-warmed secondary with zero duplicate execution."""
        planner = _make_planner()
        planner._hedge_delay_s = lambda _p, _m: 0.05  # type: ignore[method-assign]
        planner._candidate_specs = lambda include_primary=True, require_vision=False: [  # type: ignore[method-assign]
            ("groq", "primary-slow", "none"),
            ("gemini", "secondary-fast", "none"),
        ]
        executed = {"n": 0}

        async def _slow_stream(_sys, _usr, metrics, max_tokens=96):
            await asyncio.sleep(0.5)
            metrics.http_status = 200
            yield "SAY slow\nDONE\n"

        async def _fast_stream(_sys, _usr, metrics, max_tokens=96):
            metrics.http_status = 200
            metrics.ttft_ms = 20.0
            yield "SAY fast\nDONE\n"

        slow_client = MagicMock()
        slow_client.provider_cfg = MagicMock(
            provider="groq",
            resolved_model=lambda: "primary-slow",
            estimate_cost_usd=lambda *_a: 0.0,
        )
        slow_client.stream_text_fast = _slow_stream

        fast_client = MagicMock()
        fast_client.provider_cfg = MagicMock(
            provider="gemini",
            resolved_model=lambda: "secondary-fast",
            estimate_cost_usd=lambda *_a: 0.0,
        )
        fast_client.stream_text_fast = _fast_stream

        async def _get_cl(prov, model, _re="none"):
            return slow_client if prov == "groq" else fast_client

        planner._get_client = _get_cl  # type: ignore[method-assign]
        planner._fallback_clients[("gemini", "secondary-fast")] = fast_client
        orig_exec = planner._execute_one_action

        async def _count_exec(*args, **kwargs):
            executed["n"] += 1
            return await orig_exec(*args, **kwargs)

        planner._execute_one_action = _count_exec  # type: ignore[method-assign]
        snap = OSStateSnapshot(ts_mono_ns=time.perf_counter_ns(), win_title="Desk", hwnd=1)
        task = TaskState(goal="Say hello", step=1)
        out = asyncio.run(
            planner._run_semantic_step("Say hello", snap, snap.win_rect, task, dry_run=True, cmd_id=1)
        )
        self.assertEqual(out.model, "secondary-fast")
        self.assertIn("fast", " ".join(out.spoken_parts))
        self.assertEqual(executed["n"], 2)  # SAY fast + DONE (zero duplicate from slow stream)

    def test_tier2_parallel_moonshine_and_hedged_stt_source_contract(self) -> None:
        """Live STT uses native Live interims + parallel Groq Turbo hedge (no forced Moonshine overhead)."""
        from pathlib import Path

        src = Path("src/seabed_app.py").read_text(encoding="utf-8")
        self.assertIn("--no-local-preview", src)
        self.assertIn("self._last_live_interim or last_partial", src)
        self.assertIn("_LIVE_HEDGE_DELAY_S = 0.65", src)
        self.assertIn("prefer_groq=True", src)
        self.assertIn("prewarm_failover_clients", src)
        self.assertIn("start_events(", src)

    def test_tier2_smart_turn_log_mel_shape_and_single_sigmoid(self) -> None:
        """Pure-NumPy Whisper log-mel outputs finite (1, 80, 800) float32 and never double-sigmoids [0,1] ONNX outputs."""
        import numpy as np
        from src.smart_turn import SmartTurnONNX, compute_whisper_log_mel

        wav = np.zeros(24000, dtype=np.float32)
        wav[8000:16000] = 0.05 * np.sin(2.0 * np.pi * 220.0 * np.arange(8000, dtype=np.float32) / 16000.0)
        feats = compute_whisper_log_mel(wav)
        self.assertEqual(feats.shape, (1, 80, 800))
        self.assertEqual(feats.dtype, np.float32)
        self.assertTrue(np.isfinite(feats).all())

        # Fake ONNX session returning already-sigmoided probability 0.97 -> must stay 0.97, not sigmoid(0.97)=0.725!
        st = SmartTurnONNX()
        fake_sess = MagicMock()
        fake_sess.run.return_value = [np.array([[0.97]], dtype=np.float32)]
        st._sess = fake_sess
        res = st.score(wav)
        self.assertIsNotNone(res)
        self.assertAlmostEqual(res.probability, 0.97, places=3)
        self.assertTrue(res.complete)

        # Fake ONNX session returning raw logit 2.5 -> applies sigmoid cleanly.
        fake_sess.run.return_value = [np.array([[2.5]], dtype=np.float32)]
        res2 = st.score(wav)
        self.assertIsNotNone(res2)
        self.assertAlmostEqual(res2.probability, 1.0 / (1.0 + np.exp(-2.5)), places=3)

        from pathlib import Path

        app_src = Path("src/seabed_app.py").read_text(encoding="utf-8")
        self.assertIn("--no-smart-turn", app_src)
        self.assertIn("SmartTurnONNX", app_src)

    def test_tab_sibling_coherence_and_selected_marker_preserved_through_prompt(self) -> None:
        """All visible TabItems survive both _rank_elements_for_prompt and format_for_prompt with [selected]."""
        from src.os_state import UIElement

        tabs = [
            UIElement(idx=3, control_type="TabItem", name="Introducing Integration Graph", value="", rect=(0, 0, 120, 30), cx=60, cy=15, is_chrome=True, is_selected=True),
            UIElement(idx=4, control_type="TabItem", name="Google Antigravity auth success", value="", rect=(120, 0, 240, 30), cx=180, cy=15, is_chrome=True),
            UIElement(idx=5, control_type="TabItem", name="New Tab", value="", rect=(240, 0, 360, 30), cx=300, cy=15, is_chrome=True),
        ]
        noise_chrome = [
            UIElement(idx=10 + i, control_type="Button", name=f"Ext {i}", value="", rect=(600 + i * 20, 0, 620 + i * 20, 30), cx=610 + i * 20, cy=15, is_chrome=True)
            for i in range(10)
        ]
        content = [
            UIElement(idx=1, control_type="Hyperlink", name="Click here", value="", rect=(100, 200, 200, 220), cx=150, cy=210, is_chrome=False),
            UIElement(idx=2, control_type="Hyperlink", name="Blog", value="", rect=(220, 200, 300, 220), cx=260, cy=210, is_chrome=False),
        ]
        snap = OSStateSnapshot(
            ts_mono_ns=time.perf_counter_ns(),
            win_title="Introducing Integration Graph - Brave",
            hwnd=777,
            win_rect=(0, 0, 1000, 800),
            elements=content + tabs + noise_chrome,
            has_document=True,
            content_count=2,
            chrome_count=13,
        )
        # Even with tight max_elements=8, all 3 TabItems MUST survive ahead of Ext buttons, and Tab 1 shows [selected].
        rendered = snap.format_for_prompt(installed_apps=[], max_elements=8)
        self.assertIn("Introducing Integration Graph", rendered)
        self.assertIn("[selected]", rendered)
        self.assertIn("Google Antigravity auth success", rendered)
        self.assertIn("New Tab", rendered)

    def test_spec_eot_matches_safe_token_agreement(self) -> None:
        """spec_eot_matches accepts minor article/casing drift on same tail word, rejects incomplete/changed tail."""
        from src.seabed_app import spec_eot_matches

        self.assertTrue(spec_eot_matches("switch to the first tab", "Switch to first tab."))
        self.assertTrue(spec_eot_matches("close new tab", "Close new tab."))
        self.assertFalse(spec_eot_matches("open notepad", "open notepad and write"))
        self.assertFalse(spec_eot_matches("minimize", "minimize antigravity"))
        self.assertFalse(spec_eot_matches("close tab", "open tab"))
        self.assertFalse(spec_eot_matches("", "open notepad"))

    def test_rank_elements_for_prompt_preserves_tabs_with_mocked_gate(self) -> None:
        """Even if Kinglet only ranks non-tab links, _rank_elements_for_prompt always includes every TabItem."""
        from types import SimpleNamespace
        from src.os_state import UIElement
        from src.seabed_app import SeabedController

        ctrl = object.__new__(SeabedController)
        fake_gate = MagicMock()
        fake_gate.available = True
        fake_gate.score.return_value = SimpleNamespace(
            shortlist=[(SimpleNamespace(element_id=1), 0.9), (SimpleNamespace(element_id=2), 0.8)]
        )
        ctrl._kinglet_gate = fake_gate
        elems = [
            UIElement(idx=1, control_type="Hyperlink", name="A", value="", rect=(0, 100, 50, 120), cx=25, cy=110),
            UIElement(idx=2, control_type="Hyperlink", name="B", value="", rect=(60, 100, 110, 120), cx=85, cy=110),
            UIElement(idx=3, control_type="TabItem", name="Tab One", value="", rect=(0, 0, 100, 30), cx=50, cy=15, is_chrome=True, is_selected=True),
            UIElement(idx=4, control_type="TabItem", name="Tab Two", value="", rect=(100, 0, 200, 30), cx=150, cy=15, is_chrome=True),
            UIElement(idx=5, control_type="TabItem", name="Tab Three", value="", rect=(200, 0, 300, 30), cx=250, cy=15, is_chrome=True),
        ] + [
            UIElement(idx=10 + i, control_type="Button", name=f"Btn {i}", value="", rect=(0, 200 + i * 10, 50, 210 + i * 10), cx=25, cy=205 + i * 10, is_chrome=True)
            for i in range(10)
        ]
        snap = OSStateSnapshot(ts_mono_ns=time.perf_counter_ns(), win_title="Brave", hwnd=55, elements=elems)
        ids = ctrl._rank_elements_for_prompt("switch to first tab", snap, top_k=12)
        for tid in (3, 4, 5):
            self.assertIn(tid, ids)
        self.assertIn(1, ids)

    def test_stt_hedge_distinguishes_timeout_vs_socket_drop_contract(self) -> None:
        """Timeout and socket drops recover via parallel Groq-Turbo tail-hedged cloud STT before Moonshine."""
        from pathlib import Path

        src = Path("src/seabed_app.py").read_text(encoding="utf-8")
        self.assertIn("_LIVE_HEDGE_DELAY_S = 0.65", src)
        self.assertIn("_LIVE_HEDGE_TIMEOUT_S = 1.40", src)
        self.assertIn("def _finish_live_stt_hedged(", src)
        self.assertIn("whisper-large-v3-turbo", src)
        self.assertIn("except asyncio.TimeoutError:", src)
        self.assertIn("self._finalize_stt(full_audio, prefer_groq=True)", src)
        self.assertIn("spec_eot_matches(spec_eot_text, candidate_tx)", src)
        self.assertIn("[TURN/SPEC-MISS]", src)

        os_src = Path("src/os_state.py").read_text(encoding="utf-8")
        self.assertIn("SelectionItemIsSelectedProperty", os_src)
        self.assertIn("_is_iconic_hwnd", os_src)
        self.assertIn("timeout_s: float = 0.15", os_src)

    def test_fused_silence_chunks_trusts_strong_acoustic_completion(self) -> None:
        """Strong Smart Turn completion prevents macOS Kinglet false-holds from stretching VAD to 640 ms."""
        from types import SimpleNamespace
        from src.seabed_app import compute_fused_silence_chunks

        k_hold = SimpleNamespace(not_yet_prob=0.96, is_safe_short_silence=lambda **_kw: False)
        k_done = SimpleNamespace(not_yet_prob=0.04, is_safe_short_silence=lambda **_kw: True)
        # Smart Turn confident finished (0.93) overrides Kinglet false hold -> baseline None (not 640 ms).
        self.assertIsNone(compute_fused_silence_chunks(15, k_hold, 0.93))
        # Smart Turn very confident (0.97) + Kinglet non-holding -> crisp 224 ms (7 chunks).
        self.assertEqual(compute_fused_silence_chunks(15, k_done, 0.97), 7)
        # Smart Turn clearly mid-clause (0.20) -> hold 672 ms (21 chunks).
        self.assertEqual(compute_fused_silence_chunks(15, k_done, 0.20), 21)
        # Smart Turn borderline (0.60) + Kinglet hold -> honor Kinglet hold 640 ms (20 chunks).
        self.assertEqual(compute_fused_silence_chunks(15, k_hold, 0.60), 20)

    def test_self_focus_is_done_noop_not_blocked_or_parse_error(self) -> None:
        """FOCUS matching the active window is recorded as 'done' with zero stuck_count bump."""
        planner = _make_planner()
        planner.executor = MagicMock(is_dry_run=False)
        snap = OSStateSnapshot(
            ts_mono_ns=time.perf_counter_ns(),
            win_title="Introducing Integration Graph - Brave",
            hwnd=500,
            win_rect=(0, 0, 1000, 800),
            elements=[],
        )
        task = TaskState(goal="Switch to Brave", step=1)
        out = _StepOutcome()
        guard = _RepeatGuard()
        ok, esc = asyncio.run(
            planner._execute_one_action(
                ParsedAction(kind="focus", text="Introducing Integration Graph - Brave", raw="FOCUS Introducing Integration Graph - Brave"),
                snap,
                snap.win_rect,
                "Switch to Brave",
                task,
                guard,
                out,
                dry_run=False,
            )
        )
        self.assertTrue(ok)
        self.assertFalse(esc)
        self.assertEqual(out.actions_executed, 1)
        self.assertEqual(out.action_statuses, ["done"])
        self.assertFalse(out.duplicate_blocked)
        self.assertEqual(task.stuck_count, 0)

    def test_finalize_stt_prefer_groq_recovers_before_gemini_rest_and_moonshine(self) -> None:
        """prefer_groq=True uses Groq Whisper Turbo ahead of slower Gemini REST and offline Moonshine."""
        import numpy as np
        from unittest.mock import patch
        from src.seabed_app import SeabedController

        ctrl = object.__new__(SeabedController)
        ctrl.stt_mode = "gemini-live"
        ctrl.lang = "en-IN"
        ctrl._last_stt_conf = {}
        ctrl.os_slot = MagicMock(get=lambda: None)
        ctrl.app_index = MagicMock(installed_names=lambda max_items=36: ["Notepad", "Brave"])
        fake_groq = MagicMock(api_key="gsk_test", last_model_used="whisper-large-v3-turbo", last_confidence={})
        fake_groq.transcribe.return_value = ("Switch to Brave browser.", 210.0)
        fake_gemini = MagicMock(api_key="AIza_test", last_model_used="gemini-transcribe-1", last_confidence={})
        fake_gemini.transcribe.return_value = ("Switch to Brave.", 3400.0)
        ctrl._groq_stt = fake_groq
        ctrl._gemini_stt = fake_gemini
        ctrl._whisper_fb = None
        ctrl._moon_preview = None
        ctrl._preview_worker = None
        audio = np.zeros(16000, dtype=np.float32)

        with patch.dict("os.environ", {"GROQ_API_KEY": "gsk_test", "GEMINI_API_KEY": "AIza_test"}):
            tx, ms, eng = asyncio.run(ctrl._finalize_stt(audio, prefer_groq=True))
        self.assertEqual(tx, "Switch to Brave browser.")
        self.assertEqual(eng, "groq:whisper-large-v3-turbo")
        self.assertEqual(ms, 210.0)
        fake_gemini.transcribe.assert_not_called()

        # When Groq raises, falls back cleanly to Gemini REST before Moonshine.
        fake_groq.transcribe.side_effect = RuntimeError("groq down")
        with patch.dict("os.environ", {"GROQ_API_KEY": "gsk_test", "GEMINI_API_KEY": "AIza_test"}):
            tx2, _ms2, eng2 = asyncio.run(ctrl._finalize_stt(audio, prefer_groq=True))
        self.assertEqual(tx2, "Switch to Brave.")
        self.assertEqual(eng2, "gemini:gemini-transcribe-1")

    def test_phase3_direct_dispatch_dual_consensus_and_adversarial_rejection(self) -> None:
        """DirectDispatchPolicy approves clean quit/app intents and blocks negations, window ops, and disagreements."""
        from pathlib import Path
        from src.direct_dispatch import DirectDispatchPolicy
        from src.kinglet_gate import KingletGateONNX

        if not Path(".cache/models/kinglet_gate/direct_dispatch_head.npz").exists():
            self.skipTest("direct_dispatch_head.npz not built")
        kg = KingletGateONNX()
        self.assertTrue(kg.load())
        dd = DirectDispatchPolicy()
        self.assertTrue(dd.load())

        apps = ["Notepad", "Brave", "Chrome", "Calculator", "Antigravity"]
        wins = [(100, "Introducing Integration Graph - Brave", "brave.exe")]
        cands = KingletGateONNX.build_candidates([], apps, win_title="Brave", open_windows=wins, include_system=True)

        for tx, exp_kind in [
            ("Close Seabed.", "quit"),
            ("Okay, close Seabed.", "quit"),
            ("Open Calculator.", "app"),
            ("Switch to Brave browser.", "app"),
        ]:
            gr = kg.score(tx, cands, cache_key="dd_test", top_k=5)
            dec = dd.decide(tx, kg, gr)
            self.assertIsNotNone(dec, f"Expected direct dispatch for {tx!r} (gate={gr.top_choice}:{gr.best_candidate_prob:.3f})")
            self.assertEqual(dec.action_kind, exp_kind)

        for neg_tx in [
            "Never close Seabed.",
            "Don't close Seabed.",
            "Please don't close Seabed.",
            "Minimize Brave browser.",
            "Minimize Antigravity.",
            "Close Antigravity.",
            "Restart Antigravity.",
            "Open Calculator and multiply.",
            "Close this tab, ask me before closing.",
            "Why did Seabed close?",
            "Seabed.",
        ]:
            gr = kg.score(neg_tx, cands, cache_key="dd_test", top_k=5)
            self.assertIsNone(dd.decide(neg_tx, kg, gr), f"Adversarial utterance must defer: {neg_tx!r}")

        # Pending question and target disagreement must always defer.
        gr_q = kg.score("Close Seabed.", cands, cache_key="dd_test", top_k=5)
        self.assertIsNone(dd.decide("Close Seabed.", kg, gr_q, has_pending_question=True))
        gr_wrong = kg.score("Open Brave browser.", cands, cache_key="dd_test", top_k=5)
        self.assertIsNone(dd.decide("Close Seabed.", kg, gr_wrong))

    def test_phase3_direct_dispatch_missing_model_graceful(self) -> None:
        """Missing head artifact disables local fast-path cleanly without crashing."""
        from src.direct_dispatch import DirectDispatchPolicy

        dd = DirectDispatchPolicy(model_path=".cache/nonexistent_direct_dispatch.npz")
        self.assertFalse(dd.load())
        self.assertFalse(dd.available)
        self.assertIsNone(dd.decide("Close Seabed.", None, None))

    def test_phase3_seabed_app_direct_dispatch_wiring(self) -> None:
        """SeabedController wires DirectDispatchPolicy cleanly with opt-out flag and audio recording."""
        from pathlib import Path

        src = Path("src/seabed_app.py").read_text(encoding="utf-8")
        self.assertIn("--no-direct-dispatch", src)
        self.assertIn("DirectDispatchPolicy", src)
        self.assertIn("local_direct_dispatch", src)
        self.assertIn("kinglet_direct", src)

    def test_phase3_execute_local_direct_dispatch_logs_valid_phase_trace(self) -> None:
        """_execute_local_direct_dispatch executes quit/stop/app and logs valid PhaseTrace rows ($0 LLM)."""
        import asyncio
        import json
        import tempfile
        import time
        from pathlib import Path
        from unittest.mock import MagicMock, patch
        import src.seabed_app as sa
        from src.direct_dispatch import DirectDispatchDecision
        from src.session_logger import SessionPhaseLogger, TurnDecisionTrace
        from src.session_review import format_review

        with tempfile.TemporaryDirectory() as tmp:
            logger = SessionPhaseLogger(log_dir=tmp)
            ctrl = object.__new__(sa.SeabedController)
            ctrl.logger = logger
            ctrl.args = MagicMock(dry_run=False)
            ctrl.hud = MagicMock()
            ctrl.hud.get_own_pids.return_value = set()
            ctrl.speaker = MagicMock()
            ctrl.planner = MagicMock()
            ctrl.os_slot = MagicMock()
            ctrl.os_slot.get.return_value = MagicMock(win_title="Desktop")
            ctrl._vad = MagicMock()
            ctrl.app_index = MagicMock()
            ctrl.app_index.launch.return_value = (True, "Calculator", "")
            ctrl.request_shutdown = MagicMock()
            ctrl._ready_badge = MagicMock(return_value="READY")

            now_ns = time.perf_counter_ns()
            with (
                patch("src.os_state.list_open_windows_with_exe", return_value=[]),
                patch("src.os_state.focus_window_by_title", return_value=(False, "", "not found")),
            ):
                ok_app = asyncio.run(
                    ctrl._execute_local_direct_dispatch(
                        DirectDispatchDecision("app", "Calculator", "open_or_focus_app", 0.91, "app:Calculator", 0.94, 1.2),
                        "Open Calculator.",
                        1,
                        stt_ms=280.0,
                        stt_engine="gemini-live:test",
                        t_last_speech_ns=now_ns - 500_000_000,
                        t_vad_end_ns=now_ns - 280_000_000,
                        speech_dur_ms=900.0,
                        vad_endpoint_ms=224.0,
                        utt_mean_sb_rms=0.03,
                        stt_confidence={"no_speech_prob": 0.02, "avg_logprob": -0.25},
                        gate_ms=1.8,
                    )
                )
                ok_stop = asyncio.run(
                    ctrl._execute_local_direct_dispatch(
                        DirectDispatchDecision("stop", "", "stop_task", 0.89, "sys:stop", 0.95, 1.0),
                        "Stop.",
                        2,
                        stt_ms=220.0,
                        stt_engine="gemini-live:test",
                        t_last_speech_ns=now_ns - 400_000_000,
                        t_vad_end_ns=now_ns - 200_000_000,
                        speech_dur_ms=600.0,
                        vad_endpoint_ms=224.0,
                        utt_mean_sb_rms=0.02,
                        stt_confidence={},
                        gate_ms=1.5,
                    )
                )
                ok_quit = asyncio.run(
                    ctrl._execute_local_direct_dispatch(
                        DirectDispatchDecision("quit", "", "quit_seabed", 0.96, "sys:quit", 0.99, 1.1),
                        "Close Seabed.",
                        3,
                        stt_ms=240.0,
                        stt_engine="gemini-live:test",
                        t_last_speech_ns=now_ns - 450_000_000,
                        t_vad_end_ns=now_ns - 210_000_000,
                        speech_dur_ms=700.0,
                        vad_endpoint_ms=224.0,
                        utt_mean_sb_rms=0.025,
                        stt_confidence={},
                        gate_ms=1.6,
                    )
                )

            self.assertTrue(ok_app)
            self.assertTrue(ok_stop)
            self.assertTrue(ok_quit)
            ctrl.request_shutdown.assert_called_once()
            ctrl.hud.close.assert_called_once()

            rows = [json.loads(ln) for ln in Path(logger.log_path).read_text(encoding="utf-8").splitlines() if ln.strip()]
            self.assertEqual(len(rows), 3)
            self.assertEqual([r["outcome"] for r in rows], ["ok", "stopped", "quit"])
            self.assertEqual(rows[0]["planner_mode"], "local_direct_dispatch")
            self.assertEqual(rows[0]["cost_usd"], 0.0)
            self.assertGreater(rows[0]["e2e_post_vad_ms"], 0.0)
            self.assertAlmostEqual(rows[0]["stt_avg_logprob"], -0.25, places=3)
            logger.record_turn_decision(
                TurnDecisionTrace(
                    cmd_id=1,
                    kind="eot",
                    model="kinglet_direct",
                    input_text="Open Calculator.",
                    choice="complete",
                    confidence=0.91,
                    latency_ms=3.0,
                    disposition="local_direct_dispatch",
                    gate_top="app:Calculator",
                    gate_not_yet=0.01,
                    gate_ms=1.8,
                )
            )
            report = format_review(Path(tmp), logger.session_id)
            self.assertIn("local_direct_dispatch", report)
            self.assertIn("local/kinglet_direct", report)

    def test_silero_hybrid_vad_honors_speaker_proximity_and_tts_gate(self) -> None:
        """Silero mode honors calibrated speaker floor and self_speaking gate, rejecting distant room chatter."""
        import numpy as np
        from src.audio_bargein import EnergyVADGate

        vad = EnergyVADGate(threshold=0.004, min_speech_ms=250.0, min_voiced_chunks=6, use_silero=False)
        vad._noise_floor = 0.0003
        vad._speech_rms_ema = 0.045  # calibrated near-field user voice

        # Distant room speech triggers Silero (sil_max=1.0, sil_voiced=14) but sits far below calibrated EMA.
        vad.last_utterance_dur_ms = 768.0
        vad.last_utterance_voiced_chunks = 14
        vad.last_utterance_metrics = {
            "noise_floor": 0.0003,
            "start_thresh": 0.0126,
            "speech_rms_ema": 0.045,
            "mean_sb_rms": 0.0138,
            "max_sb_rms": 0.0258,
            "median_sb_ratio": 0.72,
            "median_sb_flat": 0.04,
            "silero_max_prob": 1.0,
            "silero_voiced_chunks": 14,
        }
        self.assertFalse(vad.is_last_utterance_valid())

        # Near-field user speech at calibrated EMA passes cleanly.
        vad.last_utterance_metrics["mean_sb_rms"] = 0.0370
        vad.last_utterance_metrics["max_sb_rms"] = 0.1270
        self.assertTrue(vad.is_last_utterance_valid())

        # Chunk-level Silero onset must honor self_speaking (bargein_thresh) and not trigger on quiet room voices.
        fake_sil = MagicMock()
        fake_sil.score.return_value = 0.99
        vad._silero = fake_sil
        # 1 kHz tone at RMS ~0.006 (below calibrated start_thresh=0.0126)
        t = np.arange(512, dtype=np.float32) / 16000.0
        quiet_tone = (0.0085 * np.sin(2.0 * np.pi * 1000.0 * t)).astype(np.float32)
        for _ in range(6):
            in_sp, _rms, edge = vad.process_chunk(quiet_tone, busy=False, self_speaking=False)
            self.assertFalse(in_sp)
            self.assertEqual(edge, "")

    def test_groq_whisper_acoustic_confidence_gate_rejects_quiet_hallucinations(self) -> None:
        """Purely acoustic logprob + RMS gate rejects quiet Whisper hallucinations while keeping real commands."""
        import numpy as np

        stt = GroqWhisperSTT(api_key="test", language="en")
        stt.prompt = "Seabed desktop voice assistant."
        fake_client = MagicMock()
        stt._client = fake_client

        # Quiet room murmur hallucination (clip_rms ~0.007, avg_logprob=-0.84) -> dropped cleanly to ""
        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.json.return_value = {
            "text": "Thank you.",
            "segments": [{"no_speech_prob": 0.08, "avg_logprob": -0.84}],
        }
        fake_client.post.return_value = fake_resp
        quiet_audio = np.full(16000, 0.007, dtype=np.float32)
        tx, _ms = stt.transcribe(quiet_audio)
        self.assertEqual(tx, "")

        # Real near-field user command (clip_rms ~0.055, avg_logprob=-0.53) -> preserved
        fake_resp.json.return_value = {
            "text": "Open calculator.",
            "segments": [{"no_speech_prob": 0.08, "avg_logprob": -0.53}],
        }
        loud_audio = np.full(16000, 0.055, dtype=np.float32)
        tx2, _ms2 = stt.transcribe(loud_audio)
        self.assertEqual(tx2, "Open calculator.")

    def test_direct_dispatch_aggregates_split_app_and_win_softmax_mass(self) -> None:
        """Equivalent app:<X> + win:<X> softmax split (e.g. 0.622 + 0.378) aggregates for DirectDispatchPolicy."""
        from pathlib import Path
        from src.direct_dispatch import DirectDispatchPolicy
        from src.kinglet_gate import GateCandidate, GateResult, KingletGateONNX

        if not Path(".cache/models/kinglet_gate/direct_dispatch_head.npz").exists():
            self.skipTest("direct_dispatch_head.npz not built")
        kg = KingletGateONNX()
        self.assertTrue(kg.load())
        dd = DirectDispatchPolicy()
        self.assertTrue(dd.load())

        # Reproduce exact 141749 #6 split where Brave was already open with tab title:
        # app:Brave=0.622 (<0.65 alone) + win:brave=0.378 -> aggregated 1.000 >= 0.65!
        c_app = GateCandidate("app:Brave", "app", "Brave")
        c_win = GateCandidate("win:brave", "window", "brave", detail="Google Antigravity auth success - Brave")
        gr = GateResult(
            top_choice="app:Brave",
            top_prob=0.622,
            not_yet_prob=0.0001,
            handoff_prob=0.0,
            none_prob=0.0,
            best_candidate_id="app:Brave",
            best_candidate_prob=0.622,
            shortlist=[(c_app, 0.622), (c_win, 0.378)],
            latency_ms=2.0,
        )
        dec = dd.decide("Switch to Brave browser.", kg, gr)
        self.assertIsNotNone(dec)
        assert dec is not None
        self.assertEqual(dec.action_kind, "app")
        self.assertEqual(dec.target, "Brave")
        self.assertGreaterEqual(dec.gate_prob, 0.99)

    def test_parallel_stt_tail_hedge_races_stalled_live_ws_and_skips_groq_when_fast(self) -> None:
        """Fast Live STT spends 0 Groq calls; stalled Live WS races Groq Turbo in parallel after hedge delay."""
        import asyncio
        import numpy as np
        from unittest.mock import AsyncMock, patch
        import src.seabed_app as sa

        ctrl = object.__new__(sa.SeabedController)
        ctrl._last_stt_conf = {}
        audio = np.zeros(8000, dtype=np.float32)

        # Case 1: Fast Gemini Live (< hedge delay) -> Groq fallback never called!
        live_fast = MagicMock()
        live_fast.last_model_used = "gemini-transcribe-live-1"
        live_fast.finish_utterance = AsyncMock(return_value=("Open Calculator.", 180.0))
        ctrl._live_stt = live_fast
        ctrl._finalize_stt = AsyncMock(return_value=("Groq", 200.0, "groq:whisper-large-v3-turbo"))
        tx1, _ms1, eng1 = asyncio.run(ctrl._finish_live_stt_hedged(1, audio, moon_draft="open calc"))
        self.assertEqual(tx1, "Open Calculator.")
        self.assertEqual(eng1, "gemini-live:gemini-transcribe-live-1")
        ctrl._finalize_stt.assert_not_called()

        # Case 2: Stalled Gemini Live (> hedge delay) -> Groq Turbo launched in parallel and wins!
        async def _slow_live(_tid: int, timeout_s: float = 1.4):
            await asyncio.sleep(1.0)
            return ("Late Live", 1000.0)

        async def _fast_groq(_aud: Any, prefer_groq: bool = False):
            await asyncio.sleep(0.03)
            return ("Switch to Brave.", 30.0, "groq:whisper-large-v3-turbo")

        live_slow = MagicMock()
        live_slow.last_model_used = "gemini-transcribe-live-1"
        live_slow.finish_utterance = _slow_live
        live_slow._close_session_only = AsyncMock()
        ctrl._live_stt = live_slow
        ctrl._finalize_stt = _fast_groq  # type: ignore[method-assign]
        with patch.object(sa, "_LIVE_HEDGE_DELAY_S", 0.05), patch.object(sa, "_LIVE_HEDGE_TIMEOUT_S", 0.8):
            tx2, _ms2, eng2 = asyncio.run(ctrl._finish_live_stt_hedged(2, audio, moon_draft="switch brave"))
        self.assertEqual(tx2, "Switch to Brave.")
        self.assertEqual(eng2, "groq:whisper-large-v3-turbo")

    def test_dsl_say_glued_done_and_compound_launch_auto_continues(self) -> None:
        """SAY strips glued trailing DONE, and bare L <app> on a compound goal continues to step 2."""
        import asyncio
        from src.dsl import LineParser
        from src.general_planner import GeneralPlanner, _StepOutcome
        from src.os_state import OSStateSnapshot
        from src.llm_client import StreamMetrics

        lp = LineParser()
        acts = lp.feed("SAY You're welcome! DONE\n")
        self.assertEqual([(a.kind, a.text) for a in acts], [("say", "You're welcome!"), ("done", "")])

        # Verify execute_command auto-continues bare `L Calculator` on compound instruction
        planner = object.__new__(GeneralPlanner)
        snap = OSStateSnapshot(ts_mono_ns=time.perf_counter_ns(), win_title="Desk", hwnd=1)
        planner.os_slot = MagicMock()
        planner.os_slot.get.return_value = snap
        planner.agent = MagicMock()
        planner.agent.state.latest_frame.get.return_value = None
        planner.skip_pids = set()
        planner._pending_gate_hint = ""
        planner._build_prompt = MagicMock(return_value="prompt")
        planner._init_task_for_command = MagicMock(return_value=MagicMock(step=0, initial_hwnd=0, prev_hwnd=0, prev_win_title=""))

        step1_out = _StepOutcome(
            provider="groq",
            model="qwen/qwen3.8-27b",
            metrics=StreamMetrics(raw_text="L Calculator"),
            actions_executed=1,
            step_actions=["L Calculator"],
            saw_done=False,
            saw_next=False,
        )
        continued = {"called": False}

        async def _fake_step1(*_a, **_kw):
            return step1_out

        async def _fake_continue(**kw):
            continued["called"] = True
            continued["saw_next"] = kw["first_step"].saw_next
            return MagicMock(mode="semantic", outcome="ok")

        planner._run_semantic_step = _fake_step1  # type: ignore[method-assign]
        planner._continue_task_loop = _fake_continue  # type: ignore[method-assign]

        asyncio.run(planner.execute_command("Open calculator and multiply 12 by 8.", 1, dry_run=True))
        self.assertTrue(continued["called"])
        self.assertTrue(continued["saw_next"])

    def test_exit_summary_prints_once_with_local_dispatch_and_phase_medians(self) -> None:
        """Session exit summary shows quick-glance timings, local $0 dispatches, cost, and prints once."""
        import io
        from contextlib import redirect_stdout
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from src.seabed_app import SeabedController
        from src.session_logger import PhaseTrace, SessionPhaseLogger, TurnDecisionTrace

        with TemporaryDirectory() as tmp:
            logger = SessionPhaseLogger(log_dir=tmp, session_id="test_exit_01")
            logger.record(
                PhaseTrace(
                    cmd_id=1,
                    transcript="Open calculator.",
                    planner_mode="local_direct_dispatch",
                    outcome="ok",
                    vad_endpoint_ms=224.0,
                    stt_ms=210.0,
                    exec_ms=12.0,
                    e2e_post_vad_ms=262.0,
                    e2e_from_speech_end_ms=521.0,
                    cost_usd=0.0,
                )
            )
            logger.record(
                PhaseTrace(
                    cmd_id=2,
                    transcript="Minimize Brave.",
                    planner_mode="semantic",
                    outcome="ok",
                    vad_endpoint_ms=480.0,
                    stt_ms=220.0,
                    llm_ttft_ms=390.0,
                    exec_ms=32.0,
                    e2e_post_vad_ms=940.0,
                    e2e_from_speech_end_ms=1466.0,
                    cost_usd=0.00025,
                )
            )
            logger.record_turn_decision(
                TurnDecisionTrace(cmd_id=1, kind="eot", choice="complete", latency_ms=4.5)
            )

            ctrl = SeabedController.__new__(SeabedController)
            ctrl.logger = logger
            ctrl._summary_printed = False

            buf = io.StringIO()
            with redirect_stdout(buf):
                ctrl.print_exit_summary_once()
                ctrl.print_exit_summary_once()  # idempotent second call must not duplicate
            out = buf.getvalue()
            self.assertEqual(out.count("Seabed Run Summary (test_exit_01)"), 1)
            self.assertIn("1 local $0", out)
            self.assertIn("E2E post-VAD", out)
            self.assertIn("gate=4.5", out)
            self.assertIn("python -m src.session_review test_exit_01", out)


if __name__ == "__main__":
    unittest.main()
