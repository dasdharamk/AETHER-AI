"""State and normalized positions for the lab's three virtual objects."""

from math import dist, expm1

OBJECTS = {
    "Holographic cube": (0.30, 0.38),
    "Energy sphere": (0.70, 0.38),
    "Floating information panel": (0.50, 0.68),
}
HOLD = 0.12
GAP = 0.32
RELEASE_HOLD = 0.28
RELEASE_RADIUS = 0.07


class GrabDrag:
    def __init__(self):
        self.resting = OBJECTS.copy()
        self.positions = self.resting.copy()
        self.count = 0
        self.offset = None
        self.selected = None
        self.tracking_cancelled = False
        self.cancel()

    @property
    def grabbed(self):
        return self.offset is not None

    def cancel(self, *, tracking_lost=False):
        if self.grabbed:
            self.positions[self.selected] = self.resting[self.selected]
            self.tracking_cancelled = tracking_lost
        self.offset = None
        self.selected = None
        self.last = None
        self.since = None
        self.hovered_at = None
        self.release_palm = None
        self.release_samples = 0
        self.state = "Point to select"

    def update(self, timestamp, continuity, pose, palm, target):
        previous = self.last
        if previous is not None and timestamp <= previous[0]:
            return self.grabbed or self.state == "Closing fist"
        if (palm is None or previous is None or timestamp - previous[0] > GAP
                or previous[1] != continuity):
            self.cancel(tracking_lost=True)
        self.last = timestamp, continuity
        if palm is None:
            return False

        if self.grabbed:
            if pose == "Open palm":
                if self.state != "Opening palm" or dist(palm, self.release_palm) > RELEASE_RADIUS:
                    self.state, self.since = "Opening palm", timestamp
                    self.release_palm = palm
                    self.release_samples = 1
                else:
                    self.release_samples += 1
                    if self.release_samples >= 3 and timestamp - self.since >= RELEASE_HOLD:
                        self.resting[self.selected] = self.positions[self.selected]
                        self.count += 1
                        self.cancel()
            else:
                self.state = "Grabbed"
                if pose == "Closed fist":
                    alpha = -expm1(-(timestamp - previous[0]) / 0.075)
                    self.positions[self.selected] = tuple(
                        current + alpha * (min(0.89, max(0.11, coordinate + offset)) - current)
                        for current, coordinate, offset in zip(
                            self.positions[self.selected], palm, self.offset, strict=True,
                        )
                    )
            return True

        if pose == "Pointing index finger" and target is not None:
            self.tracking_cancelled = False
            if target != self.selected or self.state == "Closing fist":
                self.selected, self.since, self.state = target, timestamp, "Selecting"
            elif self.state == "Selecting" and timestamp - self.since >= HOLD:
                self.state = "Selected"
            self.hovered_at = timestamp
        elif pose == "Closed fist" and self.state in {"Selected", "Closing fist"}:
            if self.state == "Selected":
                if timestamp - self.hovered_at > 0.55:
                    self.cancel()
                    return False
                self.state, self.since = "Closing fist", timestamp
            elif timestamp - self.since >= HOLD:
                self.state = "Grabbed"
                self.offset = tuple(center - hand for center, hand in zip(
                    self.resting[self.selected], palm, strict=True,
                ))
            return True
        else:
            self.cancel()
        return False
