"""Single-hand landmark inference from the OpenCV Zoo MediaPipe ONNX exports."""

import hashlib
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from vision.state import COUNT_GESTURES

MODEL_DIR = Path(__file__).resolve().parents[1] / ".models" / "vision"
PALM_MODEL = (
    "palm_detection_mediapipe_2023feb.onnx", 3_905_734,
    "78ff51c38496b7fc8b8ebdb6cc8c1abb02fa6c38427c6848254cdaba57fcce7c",
)
POSE_MODEL = (
    "handpose_estimation_mediapipe_2023feb.onnx", 4_099_621,
    "db0898ae717b76b075d9bf563af315b29562e11f8df5027a1ef07b02bef6d81c",
)
PALM_SIZE, POSE_SIZE = 192, 224
PALM_THRESHOLD = 0.50
POSE_THRESHOLD = 0.75
FINGERS = ((5, 6, 7, 8), (9, 10, 11, 12), (13, 14, 15, 16), (17, 18, 19, 20))
CHAINS = ((0, 1, 2, 3, 4), (0, 5, 9, 13, 17, 0), *FINGERS)
CONNECTIONS = tuple((a, b) for chain in CHAINS for a, b in zip(chain, chain[1:]))


@dataclass(frozen=True)
class Hand:
    landmarks: np.ndarray
    confidence: float
    gesture: str
    fingers: int | None = None


def _verified_net(directory: Path, spec: tuple[str, int, str]):
    filename, size, checksum = spec
    path = directory / filename
    if not path.is_file():
        raise RuntimeError(f"Hand model missing: {filename}. See Phase 5C in README.md.")
    if path.stat().st_size != size:
        raise RuntimeError(f"Hand model integrity check failed: {filename}.")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != checksum:
        raise RuntimeError(f"Hand model integrity check failed: {filename}.")
    net = cv2.dnn.readNetFromONNX(np.frombuffer(data, dtype=np.uint8))
    net.setPreferableBackend(cv2.dnn.DNN_BACKEND_OPENCV)
    net.setPreferableTarget(cv2.dnn.DNN_TARGET_CPU)
    return net


def _anchors() -> np.ndarray:
    groups = []
    for grid_size, repeats in ((24, 2), (12, 6)):
        centers = (np.arange(grid_size, dtype=np.float32) + 0.5) * PALM_SIZE / grid_size
        xy = np.stack(np.meshgrid(centers, centers), axis=-1).reshape(-1, 2)
        groups.append(np.repeat(xy, repeats, axis=0))
    return np.concatenate(groups)


ANCHORS = _anchors()


def _tensor(bgr: np.ndarray) -> np.ndarray:
    return np.divide(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB), np.float32(255), dtype=np.float32)[None]


def _hand_transform(points: np.ndarray) -> np.ndarray | None:
    # Align the wrist-to-middle-knuckle axis, then map the oriented ROI into 224px.
    up = points[2] - points[0]
    length = np.linalg.norm(up)
    if length < 2:
        return None
    up = up / length
    basis = np.array([[-up[1], up[0]], -up])
    local = points @ basis.T
    low, high = local.min(axis=0), local.max(axis=0)
    span = high - low
    center = (low + high) / 2 - np.array([0, 0.4 * span[1]])
    scale = POSE_SIZE / (3 * span.max())
    return np.column_stack((basis * scale, POSE_SIZE / 2 - center * scale))


def _straight(a, b, c) -> bool:
    first, second = b - a, c - b
    length = np.linalg.norm(first) * np.linalg.norm(second)
    return bool(length > 0 and first @ second > 0.65 * length)


def _tracking_transform(landmarks: np.ndarray) -> np.ndarray | None:
    points = landmarks[:, :2]
    up = points[9] - points[0]
    length = np.linalg.norm(up)
    if length < 2:
        return None
    up = up / length
    basis = np.array([[-up[1], up[0]], -up])
    local = (points - points[0]) @ basis.T
    low, high = local.min(axis=0), local.max(axis=0)
    center = (low + high) / 2
    size = max(2.8 * length, 1.55 * (high - low).max())
    linear = basis * (POSE_SIZE / size)
    return np.column_stack((linear, POSE_SIZE / 2 - center * (POSE_SIZE / size) - linear @ points[0]))


def _finger_extended(points: np.ndarray, wrist: np.ndarray, palm: float) -> bool:
    mcp, pip, dip, tip = points
    reach = np.linalg.norm(tip - mcp)
    path = np.linalg.norm(np.diff(points, axis=0), axis=1).sum()
    return bool(
        reach > 0.55 * palm and reach > 0.82 * path
        and (tip - pip) @ (pip - mcp) > 0
        and np.linalg.norm(tip - wrist) > np.linalg.norm(mcp - wrist) + 0.1 * palm
    )


def recognize_gesture(points: np.ndarray) -> str:
    return classify_hand(points)[0]


def pinch_distance(points: np.ndarray) -> float | None:
    # The wrist-to-middle-knuckle segment stays usable when the fingers curl.
    palm = np.linalg.norm(points[9] - points[0])
    if not np.isfinite(palm) or palm <= 0:
        return None
    distance = float(np.linalg.norm(points[4] - points[8]) / palm)
    return distance if np.isfinite(distance) else None


def classify_hand(points: np.ndarray) -> tuple[str, int | None]:
    if points.shape != (21, 3) or not np.isfinite(points).all():
        return "Hand detected", None
    wrist, middle = points[0], points[9]
    palm = np.linalg.norm(middle - wrist)
    if palm <= 0:
        return "Hand detected", None
    thumb, index = points[4], points[8]
    thumb_extended = (
        _straight(points[2], points[3], thumb)
        and np.linalg.norm(thumb - points[2]) > 0.40 * palm
        and np.linalg.norm(thumb - points[5]) > 0.60 * palm
    )
    extended = (
        thumb_extended,
        *(_finger_extended(points[first:last + 1], wrist, palm) for first, _, _, last in FINGERS),
    )
    mask = sum(1 << bit for bit, is_extended in enumerate(extended) if is_extended)
    if np.linalg.norm(thumb - index) < 0.25 * palm and np.linalg.norm((thumb + index) / 2 - middle) > 0.55 * palm:
        return "Pinch", mask
    if mask == 2:
        return "Pointing index finger", mask
    if mask == 1:
        dx, dy = (thumb - points[2])[:2]
        if dy < -0.35 * palm and abs(dx) < -0.8 * dy:
            return "Thumbs up", mask
    if mask.bit_count() == 2 and mask != 6:
        return "Two fingers", mask
    return COUNT_GESTURES[mask.bit_count()], mask


def draw_hand(frame: np.ndarray, hand: Hand) -> None:
    height, width = frame.shape[:2]
    points = np.rint(np.clip(hand.landmarks[:, :2], (0, 0), (width - 1, height - 1))).astype(int)
    for first, second in CONNECTIONS:
        cv2.line(frame, tuple(points[first]), tuple(points[second]), (220, 170, 60), 2)
    for point in points:
        cv2.circle(frame, tuple(point), 2, (255, 255, 255), -1)
    for index, (tip, label) in enumerate(zip((4, 8, 12, 16, 20), "TIMRL", strict=True)):
        x, y = points[tip]
        color = (90, 230, 120) if hand.fingers is None or hand.fingers & (1 << index) else (195, 195, 195)
        cv2.circle(frame, (x, y), 4, color, -1)
        cv2.putText(frame, label, (x + 5, max(y - 4, 12)), cv2.FONT_HERSHEY_SIMPLEX, 0.45, color, 1)


class HandTracker:
    def __init__(self, directory: Path = MODEL_DIR):
        self.palm = _verified_net(directory, PALM_MODEL)
        self.pose = _verified_net(directory, POSE_MODEL)
        self.palm_outputs = self.palm.getUnconnectedOutLayersNames()
        self.pose_outputs = self.pose.getUnconnectedOutLayersNames()
        self._region = None
        self._frame_size = None
        self._search_center = False
        self.pose_confidence = None
        self.palm_confidence = None
        self.palm_scans = 0
        self.search_area = None
        self.failure = None

    def detect(self, frame: np.ndarray) -> Hand | None:
        self.pose_confidence = None
        self.palm_confidence = None
        self.search_area = None
        self.failure = "No palm found"
        size = frame.shape[:2]
        hand = None
        if size == self._frame_size and self._region is not None:
            hand = self._estimate(frame, self._region)
        if hand is None:
            # Search at two scales across successive misses without running an extra
            # palm network pass in the same frame.
            centered = size == self._frame_size and self._search_center
            top, left = (size[0] // 8, size[1] // 8) if centered else (0, 0)
            self.search_area = "center" if centered else "full"
            image = frame[top:size[0] - top, left:size[1] - left] if centered else frame
            transform = self._detect_palm(image)
            if transform is not None:
                if centered:
                    transform[:, 2] -= transform[:, :2] @ [left, top]
                hand = self._estimate(frame, transform)
            self._search_center = hand is None and not centered
        self._frame_size = size
        self._region = _tracking_transform(hand.landmarks) if hand is not None else None
        return hand

    def _detect_palm(self, frame: np.ndarray) -> np.ndarray | None:
        height, width = frame.shape[:2]
        scale = PALM_SIZE / max(height, width)
        w, h = max(1, round(width * scale)), max(1, round(height * scale))
        left, top = (PALM_SIZE - w) // 2, (PALM_SIZE - h) // 2
        padded = np.zeros((PALM_SIZE, PALM_SIZE, 3), dtype=np.uint8)
        padded[top:top + h, left:left + w] = cv2.resize(frame, (w, h))
        self.palm.setInput(_tensor(padded))
        boxes, scores = self.palm.forward(self.palm_outputs)
        self.palm_scans += 1
        logits = scores[0, :, 0]
        best = int(np.argmax(np.where(np.isfinite(logits), logits, -np.inf)))
        logit = float(logits[best])
        if not np.isfinite(logit):
            self.failure = "Invalid palm scores"
            return None
        self.palm_confidence = float(1 / (1 + np.exp(-np.clip(logit, -80, 80))))
        if self.palm_confidence < PALM_THRESHOLD:
            if self.pose_confidence is None:
                self.failure = "Palm confidence below 50%"
            return None
        points = boxes[0, best, 4:].reshape(7, 2) + ANCHORS[best]
        points = (points - [left, top]) * [width / w, height / h]
        transform = _hand_transform(points) if np.isfinite(points).all() else None
        if transform is None:
            self.failure = "Invalid palm landmarks"
        return transform

    def _estimate(self, frame: np.ndarray, transform: np.ndarray) -> Hand | None:
        region = cv2.warpAffine(frame, transform, (POSE_SIZE, POSE_SIZE))
        self.pose.setInput(_tensor(region))
        landmarks, presence, _, _ = self.pose.forward(self.pose_outputs)
        confidence = float(presence.item())
        self.pose_confidence = confidence if 0 <= confidence <= 1 else None
        if not POSE_THRESHOLD <= confidence <= 1.0:
            self.failure = "Pose confidence below 75%"
            return None
        landmarks = landmarks.reshape(21, 3).copy()
        inverse = cv2.invertAffineTransform(transform)
        landmarks[:, :2] = landmarks[:, :2] @ inverse[:, :2].T + inverse[:, 2]
        landmarks[:, 2] *= np.linalg.norm(inverse[0, :2])
        if not np.isfinite(landmarks).all() or np.linalg.norm(landmarks[9, :2] - landmarks[0, :2]) < 2:
            self.failure = "Invalid hand landmarks"
            return None
        gesture, fingers = classify_hand(landmarks)
        return Hand(landmarks, confidence, gesture, fingers)
