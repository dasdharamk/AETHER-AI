import queue
import threading
import time
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

import numpy as np

import gui
from vision import frames, preview
from vision.commands import CameraRequest, handle_camera
from vision.session import CameraSession
from vision.state import VisionSnapshot


class EmbeddedPreviewTests(unittest.TestCase):
    def test_mailbox_keeps_one_complete_fresh_frame(self):
        writer = frames.FrameMailbox.create()
        self.addCleanup(writer.close)
        reader = frames.FrameMailbox(writer.name)
        self.addCleanup(reader.close)
        self.assertTrue(reader.controls()[3])
        writer.viewport(1000, 200)
        writer.set_flags(pressure=True)
        self.assertEqual(reader.controls(), (640, 200, True, False))
        writer.publish(1, 1, 12, 5, b"abc")
        first = reader.latest()
        writer.publish(1, 1, 6, 7, b"def")
        newest = reader.latest(first.key)
        self.assertEqual(newest.rgb, b"def")
        self.assertIsNone(reader.latest(newest.key))
        with patch("vision.frames.time.monotonic", return_value=newest.timestamp + 2):
            self.assertIsNone(reader.latest())
        with self.assertRaises(ValueError):
            writer.publish(1, 1, 0, 0, b"invalid")
        frames._UINT.pack_into(writer._map, frames._SEQUENCE, 5)
        self.assertIsNone(reader.latest())

    def test_denied_embedded_consent_creates_no_transport_or_worker(self):
        with (
            patch("vision.commands.confirm", return_value="no"),
            patch("vision.session.FrameMailbox.create") as mailbox,
            patch("vision.session.subprocess.Popen") as spawn,
        ):
            self.assertIn("cancelled", handle_camera(CameraSession(embedded=True), CameraRequest("start"), "en"))
        mailbox.assert_not_called()
        spawn.assert_not_called()

    def test_worker_sends_rgb_and_releases_capture_without_windows_or_recording(self):
        mailbox = frames.FrameMailbox.create()
        self.addCleanup(mailbox.close)
        mailbox.viewport(160, 120)
        mailbox.set_flags(pressure=True)
        capture = Mock()
        bgr = np.full((480, 640, 3), (7, 19, 201), dtype=np.uint8)
        capture.read.return_value = True, bgr
        stop = threading.Event()
        with (
            patch.object(stop, "wait", side_effect=lambda delay: stop.set()) as wait,
            patch("vision.preview._open_camera", return_value=capture),
            patch("vision.preview.detect_faces", return_value=[(40, 50, 45, 60)]),
            patch("vision.preview.cv2.namedWindow") as window,
            patch("vision.preview.cv2.imshow") as show,
            patch("vision.preview.cv2.VideoWriter") as record,
            patch("vision.preview.cv2.imwrite") as save,
        ):
            preview.run_preview(0, stop, mailbox=mailbox)
        wait.assert_called_once()
        result = mailbox.latest()
        self.assertEqual((result.width, result.height), (160, 120))
        self.assertEqual(result.rgb[-3:], bytes([201, 19, 7]))
        capture.release.assert_called_once()
        for operation in (window, show, record, save):
            operation.assert_not_called()

    def test_dashboard_draws_frame_and_restores_core_after_stop(self):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk desktop unavailable: {error}")
        controller = Mock()
        controller.events = queue.Queue()
        controller.take_audio.return_value = None
        controller.alive.return_value = False
        dashboard = gui.Dashboard(root, controller)
        dashboard.visual.set_quality("Off")
        try:
            dashboard._update_vision(VisionSnapshot("face", None, None, None))
            root.update_idletasks()
            frame = frames.PreviewFrame(("test", 2), time.monotonic(), 2, 2, 11, 4, bytes([255, 0, 0]) * 4)
            controller.camera.latest_frame.return_value = frame
            dashboard._refresh_frame()
            self.assertEqual(dashboard.preview_photo.get(1, 1), (255, 0, 0))
            self.assertIn("11.0 FPS", dashboard.preview_stats.cget("text"))
            dashboard._set_view("Split")
            self.assertTrue(dashboard.canvas.winfo_manager())
            self.assertTrue(dashboard.preview_card.winfo_manager())
            dashboard._expand_preview()
            dashboard.stop_camera()
            controller.camera.request_stop.assert_called_once()
            dashboard._update_vision(None)
            self.assertEqual(dashboard.view_choice.get(), "AI Core")
            self.assertIsNone(dashboard.preview_key)
            self.assertFalse(dashboard.preview_expanded)
        finally:
            dashboard.close()
