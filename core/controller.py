"""Shared command I/O and capture ownership for the terminal and dashboard."""

import builtins
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from queue import Empty, Full, Queue

import pythoncom
import pywintypes
import win32api
import win32event

from vision.session import CameraSession
from core.conversation import ConversationError
from core.learning import InvalidFeedback, LearningTurn, generate_feedback
from core.ollama import OllamaProvider

_frontend = ContextVar("aether_frontend", default=None)
transcript_review = ContextVar("aether_transcript_review", default=False)
RAM_FLOORS = {"Ollama": 2.5, "Whisper": 1.25, "Vision": 0.75}
APPLICATION_MUTEX = r"Local\AETHER-Application"


class SessionInUse(RuntimeError):
    pass


class MemoryPressure(RuntimeError):
    pass


@contextmanager
def application_lock():
    """Prevent the CLI and GUI from owning capture at the same time."""
    lock = win32event.CreateMutex(None, False, APPLICATION_MUTEX)
    try:
        state = win32event.WaitForSingleObject(lock, 0)
        if state not in {win32event.WAIT_OBJECT_0, win32event.WAIT_ABANDONED}:
            raise SessionInUse("AETHER is already running. Close the other CLI or dashboard session.")
        try:
            yield
        finally:
            win32event.ReleaseMutex(lock)
    finally:
        lock.Close()


def output(*parts, **kwargs):
    client = _frontend.get()
    if client is None:
        builtins.print(*parts, **kwargs)
    else:
        message = " ".join(map(str, parts))
        if not message.startswith("\r"):
            client.events.put(("output", message.strip()))


def emit_event(kind: str, value) -> None:
    client = _frontend.get()
    if client is not None:
        client.events.put((kind, value))


def assistant_reply(text: str) -> None:
    if _frontend.get() is None:
        builtins.print(text)
    else:
        emit_event("assistant", text)


def recognized_speech(text: str, language: str) -> None:
    if _frontend.get() is None:
        builtins.print(f"[{language}] {text}")
    else:
        emit_event("transcript", (text, language))


def publish_audio(level) -> None:
    client = _frontend.get()
    if client is not None:
        with client.audio_lock:
            client.latest_audio = level


def refresh_microphones() -> None:
    if _frontend.get() is not None:
        try:
            from voice.devices import input_inventory

            emit_event("microphones", input_inventory())
        except Exception as error:
            emit_event("output", f"Could not list microphones: {error}")


def activity_notifier():
    """Bind driver callbacks to this front end even on a native callback thread."""
    client = _frontend.get()
    if client is not None:
        return lambda state: client.events.put(("activity", state))
    return None


def prompt(text: str, *, confirmation: bool = False) -> str:
    client = _frontend.get()
    if client is None:
        return builtins.input(text)
    return client.ask(text, confirmation)


def confirm(text: str) -> str:
    return prompt(text, confirmation=True)


def next_command(diagnostics) -> str:
    client = _frontend.get()
    if client is None:
        return builtins.input("AETHER > ")
    return client.next_command(diagnostics)


def capture_should_stop():
    client = _frontend.get()
    return None if client is None else client.capture_stop.is_set() or client.closing.is_set()


def session_closing() -> bool:
    client = _frontend.get()
    return client is not None and client.closing.is_set()


@contextmanager
def live_conversation_scope():
    client = _frontend.get()
    if client is None:
        yield None
        return
    try:
        yield client.conversation_stop
    finally:
        with client.conversation_lock:
            client.conversation_requested.clear()
            client.events.put(("live_state", ("Standby", "Microphone off")))


@contextmanager
def reply_interrupt_scope(interrupt):
    """Expose a cancel action only for the lifetime of the current reply."""
    client = _frontend.get()
    if client is None:
        yield
        return
    with client.conversation_lock:
        client.reply_interrupt = interrupt
        client.events.put(("live_reply_interruptible", True))
    try:
        yield
    finally:
        with client.conversation_lock:
            client.reply_interrupt = None
            client.events.put(("live_reply_interruptible", False))


def acoustic_interruption_enabled() -> bool:
    client = _frontend.get()
    if client is None:
        return False
    with client.conversation_lock:
        return client.acoustic_interruption


def needs_fresh_microphone_consent() -> bool:
    return _frontend.get() is not None


def capture_status(active: bool) -> None:
    client = _frontend.get()
    if client is not None:
        with client.audio_lock:
            client.latest_audio = None
        client.events.put(("capture", active))


def health_event(state: str) -> None:
    client = _frontend.get()
    if client is not None:
        client.events.put(("health", state))


@contextmanager
def activity_scope(kind: str):
    client = _frontend.get()
    heavy = kind in {"thinking", "processing"}
    if client is not None and heavy:
        client.camera.set_pressure(True)
    if client is not None:
        client.events.put(("activity", kind))
    try:
        yield
    finally:
        if client is not None:
            if heavy:
                client.camera.set_pressure(False)
            client.events.put(("activity", None))


@contextmanager
def capture_scope():
    capture_status(True)
    try:
        yield
    finally:
        capture_status(False)


def available_memory_gib() -> float:
    return win32api.GlobalMemoryStatusEx()["AvailPhys"] / 2**30


def require_memory(workload: str) -> None:
    if _frontend.get() is None:
        return
    available = available_memory_gib()
    floor = RAM_FLOORS[workload]
    if available < floor:
        health_event("low_memory")
        raise MemoryPressure(
            f"{workload} needs more free RAM ({available:.2f} GiB available; target {floor:.2f} GiB). "
            "Close unused apps or stop the camera, then retry."
        )


@dataclass
class Prompt:
    text: str
    confirmation: bool
    ready: threading.Event = field(default_factory=threading.Event)
    value: str = ""

    def answer(self, value: str) -> None:
        self.value = value
        self.ready.set()


@dataclass(frozen=True)
class AcademyVoiceJob:
    language: str
    device_id: int | None = None
    speech: tuple[tuple[str, str], ...] = ()
    recovering: bool = False
    stop: threading.Event = field(default_factory=threading.Event, compare=False)
    repeat: bool = False


class ApplicationController:
    """Run the existing command dispatcher on a single GUI worker."""

    def __init__(self, dispatch):
        self.dispatch = dispatch
        self.camera = CameraSession(embedded=True)
        self.commands: Queue[str | LearningTurn | AcademyVoiceJob] = Queue(maxsize=8)
        self._learning_turn = None
        self._academy_voice = None
        self._academy_playback_end = None
        self.events: Queue = Queue()
        self.closing = threading.Event()
        self.capture_stop = threading.Event()
        self.conversation_stop = threading.Event()
        self.conversation_requested = threading.Event()
        self.conversation_lock = threading.Lock()
        self.reply_interrupt = None
        self.acoustic_interruption = False
        self.audio_lock = threading.Lock()
        self.latest_audio = None
        self._thread = threading.Thread(target=self._run, daemon=True, name="AETHER command worker")
        self._telemetry = threading.Thread(target=self._monitor, daemon=True, name="AETHER dashboard telemetry")
        self._last_status = 0.0
        self._closing_camera: threading.Thread | None = None
        self._lock_ready = threading.Event()

    def start(self) -> None:
        self._thread.start()
        self._telemetry.start()

    def submit(self, command: str) -> bool:
        if not command.strip() or self.closing.is_set() or not self._thread.is_alive():
            return False
        with self.conversation_lock:
            if self.closing.is_set() or self.conversation_requested.is_set() or self._academy_voice is not None:
                return False
            live = command.strip().casefold() == "/conversation"
            if live:
                self.conversation_stop.clear()
                self.conversation_requested.set()
            try:
                self.commands.put_nowait(command)
            except Full:
                if live:
                    self.conversation_requested.clear()
                return False
            return True

    def stop_conversation(self) -> None:
        self.conversation_stop.set()

    def submit_learning(self, turn: LearningTurn) -> bool:
        with self.conversation_lock:
            if (self.closing.is_set() or not self._thread.is_alive()
                    or self.conversation_requested.is_set() or self._learning_turn is not None
                    or self._academy_voice is not None):
                return False
            try:
                self.commands.put_nowait(turn)
            except Full:
                return False
            self._learning_turn = turn
            return True

    def submit_academy_voice(self, job: AcademyVoiceJob) -> bool:
        with self.conversation_lock:
            if (self.closing.is_set() or not self._thread.is_alive()
                    or self.conversation_requested.is_set() or self._learning_turn is not None
                    or self._academy_voice is not None):
                return False
            try:
                self.commands.put_nowait(job)
            except Full:
                return False
            self._academy_voice = job
            return True

    def _run_academy_voice(self, job):
        def publish(kind, value):
            if not self.closing.is_set():
                self.events.put(("learning_voice", (job, kind, value)))

        def state(stage, detail):
            publish("state", (stage, detail))

        result, error = None, ""
        try:
            if not job.stop.is_set():
                from voice.academy import capture_review, play_feedback

                if job.speech:
                    result = play_feedback(job, state, publish)
                    if result.attempted:
                        self._academy_playback_end = result.ended_at
                else:
                    result = capture_review(job, self._academy_playback_end, state, publish)
        except Exception as exc:
            error = str(exc) or type(exc).__name__
        finally:
            with self.conversation_lock:
                self._academy_voice = None
        publish("done", (result, error))

    def _run_learning(self, turn: LearningTurn) -> None:
        feedback, error = None, None
        try:
            if not turn.stop.is_set():
                self.events.put(("busy", True))
                # The previous local reply can finish before Ollama reclaims its model memory.
                if _frontend.get() is self:
                    deadline = time.monotonic() + 2
                    while (not turn.stop.is_set() and time.monotonic() < deadline
                           and available_memory_gib() < RAM_FLOORS["Ollama"]):
                        turn.stop.wait(.15)
                if not turn.stop.is_set():
                    require_memory("Ollama")
                    feedback = generate_feedback(OllamaProvider(), turn)
        except MemoryPressure as exc:
            error = str(exc)
        except InvalidFeedback as exc:
            error = f"The local model returned invalid feedback in {exc.field} ({exc.problem})."
        except ConversationError as exc:
            error = {
                "timeout": "Local Ollama timed out while generating feedback.",
                "server_unavailable": "Could not reach local Ollama at 127.0.0.1:11434.",
                "model_missing": "Local Ollama did not find qwen2.5:3b.",
                "server_error": "Local Ollama returned a server error. Check the Ollama console.",
                "response_truncated": "The local model reached its output limit before finishing.",
                "invalid_response": "Local Ollama returned incomplete or invalid response data.",
            }.get(str(exc), "Local generation failed. Check the Ollama console and retry.")
        finally:
            with self.conversation_lock:
                self._learning_turn = None
        if not turn.stop.is_set() and not self.closing.is_set():
            self.events.put(("learning", (turn, feedback, error)))
        self.events.put(("busy", False))

    def interrupt_reply(self) -> bool:
        with self.conversation_lock:
            academy_speech = self._academy_voice is not None and bool(self._academy_voice.speech)
            if ((self.conversation_stop.is_set() and not academy_speech)
                    or self.closing.is_set() or self.reply_interrupt is None):
                return False
            return self.reply_interrupt()

    def set_acoustic_interruption(self, enabled: bool) -> None:
        with self.conversation_lock:
            self.acoustic_interruption = enabled

    def ask(self, text: str, confirmation: bool) -> str:
        request = Prompt(text, confirmation)
        self.events.put(("prompt", request))
        while not self.closing.is_set():
            if request.ready.wait(0.1):
                if not self.closing.is_set():
                    return request.value
                break
        raise EOFError

    def take_audio(self):
        with self.audio_lock:
            level, self.latest_audio = self.latest_audio, None
            return level

    def next_command(self, diagnostics) -> str:
        self.events.put(("busy", False))
        while not self.closing.is_set():
            if time.monotonic() - self._last_status >= 3:
                try:
                    self.events.put(("status", (diagnostics(), self.camera.snapshot())))
                except Exception as error:
                    self.events.put(("output", f"Diagnostics unavailable: {error}"))
                self._last_status = time.monotonic()
            try:
                command = self.commands.get(timeout=0.15)
            except Empty:
                continue
            if self.closing.is_set():
                break
            if isinstance(command, LearningTurn):
                self._run_learning(command)
                continue
            if isinstance(command, AcademyVoiceJob):
                self._run_academy_voice(command)
                continue
            self.capture_stop.clear()
            self.events.put(("busy", True))
            self.events.put(("user", command))
            return command
        raise EOFError

    def close(self) -> None:
        if self.closing.is_set():
            return
        self.closing.set()
        with self.conversation_lock:
            if self._learning_turn is not None:
                self._learning_turn.stop.set()
            if self._academy_voice is not None:
                self._academy_voice.stop.set()
        self.capture_stop.set()
        self.stop_conversation()
        if self._lock_ready.is_set():
            self._closing_camera = threading.Thread(
                target=self._stop_camera, daemon=True, name="AETHER capture shutdown",
            )
            self._closing_camera.start()

    def alive(self) -> bool:
        return (
            self._thread.is_alive() or self._telemetry.is_alive()
            or bool(self._closing_camera and self._closing_camera.is_alive())
        )

    def _stop_camera(self) -> None:
        try:
            self.camera.stop()
        except (OSError, RuntimeError) as error:
            self.events.put(("output", f"Could not stop the camera: {error}"))

    def _monitor(self) -> None:
        from automation.windows import compute_usage

        last_sample = 0.0
        previous_process = time.process_time()
        previous_wall = time.monotonic()
        reported_camera_error = None
        while not self.closing.wait(0.45):
            if not self._lock_ready.is_set():
                continue
            try:
                self.events.put(("vision", self.camera.snapshot()))
                camera_error = self.camera.last_failure
                if camera_error is not None and camera_error != reported_camera_error:
                    self.events.put(("health", "error"))
                    self.events.put(("output", camera_error))
                reported_camera_error = camera_error
                if time.monotonic() - last_sample >= 2:
                    cpu, memory = compute_usage()
                    self.events.put(("usage", (cpu, memory["MemoryLoad"], memory["AvailPhys"] / 2**30)))
                    last_sample = time.monotonic()
                    process = time.process_time()
                    app_cpu = 100 * (process - previous_process) / (last_sample - previous_wall)
                    self.events.put(("app_cpu", app_cpu))
                    previous_process, previous_wall = process, last_sample
            except (OSError, RuntimeError, pywintypes.error):
                continue

    def _run(self) -> None:
        token = _frontend.set(self)
        pythoncom.CoInitialize()
        try:
            with application_lock():
                self._lock_ready.set()
                try:
                    refresh_microphones()
                    self.dispatch(camera_session=self.camera)
                finally:
                    if self._closing_camera is not None:
                        self._closing_camera.join()
        except (EOFError, KeyboardInterrupt):
            pass
        except Exception as error:
            self.events.put(("error", str(error)))
        finally:
            pythoncom.CoUninitialize()
            _frontend.reset(token)
            self.closing.set()
            self.events.put(("closed", None))
