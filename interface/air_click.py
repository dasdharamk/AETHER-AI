"""Debounce a local target selection from normalized pinch samples."""

CLOSE_DISTANCE = 0.23
OPEN_DISTANCE = 0.34
DEBOUNCE_SECONDS = 0.12
MAX_SAMPLE_GAP = 0.32


class AirClick:
    def __init__(self):
        self.reset()

    def reset(self):
        self.state = "Open to arm"
        self.target = None
        self.changed_at = None
        self.timestamp = None
        self.continuity = None

    def update(self, timestamp, distance, continuity, target):
        if self.timestamp is not None and timestamp <= self.timestamp:
            return None
        if (distance is None or self.timestamp is None or timestamp - self.timestamp > MAX_SAMPLE_GAP
                or continuity != self.continuity):
            self.reset()
        self.timestamp, self.continuity = timestamp, continuity
        if distance is None:
            return None
        if self.state in {"Open to arm", "Cancelled"}:
            if self._held(distance >= OPEN_DISTANCE, timestamp):
                self._enter("Ready")
        elif self.state == "Ready":
            if distance <= CLOSE_DISTANCE:
                self.target = target
                self._enter("Closing" if target is not None else "Cancelled", timestamp if target is not None else None)
        elif target != self.target:
            self._enter("Cancelled")
        elif self.state == "Closing":
            if distance > CLOSE_DISTANCE:
                self._enter("Cancelled")
            elif self._held(True, timestamp):
                self._enter("Pinched")
        elif self._held(distance >= OPEN_DISTANCE, timestamp):
            clicked = self.target
            self._enter("Ready")
            return clicked
        return None

    def _held(self, condition, timestamp):
        if not condition:
            self.changed_at = None
        elif self.changed_at is None:
            self.changed_at = timestamp
        return self.changed_at is not None and timestamp - self.changed_at >= DEBOUNCE_SECONDS

    def _enter(self, state, timestamp=None):
        self.state = state
        self.changed_at = timestamp
