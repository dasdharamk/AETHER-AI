import io
import subprocess
import sys
import threading
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

import numpy as np
import pywintypes

import main
from vision import commands, preview
from vision.commands import CameraRequest, handle_camera, recognize_camera
from vision.session import CameraSession, camera_names


class CameraCommandsTests(unittest.TestCase):
    def test_typed_and_spoken_commands_in_three_languages(self):
        self.assertEqual(recognize_camera("/camera 2", "en"), CameraRequest("start", 2))
        for text, expected in (("/camera list", "list"), ("/camera stop", "stop"), ("/camera 99", "help")):
            self.assertEqual(recognize_camera(text, "en").action, expected)
        for language, phrases in (
            ("en", ("Open the webcam", "List cameras", "Turn off camera")),
            ("ne", ("क्यामेरा खोल्नुहोस्।", "क्यामेराको सूची", "क्यामेरा बन्द गर")),
            ("ja", ("カメラを開いて。", "カメラの一覧", "カメラを停止して")),
        ):
            for text, action in zip(phrases, ("start", "list", "stop"), strict=True):
                with self.subTest(text=text):
                    self.assertEqual(recognize_camera(text, language, spoken=True).action, action)
        for text in ("I said open the camera", "open camera & run", "do not open camera", "/camera"):
            self.assertIsNone(recognize_camera(text, "en", spoken=True))

    def test_list_uses_metadata_and_does_not_start_a_camera(self):
        session = Mock()
        with patch.object(commands, "camera_names", return_value=["Integrated Camera"]), patch("builtins.input") as prompt:
            self.assertEqual(handle_camera(session, CameraRequest("list"), "en"), "Integrated Camera")
        prompt.assert_not_called()
        session.start.assert_not_called()
        with patch("win32com.client.GetObject") as wmi, patch.object(preview.cv2, "VideoCapture") as capture:
            wmi.return_value.ExecQuery.return_value = [Mock(Name="Integrated Camera")]
            self.assertEqual(camera_names(), ["Integrated Camera"])
        capture.assert_not_called()

    def test_activation_requires_consent_each_time(self):
        session = Mock()
        session.running.return_value = False
        for answer in ("", "no"):
            with patch("builtins.input", return_value=answer):
                self.assertIn("cancelled", handle_camera(session, CameraRequest("start"), "en"))
        session.start.assert_not_called()
        with patch("builtins.input", return_value="はい"):
            handle_camera(session, CameraRequest("start", 2), "ja")
        session.start.assert_called_once_with(2)
        with patch("builtins.input", side_effect=EOFError):
            self.assertIn("cancelled", handle_camera(session, CameraRequest("start"), "en"))
        session.start.assert_called_once()

    def test_spoken_consent_and_ai_output_cannot_start_camera(self):
        provider = Mock()
        provider.reply.return_value = "/camera"
        with (
            patch("builtins.input", side_effect=["/chat Open the camera", "/talk", "yes", "yes", "/camera stop", "stop"]),
            patch("voice.listener.listen", return_value=("Open the camera", "en")),
            patch("main.speak_offline"),
            patch.object(CameraSession, "start") as start,
            patch.object(CameraSession, "stop", return_value=True) as stop,
            redirect_stdout(io.StringIO()),
        ):
            main.command_loop(provider)
        start.assert_called_once_with(0)
        self.assertEqual(stop.call_count, 2)
        provider.reply.assert_called_once()

    def test_listing_error_is_friendly(self):
        with patch.object(commands, "camera_names", side_effect=pywintypes.com_error("Access denied")):
            self.assertIn("Camera action failed", handle_camera(Mock(), CameraRequest("list"), "en"))


class PreviewTests(unittest.TestCase):
    def test_preview_process_is_stopped_on_session_exit(self):
        with patch("vision.session.subprocess.Popen") as launch:
            child = launch.return_value
            child.stdout = io.BytesIO()
            child.poll.return_value = None
            child.wait.side_effect = [subprocess.TimeoutExpired("preview", 3), 0]
            with CameraSession() as session:
                session.start(1)
            launch.assert_called_once_with(
                [sys.executable, "-u", "-m", "vision.preview", "1"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, shell=False
            )
        child.stdin.write.assert_called_once_with(b"+")
        child.stdin.close.assert_called_once()
        child.terminate.assert_called_once()
        self.assertIsNone(session.process)

    def test_fails_without_camera_and_releases_each_attempt(self):
        capture = Mock()
        capture.open.return_value = False
        with patch.object(preview.cv2, "VideoCapture", return_value=capture):
            with self.assertRaisesRegex(RuntimeError, "Camera unavailable"):
                preview._open_camera(0, threading.Event())
        self.assertEqual(capture.release.call_count, 2)

    def test_synthetic_preview_draws_boxes_and_closes_without_saving(self):
        frame = np.zeros((480, 640, 3), dtype=np.uint8)
        detector = Mock()
        detector.empty.return_value = False
        detector.detectMultiScale.return_value = [(10, 20, 30, 40)]
        capture = Mock()
        capture.read.return_value = (True, frame)
        with (
            patch.object(preview, "_open_camera", return_value=capture),
            patch.object(preview.cv2, "CascadeClassifier", return_value=detector),
            patch.object(preview.cv2, "namedWindow") as window,
            patch.object(preview.cv2, "resizeWindow"),
            patch.object(preview.cv2, "imshow") as display,
            patch.object(preview.cv2, "putText") as overlay,
            patch.object(preview.cv2, "waitKey", return_value=ord("q")),
            patch.object(preview.cv2, "destroyWindow") as close,
            patch.object(preview.cv2, "imwrite") as save,
            patch.object(preview.cv2, "VideoWriter") as record,
        ):
            preview.run_preview(0, threading.Event())
        self.assertTrue(frame[40, 20].any())
        self.assertIn("640x480", overlay.call_args.args[1])
        self.assertIn("FPS", overlay.call_args.args[1])
        detector.detectMultiScale.assert_called_once()
        window.assert_called_once_with(preview.TITLE, preview.cv2.WINDOW_NORMAL)
        display.assert_called_once()
        close.assert_called_once_with(preview.TITLE)
        capture.release.assert_called_once()
        save.assert_not_called()
        record.assert_not_called()

    def test_preview_releases_capture_on_read_failure(self):
        capture = Mock()
        capture.read.return_value = (False, None)
        detector = Mock()
        detector.empty.return_value = False
        with (
            patch.object(preview, "_open_camera", return_value=capture),
            patch.object(preview.cv2, "CascadeClassifier", return_value=detector),
            patch.object(preview.cv2, "namedWindow"),
            patch.object(preview.cv2, "resizeWindow"),
            patch.object(preview.cv2, "waitKey"),
            patch.object(preview.cv2, "destroyWindow") as close,
        ):
            with self.assertRaisesRegex(RuntimeError, "stopped returning frames"):
                preview.run_preview(0, threading.Event())
        capture.release.assert_called_once()
        close.assert_called_once_with(preview.TITLE)
