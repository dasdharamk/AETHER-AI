"""Anonymous Windows shared memory for one latest preview frame."""

import mmap
import struct
import time
from dataclasses import dataclass
from uuid import uuid4

from vision.performance import MODES

MAX_WIDTH, MAX_HEIGHT = 640, 480
FRAME_MAX_AGE = 1.25
_UINT = struct.Struct("<I")
_DETAILS = struct.Struct("<dHHff")
_VIEWPORT, _FLAGS, _SEQUENCE, _HEADER, _PIXELS = 0, 4, 8, 16, 64
_DEBUG = 40
_AIR_CLICK_EPOCH = 44
_GRAB_EPOCH = 48
_MODE = 52
_METRICS_SEQ, _METRICS_DATA = 0, 8
_METRICS = struct.Struct("<d5f")
_SIZE = _PIXELS + MAX_WIDTH * MAX_HEIGHT * 3


@dataclass(frozen=True)
class PreviewFrame:
    key: tuple[str, int]
    timestamp: float
    width: int
    height: int
    fps: float
    inference_ms: float
    rgb: bytes

    def ppm(self) -> bytes:
        return f"P6\n{self.width} {self.height}\n255\n".encode("ascii") + self.rgb


@dataclass(frozen=True)
class PerformanceSample:
    timestamp: float
    camera_fps: float
    tracking_fps: float
    inference_ms: float
    cpu: float
    ram_mib: float


class FrameMailbox:
    def __init__(self, name: str):
        self.name = name
        self._map = mmap.mmap(-1, _SIZE, tagname=name)
        # Keep the frame layout compatible if an open dashboard predates this worker.
        try:
            self._metrics = mmap.mmap(-1, _METRICS_DATA + _METRICS.size, tagname=f"{name}-Perf")
        except OSError:
            self._map.close()
            raise

    @classmethod
    def create(cls):
        return cls(f"Local\\AETHER-Frame-{uuid4().hex}")

    def viewport(self, width: int, height: int) -> None:
        width = max(0, min(width, MAX_WIDTH))
        height = max(0, min(height, MAX_HEIGHT))
        _UINT.pack_into(self._map, _VIEWPORT, width | (height << 16))

    def set_flags(self, *, pressure: bool = False, stop: bool = False, cursor: bool | None = None) -> None:
        previous, = _UINT.unpack_from(self._map, _FLAGS)
        tracking = bool(previous & 8) if cursor is None else cursor
        tracking = tracking and not stop
        epoch = previous >> 4
        if tracking and not previous & 8:
            epoch = (epoch + 1) & 0x0FFFFFFF or 1
        _UINT.pack_into(self._map, _FLAGS, (epoch << 4) | 4 | int(pressure) | (int(stop) << 1) | (int(tracking) << 3))

    def cursor_enabled(self) -> bool:
        return bool(_UINT.unpack_from(self._map, _FLAGS)[0] & 8)

    def cursor_epoch(self) -> int:
        flags, = _UINT.unpack_from(self._map, _FLAGS)
        return flags >> 4 if flags & 8 else 0

    def set_air_click(self, enabled: bool) -> None:
        _UINT.pack_into(self._map, _AIR_CLICK_EPOCH, self.cursor_epoch() if enabled else 0)

    def air_click_enabled(self, cursor_epoch: int) -> bool:
        return bool(cursor_epoch and self.cursor_epoch() == cursor_epoch
                    and _UINT.unpack_from(self._map, _AIR_CLICK_EPOCH)[0] == cursor_epoch)

    def set_grab_drag(self, enabled: bool) -> None:
        _UINT.pack_into(self._map, _GRAB_EPOCH, self.cursor_epoch() if enabled else 0)

    def grab_drag_enabled(self, cursor_epoch: int) -> bool:
        return bool(cursor_epoch and self.cursor_epoch() == cursor_epoch
                    and _UINT.unpack_from(self._map, _GRAB_EPOCH)[0] == cursor_epoch)

    def set_debug(self, enabled: bool) -> None:
        _UINT.pack_into(self._map, _DEBUG, int(enabled))

    def debug_enabled(self) -> bool:
        return bool(_UINT.unpack_from(self._map, _DEBUG)[0])

    def set_performance_mode(self, mode: str) -> None:
        _UINT.pack_into(self._map, _MODE, MODES.index(mode) + 1)

    def performance_mode(self) -> str:
        code, = _UINT.unpack_from(self._map, _MODE)
        return MODES[code - 1] if 1 <= code <= len(MODES) else "Auto"

    def publish_performance(self, sample: PerformanceSample) -> None:
        previous, = _UINT.unpack_from(self._metrics, _METRICS_SEQ)
        sequence = ((previous & ~1) + 2) & 0xFFFFFFFF or 2
        _UINT.pack_into(self._metrics, _METRICS_SEQ, sequence - 1)
        _METRICS.pack_into(self._metrics, _METRICS_DATA, sample.timestamp, sample.camera_fps, sample.tracking_fps,
                           sample.inference_ms, sample.cpu, sample.ram_mib)
        _UINT.pack_into(self._metrics, _METRICS_SEQ, sequence)

    def latest_performance(self) -> PerformanceSample | None:
        sequence, = _UINT.unpack_from(self._metrics, _METRICS_SEQ)
        if not sequence or sequence & 1:
            return None
        values = _METRICS.unpack_from(self._metrics, _METRICS_DATA)
        if _UINT.unpack_from(self._metrics, _METRICS_SEQ)[0] != sequence or not 0 <= time.monotonic() - values[0] <= 2:
            return None
        return PerformanceSample(*values)

    def controls(self) -> tuple[int, int, bool, bool]:
        size, = _UINT.unpack_from(self._map, _VIEWPORT)
        flags, = _UINT.unpack_from(self._map, _FLAGS)
        return size & 0xFFFF, size >> 16, bool(flags & 1), not flags & 4 or bool(flags & 2)

    def publish(self, width: int, height: int, fps: float, inference_ms: float, rgb: bytes | memoryview) -> None:
        if not (0 < width <= MAX_WIDTH and 0 < height <= MAX_HEIGHT and len(rgb) == width * height * 3):
            raise ValueError("Invalid shared preview frame.")
        previous, = _UINT.unpack_from(self._map, _SEQUENCE)
        sequence = ((previous & ~1) + 2) & 0xFFFFFFFF or 2
        # The odd sequence marks a write in progress. A reader retries on its next GUI tick.
        _UINT.pack_into(self._map, _SEQUENCE, sequence - 1)
        _DETAILS.pack_into(self._map, _HEADER, time.monotonic(), width, height, fps, inference_ms)
        self._map[_PIXELS:_PIXELS + len(rgb)] = rgb
        _UINT.pack_into(self._map, _SEQUENCE, sequence)

    def latest(self, after=None) -> PreviewFrame | None:
        sequence, = _UINT.unpack_from(self._map, _SEQUENCE)
        key = self.name, sequence
        if not sequence or sequence & 1 or key == after:
            return None
        timestamp, width, height, fps, inference_ms = _DETAILS.unpack_from(self._map, _HEADER)
        if not (0 < width <= MAX_WIDTH and 0 < height <= MAX_HEIGHT):
            return None
        if not 0 <= time.monotonic() - timestamp <= FRAME_MAX_AGE:
            return None
        rgb = self._map[_PIXELS:_PIXELS + width * height * 3]
        if _UINT.unpack_from(self._map, _SEQUENCE)[0] != sequence:
            return None
        return PreviewFrame(key, timestamp, width, height, fps, inference_ms, rgb)

    def close(self) -> None:
        self._metrics.close()
        self._map.close()
