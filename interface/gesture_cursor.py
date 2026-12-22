"""Calibrate and filter normalized fingertip positions for a virtual cursor."""

import math
from dataclasses import dataclass

from vision.state import Fingertip, Observation

TRACKING_TIMEOUT = 0.85
MIN_CALIBRATION_SPAN = 0.15
EDGE_DEAD_ZONE = 0.04
JITTER_RADIUS = 0.012
SLOW_SMOOTHING_SECONDS = 0.12
FAST_SMOOTHING_SECONDS = 0.042


def _clamp(value: float) -> float:
    return min(1.0, max(0.0, value))


@dataclass(frozen=True)
class Calibration:
    left: float = 0.2
    top: float = 0.2
    right: float = 0.8
    bottom: float = 0.8
    edge_dead_zone: float = EDGE_DEAD_ZONE

    @classmethod
    def from_corners(cls, upper: Fingertip, lower: Fingertip, *, mirrored: bool) -> "Calibration":
        left, right = (lower.x, upper.x) if mirrored else (upper.x, lower.x)
        if right - left < MIN_CALIBRATION_SPAN or lower.y - upper.y < MIN_CALIBRATION_SPAN:
            raise ValueError("Use opposite corners at least 15% of the camera frame apart.")
        return cls(left, upper.y, right, lower.y)

    def map(self, tip: Fingertip, *, mirrored: bool, sensitivity: float) -> tuple[float, float]:
        x = (tip.x - self.left) / (self.right - self.left)
        y = (tip.y - self.top) / (self.bottom - self.top)
        if mirrored:
            x = 1 - x

        def scale(value: float) -> float:
            value = _clamp((value - self.edge_dead_zone) / (1 - 2 * self.edge_dead_zone))
            return _clamp(value + (sensitivity - 1) * (value - 0.5) * 4 * value * (1 - value))

        return scale(x), scale(y)


DEFAULT_CALIBRATION = Calibration(0.0, 0.0, 1.0, 1.0, edge_dead_zone=0.0)


class CursorMotion:
    def __init__(self):
        self.calibration = DEFAULT_CALIBRATION
        self.mirrored = True
        self.sensitivity = 1.0
        self.reset()

    def reset(self):
        self.position = None
        self.timestamp = None
        self._target = None
        self._target_at = None
        self.mapped = None

    def update(self, sample: Observation[Fingertip]) -> tuple[float, float]:
        if self.timestamp is not None and sample.timestamp <= self.timestamp:
            return self.position
        target = self.calibration.map(sample.value, mirrored=self.mirrored, sensitivity=self.sensitivity)
        self.mapped = target
        if self.position is None:
            self.position = self._target = target
            self._target_at = sample.timestamp
        else:
            reached_edge = any(
                axis in (0, 1) and axis != previous
                for axis, previous in zip(target, self._target, strict=True)
            )
            idle = sample.timestamp - self._target_at
            radius = JITTER_RADIUS if idle < 0.25 else 0.004
            if math.dist(target, self._target) >= radius or reached_edge:
                self._target = target
                self._target_at = sample.timestamp
            elapsed = min(sample.timestamp - self.timestamp, 0.18)
            speed = math.dist(self.position, self._target) / elapsed
            smoothing = SLOW_SMOOTHING_SECONDS + (FAST_SMOOTHING_SECONDS - SLOW_SMOOTHING_SECONDS) * min(speed / 3, 1)
            alpha = -math.expm1(-elapsed / smoothing)
            self.position = tuple(
                destination if abs(destination - current) < 0.002 else current + alpha * (destination - current)
                for current, destination in zip(self.position, self._target, strict=True)
            )
        self.timestamp = sample.timestamp
        return self.position
