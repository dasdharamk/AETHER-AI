"""Decode the pinned OpenCV Zoo NanoDet Plus model with OpenCV DNN on CPU."""

import hashlib
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

MODEL_PATH = Path(__file__).resolve().parents[1] / ".models" / "vision" / "object_detection_nanodet_2022nov.onnx"
MODEL_SHA256 = "4b82da9944b88577175ee23a459dce2e26e6e4be573def65b1055dc2d9720186"
MODEL_BYTES = 3_800_954
SIZE = 416
STRIDES = (8, 16, 32)
MIN_CONFIDENCE = 0.35
LABELS = {0: "Person", 39: "Bottle", 56: "Chair", 63: "Laptop", 67: "Mobile phone", 73: "Book"}
_CLASS_IDS = tuple(LABELS)
_BINS = np.arange(8, dtype=np.float32)
_MEAN = np.array([103.53, 116.28, 123.675], dtype=np.float32)
_STD = np.array([57.375, 57.12, 58.395], dtype=np.float32)


@dataclass(frozen=True)
class Detection:
    label: str
    confidence: float
    box: tuple[int, int, int, int]


def _letterbox(frame):
    height, width = frame.shape[:2]
    scale = SIZE / max(height, width)
    new_width = max(1, round(width * scale))
    new_height = max(1, round(height * scale))
    left, top = (SIZE - new_width) // 2, (SIZE - new_height) // 2
    rgb = cv2.cvtColor(cv2.resize(frame, (new_width, new_height), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB)
    padded = np.zeros((SIZE, SIZE, 3), dtype=np.uint8)
    padded[top:top + new_height, left:left + new_width] = rgb
    return (padded.astype(np.float32) - _MEAN) / _STD, (left, top, new_width, new_height)


def decode(outputs, shape, letterbox) -> list[Detection]:
    """Decode score and distribution tensors, then suppress same-class overlaps."""
    if len(outputs) != 2 * len(STRIDES):
        raise RuntimeError("Unexpected NanoDet output count.")
    height, width = shape[:2]
    left, top, new_width, new_height = letterbox
    boxes = []
    confidences = []
    classes = []
    for stride, scores, logits in zip(STRIDES, outputs[::2], outputs[1::2], strict=True):
        grid = SIZE // stride
        if scores.shape != (1, grid**2, 80) or logits.shape != (1, grid**2, 32):
            raise RuntimeError("Unexpected NanoDet output shape.")
        scores = scores[0]
        best_classes = scores.argmax(axis=1)
        best_scores = scores.max(axis=1)
        selected = np.flatnonzero((best_scores >= MIN_CONFIDENCE) & np.isin(best_classes, _CLASS_IDS))
        if not selected.size:
            continue

        distributions = logits[0, selected].reshape(-1, 4, 8)
        weights = np.exp(distributions - distributions.max(axis=-1, keepdims=True))
        distances = (weights @ _BINS) / weights.sum(axis=-1) * stride
        center_x = (selected % grid) * stride + (stride - 1) / 2
        center_y = (selected // grid) * stride + (stride - 1) / 2
        x1 = np.clip((center_x - distances[:, 0] - left) * width / new_width, 0, width - 1)
        y1 = np.clip((center_y - distances[:, 1] - top) * height / new_height, 0, height - 1)
        x2 = np.clip((center_x + distances[:, 2] - left) * width / new_width, 0, width - 1)
        y2 = np.clip((center_y + distances[:, 3] - top) * height / new_height, 0, height - 1)
        for x, y, w, h, score, class_id in zip(
            x1, y1, x2 - x1, y2 - y1, best_scores[selected], best_classes[selected], strict=True
        ):
            if w >= 2 and h >= 2:
                boxes.append([float(x), float(y), float(w), float(h)])
                confidences.append(float(score))
                classes.append(int(class_id))

    if not boxes:
        return []
    kept = cv2.dnn.NMSBoxesBatched(boxes, confidences, classes, MIN_CONFIDENCE, 0.6)
    detections = []
    for index in kept[:20]:
        x, y, w, h = boxes[index]
        detections.append(Detection(LABELS[classes[index]], confidences[index], (round(x), round(y), round(x + w), round(y + h))))
    return detections


class ObjectDetector:
    def __init__(self, path: Path = MODEL_PATH):
        if not path.is_file():
            raise RuntimeError("The local NanoDet model is missing. See Phase 5B in README.md.")
        if path.stat().st_size != MODEL_BYTES:
            raise RuntimeError("NanoDet model integrity check failed.")
        model = path.read_bytes()
        if hashlib.sha256(model).hexdigest() != MODEL_SHA256:
            raise RuntimeError("NanoDet model integrity check failed.")
        self.net = cv2.dnn.readNetFromONNX(np.frombuffer(model, dtype=np.uint8))
        self.net.setPreferableBackend(cv2.dnn.DNN_BACKEND_OPENCV)
        self.net.setPreferableTarget(cv2.dnn.DNN_TARGET_CPU)
        self.output_names = self.net.getUnconnectedOutLayersNames()

    def detect(self, frame) -> list[Detection]:
        image, letterbox = _letterbox(frame)
        self.net.setInput(cv2.dnn.blobFromImage(image))
        return decode(self.net.forward(self.output_names), frame.shape, letterbox)
