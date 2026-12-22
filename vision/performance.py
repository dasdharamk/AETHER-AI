"""Scheduling budgets for embedded hand capture and its dashboard."""

from dataclasses import dataclass

MODES = ("Low", "Balanced", "High", "Auto")


@dataclass(frozen=True)
class Budget:
    camera_fps: int
    preview_fps: int
    poll_ms: int
    preview_width: int


_NORMAL = {
    "Low": Budget(8, 5, 50, 320),
    "Balanced": Budget(12, 9, 45, 480),
    "High": Budget(15, 15, 30, 640),
}
_BUSY = {
    "Low": Budget(6, 4, 50, 320),
    "Balanced": Budget(8, 5, 45, 480),
    "High": Budget(10, 7, 30, 640),
}


def budget(mode: str, *, pressure: bool = False, inference_ms: float = 0.0) -> Budget:
    if mode == "Auto":
        mode = "Low" if pressure or inference_ms > 85.0 else "Balanced"
    return (_BUSY if pressure else _NORMAL)[mode]
