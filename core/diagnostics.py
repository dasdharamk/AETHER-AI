"""Read-only status snapshot shared by the terminal and future frontends."""

import sys
import threading
from dataclasses import dataclass

import pywintypes

from automation.windows import compute_usage
from core.conversation import ConversationProvider
from core.ollama import OllamaProvider
from vision.session import CameraSession
from voice.model_files import missing_model_files


@dataclass(frozen=True)
class Diagnostics:
    cpu: float | None
    ram_percent: int | None
    ram_available_gib: float | None
    ollama: str
    whisper: str
    camera: str
    microphone: str
    threads: tuple[str, ...]

    def text(self) -> str:
        cpu = f"{self.cpu:.1f}%" if self.cpu is not None else "unavailable"
        ram = (
            f"{self.ram_percent}% used ({self.ram_available_gib:.2f} GiB available)"
            if self.ram_available_gib is not None else "unavailable"
        )
        return "\n".join((
            f"CPU: {cpu}", f"RAM: {ram}", f"Ollama: {self.ollama}", f"Whisper: {self.whisper}",
            f"Camera: {self.camera}", f"Microphone: {self.microphone}",
            f"Active background threads ({len(self.threads)}): {', '.join(self.threads) or 'none'}",
        ))


def collect_diagnostics(
    camera: CameraSession, provider: ConversationProvider, microphone_id: int | None, microphone_allowed: bool,
) -> Diagnostics:
    try:
        cpu, memory = compute_usage()
        ram_percent = memory["MemoryLoad"]
        ram_available = memory["AvailPhys"] / 2**30
    except (OSError, pywintypes.error):
        cpu = ram_percent = ram_available = None

    voice = sys.modules.get("voice.listener")
    if voice is not None:
        whisper = voice.model_status()
    else:
        whisper = "model missing" if missing_model_files() else "available, unloaded"
    consent = "session consent granted" if microphone_allowed else "awaiting consent"
    try:
        import sounddevice as sd

        name = sd.query_devices(microphone_id, kind="input")["name"]
        microphone = f"idle, {name} ({consent})"
    except Exception as error:
        microphone = f"idle, input unavailable ({consent}): {error}"

    snapshot = camera.snapshot()
    camera_status = "off"
    if snapshot is not None:
        fresh = snapshot.objects or snapshot.gesture or snapshot.faces
        camera_status = f"{snapshot.mode} preview worker running, {'fresh detection' if fresh else 'no fresh detection'}"
    threads = tuple(sorted(thread.name for thread in threading.enumerate() if thread is not threading.main_thread()))
    return Diagnostics(
        cpu, ram_percent, ram_available,
        provider.status() if isinstance(provider, OllamaProvider) else "custom provider (status unavailable)",
        whisper, camera_status, microphone, threads,
    )
