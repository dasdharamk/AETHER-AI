"""Render a local, visible webcam preview. Frames are never saved or sent."""

import json
import os
import re
import sys
import threading
import time
from contextlib import contextmanager, suppress
from pathlib import Path

import cv2
import numpy as np
import pywintypes
import win32api
import win32event
import win32gui
import win32process

from vision.frames import FrameMailbox, PerformanceSample
from vision.performance import budget

TITLE = "AETHER Camera"
WIDTH, HEIGHT, TARGET_FPS = 640, 480, 15
FACE_INTERVAL = 5
OBJECT_INTERVAL = 6
HAND_INTERVAL = 3
EMBEDDED_FPS = 12
BUSY_FPS = 6
HAND_REACQUIRE_SECONDS = 0.35


class PerformanceMeter:
    def __init__(self, now):
        self.process = win32api.GetCurrentProcess()
        self.reset(now)

    def reset(self, now):
        self.since, self.cpu = now, time.process_time()
        self.frames = self.hands = self.attempts = 0
        self.inference_ms = 0.0

    def sample(self, mailbox, now):
        elapsed = now - self.since
        if elapsed < 0.75:
            return
        working_set = win32process.GetProcessMemoryInfo(self.process)["WorkingSetSize"]
        mailbox.publish_performance(PerformanceSample(
            now, self.frames / elapsed, self.hands / elapsed,
            self.inference_ms / self.attempts if self.attempts else 0.0,
            100 * (time.process_time() - self.cpu) / elapsed, working_set / 2**20,
        ))
        self.reset(now)


@contextmanager
def _preview_lock():
    """Allow only one AETHER camera worker in this Windows logon session."""
    lock = win32event.CreateMutex(None, False, r"Local\AETHER-Camera-Preview")
    try:
        state = win32event.WaitForSingleObject(lock, 0)
        if state not in {win32event.WAIT_OBJECT_0, win32event.WAIT_ABANDONED}:
            raise RuntimeError("Another AETHER camera preview is already running.")
        try:
            yield
        finally:
            win32event.ReleaseMutex(lock)
    finally:
        lock.Close()


def _open_camera(index: int, stop: threading.Event):
    for backend in (cv2.CAP_DSHOW, cv2.CAP_MSMF):
        if stop.is_set():
            break
        capture = cv2.VideoCapture()
        try:
            if capture.open(index, backend):
                return capture
        except cv2.error:
            pass
        capture.release()
    raise RuntimeError(
        "Camera unavailable. Close other camera apps and check Windows "
        "Settings > Privacy & security > Camera, including desktop app access."
    )


def detect_faces(frame, classifier) -> list[tuple[int, int, int, int]]:
    height, width = frame.shape[:2]
    reduced_width = min(320, width)
    reduced_height = max(1, round(height * reduced_width / width))
    small = cv2.resize(frame, (reduced_width, reduced_height), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    faces = classifier.detectMultiScale(gray, scaleFactor=1.15, minNeighbors=5, minSize=(28, 28))
    return [
        (round(x * width / reduced_width), round(y * height / reduced_height),
         round(w * width / reduced_width), round(h * height / reduced_height))
        for x, y, w, h in faces
    ]


def _publish_frame(mailbox, frame, viewport_width, viewport_height, fps, inference_ms, overlay=None):
    if not viewport_width or not viewport_height:
        return
    height, width = frame.shape[:2]
    scale = min(viewport_width / width, viewport_height / height, 1)
    if scale < 1:
        frame = cv2.resize(frame, (max(1, round(width * scale)), max(1, round(height * scale))),
                           interpolation=cv2.INTER_AREA)
    if overlay is not None and mailbox.debug_enabled():
        overlay(frame)
    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    mailbox.publish(rgb.shape[1], rgb.shape[0], fps, inference_ms, memoryview(rgb).cast("B"))


def _draw_hand_debug(frame, tracker, captured, hand, cursor, source_size):
    def score(value):
        return f"{value:.0%}" if isinstance(value, float) else "--"

    height, width = source_size
    tip = "--" if hand is None or not cursor else (
        f"{hand.landmarks[8, 0] / max(1, width - 1):.3f}, "
        f"{hand.landmarks[8, 1] / max(1, height - 1):.3f}"
    )
    lines = (
        f"Py {sys.version.split()[0]} | CV {cv2.__version__} | PID {os.getpid()}",
        f"Frames {captured} | Scans {tracker.palm_scans} ({tracker.search_area or '--'})",
        f"Palm {score(tracker.palm_confidence)} / 50% | Pose {score(tracker.pose_confidence)} / 75%",
        f"Tip 8: {tip}" if hand is not None else tracker.failure or "Waiting for first scan",
    )
    font = cv2.FONT_HERSHEY_SIMPLEX
    widest = max(cv2.getTextSize(line, font, 1, 1)[0][0] for line in lines)
    scale = min(0.55, max(0.10, (frame.shape[1] - 8) / widest))
    spacing = max(9, round(scale * 35))
    for row, line in enumerate(reversed(lines)):
        origin = (4, frame.shape[0] - 5 - row * spacing)
        cv2.putText(frame, line, origin, font, scale, (0, 0, 0), 3)
        cv2.putText(frame, line, origin, font, scale, (255, 255, 255), 1)


def run_preview(
    index: int, stop: threading.Event, *, objects: bool = False, hands: bool = False, publish=None,
    mailbox: FrameMailbox | None = None,
) -> None:
    if stop.is_set() or (mailbox is not None and mailbox.controls()[3]):
        return
    cv2.setNumThreads(1)
    cv2.ocl.setUseOpenCL(False)
    detector = None
    tracker = None
    if objects:
        from vision.objects import ObjectDetector

        detector = ObjectDetector()
    if hands:
        from vision.hands import HandTracker, draw_hand, pinch_distance

        tracker = HandTracker()
    cascade = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
    classifier = cv2.CascadeClassifier(str(cascade))
    if classifier.empty():
        raise RuntimeError("The bundled face detector is unavailable.")

    if stop.is_set() or (mailbox is not None and mailbox.controls()[3]):
        return
    capture = _open_camera(index, stop)
    window_opened = False
    try:
        for property_id, value in (
            (cv2.CAP_PROP_FRAME_WIDTH, WIDTH), (cv2.CAP_PROP_FRAME_HEIGHT, HEIGHT),
            (cv2.CAP_PROP_FPS, EMBEDDED_FPS if mailbox is not None and not hands else TARGET_FPS),
        ):
            capture.set(property_id, value)
        if stop.is_set():
            return
        if mailbox is None:
            cv2.namedWindow(TITLE, cv2.WINDOW_NORMAL)
            window_opened = True
            cv2.resizeWindow(TITLE, WIDTH, HEIGHT)
        faces = []
        previous = None
        fps = 0.0
        count = 0
        detections = []
        hand = None
        last_cursor_tip = None
        previous_epoch = 0
        inference_ms = 0.0
        hand_latency = 0.0
        meter = PerformanceMeter(time.monotonic()) if mailbox is not None and hands else None
        deadline = next_render = next_face = 0.0
        prior_rate = None
        while not stop.is_set():
            started = time.monotonic()
            target_fps = TARGET_FPS
            cursor = False
            epoch = 0
            new_consent = False
            air_click = False
            grab_drag = False
            pressure = False
            preview_rate = None
            if mailbox is not None:
                viewport_width, viewport_height, pressure, finished = mailbox.controls()
                if finished:
                    break
                epoch = mailbox.cursor_epoch() if hands else 0
                cursor = bool(epoch)
                air_click = mailbox.air_click_enabled(epoch)
                grab_drag = mailbox.grab_drag_enabled(epoch)
                new_consent = cursor and epoch != previous_epoch
                if not cursor or new_consent:
                    last_cursor_tip = None
                previous_epoch = epoch
                if pressure or not (cursor or (viewport_width and viewport_height)):
                    target_fps = BUSY_FPS
                else:
                    target_fps = EMBEDDED_FPS
                if hands and (cursor or (viewport_width and viewport_height)):
                    profile = budget(mailbox.performance_mode(), pressure=pressure, inference_ms=hand_latency)
                    target_fps, preview_rate = profile.camera_fps, profile.preview_fps
                    viewport_width = min(viewport_width, profile.preview_width)
            elif count:
                window = win32gui.FindWindow(None, TITLE)
                if not window or win32gui.IsIconic(window) or cv2.getWindowProperty(TITLE, cv2.WND_PROP_VISIBLE) < 1:
                    break
            ok, frame = capture.read()
            if stop.is_set():
                break
            if not ok or frame is None or not frame.size:
                raise RuntimeError("Camera stopped returning frames. Check its connection and permissions.")
            update = {}
            captured_at = time.monotonic()
            if meter is not None:
                meter.frames += 1
            period = 1 / target_fps
            if prior_rate != target_fps:
                deadline = started
                next_render = started
            deadline = max(deadline, started - period / 4) + period
            prior_rate = target_fps
            height, width = frame.shape[:2]
            if width > WIDTH or height > HEIGHT:
                scale = min(WIDTH / width, HEIGHT / height)
                frame = cv2.resize(
                    frame, (max(1, round(width * scale)), max(1, round(height * scale))),
                    interpolation=cv2.INTER_AREA,
                )
            # Keep the face badge up to date without competing with every fifth hand frame.
            if (cursor and started >= next_face) or (not cursor and count % FACE_INTERVAL == 0):
                next_face = started + 1.0
                face_start = time.monotonic()
                faces = detect_faces(frame, classifier)
                update["faces"] = len(faces)
                if detector is None and tracker is None:
                    inference_ms = (time.monotonic() - face_start) * 1000
            if detector is not None and count % OBJECT_INTERVAL == 0:
                inference_start = time.monotonic()
                detections = detector.detect(frame)
                update["objects"] = [[item.label, item.confidence] for item in detections]
                inference_ms = (time.monotonic() - inference_start) * 1000
            # The tracker reuses the previous landmark crop while a hand is visible.
            # Keep full-frame searches and concurrent-inference sampling throttled.
            hand_interval = (1 if hand is not None else HAND_INTERVAL if pressure else 2) if cursor else HAND_INTERVAL
            if tracker is not None and (new_consent or count % hand_interval == 0):
                inference_start = time.monotonic()
                hand = tracker.detect(frame)
                update["gesture"] = hand.gesture if hand is not None else None
                if hand is not None and hand.fingers is not None:
                    update["fingers"] = hand.fingers
                if cursor and mailbox.cursor_epoch() == epoch:
                    update["tip"] = None
                    if hand is not None:
                        last_cursor_tip = captured_at
                        x, y = hand.landmarks[8, :2]
                        frame_height, frame_width = frame.shape[:2]
                        update["tip"] = [float(np.clip(x / max(1, frame_width - 1), 0, 1)),
                                         float(np.clip(y / max(1, frame_height - 1), 0, 1)), hand.confidence]
                        if air_click and mailbox.air_click_enabled(epoch):
                            update["pinch"] = pinch_distance(hand.landmarks)
                        if grab_drag and mailbox.grab_drag_enabled(epoch):
                            center = hand.landmarks[[0, 5, 9, 13, 17], :2].mean(axis=0)
                            scale = (max(1, frame_width - 1), max(1, frame_height - 1))
                            update["palm"] = np.clip(center / scale, 0, 1).tolist()
                    else:
                        update["tip_retry"] = (
                            last_cursor_tip is not None and captured_at - last_cursor_tip < HAND_REACQUIRE_SECONDS
                        )
                        if isinstance(tracker.failure, str):
                            update["tip_failure"] = tracker.failure
                        if isinstance(tracker.pose_confidence, float):
                            update["tip_confidence"] = tracker.pose_confidence
                inference_ms = (time.monotonic() - inference_start) * 1000
                hand_latency = 0.9 * hand_latency + 0.1 * inference_ms if hand_latency else inference_ms
                if meter is not None:
                    meter.hands += int(hand is not None)
                    meter.attempts += 1
                    meter.inference_ms += inference_ms
            if publish is not None and update and not stop.is_set():
                publish({"timestamp": captured_at, **update})
            count += 1
            if meter is not None:
                meter.sample(mailbox, time.monotonic())
            if mailbox is not None and (not (viewport_width and viewport_height)
                                        or (preview_rate is not None and started < next_render)):
                stop.wait(max(0, deadline - time.monotonic()))
                continue
            if preview_rate is not None:
                next_render = max(started - 0.5 / preview_rate, next_render) + 1 / preview_rate
            if hand is not None:
                draw_hand(frame, hand)
            for detection in detections:
                x1, y1, x2, y2 = detection.box
                color = (80, 220, 95)
                cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
                cv2.putText(
                    frame, f"{detection.label} {detection.confidence:.0%}", (x1, max(14, y1 - 5)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 1,
                )
            for x, y, w, h in faces:
                cv2.rectangle(frame, (x, y), (x + w, y + h), (225, 200, 35), 2)
            if previous is not None:
                measured = 1 / max(started - previous, 0.001)
                fps = measured if not fps else 0.2 * measured + 0.8 * fps
            previous = started
            cv2.putText(
                frame, f"{width}x{height} | {fps:.1f} FPS | Faces: {len(faces)}",
                (10, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2,
            )
            if detector is not None:
                cv2.putText(
                    frame, f"Objects: {len(detections)} | Inference: {inference_ms:.1f} ms",
                    (10, 51), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 2,
                )
            if tracker is not None:
                gesture = hand.gesture if hand is not None else "No hand"
                cv2.putText(
                    frame, f"{gesture} | Inference: {inference_ms:.1f} ms",
                    (10, 51), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 2,
                )
            if mailbox is None:
                cv2.imshow(TITLE, frame)
            elif not stop.is_set() and not mailbox.controls()[3]:
                overlay = None
                if tracker is not None and mailbox.debug_enabled():
                    source_size = frame.shape[:2]

                    def overlay(image):
                        _draw_hand_debug(image, tracker, count, hand,
                                         cursor and mailbox.cursor_epoch() == epoch, source_size)

                _publish_frame(mailbox, frame, viewport_width, viewport_height, fps, inference_ms, overlay)
            delay = max(0, 1 / target_fps - (time.monotonic() - started))
            if mailbox is not None:
                stop.wait(max(0, deadline - time.monotonic()))
            elif cv2.waitKey(max(1, round(1000 * delay))) & 0xFF in {27, ord("q"), ord("Q")}:
                break
    finally:
        with suppress(cv2.error):
            capture.release()
        if window_opened:
            with suppress(cv2.error):
                cv2.destroyWindow(TITLE)
                cv2.waitKey(1)


def main() -> int:
    args = sys.argv[1:]
    tag = None
    if len(args) >= 3 and args[-2] == "--embedded":
        tag = args[-1]
        args = args[:-2]
    if (len(args) not in {1, 2} or sys.stdin.isatty() or args[0] not in tuple("0123456789")
        or (len(args) == 2 and args[1] not in {"objects", "hands"})
        or (tag is not None and not re.fullmatch(r"Local\\AETHER-Frame-[0-9a-f]{32}", tag))):
        print("Start previews from AETHER using /camera, /vision, or /hand.", file=sys.stderr)
        return 2
    pipe = sys.stdin.fileno()
    if os.read(pipe, 1) != b"+":
        return 2
    stop = threading.Event()

    def watch_parent():
        try:
            os.read(pipe, 1)
        finally:
            stop.set()

    threading.Thread(target=watch_parent, daemon=True).start()
    try:
        with _preview_lock():
            mode = args[1] if len(args) == 2 else ""
            def publish(update):
                print(json.dumps(update, allow_nan=False), flush=True)

            mailbox = FrameMailbox(tag) if tag is not None else None
            try:
                run_preview(int(args[0]), stop, objects=mode == "objects", hands=mode == "hands",
                            publish=publish, mailbox=mailbox)
            finally:
                if mailbox is not None:
                    mailbox.close()
    except (RuntimeError, cv2.error, OSError, pywintypes.error) as error:
        if not stop.is_set():
            print(f"AETHER camera: {error}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
