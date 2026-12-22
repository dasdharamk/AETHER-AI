import queue
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import gui
from core.controller import _frontend, activity_scope, health_event
from interface.hud import CoreAnimator, core_state, frame_rate


class HudTests(unittest.TestCase):
    def test_states_and_inference_budget(self):
        for flags, expected in (
            ((False, None, False, False, False), "Standby"),
            ((True, None, False, False, False), "Listening"),
            ((False, "processing", False, False, False), "Processing"),
            ((False, "thinking", True, True, False), "Thinking"),
            ((False, "speaking", True, False, False), "Speaking"),
            ((False, None, True, False, False), "Vision active"),
            ((False, None, True, True, False), "Low memory"),
            ((False, None, True, True, True), "Error"),
        ):
            self.assertEqual(core_state(*flags), expected)
        self.assertEqual(frame_rate("Medium", "Standby"), 20)
        self.assertEqual(frame_rate("High", "Thinking"), 10)
        self.assertEqual(frame_rate("Off", "Thinking"), 0)

    def test_one_timer_pause_resume_and_quality(self):
        canvas = Mock()
        animator = CoreAnimator(canvas)
        animator.resize(SimpleNamespace(width=420, height=220))
        self.assertEqual(canvas.after.call_args.args[0], 50)
        animator.resize(SimpleNamespace(width=410, height=200))
        self.assertEqual(canvas.after.call_count, 1)
        animator.set_state("Thinking")
        canvas.after_cancel.assert_called_once()
        self.assertEqual(canvas.after.call_args.args[0], 100)
        animator.set_visible(False)
        self.assertIsNone(animator.timer)
        animator.set_visible(True)
        self.assertEqual(canvas.after.call_args.args[0], 100)
        animator.set_quality("Off")
        self.assertIsNone(animator.timer)
        animator.set_state("Error")
        self.assertIsNone(animator.timer)

    def test_activity_scope_ends_even_when_work_fails(self):
        client = Mock()
        token = _frontend.set(client)
        try:
            with self.assertRaises(ValueError), activity_scope("thinking"):
                raise ValueError("test error")
            health_event("error")
            self.assertEqual([call.args[0] for call in client.events.put.call_args_list], [
                ("activity", "thinking"), ("activity", None), ("health", "error"),
            ])
        finally:
            _frontend.reset(token)


class ResponsiveHudTests(unittest.TestCase):
    def test_command_and_capture_controls_fit_scaled_compact_and_wide_windows(self):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk desktop unavailable: {error}")
        try:
            root.tk.call("tk", "scaling", 1.75)
            controller = Mock()
            controller.events = queue.Queue()
            controller.alive.return_value = False
            dashboard = gui.Dashboard(root, controller)
            dashboard.visual.set_quality("Off")
            for width, height, narrow in ((755, 540, True), (1120, 660, False)):
                root.state("normal")
                root.geometry(f"{width}x{height}+30+30")
                root.update()
                self.assertEqual(dashboard._layout_mode[0], narrow)
                for control in (dashboard.entry, dashboard.mic_button, dashboard.stop_mic_button,
                                dashboard.stop_preview, dashboard.waveform.canvas):
                    with self.subTest(control=str(control), width=width):
                        self.assertGreater(control.winfo_height(), 15)
                        self.assertLessEqual(
                            control.winfo_rooty() + control.winfo_height(),
                            root.winfo_rooty() + root.winfo_height(),
                        )
            with patch.object(dashboard.visual, "set_visible") as visible:
                dashboard._visibility(SimpleNamespace(widget=root, type=tk.EventType.Unmap))
                visible.assert_called_once_with(False)
            dashboard.close()
        finally:
            try:
                root.destroy()
            except tk.TclError:
                pass
