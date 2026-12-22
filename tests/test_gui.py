import queue
import threading
import time
import tkinter as tk
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

import gui
import main
from core.controller import ApplicationController, Prompt, SessionInUse, application_lock
from core.diagnostics import Diagnostics
from vision.session import CameraSession


def event_of(controller, kind):
    end = time.monotonic() + 5
    while time.monotonic() < end:
        event, payload = controller.events.get(timeout=max(0.01, end - time.monotonic()))
        if event == kind:
            return payload
    raise AssertionError(f"Missing event: {kind}")


class DashboardControllerTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("core.controller.APPLICATION_MUTEX", rf"Local\AETHER-Test-{uuid4().hex}"))

    def use_controller(self, provider=None):
        controller = ApplicationController(lambda **kwargs: main.command_loop(provider, **kwargs))
        controller.start()

        def cleanup():
            controller.close()
            controller._thread.join(timeout=5)
            controller._telemetry.join(timeout=5)

        self.addCleanup(cleanup)
        return controller

    def test_commands_wait_for_one_consent_in_order_and_only_approved_camera_starts(self):
        with (
            patch.object(CameraSession, "start") as start,
            patch("main.collect_diagnostics", return_value=Mock()),
            patch("main.speak_offline"),
        ):
            controller = self.use_controller(Mock())
            try:
                self.assertTrue(controller.submit("/camera"))
                first = event_of(controller, "prompt")
                self.assertTrue(first.confirmation)
                self.assertTrue(controller.submit("/hand"))
                start.assert_not_called()
                first.answer("no")
                second = event_of(controller, "prompt")
                start.assert_not_called()
                second.answer("yes")
                self.assertTrue(controller.submit("stop"))
                event_of(controller, "closed")
            finally:
                controller.close()
        start.assert_called_once_with(0, hands=True)

    def test_close_cancels_pending_microphone_consent(self):
        with patch("main.collect_diagnostics", return_value=Mock()), patch("voice.listener.listen") as listen:
            controller = self.use_controller(Mock())
            self.assertTrue(controller.submit("/talk"))
            request = event_of(controller, "prompt")
            controller.close()
            request.answer("yes")
            event_of(controller, "closed")
        listen.assert_not_called()

    def test_gui_mic_asks_for_fresh_consent_even_after_an_approved_turn(self):
        with (
            patch("main.collect_diagnostics", return_value=Mock()),
            patch("voice.listener.listen", return_value=("", "")) as listen,
            patch("voice.listener.release_model"),
            patch("main.speak_offline"),
            patch("core.controller.win32api.GlobalMemoryStatusEx", return_value={"AvailPhys": 4 << 30}),
        ):
            controller = self.use_controller(Mock())
            self.assertTrue(controller.submit("/talk"))
            event_of(controller, "prompt").answer("yes")
            self.assertTrue(controller.submit("/talk"))
            event_of(controller, "prompt").answer("no")
            self.assertTrue(controller.submit("stop"))
            event_of(controller, "closed")
        listen.assert_called_once_with(None)

    def test_selected_input_and_language_apply_only_to_approved_voice_turn(self):
        with (
            patch("main.collect_diagnostics", return_value=Mock()),
            patch("voice.listener.input_device", return_value={"name": "Test headset"}) as input_device,
            patch("voice.listener.listen", return_value=("こんにちは", "ja")) as listen,
            patch("voice.listener.release_model"),
            patch("main.speak_offline"),
            patch("core.controller.win32api.GlobalMemoryStatusEx", return_value={"AvailPhys": 4 << 30}),
        ):
            controller = self.use_controller(Mock())
            self.assertTrue(controller.submit("/mic use 2"))
            self.assertEqual(event_of(controller, "microphone_selected"), 2)
            self.assertTrue(controller.submit("/language ja"))
            self.assertEqual(event_of(controller, "language_selected"), "ja")
            self.assertTrue(controller.submit("/talk"))
            event_of(controller, "prompt").answer("no")
            self.assertTrue(controller.submit("/talk"))
            request = event_of(controller, "prompt")
            listen.assert_not_called()
            request.answer("yes")
            self.assertEqual(event_of(controller, "transcript"), ("こんにちは", "ja"))
            self.assertTrue(controller.submit("stop"))
            event_of(controller, "closed")
        input_device.assert_called_once_with(2)
        listen.assert_called_once_with("ja", device_id=2)

    def test_low_memory_defers_ollama_without_blocking_light_commands(self):
        provider = Mock()
        with (
            patch("main.collect_diagnostics", return_value=Mock()),
            patch("main.speak_offline"),
            patch("core.controller.win32api.GlobalMemoryStatusEx", return_value={"AvailPhys": 1 << 30}),
        ):
            controller = self.use_controller(provider)
            self.assertTrue(controller.submit("/chat Explain photosynthesis."))
            self.assertTrue(controller.submit("time"))
            self.assertTrue(controller.submit("stop"))
            messages = []
            while True:
                kind, value = controller.events.get(timeout=5)
                if kind == "closed":
                    break
                if kind in {"output", "assistant"}:
                    messages.append(value)
        self.assertTrue(any("Ollama needs more free RAM" in item for item in messages))
        self.assertTrue(any(item.startswith("It is ") for item in messages))
        provider.reply.assert_not_called()

    def test_low_memory_defers_microphone_capture_even_after_consent(self):
        with (
            patch("main.collect_diagnostics", return_value=Mock()),
            patch("voice.listener.listen") as listen,
            patch("main.speak_offline"),
            patch("core.controller.win32api.GlobalMemoryStatusEx", return_value={"AvailPhys": 1 << 30}),
        ):
            controller = self.use_controller(Mock())
            self.assertTrue(controller.submit("/talk"))
            event_of(controller, "prompt").answer("yes")
            self.assertIn("Whisper needs more free RAM", event_of(controller, "output"))
            self.assertTrue(controller.submit("stop"))
            event_of(controller, "closed")
        listen.assert_not_called()

    def test_application_mutex_rejects_a_competing_thread(self):
        errors = queue.Queue()
        def contender():
            try:
                with application_lock():
                    errors.put("unexpected acquisition")
            except SessionInUse:
                errors.put("blocked")
        with application_lock():
            thread = threading.Thread(target=contender)
            thread.start()
            thread.join(3)
        self.assertEqual(errors.get_nowait(), "blocked")


class TkDashboardTests(unittest.TestCase):
    def test_native_window_renders_status_consent_and_fullscreen_without_devices(self):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk desktop unavailable: {error}")
        try:
            root.withdraw()
            controller = Mock()
            controller.events = queue.Queue()
            controller.submit.return_value = True
            controller.alive.return_value = False
            dashboard = gui.Dashboard(root, controller)
            request = Prompt("Open camera?", True)
            controller.events.put(("status", (Diagnostics(
                24.0, 51, 6.25, "offline", "available", "off", "idle, default", ()
            ), None)))
            controller.events.put(("prompt", request))
            with patch("gui.messagebox.askyesno", return_value=False) as answer:
                dashboard._poll()
            self.assertEqual(request.value, "no")
            answer.assert_called_once()
            self.assertIn("6.25 GiB", dashboard.free_ram.cget("text"))
            self.assertEqual(dashboard.vision.cget("text"), "Camera off")
            dashboard.entry.insert(0, "time")
            dashboard._send_entry()
            controller.submit.assert_called_once_with("time")
            root.geometry("895x615")
            root.deiconify()
            root.update_idletasks()
            self.assertLessEqual(
                dashboard.stop_preview.winfo_rooty() + dashboard.stop_preview.winfo_height(),
                root.winfo_rooty() + root.winfo_height(),
            )
            dashboard.toggle_fullscreen()
            self.assertTrue(dashboard.fullscreen)
            dashboard.leave_fullscreen()
            self.assertFalse(dashboard.fullscreen)
            dashboard.close()
            controller.close.assert_called_once()
        finally:
            try:
                root.destroy()
            except tk.TclError:
                pass
