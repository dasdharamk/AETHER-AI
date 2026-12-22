"""Bounded, thread-safe metadata received from the local preview worker."""

import json
import math
import threading
import time
from dataclasses import dataclass

MAX_AGE_SECONDS = 2.0
OBJECT_NAMES = frozenset({"Person", "Bottle", "Chair", "Laptop", "Mobile phone", "Book"})
FINGER_NAMES = ("Thumb", "Index", "Middle", "Ring", "Little")
COUNT_GESTURES = ("Closed fist", "One finger", "Two fingers / Victory", "Three fingers", "Four fingers", "Open palm")
GESTURES = frozenset((*COUNT_GESTURES, "Two fingers", "Pinch", "Pointing index finger", "Thumbs up", "Hand detected"))
GESTURE_HOLD_SECONDS = 0.12


@dataclass(frozen=True)
class ObjectSeen:
    name: str
    confidence: float


@dataclass(frozen=True)
class Observation[T]:
    timestamp: float
    value: T


@dataclass(frozen=True)
class VisionSnapshot:
    mode: str
    objects: Observation[tuple[ObjectSeen, ...]] | None
    faces: Observation[int] | None
    gesture: Observation[str | None] | None
    fingers: Observation[int | None] | None = None


@dataclass(frozen=True)
class GestureEvent:
    timestamp: float
    gesture: str


@dataclass(frozen=True)
class Fingertip:
    x: float
    y: float
    confidence: float
    gesture: str = "Hand detected"
    pinch: float | None = None
    continuity: int = 0
    palm: tuple[float, float] | None = None


@dataclass(frozen=True)
class TipDiagnostic:
    timestamp: float
    landmarks: bool
    confidence: float | None
    reason: str
    retrying: bool = False


class VisionState:
    def __init__(self, mode: str):
        self.mode = mode
        self._lock = threading.Lock()
        self._objects: Observation[tuple[ObjectSeen, ...]] | None = None
        self._faces: Observation[int] | None = None
        self._gesture: Observation[str | None] | None = None
        self._fingers: Observation[int | None] | None = None
        self._gesture_since = None
        self._gesture_event: GestureEvent | None = None
        self._fingertip: Observation[Fingertip | None] | None = None
        self._valid_tip: Observation[Fingertip] | None = None
        self._tip_diagnostic: TipDiagnostic | None = None
        self._cursor_since = float("-inf")
        self._tip_continuity = 0

    def reset_cursor(self, *, enabled: bool) -> None:
        with self._lock:
            self._fingertip = self._valid_tip = self._tip_diagnostic = None
            self._cursor_since = time.monotonic() if enabled else float("inf")
            self._tip_continuity = 0

    def accept(self, line: bytes) -> None:
        try:
            data = json.loads(line)
            captured_at = data["timestamp"]
            if type(captured_at) not in {int, float} or not math.isfinite(captured_at):
                return
            age = time.monotonic() - captured_at
            face = data.get("faces")
            gesture = data.get("gesture")
            items = data.get("objects")
            detections = None
            if self.mode == "objects" and isinstance(items, list) and len(items) <= 20:
                validated = []
                for item in items:
                    name, confidence = item
                    if name not in OBJECT_NAMES or type(confidence) not in {int, float} or not 0 <= confidence <= 1:
                        return
                    validated.append(ObjectSeen(name, confidence))
                detections = tuple(validated)
            with self._lock:
                if self.mode == "hands" and "tip" in data and captured_at >= self._cursor_since:
                    self._accept_tip(data, captured_at, age)
                if not 0 <= age <= MAX_AGE_SECONDS:
                    return
                if type(face) is int and 0 <= face <= 100 and (
                    self._faces is None or captured_at >= self._faces.timestamp
                ):
                    self._faces = Observation(captured_at, face)
                if detections is not None and (self._objects is None or captured_at >= self._objects.timestamp):
                    self._objects = Observation(captured_at, detections)
                known_pose = isinstance(gesture, str) and gesture in GESTURES
                if self.mode == "hands" and "gesture" in data and (gesture is None or known_pose) and (
                    self._gesture is None or captured_at >= self._gesture.timestamp
                ):
                    self._accept_gesture(captured_at, gesture)
                    mask = data.get("fingers")
                    mask = mask if gesture is not None and type(mask) is int and 0 <= mask < 32 else None
                    self._fingers = Observation(captured_at, mask)
        except (ValueError, KeyError, TypeError, OverflowError):
            return

    def _accept_tip(self, data, timestamp, age):
        previous = self._fingertip
        if previous is not None and timestamp <= previous.timestamp:
            return
        tip = data["tip"]
        payload = isinstance(tip, list) and len(tip) == 3
        confidence = tip[2] if payload else data.get("tip_confidence")
        if type(confidence) not in {float, int} or not 0 <= confidence <= 1:
            confidence = None
        coordinates = payload and all(type(axis) in {float, int} and 0 <= axis <= 1 for axis in tip[:2])
        value = None
        retrying = False
        if not 0 <= age <= MAX_AGE_SECONDS:
            reason = "Worker timestamp is ahead" if age < 0 else "Sample expired in transit"
        elif tip is None:
            retrying = data.get("tip_retry") is True
            failure = data.get("tip_failure")
            if failure in ("No palm found", "Palm confidence below 50%", "Invalid palm scores",
                           "Invalid palm landmarks", "Pose confidence below 75%", "Invalid hand landmarks"):
                reason = failure
            else:
                reason = "No valid landmark 8"
        elif not coordinates or confidence is None:
            reason = "Invalid landmark 8 payload"
        elif confidence < 0.75:
            reason = "Pose confidence below 75%"
        else:
            gesture = data.get("gesture")
            pose = gesture if isinstance(gesture, str) and gesture in GESTURES else "Hand detected"
            pinch = data.get("pinch")
            pinch = pinch if type(pinch) in {int, float} and 0 <= pinch <= 10 else None
            palm = data.get("palm")
            palm = tuple(palm) if isinstance(palm, list) and len(palm) == 2 and all(
                type(axis) in {float, int} and 0 <= axis <= 1 for axis in palm
            ) else None
            value = Fingertip(*tip, pose, pinch, self._tip_continuity, palm)
            reason = "Accepted"
            self._valid_tip = Observation(timestamp, value)
        if 0 <= age <= MAX_AGE_SECONDS:
            self._fingertip = Observation(timestamp, value)
            if value is None:
                self._tip_continuity += 1
            if value is None and not retrying:
                self._valid_tip = None
        self._tip_diagnostic = TipDiagnostic(timestamp, bool(coordinates), confidence, reason, retrying)

    def cursor_samples(self):
        with self._lock:
            return self._fingertip, self._valid_tip, self._tip_diagnostic, self._gesture

    def _accept_gesture(self, timestamp: float, gesture: str | None) -> None:
        prior = self._gesture
        self._gesture = Observation(timestamp, gesture)
        if prior is None or gesture != prior.value or timestamp - prior.timestamp > MAX_AGE_SECONDS:
            self._gesture_since = timestamp
            self._gesture_event = None
        elif gesture not in {None, "Hand detected"} and self._gesture_event is None and (
            timestamp - self._gesture_since >= GESTURE_HOLD_SECONDS
        ):
            self._gesture_event = GestureEvent(timestamp, gesture)

    def latest_gesture_event(self, after: float = 0.0) -> GestureEvent | None:
        with self._lock:
            event = self._gesture_event
            if event is not None and event.timestamp > after and time.monotonic() - event.timestamp <= MAX_AGE_SECONDS:
                return event
            return None

    def latest_fingertip(self) -> Observation[Fingertip | None] | None:
        with self._lock:
            return self._fingertip

    def snapshot(self) -> VisionSnapshot:
        now = time.monotonic()

        def fresh[T](item: Observation[T] | None) -> Observation[T] | None:
            return item if item is not None and 0 <= now - item.timestamp <= MAX_AGE_SECONDS else None

        with self._lock:
            return VisionSnapshot(self.mode, fresh(self._objects), fresh(self._faces), fresh(self._gesture),
                                  fresh(self._fingers))
