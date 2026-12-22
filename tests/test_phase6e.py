import io
import json
import queue
import threading
import time
import tkinter as tk
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

from core import controller
from gui import Dashboard
from interface.waveform import WaveformView
from vision.frames import FrameMailbox
from vision.session import CameraSession
from vision.state import VisionState
from voice import listener


class StabilityTests(unittest.TestCase):
    def test_gesture_events_require_a_stable_pose_and_expire(self):
        state = VisionState("hands")
        now = time.monotonic()

        def observe(offset, gesture):
            state.accept(json.dumps({"timestamp": now + offset, "gesture": gesture}).encode())

        with patch("vision.state.time.monotonic", return_value=now + 1):
            observe(0, "Pinch")
            observe(0.05, "Pinch")
            self.assertIsNone(state.latest_gesture_event())
            observe(0.15, "Pinch")
            event = state.latest_gesture_event()
            self.assertEqual(event.gesture, "Pinch")
            observe(0.3, "Pinch")
            self.assertIsNone(state.latest_gesture_event(event.timestamp))
            observe(0.4, None)
            self.assertIsNone(state.latest_gesture_event())
            observe(0.5, "Pinch")
            observe(0.7, "Pinch")
            self.assertGreater(state.latest_gesture_event().timestamp, event.timestamp)
        with patch("vision.state.time.monotonic", return_value=now + 3):
            self.assertIsNone(state.latest_gesture_event())

    def test_minimize_during_lifecycle_lock_still_stops_preview_after_restore(self):
        session = CameraSession(embedded=True)
        with patch.object(session, "_frames", FrameMailbox.create()):
            self.addCleanup(session._frames.close)
            session._frames.set_flags()
            owner_ready = threading.Event()
            release_owner = threading.Event()

            def hold_lock():
                with session._lifecycle:
                    owner_ready.set()
                    release_owner.wait(2)

            owner = threading.Thread(target=hold_lock)
            owner.start()
            try:
                self.assertTrue(owner_ready.wait(1))
                session.set_visible(False)
                session.set_visible(True)
                self.assertFalse(session._frames.controls()[3])
            finally:
                release_owner.set()
                owner.join()
            with patch.object(session, "process", Mock(**{"poll.return_value": None})):
                self.assertTrue(session.running())
                self.assertTrue(session._frames.controls()[3])

    def test_heavy_work_releases_camera_pressure_after_failure(self):
        client = controller.ApplicationController(Mock())
        token = controller._frontend.set(client)
        try:
            with patch.object(client.camera, "set_pressure") as pressure:
                with self.assertRaisesRegex(RuntimeError, "synthetic error"):
                    with controller.activity_scope("thinking"):
                        pressure.assert_called_once_with(True)
                        raise RuntimeError("synthetic error")
                self.assertEqual([call.args for call in pressure.call_args_list], [(True,), (False,)])
            self.assertEqual(client.events.get_nowait(), ("activity", "thinking"))
            self.assertEqual(client.events.get_nowait(), ("activity", None))
        finally:
            controller._frontend.reset(token)

    def test_failed_whisper_unload_stays_available_for_retry(self):
        with patch.object(listener, "_load_model") as load:
            load.cache_info.return_value.currsize = 1
            unload = load.return_value.model.unload_model
            unload.side_effect = [RuntimeError("still busy"), None]
            with self.assertRaisesRegex(RuntimeError, "still busy"):
                listener.release_model()
            load.cache_clear.assert_not_called()
            listener.release_model()
            load.cache_clear.assert_called_once()

    def test_repeated_microphone_cancellation_closes_each_stream(self):
        capture_stop = threading.Event()
        streams = []

        def open_stream(**_):
            stream = Mock()
            stream.__enter__ = Mock(side_effect=lambda: capture_stop.set())
            stream.__exit__ = Mock(return_value=False)
            streams.append(stream)
            return stream

        with (
            patch.object(listener, "input_device", return_value={"name": "Synthetic", "default_samplerate": 16000}),
            patch.object(listener.sd, "RawInputStream", side_effect=open_stream),
            patch.object(listener, "capture_should_stop", side_effect=capture_stop.is_set),
            redirect_stdout(io.StringIO()),
        ):
            for _ in range(5):
                capture_stop.clear()
                self.assertEqual(listener._record(None, 1), (b"", 16000))
            self.assertEqual(len(streams), 5)
            self.assertEqual(listener._record(None, 1), (b"", 16000))
            self.assertEqual(len(streams), 5)
        for stream in streams:
            stream.__exit__.assert_called_once()

    def test_waveform_skips_duplicate_updates_and_only_toggles_changed_bars(self):
        canvas = Mock()
        canvas.winfo_width.return_value = 320
        canvas.winfo_height.return_value = 40
        view = WaveformView(canvas)
        view.show(((-0.5, 0.5),))
        canvas.reset_mock()
        view.show(((-0.5, 0.5),))
        canvas.coords.assert_not_called()
        view.show(((-0.25, 0.25),))
        canvas.coords.assert_called_once()
        canvas.itemconfigure.assert_not_called()
        view.clear()
        canvas.itemconfigure.assert_called_once_with(view.bars[0], state="hidden")

    def test_settings_share_controls_and_resize_without_enabling_capture(self):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk desktop unavailable: {error}")
        client = Mock(events=queue.Queue())
        client.take_audio.return_value = None
        client.alive.return_value = False
        dashboard = Dashboard(root, client)
        try:
            dashboard.open_settings()
            first = dashboard.settings
            dashboard.open_settings()
            self.assertIs(dashboard.settings, first)
            dashboard._set_view("Camera")
            dashboard.vision_quality.set("Low")
            root.update_idletasks()
            dashboard._size_preview()
            width, height = dashboard.preview_size
            self.assertTrue(0 < width <= 320 and 0 < height <= 240)
            dashboard._show_mic(None)
            self.assertEqual(dashboard.mic_value.get(), dashboard.mic_choice.get())
            client.submit.assert_not_called()
            client.camera.start.assert_not_called()
            dashboard._close_settings()
            self.assertIsNone(dashboard.settings)
        finally:
            dashboard.close()
