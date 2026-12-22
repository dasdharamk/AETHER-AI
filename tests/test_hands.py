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
from vision import hands, preview
from vision.commands import CameraRequest, handle_camera, recognize_camera
from vision.session import CameraSession


def pose(extended=(), *, thumb=False):
    """Build a hand with configurable straight fingers in display coordinates."""
    extended = set(extended)
    points = np.zeros((21, 3), dtype=np.float32)
    points[0, :2] = (0, 5)
    points[1:5, :2] = [(-1.2, 4), (-2, 3.4), (-2.7, 3), (-3.5, 2.7)]
    if not thumb:
        points[3:5, :2] = [(-1.7, 2.9), (-1.2, 3.2)]
    for index, chain in enumerate(hands.FINGERS):
        x = index - 1
        if index in extended:
            xy = [(x, 2), (x, 1), (x, 0), (x, -1.5)]
        else:
            xy = [(x, 2), (x, 1), (x + 0.3, 1.3), (x + 0.4, 2.2)]
        points[list(chain), :2] = xy
    return points


class HandTrackingTests(unittest.TestCase):
    def test_original_gestures_and_victory(self):
        pinch = pose((0,))
        pinch[4] = pinch[8] + (0, 0.1, 0)
        thumb = pose()
        thumb[2:5, :2] = [(-2.8, 2.5), (-2.8, 1), (-2.8, -1)]
        gestures = (
            (pose(range(4), thumb=True), "Open palm"), (pose(), "Closed fist"), (pinch, "Pinch"),
            (pose((0,)), "Pointing index finger"), (thumb, "Thumbs up"),
            (pose((0, 1)), "Two fingers / Victory"), (np.zeros((21, 3)), "Hand detected"),
        )
        for points, label in gestures:
            with self.subTest(label=label):
                self.assertEqual(hands.recognize_gesture(points), label)
                self.assertEqual(hands.recognize_gesture(points * [-3, 3, 3] + 20), label)

    def test_each_finger_and_every_count_for_both_hands(self):
        for mask in range(32):
            points = pose((bit - 1 for bit in range(1, 5) if mask & (1 << bit)), thumb=bool(mask & 1))
            label = hands.COUNT_GESTURES[mask.bit_count()]
            label = {2: "Pointing index finger", 6: "Two fingers / Victory"}.get(
                mask, "Two fingers" if mask.bit_count() == 2 else label,
            )
            for direction in (-1, 1):
                with self.subTest(mask=mask, direction=direction):
                    self.assertEqual(hands.classify_hand(points * [direction, 1, 1]), (label, mask))

    def test_palm_crop_aligns_wrist_and_knuckle(self):
        palm = np.array([(2, 2), (4, 1), (8, 2), (8, 3), (8, 4), (5, 5), (3, 6)])
        matrix = hands._hand_transform(palm)
        transformed = palm @ matrix[:, :2].T + matrix[:, 2]
        self.assertAlmostEqual(transformed[0, 0], transformed[2, 0])
        self.assertLess(transformed[2, 1], transformed[0, 1])
        self.assertEqual(hands.ANCHORS.shape, (2016, 2))
        self.assertIsNone(hands._hand_transform(np.zeros((7, 2))))

    def test_palm_threshold_accepts_marginal_candidate_but_pose_is_still_required(self):
        tracker = hands.HandTracker.__new__(hands.HandTracker)
        tracker.palm = Mock()
        tracker.palm_outputs = ()
        tracker.palm_scans = 0
        tracker.pose_confidence = None
        boxes = np.zeros((1, len(hands.ANCHORS), 18), dtype=np.float32)
        boxes[0, 0, 4:] = np.array([(2, 2), (4, 1), (8, 2), (8, 3), (8, 4), (5, 5), (3, 6)]).ravel()
        logits = np.full((1, len(hands.ANCHORS), 1), -10, dtype=np.float32)
        logits[0, 0, 0] = 0.10
        tracker.palm.forward.return_value = boxes, logits
        frame = np.zeros((480, 640, 3), dtype=np.uint8)
        self.assertIsNotNone(tracker._detect_palm(frame))
        self.assertAlmostEqual(tracker.palm_confidence, 0.525, places=3)
        logits[0, 0, 0] = -0.10
        self.assertIsNone(tracker._detect_palm(frame))
        self.assertEqual(tracker.failure, "Palm confidence below 50%")

    def test_pointing_tolerates_a_bent_index_joint_with_other_fingers_folded(self):
        points = pose((0,))
        points[7] += (1, 0, 0)
        self.assertFalse(hands._straight(*points[6:9]))
        self.assertEqual(hands.recognize_gesture(points), "Pointing index finger")

    def test_tracking_crop_preserves_tip_and_falls_back_to_palm_on_failure(self):
        tracker = hands.HandTracker.__new__(hands.HandTracker)
        tracker._region = tracker._frame_size = None
        tracker._search_center = False
        frame = np.zeros((480, 640, 3), dtype=np.uint8)
        points = pose((0,)) * 30 + [240, 200, 0]
        hand = hands.Hand(points, 0.9, "Pointing index finger")
        initial = np.eye(2, 3)
        tracker._detect_palm = Mock(side_effect=[initial, initial, None])
        tracker._estimate = Mock(side_effect=[hand, hand, None, hand, None])
        self.assertIs(tracker.detect(frame), hand)
        self.assertIs(tracker.detect(frame), hand)
        tracker._detect_palm.assert_called_once_with(frame)
        matrix = tracker._estimate.call_args.args[1]
        local = points[:, :2] @ matrix[:, :2].T + matrix[:, 2]
        self.assertTrue(((local > 0) & (local < hands.POSE_SIZE)).all())
        self.assertIs(tracker.detect(frame), hand)
        self.assertIsNone(tracker.detect(frame))
        self.assertIsNone(tracker._region)

    def test_search_alternates_scale_and_remaps_center_crop(self):
        tracker = hands.HandTracker.__new__(hands.HandTracker)
        tracker._region = tracker._frame_size = None
        tracker._search_center = False
        frame = np.zeros((480, 640, 3), dtype=np.uint8)
        tracker._detect_palm = Mock(side_effect=[None, np.eye(2, 3), None])
        tracker._estimate = Mock(return_value=None)
        for _ in range(3):
            self.assertIsNone(tracker.detect(frame))
        sizes = [call.args[0].shape[:2] for call in tracker._detect_palm.call_args_list]
        self.assertEqual(sizes, [(480, 640), (360, 480), (480, 640)])
        transform = tracker._estimate.call_args.args[1]
        np.testing.assert_array_equal(transform, [[1, 0, -80], [0, 1, -60]])

    def test_real_cpu_models_reject_blank_frame_and_check_integrity(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaisesRegex(RuntimeError, "missing"):
                hands.HandTracker(root)
            (root / hands.PALM_MODEL[0]).write_bytes(bytes(hands.PALM_MODEL[1]))
            with self.assertRaisesRegex(RuntimeError, "integrity"):
                hands.HandTracker(root)
        if not all((hands.MODEL_DIR / spec[0]).is_file() for spec in (hands.PALM_MODEL, hands.POSE_MODEL)):
            self.skipTest("Verified local models have not been installed.")
        cv2.setNumThreads(1)
        cv2.ocl.setUseOpenCL(False)
        tracker = hands.HandTracker()
        self.assertIsNone(tracker.detect(np.zeros((480, 640, 3), dtype=np.uint8)))
        tracker.pose.setInput(np.zeros((1, 224, 224, 3), dtype=np.float32))
        self.assertEqual(tracker.pose.forward(tracker.pose_outputs)[0].shape, (1, 63))

    def test_preview_skips_frames_and_displays_landmarks_without_writes(self):
        frame = np.zeros((480, 640, 3), dtype=np.uint8)
        landmark = hands.Hand(pose(range(4)) * 12 + 100, 0.95, "Open palm")
        capture = Mock()
        capture.read.side_effect = lambda: (True, frame.copy())
        tracker = Mock()
        tracker.detect.return_value = landmark
        with (
            patch.object(preview, "_open_camera", return_value=capture),
            patch.object(hands, "HandTracker", return_value=tracker),
            patch.object(preview.cv2, "namedWindow"),
            patch.object(preview.cv2, "resizeWindow"),
            patch.object(preview.cv2, "imshow") as display,
            patch.object(preview.cv2, "waitKey", side_effect=[-1, -1, -1, ord("q"), -1]),
            patch.object(preview.cv2, "getWindowProperty", return_value=1),
            patch.object(preview.cv2, "destroyWindow"),
            patch.object(preview.cv2, "imwrite") as save,
            patch.object(preview.cv2, "VideoWriter") as record,
            patch.object(preview.win32gui, "FindWindow", return_value=1),
            patch.object(preview.win32gui, "IsIconic", return_value=False),
            patch.object(preview.cv2, "putText", wraps=preview.cv2.putText) as overlay,
        ):
            preview.run_preview(0, threading.Event(), hands=True)
        self.assertEqual(tracker.detect.call_count, 2)
        self.assertTrue(display.call_args.args[1][160, 100].any())
        self.assertTrue(any("Open palm | Inference:" in call.args[1] for call in overlay.call_args_list))
        capture.release.assert_called_once()
        save.assert_not_called()
        record.assert_not_called()

    def test_shared_consent_stop_and_ai_isolation(self):
        self.assertEqual(recognize_camera("/hand", "en"), CameraRequest("hands"))
        self.assertEqual(recognize_camera("/hand stop", "en"), CameraRequest("stop"))
        self.assertEqual(recognize_camera("手を追跡して", "ja", spoken=True), CameraRequest("hands"))
        session = Mock()
        session.running.return_value = True
        with patch("builtins.input") as prompt:
            self.assertIn("already running", handle_camera(session, CameraRequest("hands"), "en"))
        prompt.assert_not_called()
        provider = Mock()
        provider.reply.return_value = "/hand"
        with (
            patch("builtins.input", side_effect=["/chat /hand", "/hand", "", "/hand", "yes", "/hand stop", "stop"]),
            patch("main.speak_offline"),
            patch.object(CameraSession, "start") as start,
            patch.object(CameraSession, "stop", return_value=True) as stop,
            redirect_stdout(io.StringIO()),
        ):
            main.command_loop(provider)
        start.assert_called_once_with(0, hands=True)
        self.assertEqual(stop.call_count, 2)
        provider.reply.assert_called_once()
