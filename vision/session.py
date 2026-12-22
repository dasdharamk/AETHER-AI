"""Manage the visible camera-preview process without loading OpenCV in AETHER."""

import subprocess
import sys
import threading
from contextlib import suppress
from dataclasses import dataclass

from vision.frames import FrameMailbox, PerformanceSample, PreviewFrame
from vision.performance import MODES
from vision.state import Fingertip, GestureEvent, Observation, TipDiagnostic, VisionSnapshot, VisionState


@dataclass(frozen=True)
class CursorReading:
    session: str
    tip: Observation[Fingertip | None] | None = None
    gesture: GestureEvent | None = None
    valid_tip: Observation[Fingertip] | None = None
    diagnostic: TipDiagnostic | None = None
    pose: Observation[str | None] | None = None


class CameraSession:
    def __init__(self, *, embedded: bool = False):
        self.process: subprocess.Popen | None = None
        self._state: VisionState | None = None
        self._reader: threading.Thread | None = None
        self._lifecycle = threading.RLock()
        self.last_failure: str | None = None
        self.embedded = embedded
        self._frames: FrameMailbox | None = None
        self._size = (0, 0)
        self._pressure = False
        self._performance_mode = "Auto"
        self._visible = True
        self._stop_on_hide = threading.Event()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.stop()

    def running(self) -> bool:
        with self._lifecycle:
            if self.process is None:
                return False
            if self._stop_on_hide.is_set() and self._frames is not None:
                self._frames.set_flags(pressure=self._pressure, stop=True)
            code = self.process.poll()
            if code is None:
                return True
            if code:
                mode = self._state.mode if self._state is not None else "camera"
                self.last_failure = (
                    f"The {mode} preview exited (code {code}). Check Windows camera permissions and /camera list, "
                    "then try Camera mode. If only Objects or Track hand fails, check /diagnostics for model status."
                )
            self._stop()
            return False

    def start(self, index: int, *, objects: bool = False, hands: bool = False) -> None:
        with self._lifecycle:
            self._start(index, objects=objects, hands=hands)

    def _start(self, index: int, *, objects: bool, hands: bool) -> None:
        if type(index) is not int or not 0 <= index <= 9:
            raise ValueError("Camera index must be between 0 and 9.")
        if self.running():
            raise RuntimeError("A camera preview is already running.")
        if self._reader is not None and self._reader.is_alive():
            raise RuntimeError("The previous camera preview is still shutting down.")
        if objects and hands:
            raise ValueError("Choose one vision mode at a time.")
        self._stop_on_hide.clear()
        if self.embedded and not self._visible:
            raise RuntimeError("Restore the dashboard before starting its camera.")
        self.last_failure = None
        args = [sys.executable, "-u", "-m", "vision.preview", str(index)]
        if objects:
            args.append("objects")
        elif hands:
            args.append("hands")
        if self.embedded:
            self._frames = FrameMailbox.create()
            self._frames.viewport(*self._size)
            self._frames.set_performance_mode(self._performance_mode)
            self._frames.set_flags(pressure=self._pressure)
            args.extend(("--embedded", self._frames.name))
        try:
            self.process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, shell=False)
        except OSError:
            self._close_frames()
            raise
        state = VisionState("objects" if objects else "hands" if hands else "camera")
        self._state = state
        state.reset_cursor(enabled=False)
        stream = self.process.stdout

        def read_detections():
            with suppress(OSError), stream:
                while line := stream.readline(4096):
                    if len(line) < 4096 and line.endswith(b"\n"):
                        state.accept(line)

        self._reader = threading.Thread(target=read_detections, name="AETHER camera metadata", daemon=True)
        try:
            self._reader.start()
            if self.embedded and (not self._visible or self._stop_on_hide.is_set()):
                raise RuntimeError("Restore the dashboard before starting its camera.")
            self.process.stdin.write(b"+")
            self.process.stdin.flush()
        except (OSError, RuntimeError):
            self._stop()
            raise

    def stop(self) -> bool:
        with self._lifecycle:
            return self._stop()

    def _stop(self) -> bool:
        process = self.process
        if process is None:
            return False
        self._state = None
        self._close_frames()
        was_running = process.poll() is None
        if process.stdin is not None:
            with suppress(OSError):
                process.stdin.close()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired as error:
                raise RuntimeError("Camera worker did not exit. Retry /camera stop.") from error
        self.process = None
        if self._reader is not None:
            if self._reader.ident is not None:
                self._reader.join(timeout=1)
            else:
                process.stdout.close()
            if not self._reader.is_alive():
                self._reader = None
        return was_running

    def _close_frames(self) -> None:
        if self._frames is not None:
            self._frames.set_flags(stop=True)
            self._frames.close()
            self._frames = None

    def set_viewport(self, width: int, height: int) -> bool:
        if not self._lifecycle.acquire(blocking=False):
            return False
        try:
            self._size = (width, height)
            if self._frames is not None:
                self._frames.viewport(width, height)
            return True
        finally:
            self._lifecycle.release()

    def set_visible(self, visible: bool) -> None:
        self._visible = visible
        if not visible:
            self._stop_on_hide.set()
        if not self._lifecycle.acquire(blocking=False):
            return
        try:
            if self._stop_on_hide.is_set() and self._frames is not None:
                self._frames.set_flags(pressure=self._pressure, stop=True)
        finally:
            self._lifecycle.release()

    def set_pressure(self, pressure: bool) -> None:
        with self._lifecycle:
            self._pressure = pressure
            if self._frames is not None:
                _, _, _, stop = self._frames.controls()
                self._frames.set_flags(pressure=pressure, stop=stop or self._stop_on_hide.is_set())

    def request_stop(self) -> bool:
        """Signal the embedded worker immediately without waiting on Tk's thread."""
        if not self._lifecycle.acquire(blocking=False):
            return False
        try:
            if self._frames is None:
                return False
            self._frames.set_flags(pressure=self._pressure, stop=True)
            return True
        finally:
            self._lifecycle.release()

    def latest_frame(self, after=None) -> PreviewFrame | None:
        if not self._lifecycle.acquire(blocking=False):
            return None
        try:
            if self._frames is None or self._stop_on_hide.is_set() or self._frames.controls()[3]:
                return None
            return self._frames.latest(after)
        finally:
            self._lifecycle.release()

    def set_performance_mode(self, mode: str) -> None:
        if mode not in MODES:
            raise ValueError("Unknown gesture performance mode.")
        with self._lifecycle:
            self._performance_mode = mode
            if self._frames is not None:
                self._frames.set_performance_mode(mode)

    def latest_performance(self) -> PerformanceSample | None:
        if not self._lifecycle.acquire(blocking=False):
            return None
        try:
            if self._frames is None or self._stop_on_hide.is_set() or self._frames.controls()[3]:
                return None
            return self._frames.latest_performance()
        finally:
            self._lifecycle.release()

    def latest_gesture_event(self, after: float = 0.0) -> GestureEvent | None:
        with self._lifecycle:
            if not self.running() or self._state is None or self._stop_on_hide.is_set():
                return None
            if self._frames is not None and self._frames.controls()[3]:
                return None
            return self._state.latest_gesture_event(after)

    def _cursor_session_active(self) -> bool:
        return (
            self._state is not None and self._state.mode == "hands" and self._frames is not None
            and not self._stop_on_hide.is_set() and not self._frames.controls()[3]
            and self.process is not None and self.process.poll() is None
        )

    def cursor_reading(self, after: float = 0.0) -> CursorReading | None:
        """Read current hand-session data without waiting on camera startup or cleanup."""
        if not self._lifecycle.acquire(blocking=False):
            raise BlockingIOError("Camera session is changing.")
        try:
            if not self._cursor_session_active():
                return None
            if not self._frames.cursor_enabled():
                return CursorReading(self._frames.name, pose=self._state.snapshot().gesture)
            tip, valid, diagnostic, pose = self._state.cursor_samples()
            return CursorReading(self._frames.name, tip, self._state.latest_gesture_event(after), valid, diagnostic, pose)
        finally:
            self._lifecycle.release()

    def set_cursor_tracking(self, session: str, enabled: bool) -> bool:
        if not self._lifecycle.acquire(blocking=False):
            raise BlockingIOError("Camera session is changing.")
        try:
            if not self._cursor_session_active() or self._frames.name != session:
                return False
            if enabled and self._frames.cursor_enabled():
                return True
            self._state.reset_cursor(enabled=enabled)
            self._frames.set_air_click(False)
            self._frames.set_grab_drag(False)
            self._frames.set_flags(pressure=self._pressure, cursor=enabled)
            return True
        finally:
            self._lifecycle.release()

    def set_air_click(self, session: str, enabled: bool) -> bool:
        return self._set_cursor_feature(session, enabled, FrameMailbox.set_air_click)

    def set_grab_drag(self, session: str, enabled: bool) -> bool:
        return self._set_cursor_feature(session, enabled, FrameMailbox.set_grab_drag)

    def _set_cursor_feature(self, session, enabled, setter):
        if not self._lifecycle.acquire(blocking=False):
            raise BlockingIOError("Camera session is changing.")
        try:
            if not self._cursor_session_active() or self._frames.name != session:
                return False
            if enabled and not self._frames.cursor_enabled():
                return False
            setter(self._frames, enabled)
            return True
        finally:
            self._lifecycle.release()

    def set_hand_debug(self, session: str, enabled: bool) -> bool:
        if not self._lifecycle.acquire(blocking=False):
            raise BlockingIOError("Camera session is changing.")
        try:
            if not self._cursor_session_active() or self._frames.name != session:
                return False
            self._frames.set_debug(enabled)
            return True
        finally:
            self._lifecycle.release()

    def snapshot(self) -> VisionSnapshot | None:
        with self._lifecycle:
            if self.running() and self._state is not None:
                return self._state.snapshot()
            return None


def camera_names() -> list[str]:
    """Read present Windows device metadata without opening any video stream."""
    from win32com.client import GetObject

    service = GetObject("winmgmts:root/cimv2")
    devices = service.ExecQuery(
        "SELECT Name FROM Win32_PnPEntity WHERE Present = TRUE "
        "AND (PNPClass = 'Camera' OR PNPClass = 'Image')"
    )
    return sorted({device.Name for device in devices if device.Name})
