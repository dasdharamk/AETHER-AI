"""Recognize deliberate, camera-normalized two-finger swipes."""

from math import hypot

SWIPE_POSE = "Two fingers / Victory"
REST_SECONDS = 0.12
REST_RADIUS = 0.026
MIN_DISTANCE = 0.16
MIN_DURATION = 0.10
MAX_DURATION = 0.65
MIN_SPEED = 0.45
MAX_SPEED = 3.5
AXIS_RATIO = 1.6
SAMPLE_GAP = 0.32
COOLDOWN = 0.65


class Swipe:
    def __init__(self):
        self.cooldown_until = 0.0
        self.reset()

    def reset(self):
        self.origin = None
        self.started = None
        self.last = None
        self.armed = False
        self.speed = 0.0
        self.path = 0.0

    def update(self, timestamp, position, continuity):
        if self.last is not None and timestamp <= self.last[0]:
            return None
        if position is None or timestamp < self.cooldown_until:
            self.reset()
            return None
        if self.last is None or timestamp - self.last[0] > SAMPLE_GAP or continuity != self.last[1]:
            self.reset()
        previous = self.last
        self.last = timestamp, continuity, position
        if self.origin is None:
            self.origin, self.started = position, timestamp
            return None
        dx, dy = position[0] - self.origin[0], position[1] - self.origin[1]
        distance = hypot(dx, dy)
        duration = timestamp - self.started
        self.speed = distance / duration
        if not self.armed:
            if distance > REST_RADIUS:
                self.origin, self.started = position, timestamp
            elif duration >= REST_SECONDS:
                self.origin, self.started = position, timestamp
                self.armed = True
            return None
        if distance <= REST_RADIUS:
            self.origin, self.started = position, timestamp
            self.path = 0.0
            return None
        self.path += hypot(position[0] - previous[2][0], position[1] - previous[2][1])
        if duration > MAX_DURATION or self.speed > MAX_SPEED:
            self.reset()
            return None
        if distance < MIN_DISTANCE or duration < MIN_DURATION or self.speed < MIN_SPEED:
            return None
        if distance < 0.80 * self.path:
            self.reset()
            return None
        if abs(dx) >= AXIS_RATIO * abs(dy):
            direction = "Right" if dx > 0 else "Left"
        elif abs(dy) >= AXIS_RATIO * abs(dx):
            direction = "Down" if dy > 0 else "Up"
        else:
            self.reset()
            return None
        self.cooldown_until = timestamp + COOLDOWN
        self.origin = None
        return direction
