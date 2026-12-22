import gc
import json
import queue
import subprocess
import threading
import time
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from gui import GESTURE_VIEW, Dashboard
from interface.air_click import AirClick
from interface.gesture_cursor import TRACKING_TIMEOUT, Calibration, CursorMotion
from interface.grab_drag import GrabDrag, OBJECTS
from interface.swipe import SWIPE_POSE, Swipe
from vision import hands, preview
from vision.frames import FrameMailbox, PerformanceSample
from vision.performance import budget
from vision.session import CameraSession
from vision.state import Fingertip, Observation, VisionState


def observe(state, timestamp, tip, gesture="Pointing index finger"):
    state.accept(json.dumps({"timestamp": timestamp, "tip": tip, "gesture": gesture}).encode())


class AirClickTests(unittest.TestCase):
    def test_pinch_is_scale_invariant_and_requires_valid_hand_size(self):
        points = np.zeros((21, 3))
        self.assertIsNone(hands.pinch_distance(points))
        points[9] = (0, 10, 0)
        points[4] = (1, 2, 2)
        points[8] = (2, 2, 2)
        self.assertAlmostEqual(hands.pinch_distance(points), 0.1)
        self.assertAlmostEqual(hands.pinch_distance(points * [-3, 3, 3] + 15), 0.1)

    def test_hysteresis_holding_and_debounced_release(self):
        air = AirClick()
        distances = (.18, .18, .45, .45, .18, .18, .29, .18, .40, .29, .40, .40, .40)
        results = [air.update(index * .14, distance, 0, 7) for index, distance in enumerate(distances)]
        self.assertEqual([index for index, item in enumerate(results) if item is not None], [11])
        self.assertEqual(results[11], 7)

    def test_abandoned_target_and_tracking_gaps_cancel_pending_click(self):
        for target, continuity, delay in ((None, 0, .14), (8, 0, .14), (7, 1, .14), (7, 0, .40)):
            with self.subTest(target=target, continuity=continuity, delay=delay):
                air = AirClick()
                for timestamp, distance in ((0, .45), (.14, .45), (.28, .18), (.42, .18)):
                    self.assertIsNone(air.update(timestamp, distance, 0, 7))
                timestamp = .42 + delay
                self.assertIsNone(air.update(timestamp, .45, continuity, target))
                self.assertIsNone(air.update(timestamp + .14, .45, continuity, 7))


class SwipeTests(unittest.TestCase):
    def test_four_directions_and_cooldown(self):
        for direction, end in (("Left", (.28, .5)), ("Right", (.72, .5)),
                               ("Up", (.5, .28)), ("Down", (.5, .72))):
            with self.subTest(direction=direction):
                swipe = Swipe()
                self.assertIsNone(swipe.update(1, (.5, .5), 0))
                self.assertIsNone(swipe.update(1.15, (.5, .5), 0))
                self.assertEqual(swipe.update(1.35, end, 0), direction)
                self.assertGreater(swipe.speed, 1)
                self.assertIsNone(swipe.update(1.5, (.5, .5), 0))
                self.assertFalse(swipe.armed)

    def test_rejects_diagonal_slow_short_and_discontinuous_motion(self):
        for end, finish, continuity in (((.72, .72), 1.35, 0),
                                        ((.58, .50), 1.35, 0), ((.75, .50), 1.35, 1),
                                        ((.75, .50), 1.55, 0), (None, 1.35, 0)):
            with self.subTest(end=end, finish=finish, continuity=continuity):
                swipe = Swipe()
                swipe.update(1, (.5, .5), 0)
                swipe.update(1.15, (.5, .5), 0)
                self.assertIsNone(swipe.update(finish, end, continuity))
        swipe = Swipe()
        for timestamp, position in ((1, (.5, .5)), (1.15, (.5, .5)), (1.35, (.59, .5)), (1.55, (.67, .5))):
            self.assertIsNone(swipe.update(timestamp, position, 0))


class GrabDragTests(unittest.TestCase):
    def test_dwell_grab_smoothing_and_open_palm_release(self):
        drag = GrabDrag()
        cube = "Holographic cube"
        for timestamp, pose in ((1, "Pointing index finger"), (1.15, "Pointing index finger"),
                                (1.30, "Closed fist"), (1.45, "Closed fist")):
            drag.update(timestamp, 0, pose, (.4, .4), cube)
        self.assertTrue(drag.grabbed)
        self.assertEqual(drag.positions[cube], OBJECTS[cube])
        drag.update(1.55, 0, "Closed fist", (.6, .5), None)
        x, y = drag.positions[cube]
        self.assertTrue(.30 < x < .50 and .38 < y < .48)
        drag.update(1.65, 0, "Open palm", (.9, .9), None)
        drag.update(1.80, 0, "Open palm", (.9, .9), None)
        drag.update(1.95, 0, "Open palm", (.9, .9), None)
        self.assertEqual(drag.positions[cube], (x, y))
        self.assertEqual(drag.count, 1)
        self.assertFalse(drag.grabbed)

    def test_continuity_loss_rolls_back_and_returning_fist_cannot_grab(self):
        drag = GrabDrag()
        cube = "Holographic cube"
        for timestamp, pose in ((1, "Pointing index finger"), (1.15, "Pointing index finger"),
                                (1.30, "Closed fist"), (1.45, "Closed fist")):
            drag.update(timestamp, 0, pose, (.4, .4), cube)
        drag.update(1.55, 0, "Closed fist", (.6, .4), None)
        self.assertNotEqual(drag.positions[cube], OBJECTS[cube])
        drag.update(1.65, 1, "Closed fist", (.6, .4), cube)
        drag.update(1.80, 1, "Closed fist", (.6, .4), cube)
        self.assertEqual(drag.positions[cube], OBJECTS[cube])
        self.assertIsNone(drag.selected)
        self.assertEqual(drag.count, 0)

    def test_false_release_then_loss_restores_last_committed_position_for_every_object(self):
        for name, original in OBJECTS.items():
            with self.subTest(object=name):
                drag = GrabDrag()

                def move(start, offset):
                    for index, pose in enumerate(("Pointing index finger", "Pointing index finger",
                                                  "Closed fist", "Closed fist", "Closed fist")):
                        palm = (.4, .4) if index < 4 else (.4 + offset, .4)
                        drag.update(start + index * .15, 0, pose, palm, name)

                move(1, .10)
                for timestamp in (1.75, 1.90, 2.05):
                    drag.update(timestamp, 0, "Open palm", (.5, .4), None)
                resting = drag.positions[name]
                self.assertNotEqual(resting, original)
                self.assertEqual(drag.count, 1)

                move(2.2, -.12)
                self.assertNotEqual(drag.positions[name], resting)
                # Two open-palm frames 150 ms apart committed prematurely in 7D.
                drag.update(2.95, 0, "Open palm", (.28, .4), None)
                drag.update(3.10, 0, "Open palm", (.28, .4), None)
                self.assertTrue(drag.grabbed)
                drag.update(3.25, 1, "Closed fist", (.28, .4), name)
                self.assertEqual(drag.positions[name], resting)
                self.assertEqual(drag.resting[name], resting)
                self.assertEqual(drag.count, 1)
                self.assertTrue(drag.tracking_cancelled)
                self.assertFalse(drag.grabbed)


class CursorMotionTests(unittest.TestCase):
    def test_mirrored_mapping_edges_and_sensitivity(self):
        calibration = Calibration()
        for mirrored, expected in ((False, (0.0, 0.0)), (True, (1.0, 0.0))):
            self.assertEqual(calibration.map(Fingertip(0.21, 0.21, 0.9), mirrored=mirrored,
                                             sensitivity=1.0), expected)
        tip = Fingertip(0.65, 0.65, 0.9)
        low = calibration.map(tip, mirrored=False, sensitivity=0.75)
        high = calibration.map(tip, mirrored=False, sensitivity=1.35)
        self.assertGreater(high[0], low[0])
        self.assertGreater(high[1], low[1])

    def test_calibrates_mirrored_corners_and_rejects_small_or_reversed_spans(self):
        upper = Fingertip(0.72, 0.28, 0.95)
        lower = Fingertip(0.27, 0.66, 0.95)
        calibration = Calibration.from_corners(upper, lower, mirrored=True)
        self.assertEqual(calibration.map(upper, mirrored=True, sensitivity=1.0), (0, 0))
        self.assertEqual(calibration.map(lower, mirrored=True, sensitivity=1.0), (1, 1))
        for corner in (Fingertip(0.68, 0.66, 0.9), Fingertip(0.27, 0.15, 0.9), lower):
            with self.assertRaises(ValueError):
                Calibration.from_corners(upper, corner, mirrored=corner != lower)
        for sensitivity in (0.75, 1.0, 1.35):
            self.assertEqual(calibration.map(upper, mirrored=True, sensitivity=sensitivity), (0, 0))
            self.assertEqual(calibration.map(lower, mirrored=True, sensitivity=sensitivity), (1, 1))

    def test_smoothing_ignores_jitter_and_moves_progressively(self):
        motion = CursorMotion()
        center = motion.update(Observation(1, Fingertip(0.5, 0.5, 0.9)))
        self.assertEqual(motion.update(Observation(1.1, Fingertip(0.502, 0.502, 0.9))), center)
        first = motion.update(Observation(1.2, Fingertip(0.2, 0.8, 0.9)))
        following = motion.update(Observation(1.3, Fingertip(0.2, 0.8, 0.9)))
        self.assertTrue(0.5 < first[0] < following[0] < 1)
        self.assertEqual(motion.update(Observation(1.15, Fingertip(0.8, 0.8, 0.9))), following)
        motion.reset()
        self.assertIsNone(motion.position)

    def test_smoothing_responds_faster_to_large_moves_and_limits_gap_jumps(self):
        def fraction_moved(x, timestamp):
            motion = CursorMotion()
            motion.mirrored = False
            motion.update(Observation(1, Fingertip(0.5, 0.5, 0.9)))
            tip = Fingertip(x, 0.5, 0.9)
            target, _ = motion.calibration.map(tip, mirrored=False, sensitivity=1)
            actual, _ = motion.update(Observation(timestamp, tip))
            return (actual - 0.5) / (target - 0.5)

        self.assertGreater(fraction_moved(0.75, 1.08), fraction_moved(0.52, 1.08))
        self.assertAlmostEqual(fraction_moved(0.75, 1.8), fraction_moved(0.75, 1.18))

    def test_small_sustained_motion_escapes_the_jitter_filter(self):
        motion = CursorMotion()
        first = motion.update(Observation(1, Fingertip(0.5, 0.5, 0.9)))
        for timestamp in (1.08, 1.16, 1.24):
            self.assertEqual(motion.update(Observation(timestamp, Fingertip(0.506, 0.5, 0.9))), first)
        self.assertLess(motion.update(Observation(1.32, Fingertip(0.506, 0.5, 0.9)))[0], first[0])


class CursorTransportTests(unittest.TestCase):
    def test_tensor_normalization_matches_previous_model_inputs(self):
        bgr = np.arange(256, dtype=np.uint8).reshape(16, 16, 1) * np.array([1, 2, 3], dtype=np.uint8)
        expected = bgr[..., ::-1].astype(np.float32)[None] / 255.0
        np.testing.assert_array_equal(hands._tensor(bgr), expected)

    def test_performance_modes_and_metrics_are_independent_of_preview_frames(self):
        mailbox = FrameMailbox.create()
        self.addCleanup(mailbox.close)
        self.assertEqual(mailbox.performance_mode(), "Auto")
        for mode in ("Low", "Balanced", "High", "Auto"):
            mailbox.set_performance_mode(mode)
            self.assertEqual(mailbox.performance_mode(), mode)
        self.assertLess(budget("Low").camera_fps, budget("Balanced").camera_fps)
        self.assertLess(budget("Balanced").camera_fps, budget("High").camera_fps)
        self.assertEqual(budget("Auto", inference_ms=100), budget("Low"))
        self.assertLess(budget("Auto", pressure=True).preview_fps, budget("Auto", pressure=True).camera_fps)
        sample = PerformanceSample(time.monotonic(), 12, 9, 40, 50, 80)
        mailbox.publish_performance(sample)
        self.assertEqual(mailbox.latest_performance(), sample)
        peer = FrameMailbox(mailbox.name)
        self.addCleanup(peer.close)
        self.assertEqual(peer.latest_performance(), sample)
        self.assertIsNone(mailbox.latest())
        with patch("vision.frames.time.monotonic", return_value=sample.timestamp + 3):
            self.assertIsNone(mailbox.latest_performance())

    def test_busy_worker_still_tracks_each_frame_once_it_has_a_hand(self):
        mailbox = FrameMailbox.create()
        self.addCleanup(mailbox.close)
        mailbox.set_flags(cursor=True, pressure=True)
        capture = Mock()
        tracker = Mock()
        tracker.detect.return_value = hands.Hand(np.zeros((21, 3)), .95, "Open palm")
        stop = threading.Event()
        clock = [10.0]
        tips = []

        def read():
            clock[0] += 1 / 6
            return True, np.zeros((480, 640, 3), dtype=np.uint8)

        def publish(update):
            if "tip" in update:
                tips.append(update)
            if capture.read.call_count == 6:
                stop.set()

        capture.read.side_effect = read
        with (patch.object(preview, "_open_camera", return_value=capture),
              patch.object(hands, "HandTracker", return_value=tracker),
              patch.object(preview.time, "monotonic", side_effect=lambda: clock[0]), patch.object(stop, "wait")):
            preview.run_preview(0, stop, hands=True, mailbox=mailbox, publish=publish)
            stats = mailbox.latest_performance()
        self.assertEqual(len(tips), 6)
        self.assertAlmostEqual(stats.tracking_fps, 6)
        self.assertIsNone(mailbox.latest())

    def test_worker_publishes_palm_center_only_after_grab_consent(self):
        mailbox = FrameMailbox.create()
        self.addCleanup(mailbox.close)
        mailbox.set_flags(cursor=True)
        capture = Mock()
        capture.read.return_value = (True, np.zeros((480, 640, 3), dtype=np.uint8))
        landmarks = np.zeros((21, 3))
        landmarks[[0, 5, 9, 13, 17], :2] = (159.75, 239.5)
        tracker = Mock()
        tracker.detect.return_value = hands.Hand(landmarks, .99, "Closed fist")
        stop, updates = threading.Event(), []

        def publish(update):
            if "tip" in update:
                updates.append(update)
                if len(updates) == 1:
                    mailbox.set_grab_drag(True)
                else:
                    stop.set()

        with (patch.object(preview, "_open_camera", return_value=capture),
              patch.object(hands, "HandTracker", return_value=tracker),
              patch.object(stop, "wait")):
            preview.run_preview(0, stop, hands=True, mailbox=mailbox, publish=publish)
        self.assertNotIn("palm", updates[0])
        self.assertEqual(updates[1]["palm"], [.25, .5])

    def test_latest_valid_tip_preserves_a_missed_frame_for_air_click(self):
        state = VisionState("hands")
        now = time.monotonic()
        for age, tip in ((.20, [.5, .5, .97]), (.10, None), (.01, [.5, .5, .97])):
            state.accept(json.dumps({
                "timestamp": now - age, "tip": tip, "pinch": .20, "tip_retry": tip is None,
            }).encode())
        sample = state.latest_fingertip()
        self.assertEqual(sample.value.pinch, .20)
        self.assertEqual(sample.value.continuity, 1)

    def test_worker_publishes_pinch_only_with_separate_consent(self):
        mailbox = FrameMailbox.create()
        self.addCleanup(mailbox.close)
        mailbox.set_flags(cursor=True)
        frame = np.zeros((480, 640, 3), dtype=np.uint8)
        capture = Mock()
        capture.read.return_value = (True, frame)
        landmarks = np.zeros((21, 3))
        landmarks[9, 1] = 30
        landmarks[4, 0] = 3
        tracker = Mock()
        tracker.detect.return_value = hands.Hand(landmarks, .99, "Pinch")
        stop = threading.Event()
        updates = []

        def publish(update):
            if "tip" in update:
                updates.append(update)
                if len(updates) == 1:
                    mailbox.set_air_click(True)
                else:
                    stop.set()

        with (patch.object(preview, "_open_camera", return_value=capture),
              patch.object(hands, "HandTracker", return_value=tracker),
              patch.object(stop, "wait")):
            preview.run_preview(0, stop, hands=True, mailbox=mailbox, publish=publish)
        self.assertNotIn("pinch", updates[0])
        self.assertAlmostEqual(updates[1]["pinch"], .1)

    def test_inflight_frame_cannot_cross_cursor_consent_sessions(self):
        mailbox = FrameMailbox.create()
        self.addCleanup(mailbox.close)
        mailbox.set_flags(cursor=True)
        epoch = mailbox.cursor_epoch()
        pixels = np.zeros((480, 640, 3), dtype=np.uint8)
        capture = Mock()
        capture.read.return_value = (True, pixels)
        tracker = Mock()
        stop = threading.Event()
        updates = []

        def infer(frame):
            if not updates:
                mailbox.set_flags(cursor=False)
                mailbox.set_flags(cursor=True)
                self.assertNotEqual(mailbox.cursor_epoch(), epoch)
            return hands.Hand(np.zeros((21, 3)), 0.99, "Open palm")

        def publish(update):
            if "gesture" in update:
                updates.append(update)
                if len(updates) == 2:
                    stop.set()

        tracker.detect.side_effect = infer
        with (patch.object(preview, "_open_camera", return_value=capture),
              patch.object(hands, "HandTracker", return_value=tracker),
              patch.object(stop, "wait")):
            preview.run_preview(0, stop, hands=True, mailbox=mailbox, publish=publish)
        self.assertNotIn("tip", updates[0])
        self.assertEqual(updates[1]["tip"], [0.0, 0.0, 0.99])

    def test_live_rate_recovery_is_bounded_by_elapsed_time(self):
        mailbox = FrameMailbox.create()
        self.addCleanup(mailbox.close)
        mailbox.set_flags(cursor=True)
        pixels = np.zeros((480, 640, 3), dtype=np.uint8)
        tracker = Mock()
        tracker.detect.side_effect = [hands.Hand(np.zeros((21, 3)), 0.95, "Open palm"), None, None, None]
        stop = threading.Event()
        clock = [0]
        capture = Mock()

        def read():
            clock[0] += 0.1
            return True, pixels

        capture.read.side_effect = read
        misses = []

        def publish(update):
            if "tip_retry" in update:
                misses.append(update["tip_retry"])
                if len(misses) == 3:
                    stop.set()

        with (
            patch.object(preview, "_open_camera", return_value=capture),
            patch.object(hands, "HandTracker", return_value=tracker),
            patch.object(preview.time, "monotonic", side_effect=lambda: clock[0]),
            patch.object(stop, "wait"),
        ):
            preview.run_preview(0, stop, hands=True, mailbox=mailbox, publish=publish)
        self.assertEqual(misses, [True, True, False])

    def test_clock_skew_is_reported_and_does_not_block_a_fresh_tip(self):
        state = VisionState("hands")
        now = time.monotonic()
        observe(state, now + 1, [0.4, 0.6, 0.92])
        tip, valid, diagnostic, _ = state.cursor_samples()
        self.assertIsNone(tip)
        self.assertIsNone(valid)
        self.assertEqual(diagnostic.reason, "Worker timestamp is ahead")
        observe(state, now, [0.4, 0.6, 0.92])
        tip, valid, diagnostic, _ = state.cursor_samples()
        self.assertEqual(tip, valid)
        self.assertEqual(diagnostic.reason, "Accepted")

    def test_coordinates_survive_unclassified_or_missing_pose_labels(self):
        state = VisionState("hands")
        now = time.monotonic()
        for index, gesture in enumerate(("Closed fist", "Hand detected", None, ["invalid"])):
            with self.subTest(gesture=gesture):
                observe(state, now - 0.04 + index * 0.01, [0.2, 0.7, 0.92], gesture)
                self.assertEqual(state.latest_fingertip().value, Fingertip(
                    0.2, 0.7, 0.92, gesture if isinstance(gesture, str) else "Hand detected",
                ))

    def test_worker_publishes_only_approved_normalized_tip_and_explicit_loss(self):
        pixels = np.zeros((480, 640, 3), dtype=np.uint8)
        landmarks = np.zeros((21, 3))
        landmarks[8, :2] = 639 * 0.25, 479 * 0.75
        hand = hands.Hand(landmarks, 0.95, "Pointing index finger")
        for enabled in (False, True):
            with self.subTest(enabled=enabled):
                mailbox = FrameMailbox.create()
                self.addCleanup(mailbox.close)
                mailbox.set_flags(cursor=enabled)
                capture = Mock()
                capture.read.side_effect = lambda: (True, pixels.copy())
                tracker = Mock()
                tracker.detect.side_effect = [hand, None]
                stop = threading.Event()
                updates = []

                def publish(update):
                    if "gesture" in update:
                        updates.append(update)
                        if len(updates) == 2:
                            stop.set()

                with (
                    patch.object(preview, "_open_camera", return_value=capture),
                    patch.object(hands, "HandTracker", return_value=tracker),
                ):
                    preview.run_preview(0, stop, hands=True, mailbox=mailbox, publish=publish)
                if enabled:
                    self.assertEqual(updates[0]["tip"], [0.25, 0.75, 0.95])
                    self.assertIsNone(updates[1]["tip"])
                    self.assertTrue(updates[1]["tip_retry"])
                else:
                    self.assertTrue(all("tip" not in update for update in updates))
                capture.release.assert_called_once()

    def test_validates_fingertips_and_preserves_gesture_event_api(self):
        state = VisionState("hands")
        now = time.monotonic()
        observe(state, now - 0.3, [0.4, 0.6, 0.9])
        observe(state, now - 0.1, [0.45, 0.6, 0.95])
        self.assertEqual(state.latest_gesture_event().gesture, "Pointing index finger")
        self.assertEqual(state.latest_fingertip().value.x, 0.45)
        observe(state, now - 0.2, [0.1, 0.1, 0.9])
        self.assertEqual(state.latest_fingertip().value.x, 0.45)
        observe(state, now, [float("nan"), 0.6, 0.95])
        self.assertIsNone(state.latest_fingertip().value)


class NativeCursorTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk desktop unavailable: {error}")
        camera = self.camera = CameraSession(embedded=True)
        camera.process = Mock(**{"poll.return_value": None})
        camera._state = VisionState("hands")
        camera._frames = FrameMailbox.create()
        camera._frames.set_flags()
        self.addCleanup(camera._frames.close)
        client = self.client = Mock(camera=camera, events=queue.Queue())
        client.alive.return_value = False
        client.take_audio.return_value = None
        self.dashboard = Dashboard(self.root, client)
        self.addCleanup(self.close_dashboard)
        self.dashboard._set_view(GESTURE_VIEW)
        self.lab = self.dashboard.gesture_lab
        self.root.update_idletasks()

    def close_dashboard(self):
        self.dashboard.close()
        self.dashboard = self.lab = self.root = self.client = None
        gc.collect()

    def enable(self):
        with patch("interface.gesture_lab.messagebox.askyesno", return_value=True) as consent:
            self.lab.toggle.invoke()
        consent.assert_called_once()
        self.assertIsNotNone(self.lab.session)
        self.assertTrue(self.camera._frames.cursor_enabled())

    def track(self, tip=(0.5, 0.5, 0.94), *, gesture="Pointing index finger", timestamp=None):
        observe(self.camera._state, timestamp if timestamp is not None else time.monotonic(),
                list(tip) if tip is not None else None, gesture)
        self.lab.poll()

    def assert_off(self):
        self.assertIsNone(self.lab.session)
        self.assertFalse(self.camera._frames.cursor_enabled())
        self.assertEqual(self.lab.canvas.itemcget(self.lab.ring, "state"), "hidden")

    def test_performance_readouts_do_not_resize_live_debug_viewport(self):
        self.root.geometry("1020x700")
        self.dashboard._update_vision(self.camera._state.snapshot())
        with patch("gui.messagebox.askyesno", return_value=True):
            self.dashboard._toggle_hand_debug()
        self.root.update()
        self.camera.set_performance_mode("High")
        self.assertEqual(self.camera._frames.performance_mode(), "High")
        now = time.monotonic()
        self.camera._frames.publish_performance(PerformanceSample(now, 12, 9, 40, 50, 80))
        self.dashboard._update_vision_performance(now + .6)
        self.root.update_idletasks()
        size = self.dashboard.preview_size
        self.assertIn("Tracking", self.dashboard.vision_performance.cget("text"))
        self.lab._diagnose("An extended diagnostic message fills the available label")
        self.lab._status("ACTIVE · Tracking index tip · Pose: Pointing index finger · Hand 100%")
        self.dashboard._set_preview_caption("15.0 FPS · 105.0 ms inference")
        self.root.update_idletasks()
        self.assertEqual(self.dashboard.preview_size, size)

    def test_all_gesture_controls_complete_actions_together(self):
        self.enable()
        with patch("interface.gesture_lab.messagebox.askyesno", return_value=True):
            for toggle in (self.lab.air_toggle, self.lab.swipe_toggle, self.lab.grab_toggle):
                toggle.invoke()
        self.root.update_idletasks()
        start = time.monotonic()
        for index, distance in enumerate((.45, .45, .18, .18, .45, .45)):
            self.timed_tip(start + index * .15, pinch=distance, palm=(.5, .5))
        self.assertEqual(self.lab.click_count, 1)
        for elapsed, x in ((.90, .5), (1.05, .5), (1.25, .27)):
            self.timed_tip(start + elapsed, (x, .5, .97), pinch=.45, palm=(x, .5), gesture=SWIPE_POSE)
        self.assertEqual(self.lab.swipe_count, 1)

        cube = "Holographic cube"
        left, top, right, bottom = self.lab.grab_objects.hit_boxes[cube]
        pad_x, pad_y, width, height = self.lab._bounds()
        pointer = (1 - ((left + right) / 2 - pad_x) / (width - 2 * pad_x),
                   ((top + bottom) / 2 - pad_y) / (height - 2 * pad_y), .97)
        for index in range(6):
            self.timed_tip(start + 1.4 + index * .15, pointer, palm=(.5, .5),
                           gesture="Pointing index finger")
        for elapsed, palm in ((2.30, (.5, .5)), (2.45, (.5, .5)), (2.60, (.32, .42))):
            self.timed_tip(start + elapsed, pointer, palm=palm, gesture="Closed fist")
        self.assertNotEqual(self.lab.grab.positions[cube], OBJECTS[cube])
        for elapsed in (2.75, 2.90, 3.05):
            self.timed_tip(start + elapsed, pointer, palm=(.32, .42), gesture="Open palm")
        self.assertEqual((self.lab.click_count, self.lab.swipe_count, self.lab.grab.count), (1, 1, 1))
        self.assertEqual(self.lab.canvas.itemcget(self.lab.dot, "state"), "normal")

    def test_compact_live_debug_preserves_full_width_gesture_controls(self):
        self.root.geometry("755x540")
        self.root.update()
        width = self.lab.frame.winfo_width()
        with patch("gui.messagebox.askyesno", return_value=True):
            self.dashboard._toggle_hand_debug()
        self.root.update()
        self.assertEqual(self.lab.frame.winfo_width(), width)
        self.assertTrue(self.dashboard.preview_card.winfo_ismapped())
        self.assertLess(self.lab.canvas.winfo_width(), width)
        self.assertGreater(self.dashboard.preview.winfo_height(), 1)
        for widget in (self.lab.toggle, self.lab.air_toggle, self.lab.swipe_toggle, self.lab.grab_toggle,
                       self.lab.calibrate, self.lab.debug_button):
            with self.subTest(control=widget.cget("text")):
                self.assertTrue(widget.winfo_ismapped())
                self.assertGreaterEqual(widget.winfo_width(), widget.winfo_reqwidth())
        self.enable()
        with patch("interface.gesture_lab.messagebox.askyesno", return_value=True):
            self.lab.grab_toggle.invoke()
        self.root.update_idletasks()
        self.assertEqual(self.lab.grab_toggle.cget("text"), "Grab & Drag ON")
        for primary, _ in self.lab.grab_objects.items:
            self.assertEqual(self.lab.canvas.itemcget(primary, "state"), "normal")

    def assert_approved_and_hidden(self, state):
        self.assertIsNotNone(self.lab.session)
        self.assertTrue(self.camera._frames.cursor_enabled())
        self.assertIn(state, self.lab.status.cget("text"))
        self.assertEqual(self.lab.canvas.itemcget(self.lab.dot, "state"), "hidden")

    def timed_tip(self, timestamp, tip=(.5, .5, .97), *, pinch=None, palm=None, poll=True, gesture="Open palm"):
        with patch("interface.gesture_lab.time.monotonic", return_value=timestamp):
            self.camera._state.accept(json.dumps({
                "timestamp": timestamp, "tip": tip, "gesture": gesture if tip else None,
                "pinch": pinch, "palm": palm,
            }).encode())
            if poll:
                self.lab.poll()

    def test_grab_consent_canvas_arbitration_release_and_reacquisition(self):
        self.enable()
        epoch = self.camera._frames.cursor_epoch()
        self.assertEqual(self.lab.grab_toggle.cget("text"), "Grab & Drag OFF")
        with patch("interface.gesture_lab.messagebox.askyesno", return_value=False):
            self.lab.grab_toggle.invoke()
        self.assertFalse(self.camera._frames.grab_drag_enabled(epoch))
        with patch("interface.gesture_lab.messagebox.askyesno", return_value=True) as consent:
            self.lab.grab_toggle.invoke()
            self.lab.air_toggle.invoke()
            self.lab.swipe_toggle.invoke()
        self.assertEqual(consent.call_count, 3)
        self.assertTrue(self.camera._frames.grab_drag_enabled(epoch))
        self.assert_approved_and_hidden("WAITING FOR HAND")
        self.root.update_idletasks()
        cube = "Holographic cube"
        left, top, right, bottom = self.lab.grab_objects.hit_boxes[cube]
        pad_x, pad_y, width, height = self.lab._bounds()
        pointer = (1 - ((left + right) / 2 - pad_x) / (width - 2 * pad_x),
                   ((top + bottom) / 2 - pad_y) / (height - 2 * pad_y), .97)
        start = time.monotonic()
        for index, pose in enumerate(("Pointing index finger", "Pointing index finger", "Closed fist", "Closed fist")):
            self.timed_tip(start + index * .15, pointer, palm=(.5, .5), pinch=.45, gesture=pose)
        self.assertTrue(self.lab.grab.grabbed)
        self.assertEqual(self.lab.canvas.itemcget(self.lab.grab_objects.glows[cube], "state"), "normal")
        self.timed_tip(start + .6, pointer, palm=(.32, .35), pinch=.45, gesture="Closed fist")
        moved = self.lab.grab.positions[cube]
        self.assertNotEqual(moved, OBJECTS[cube])
        self.timed_tip(start + .75, pointer, palm=(.32, .35), pinch=.18, gesture="Pinch")
        self.timed_tip(start + .90, pointer, palm=(.32, .35), pinch=.45, gesture=SWIPE_POSE)
        self.assertEqual((self.lab.click_count, self.lab.swipe_count), (0, 0))
        for elapsed in (1.05, 1.20, 1.35):
            self.timed_tip(start + elapsed, pointer, palm=(.32, .35), gesture="Open palm")
        self.assertEqual(self.lab.grab.positions[cube], moved)
        self.assertEqual(self.lab.grab.count, 1)
        self.timed_tip(start + 1.50, None)
        self.assert_approved_and_hidden("PAUSED - TRACKING LOST")
        for elapsed in (1.65, 1.80):
            self.timed_tip(start + elapsed, pointer, palm=(.32, .35), gesture="Closed fist")
        self.assertEqual(self.lab.grab_toggle.cget("text"), "Grab & Drag ON")
        self.assertFalse(self.lab.grab.grabbed)
        self.dashboard.stop_camera()
        self.assertFalse(self.camera._frames.grab_drag_enabled(epoch))

    def test_active_grab_loss_rolls_back_canvas_and_reports_cancellation(self):
        self.enable()
        with patch("interface.gesture_lab.messagebox.askyesno", return_value=True):
            self.lab.grab_toggle.invoke()
        self.root.update_idletasks()
        cube = "Holographic cube"
        left, top, right, bottom = self.lab.grab_objects.hit_boxes[cube]
        pad_x, pad_y, width, height = self.lab._bounds()
        pointer = (1 - ((left + right) / 2 - pad_x) / (width - 2 * pad_x),
                   ((top + bottom) / 2 - pad_y) / (height - 2 * pad_y), .97)
        start = time.monotonic()
        for index, pose in enumerate(("Pointing index finger", "Pointing index finger", "Closed fist", "Closed fist",
                                      "Closed fist", "Open palm", "Open palm")):
            palm = (.5, .5) if index < 4 else (.33, .42)
            self.timed_tip(start + index * .15, pointer, palm=palm, gesture=pose)
        self.assertTrue(self.lab.grab.grabbed)
        self.assertNotEqual(self.lab.grab.positions[cube], OBJECTS[cube])
        self.timed_tip(start + 1.05, None)
        self.assertEqual(self.lab.grab.positions[cube], OBJECTS[cube])
        self.assertEqual(self.lab.grab_objects.hit_boxes[cube], (left, top, right, bottom))
        self.assertIn("Drag cancelled - tracking lost", self.lab.canvas.itemcget(self.lab.grab_readout, "text"))
        self.assertEqual(self.lab.grab_toggle.cget("text"), "Grab & Drag ON")

    def test_swipe_consent_pause_resume_and_air_click_exclusion(self):
        self.enable()
        self.assertEqual(self.lab.swipe_toggle.cget("text"), "Swipe Control OFF")
        with patch("interface.gesture_lab.messagebox.askyesno", return_value=False) as prompt:
            self.lab.swipe_toggle.invoke()
        prompt.assert_called_once()
        self.assertIsNone(self.lab.swipe_started)
        with patch("interface.gesture_lab.messagebox.askyesno", return_value=True) as prompt:
            self.lab.swipe_toggle.invoke()
            self.lab.air_toggle.invoke()
        self.assertEqual(prompt.call_count, 2)
        self.assert_approved_and_hidden("WAITING FOR HAND")
        self.root.update_idletasks()
        start = self.lab.air_started + .1
        for index, distance in enumerate((.45, .45, .18, .18)):
            self.timed_tip(start + index * .15, pinch=distance)
        self.assertEqual(self.lab.air_click.state, "Pinched")
        self.timed_tip(start + .60, pinch=.45, gesture=SWIPE_POSE)
        self.timed_tip(start + .75, pinch=.45, gesture=SWIPE_POSE)
        self.timed_tip(start + .95, (.26, .5, .97), pinch=.45, gesture=SWIPE_POSE)
        self.assertEqual(self.lab.swipe_count, 1)
        self.assertEqual(self.lab.swipe_direction, "Right")
        self.assertEqual(self.lab.swipe_panels.selected, (2, 1))
        self.assertIsNotNone(self.lab.swipe_panels.animation)
        incoming = self.lab.swipe_panels.cards[1][0]
        before = self.lab.canvas.coords(incoming)[0]
        with patch("interface.swipe_panels.time.monotonic", return_value=start + 1.06):
            self.lab.swipe_panels.draw()
        self.assertGreater(before, self.lab.canvas.coords(incoming)[0])
        self.assertGreater(self.lab.canvas.coords(incoming)[0], 0)
        self.assertIn("Cooldown", self.lab.canvas.itemcget(self.lab.swipe_readout, "text"))
        self.assertEqual(self.lab.click_count, 0)
        self.timed_tip(start + 1.10, None)
        self.assert_approved_and_hidden("PAUSED - TRACKING LOST")
        self.assertEqual(self.lab.swipe_toggle.cget("text"), "Swipe Control ON")
        self.timed_tip(start + 1.25, pinch=.45, gesture=SWIPE_POSE)
        self.timed_tip(start + 1.40, pinch=.45, gesture=SWIPE_POSE)
        self.assertIn("ACTIVE", self.lab.status.cget("text"))
        self.assertEqual(self.lab.swipe_count, 1)
        self.dashboard.stop_camera()
        self.assert_off()
        self.assertIsNone(self.lab.swipe_started)
        self.assertEqual(self.lab.swipe_toggle.cget("text"), "Swipe Control OFF")
        self.assertIsNone(self.lab.swipe_panels.job)

    def test_air_click_consent_canvas_feedback_and_camera_stop(self):
        self.root.update_idletasks()
        self.assertEqual(self.lab.air_toggle.cget("text"), "Air Click OFF")
        self.enable()
        with patch("interface.gesture_lab.messagebox.askyesno", return_value=False):
            self.lab.air_toggle.invoke()
        epoch = self.camera._frames.cursor_epoch()
        self.assertFalse(self.camera._frames.air_click_enabled(epoch))
        with patch("interface.gesture_lab.messagebox.askyesno", return_value=True) as consent:
            self.lab.air_toggle.invoke()
        consent.assert_called_once()
        self.assertTrue(self.camera._frames.air_click_enabled(epoch))
        self.root.update_idletasks()
        start = self.lab.air_started + .1

        def sample(index, distance):
            timestamp = start + index * .14
            with patch("interface.gesture_lab.time.monotonic", return_value=timestamp):
                self.camera._state.accept(json.dumps({
                    "timestamp": timestamp, "tip": [.5, .5, .97], "pinch": distance,
                    "gesture": "Pinch" if distance < .3 else "Open palm",
                }).encode())
                self.lab.poll()

        for index, distance in enumerate((.45, .45, .18, .18, .18)):
            sample(index, distance)
        self.assertEqual(self.lab.canvas.itemcget(self.lab.ring, "outline"), "#FFD65C")
        self.assertEqual(self.lab.click_count, 0)
        sample(5, .45)
        sample(6, .45)
        self.assertEqual(self.lab.canvas.itemcget(self.lab.ring, "outline"), "#62F59A")
        self.assertEqual(self.lab.click_count, 1)
        self.assertIn("Clicks 1", self.lab.air_diagnostic.cget("text"))
        self.assertEqual(self.lab.clicked_target, self.lab.targets[2])
        sample(7, .18)
        sample(8, .18)
        self.dashboard.stop_camera()
        self.assert_off()
        self.assertFalse(self.camera._frames.air_click_enabled(epoch))
        self.assertEqual(self.lab.air_toggle.cget("text"), "Air Click OFF")
        self.assertEqual(self.lab.click_count, 1)
        self.client.submit.assert_not_called()

    def test_live_debug_has_separate_consent_and_keeps_cursor_in_split_view(self):
        activate = self.lab.debug_button.invoke
        with patch("gui.messagebox.askyesno", return_value=False):
            activate()
        self.assertFalse(self.camera._frames.debug_enabled())
        with patch("gui.messagebox.askyesno", return_value=True):
            activate()
        self.root.update_idletasks()
        self.assertTrue(self.camera._frames.debug_enabled())
        self.assertTrue(self.dashboard.preview_card.winfo_ismapped())
        self.assertTrue(self.lab.canvas.winfo_ismapped())
        self.assert_off()
        self.enable()
        self.track()
        self.assertEqual(self.lab.canvas.itemcget(self.lab.dot, "state"), "normal")
        self.dashboard._set_view("Camera")
        self.assert_off()
        self.assertFalse(self.camera._frames.debug_enabled())

    def test_off_by_default_denial_and_camera_replacement_do_not_enable(self):
        self.assert_off()
        with (
            patch.object(self.camera, "_state", None),
            patch("interface.gesture_lab.messagebox.askyesno") as consent,
        ):
            self.lab.toggle.invoke()
        consent.assert_not_called()
        with patch("interface.gesture_lab.messagebox.askyesno", return_value=False) as consent:
            self.lab.toggle.invoke()
        consent.assert_called_once()
        self.assert_off()
        with patch("interface.gesture_lab.messagebox.askyesno", side_effect=self.replace_camera):
            self.lab.toggle.invoke()
        self.assert_off()
        self.client.submit.assert_not_called()

    def replace_camera(self, *_args, **_kwargs):
        mailbox = FrameMailbox.create()
        self.addCleanup(mailbox.close)
        mailbox.set_flags()
        self.camera._frames = mailbox
        return True

    def test_positive_tracking_calibration_and_explicit_loss(self):
        self.root.geometry("755x540")
        self.root.update()
        self.assertGreater(self.lab.canvas.winfo_height(), 30)
        self.enable()
        self.track((0.74, 0.27, 0.94))
        self.assertIn("Hand 94%", self.lab.status.cget("text"))
        self.assertEqual(self.lab.canvas.itemcget(self.lab.ring, "state"), "normal")
        self.lab.calibrate.invoke()
        self.lab.calibrate.invoke()
        self.track((0.29, 0.7, 0.95))
        self.lab.calibrate.invoke()
        self.assertIn("Calibrated", self.lab.instructions.cget("text"))
        self.assertEqual(self.lab.motion.position, (1.0, 1.0))
        self.track(None, gesture=None)
        self.assert_approved_and_hidden("PAUSED - TRACKING LOST")
        self.track()
        self.assert_approved_and_hidden("PAUSED - TRACKING LOST")
        self.client.submit.assert_not_called()

    def test_status_and_calibration_use_tip_independent_of_pose(self):
        self.enable()
        for x in (0.74, 0.74, 0.76):
            self.track((x, 0.27, 0.94), gesture="Hand detected")
        status = self.lab.status.cget("text")
        self.assertIn("Tracking index tip", status)
        self.assertIn("Pose unclassified", status)
        self.lab.calibrate.invoke()
        self.lab.calibrate.invoke()
        self.assertEqual(self.lab.upper_corner.x, 0.74)

    def test_worker_landmark_motion_reaches_canvas_near_frame_edge(self):
        self.root.geometry("755x540")
        self.root.update()
        self.enable()
        capture = Mock()
        capture.read.side_effect = lambda: (True, np.zeros((480, 640, 3), dtype=np.uint8))
        tracker = Mock()
        frames = []
        for x, y, gesture, fingers in (
            (0.06, 0.08, "Pointing index finger", 2),
            (0.12, 0.15, "Two fingers / Victory", 6),
            (0.18, 0.21, "Three fingers", 14),
        ):
            landmarks = np.zeros((21, 3))
            landmarks[8, :2] = (639 * x, 479 * y)
            frames.append(hands.Hand(landmarks, 0.94, gesture, fingers))
        tracker.detect.side_effect = frames
        stop = threading.Event()
        centers = []

        def publish(update):
            self.camera._state.accept(json.dumps(update).encode())
            if "tip" in update:
                self.dashboard._poll()
                self.dashboard._update_vision(self.camera._state.snapshot())
                self.assertTrue(self.camera._frames.cursor_enabled())
                self.assertEqual(self.lab.canvas.itemcget(self.lab.dot, "state"), "normal")
                left, top, right, bottom = self.lab.canvas.coords(self.lab.dot)
                centers.append(((left + right) / 2, (top + bottom) / 2))
                if len(centers) == len(frames):
                    stop.set()

        with (
            patch.object(preview, "_open_camera", return_value=capture),
            patch.object(hands, "HandTracker", return_value=tracker),
        ):
            preview.run_preview(0, stop, hands=True, mailbox=self.camera._frames, publish=publish)
        for previous, following in zip(centers, centers[1:]):
            self.assertLess(following[0], previous[0])
            self.assertGreater(following[1], previous[1])
        diagnostic = self.lab.coordinates.cget("text")
        self.assertIn("Raw 0.180, 0.210", diagnostic)
        self.assertIn("Mapped 0.820, 0.210", diagnostic)
        self.assertIn(f"Canvas {centers[-1][0]:.1f}, {centers[-1][1]:.1f} px", diagnostic)
        self.assertIn("3 FPS", diagnostic)
        self.assertIn("Fingers: 3/5", self.dashboard.vision.cget("text"))
        self.assertIn("Extended: Index, Middle, Ring", self.dashboard.vision.cget("text"))

    def test_short_canvas_keeps_travel_on_both_axes(self):
        canvas = self.lab.canvas
        canvas.grid_remove()
        canvas.place(x=0, y=0, width=28, height=24)
        self.root.update_idletasks()
        self.enable()
        self.track((0.1, 0.1, 0.95))
        first = canvas.coords(self.lab.dot)
        with patch("interface.gesture_lab.time.monotonic", return_value=self.lab.sample.timestamp + 0.1):
            self.track((0.9, 0.9, 0.95))
        second = canvas.coords(self.lab.dot)
        self.assertLess(second[0], first[0] - 5)
        self.assertGreater(second[1], first[1] + 5)

    def test_reset_range_restores_canvas_motion_across_pose_changes(self):
        self.enable()
        self.lab.motion.calibration = Calibration(0.35, 0.35, 0.65, 0.65)
        self.track((0.11, 0.12, 0.95), gesture="Two fingers / Victory")
        pinned = self.lab.canvas.coords(self.lab.dot)
        self.track((0.16, 0.16, 0.95), gesture="Three fingers")
        self.assertEqual(self.lab.canvas.coords(self.lab.dot), pinned)
        self.lab.reset_calibration()
        first = self.lab.canvas.coords(self.lab.dot)
        with patch("interface.gesture_lab.time.monotonic", return_value=self.lab.sample.timestamp + 0.1):
            self.track((0.23, 0.23, 0.95), gesture="Four fingers")
        self.assertNotEqual(self.lab.canvas.coords(self.lab.dot), first)
        self.assertIn("Four fingers", self.lab.status.cget("text"))
        self.assertTrue(self.camera._frames.cursor_enabled())

    def test_live_subprocess_delivers_count_and_motion_through_shared_mailbox(self):
        child_code = """
import sys
from contextlib import nullcontext
from unittest.mock import Mock
import numpy as np
from tests.test_hands import pose
from vision import hands, preview

def forbidden(*args, **kwargs):
    raise AssertionError("Physical capture forbidden")

class SyntheticTracker:
    frame = 0

    def detect(self, image):
        self.frame += 1
        fingers = 2 + (self.frame // 4) % 2
        points = pose(range(fingers)) * 30 + [150 + 25 * (self.frame % 12), 200, 0]
        label, mask = hands.classify_hand(points)
        return hands.Hand(points, 0.95, label, mask)

capture = Mock()
capture.read.side_effect = lambda: (True, np.zeros((480, 640, 3), dtype=np.uint8))
preview.cv2.VideoCapture = forbidden
preview._open_camera = lambda *_: capture
preview._preview_lock = nullcontext
hands.HandTracker = SyntheticTracker
sys.exit(preview.main())
"""
        spawn = subprocess.Popen

        def spawn_synthetic(args, **kwargs):
            self.assertEqual(args[1:4], ["-u", "-m", "vision.preview"])
            return spawn([args[0], "-u", "-c", child_code, *args[4:]], **kwargs)

        with CameraSession(embedded=True) as camera:
            self.camera = self.client.camera = self.lab.camera = camera
            with patch("vision.session.subprocess.Popen", side_effect=spawn_synthetic):
                camera.start(0, hands=True)
            self.enable()
            centers = set()
            counts = set()
            deadline = time.monotonic() + 3.8
            while time.monotonic() < deadline and (len(centers) < 3 or counts != {2, 3}):
                self.root.update()
                sample = self.lab.sample
                if sample is not None:
                    centers.add(tuple(self.lab.canvas.coords(self.lab.dot)))
                    snapshot = camera.snapshot()
                    if snapshot is not None and snapshot.fingers is not None and snapshot.fingers.value is not None:
                        counts.add(snapshot.fingers.value.bit_count())
                time.sleep(0.01)
            self.assertGreaterEqual(len(centers), 3)
            self.assertEqual(counts, {2, 3})
            self.assertTrue(camera._frames.cursor_enabled())
            self.assertIn("Canvas ", self.lab.coordinates.cget("text"))
            self.lab.stop()
            self.assert_off()

    def worker_miss(self, *, retry):
        self.camera._state.accept(json.dumps({
            "timestamp": time.monotonic(), "gesture": None, "tip": None,
            "tip_retry": retry, "tip_failure": "Pose confidence below 75%", "tip_confidence": 0.68,
        }).encode())

    def test_missed_frame_before_first_poll_stays_hidden_and_allows_acquisition(self):
        self.enable()
        observe(self.camera._state, time.monotonic(), [0.5, 0.5, 0.94])
        self.worker_miss(retry=True)
        self.lab.poll()
        self.assert_approved_and_hidden("WAITING FOR HAND")
        self.assertIn("Confidence: 68%", self.lab.diagnostic.cget("text"))
        self.assertEqual(self.lab.calibrate.cget("state"), "disabled")
        self.track()
        self.assertIn("Accepted", self.lab.diagnostic.cget("text"))
        self.assertEqual(self.lab.calibrate.cget("state"), "normal")

    def test_coalesced_loss_still_requires_stable_tracking(self):
        self.enable()
        self.track()
        self.worker_miss(retry=True)
        self.worker_miss(retry=False)
        self.track()
        self.assert_approved_and_hidden("PAUSED - TRACKING LOST")
        self.assertIn("Waiting for stable tracking", self.lab.diagnostic.cget("text"))
        self.timed_tip(self.lab.resume_sample.timestamp + .14)
        self.assertIn("ACTIVE", self.lab.status.cget("text"))

    def test_consent_ignores_queued_old_tip_and_waits_past_old_timeout(self):
        before_consent = time.monotonic()
        self.enable()
        observe(self.camera._state, before_consent, [0.4, 0.5, 0.94])
        now = time.monotonic()
        self.camera._state.accept(json.dumps({"timestamp": now, "gesture": "Open palm"}).encode())
        self.lab.poll()
        self.assertIsNone(self.lab.sample)
        self.assertIn("Pose stream active", self.lab.diagnostic.cget("text"))
        with patch("interface.gesture_lab.time.monotonic", return_value=self.lab.started + 4.01):
            self.lab.poll()
        self.assert_approved_and_hidden("WAITING FOR HAND")

    def test_late_hand_acquires_without_reconsent(self):
        self.enable()
        self.worker_miss(retry=False)
        with patch("interface.gesture_lab.time.monotonic", return_value=self.lab.started + 4.01):
            self.lab.poll()
        self.assert_approved_and_hidden("WAITING FOR HAND")
        self.assertIn("Pose confidence below 75%", self.lab.diagnostic.cget("text"))
        self.timed_tip(self.lab.started + 4.2)
        self.assertEqual(self.lab.canvas.itemcget(self.lab.dot, "state"), "normal")

    def test_stale_tracking_escape_minimize_and_camera_stop_disarm(self):
        self.enable()
        self.track()
        with patch("interface.gesture_lab.time.monotonic", return_value=self.lab.sample.timestamp + TRACKING_TIMEOUT + 0.1):
            self.lab.poll()
        self.assert_approved_and_hidden("PAUSED - TRACKING LOST")
        self.dashboard._escape(None)
        self.assert_off()
        self.enable()
        self.dashboard._visibility(SimpleNamespace(widget=self.root, type=SimpleNamespace(name="Unmap")))
        self.assert_off()
        self.camera.set_visible(True)
        self.camera._stop_on_hide.clear()
        self.camera._frames.set_flags()
        self.enable()
        self.dashboard.stop_camera()
        self.assert_off()

    def test_air_click_approval_survives_wait_and_loss_but_requires_fresh_release(self):
        self.enable()
        with patch("interface.gesture_lab.messagebox.askyesno", return_value=True):
            self.lab.air_toggle.invoke()
        self.root.update_idletasks()
        begin = self.lab.air_started + 4.1
        self.timed_tip(begin, None)
        self.assert_approved_and_hidden("WAITING FOR HAND")
        self.assertEqual(self.lab.air_toggle.cget("text"), "Air Click ON")
        for index, distance in enumerate((.45, .45, .18, .18), start=1):
            self.timed_tip(begin + index * .14, pinch=distance)
        self.assertEqual(self.lab.air_click.state, "Pinched")
        self.timed_tip(begin + .70, None)
        self.assert_approved_and_hidden("PAUSED - TRACKING LOST")
        self.assertIn("PAUSED", self.lab.air_diagnostic.cget("text"))
        self.timed_tip(begin + .84, pinch=.18)
        self.assert_approved_and_hidden("PAUSED - TRACKING LOST")
        for index, distance in enumerate((.18, .45, .45), start=7):
            self.timed_tip(begin + index * .14, pinch=distance)
        self.assertEqual(self.lab.air_click.state, "Ready")
        self.assertEqual(self.lab.click_count, 0)
        self.assertEqual(self.lab.air_toggle.cget("text"), "Air Click ON")
        for index, distance in enumerate((.18, .18, .45, .45), start=10):
            self.timed_tip(begin + index * .14, pinch=distance)
        self.assertEqual(self.lab.click_count, 1)
        self.lab.air_toggle.invoke()
        self.assertIn("ACTIVE", self.lab.status.cget("text"))
        self.assertTrue(self.camera._frames.cursor_enabled())
        self.assertEqual(self.lab.air_toggle.cget("text"), "Air Click OFF")

    def test_air_click_approval_keeps_gesture_control_during_modal_events(self):
        self.dashboard._update_vision(self.camera._state.snapshot())
        self.enable()
        self.track()
        session = self.lab.session
        epoch = self.camera._frames.cursor_epoch()

        def approve_air(*args, **kwargs):
            # A native consent dialog can run Tk callbacks before it returns.
            self.dashboard._update_vision(None)
            self.track(None)
            self.assert_approved_and_hidden("PAUSED - TRACKING LOST")
            return True

        with (patch("interface.gesture_lab.messagebox.askyesno", side_effect=approve_air) as consent,
              patch.object(self.lab, "stop", wraps=self.lab.stop) as stop):
            self.lab.air_toggle.invoke()
            consent.assert_called_once()
            stop.assert_not_called()
        self.assertEqual(self.lab.session, session)
        self.assertEqual(self.camera._frames.cursor_epoch(), epoch)
        self.assertEqual(self.lab.toggle.cget("text"), "Gesture Control ON")
        self.assertEqual(self.lab.air_toggle.cget("text"), "Air Click ON")
        self.assertTrue(self.camera._frames.air_click_enabled(epoch))
        self.track()
        self.timed_tip(self.lab.resume_sample.timestamp + .14)
        self.assertIn("ACTIVE", self.lab.status.cget("text"))
        self.lab.toggle.invoke()
        self.assert_off()
        self.assertEqual(self.lab.air_toggle.cget("text"), "Air Click OFF")
        self.assertFalse(self.camera._frames.air_click_enabled(epoch))

    def test_reapplying_same_gesture_approval_preserves_air_click_and_sample(self):
        self.enable()
        self.track()
        reading = self.camera.cursor_reading()
        with patch("interface.gesture_lab.messagebox.askyesno", return_value=True):
            self.lab.air_toggle.invoke()
        epoch = self.camera._frames.cursor_epoch()
        self.assertTrue(self.camera.set_cursor_tracking(reading.session, True))
        self.assertEqual(self.camera.cursor_reading().tip, reading.tip)
        self.assertEqual(self.camera._frames.cursor_epoch(), epoch)
        self.assertTrue(self.camera._frames.air_click_enabled(epoch))

    def test_empty_frame_approvals_wait_through_busy_camera_and_require_open_pinch(self):
        with (
            patch("interface.gesture_lab.messagebox.askyesno", return_value=True) as consent,
            patch.object(self.camera, "set_cursor_tracking", side_effect=BlockingIOError()),
        ):
            self.lab.toggle.invoke()
            self.assertEqual(self.lab.approved_cursor_session, self.camera._frames.name)
            self.assertIn("WAITING FOR HAND", self.lab.status.cget("text"))
        self.lab.poll()
        consent.assert_called_once()
        with (
            patch("interface.gesture_lab.messagebox.askyesno", return_value=True) as consent,
            patch.object(self.camera, "set_air_click", side_effect=BlockingIOError()),
        ):
            self.lab.air_toggle.invoke()
            self.assertEqual(self.lab.approved_air_session, self.camera._frames.name)
        self.lab.poll()
        consent.assert_called_once()
        self.root.update_idletasks()
        start = self.lab.air_started + 30
        self.timed_tip(start, None)
        self.assert_approved_and_hidden("WAITING FOR HAND")
        self.assertEqual(self.lab.air_toggle.cget("text"), "Air Click ON")
        for index, distance in enumerate((.18, .18, .45, .45), start=1):
            self.timed_tip(start + index * .14, pinch=distance)
        self.assertEqual(self.lab.click_count, 0)
        self.assertEqual(self.lab.air_click.state, "Ready")
        self.assertIn("ACTIVE", self.lab.status.cget("text"))

    def test_delayed_camera_off_snapshot_does_not_revoke_active_session(self):
        self.dashboard._update_vision(self.camera._state.snapshot())
        self.enable()
        with patch("interface.gesture_lab.messagebox.askyesno", return_value=True):
            self.lab.air_toggle.invoke()
        self.dashboard._update_vision(None)
        self.assertTrue(self.dashboard.camera_active)
        self.assert_approved_and_hidden("WAITING FOR HAND")
        self.assertEqual(self.lab.air_toggle.cget("text"), "Air Click ON")
        self.assertTrue(self.camera.request_stop())
        self.dashboard._update_vision(None)
        self.assert_off()

    def test_minimize_and_leaving_lab_revoke_air_click_even_while_paused(self):
        for action in ("minimize", "leave"):
            self.dashboard._set_view(GESTURE_VIEW)
            self.enable()
            with patch("interface.gesture_lab.messagebox.askyesno", return_value=True):
                self.lab.air_toggle.invoke()
            epoch = self.camera._frames.cursor_epoch()
            self.track()
            self.track(None)
            self.assert_approved_and_hidden("PAUSED - TRACKING LOST")
            if action == "minimize":
                self.dashboard._visibility(SimpleNamespace(widget=self.root, type=SimpleNamespace(name="Unmap")))
            else:
                self.dashboard._set_view("Camera")
            self.assert_off()
            self.assertFalse(self.camera._frames.air_click_enabled(epoch))
            self.assertEqual(self.lab.air_toggle.cget("text"), "Air Click OFF")
            self.camera.set_visible(True)
            self.camera._stop_on_hide.clear()
            self.camera._frames.set_flags()


    def test_leaving_lab_and_exiting_release_the_approved_cursor(self):
        self.enable()
        self.dashboard._set_view("Split")
        self.assert_off()
        self.dashboard._set_view(GESTURE_VIEW)
        self.enable()
        self.dashboard.close()
        self.assertIsNone(self.lab.session)
        self.assertFalse(self.camera._frames.cursor_enabled())
        self.client.close.assert_called_once()
