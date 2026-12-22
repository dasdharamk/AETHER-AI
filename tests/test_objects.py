import io
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

import cv2
import numpy as np

import main
from vision import objects, preview
from vision.commands import CameraRequest, handle_camera, recognize_camera
from vision.session import CameraSession


class ObjectDetectionTests(unittest.TestCase):
    def test_decodes_all_requested_objects_and_applies_class_aware_nms(self):
        outputs = [
            np.zeros((1, (objects.SIZE // stride) ** 2, columns), np.float32)
            for stride in objects.STRIDES for columns in (80, 32)
        ]
        scores = outputs[0][0]
        for index, class_id in enumerate(objects.LABELS):
            scores[(17 + index * 3) * 52 + 20, class_id] = 0.9
        scores[17 * 52 + 21, 0] = 0.75  # overlapped duplicate person
        scores[17 * 52 + 22, 56] = 0.8  # overlapped but different class
        scores[14 * 52 + 30, 2] = 0.99  # class outside the six displayed labels
        scores[18 * 52 + 30, 0] = 0.2   # below threshold
        detections = objects.decode(outputs, (480, 640, 3), (0, 52, 416, 312))
        self.assertEqual({item.label for item in detections}, set(objects.LABELS.values()))
        self.assertEqual(sum(item.label == "Person" for item in detections), 1)
        self.assertEqual(sum(item.label == "Chair" for item in detections), 2)
        for item in detections:
            x1, y1, x2, y2 = item.box
            self.assertTrue(0 <= x1 < x2 < 640 and 0 <= y1 < y2 < 480)

    def test_verifies_weights_and_runs_real_model_on_cpu_without_camera(self):
        with tempfile.TemporaryDirectory() as directory:
            fake = Path(directory) / "corrupt.onnx"
            with self.assertRaisesRegex(RuntimeError, "missing"):
                objects.ObjectDetector(fake)
            fake.write_bytes(bytes(objects.MODEL_BYTES))
            with self.assertRaisesRegex(RuntimeError, "integrity"):
                objects.ObjectDetector(fake)
        if not objects.MODEL_PATH.is_file():
            self.skipTest("Verified local model has not been installed.")
        cv2.setNumThreads(1)
        cv2.ocl.setUseOpenCL(False)
        detector = objects.ObjectDetector()
        self.assertEqual(detector.detect(np.zeros((480, 640, 3), dtype=np.uint8)), [])

    def test_preview_skips_frames_and_displays_objects_and_faces_without_writes(self):
        frame = np.zeros((480, 640, 3), dtype=np.uint8)
        capture = Mock()
        capture.read.side_effect = lambda: (True, frame.copy())
        detector = Mock()
        detector.detect.return_value = [objects.Detection("Book", 0.9, (40, 50, 100, 110))]
        face = Mock()
        face.empty.return_value = False
        face.detectMultiScale.return_value = [(10, 20, 30, 40)]
        with (
            patch.object(preview, "_open_camera", return_value=capture),
            patch.object(objects, "ObjectDetector", return_value=detector),
            patch.object(preview.cv2, "CascadeClassifier", return_value=face),
            patch.object(preview.cv2, "namedWindow"),
            patch.object(preview.cv2, "resizeWindow"),
            patch.object(preview.cv2, "imshow"),
            patch.object(preview.cv2, "putText") as text,
            patch.object(preview.cv2, "waitKey", side_effect=[-1] * 6 + [ord("q"), -1]),
            patch.object(preview.cv2, "getWindowProperty", return_value=1),
            patch.object(preview.cv2, "destroyWindow"),
            patch.object(preview.cv2, "imwrite") as save,
            patch.object(preview.cv2, "VideoWriter") as record,
            patch.object(preview.win32gui, "FindWindow", return_value=1),
            patch.object(preview.win32gui, "IsIconic", return_value=False),
        ):
            preview.run_preview(0, threading.Event(), objects=True)
        self.assertEqual(detector.detect.call_count, 2)
        self.assertEqual(face.detectMultiScale.call_count, 2)
        lines = [call.args[1] for call in text.call_args_list]
        self.assertIn("Book 90%", lines)
        self.assertTrue(any("FPS | Faces: 1" in line for line in lines))
        self.assertTrue(any("Objects: 1 | Inference:" in line for line in lines))
        capture.release.assert_called_once()
        save.assert_not_called()
        record.assert_not_called()


class VisionPrivacyTests(unittest.TestCase):
    def test_uses_same_consent_and_camera_session(self):
        for phrase in ("/vision", "/vision objects"):
            self.assertEqual(recognize_camera(phrase, "en"), CameraRequest("objects"))
        self.assertEqual(recognize_camera("/vision stop", "en"), CameraRequest("stop"))
        session = Mock()
        session.running.return_value = False
        with patch("builtins.input", side_effect=["", "yes"]):
            for _ in range(2):
                handle_camera(session, CameraRequest("objects"), "en")
        session.start.assert_called_once_with(0, objects=True)
        session.running.return_value = True
        with patch("builtins.input") as prompt:
            self.assertIn("already running", handle_camera(session, CameraRequest("start"), "en"))
            prompt.assert_not_called()
        session.stop.return_value = True
        self.assertEqual(handle_camera(session, CameraRequest("stop"), "en"), "Camera stopped.")

    def test_second_worker_cannot_open_a_camera(self):
        with (
            patch.object(preview.win32event, "CreateMutex") as mutex,
            patch.object(preview.win32event, "WaitForSingleObject", return_value=preview.win32event.WAIT_TIMEOUT),
            patch.object(preview.win32event, "ReleaseMutex") as release,
            self.assertRaisesRegex(RuntimeError, "already running"),
            preview._preview_lock(),
        ):
            self.fail("Concurrent camera worker acquired the lock")
        mutex.return_value.Close.assert_called_once()
        release.assert_not_called()

    def test_no_automation_from_ai_reply(self):
        provider = Mock()
        provider.reply.return_value = "/vision objects"
        with (
            patch("builtins.input", side_effect=["/chat /vision objects", "stop"]),
            patch("main.speak_offline"),
            patch.object(CameraSession, "start") as start,
            redirect_stdout(io.StringIO()),
        ):
            main.command_loop(provider)
        provider.reply.assert_called_once()
        start.assert_not_called()
