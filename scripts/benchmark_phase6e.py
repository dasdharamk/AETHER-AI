"""Measure the dashboard with synthetic capture and installed local models."""

import threading
import time
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch

import numpy as np
import pythoncom
import win32api
import win32process
from win32com.client import Dispatch

from core.controller import ApplicationController, application_lock
from core.conversation import Conversation
from core.ollama import OllamaProvider
from gui import Dashboard
from main import command_loop
from vision import preview
from vision.frames import FrameMailbox
from vision.state import VisionSnapshot
from voice import listener
from voice.meter import measure_block


class SyntheticCamera:
    def __init__(self):
        self.pixels = np.zeros((480, 640, 3), dtype=np.uint8)
        self.released = False

    def set(self, *_):
        pass

    def read(self):
        return True, self.pixels.copy()

    def release(self):
        self.released = True


def transcribe():
    pythoncom.CoInitialize()
    try:
        speaker = Dispatch("SAPI.SpVoice")
        stream = Dispatch("SAPI.SpMemoryStream")
        stream.Format.Type = 38
        speaker.AudioOutputStream = stream
        speaker.Speak("What time is it?")
        pcm = bytes(stream.GetData())
        del speaker, stream
    finally:
        pythoncom.CoUninitialize()
    with patch.object(listener, "_record", return_value=(pcm, 48000)), redirect_stdout(StringIO()):
        text, language = listener.listen("en")
    if language != "en" or "time" not in text.lower():
        raise RuntimeError(f"Unexpected Whisper output: {text!r}")


def measure(root, dashboard, client, name, workload, *, objects, waveform=False):
    capture = SyntheticCamera()
    mailbox = FrameMailbox.create()
    mailbox.set_flags()
    stop = threading.Event()
    client.camera._frames = mailbox
    mode = "objects" if objects else "camera"
    dashboard._update_vision(VisionSnapshot(mode, None, None, None))
    dashboard._set_view("Split")
    client.camera.set_pressure(not waveform)
    dashboard._capture(waveform)
    dashboard.activity_state = None if waveform else ("processing" if name.endswith("Whisper") else "thinking")
    dashboard._sync_core()
    root.update_idletasks()
    dashboard._size_preview()
    rendered, gaps = [], []
    process = win32api.GetCurrentProcess()
    peak = 0
    low_free = float("inf")
    previous = time.perf_counter()
    started = previous
    start_cpu = time.process_time()
    last_audio = started - 1
    audio_phase = np.linspace(0, 2 * np.pi, 3200)
    refresh = dashboard._refresh_frame

    def refresh_counted():
        before = dashboard.preview_key
        refresh()
        if dashboard.preview_key is not None and dashboard.preview_key != before:
            rendered.append(dashboard.preview_key)

    def tick():
        nonlocal previous, peak, low_free, last_audio
        now = time.perf_counter()
        gaps.append(now - previous)
        previous = now
        peak = max(peak, win32process.GetProcessMemoryInfo(process)["WorkingSetSize"])
        low_free = min(low_free, win32api.GlobalMemoryStatusEx()["AvailPhys"])
        if waveform and now - last_audio >= 0.2:
            block = 0.15 * np.sin(audio_phase * (5 + len(rendered) % 4))
            with client.audio_lock:
                client.latest_audio = measure_block(block, -19.5, now - started, 4, "Synthetic")
            last_audio = now
        if (job.done() or camera.done()) and now - started >= 1:
            root.quit()
        else:
            root.after(25, tick)

    try:
        with patch.object(preview, "_open_camera", return_value=capture), patch.object(
            dashboard, "_refresh_frame", side_effect=refresh_counted
        ), ThreadPoolExecutor(max_workers=2) as pool:
            camera = pool.submit(preview.run_preview, 0, stop, objects=objects, mailbox=mailbox)
            job = pool.submit(workload)
            try:
                root.after(25, tick)
                root.mainloop()
                job.result()
            finally:
                stop.set()
                camera.result()
        elapsed = time.perf_counter() - started
        if not capture.released or not rendered:
            raise RuntimeError("Synthetic capture did not render and release as expected.")
        print(
            f"{name}: {elapsed:.2f} s, {len(rendered) / elapsed:.1f} rendered FPS, "
            f"{1000 * max(gaps):.0f} ms longest Tk callback interval, "
            f"{100 * (time.process_time() - start_cpu) / elapsed:.1f}% of one core, "
            f"{peak / 2**20:.1f} MiB peak working set, {low_free / 2**30:.2f} GiB minimum system free RAM",
            flush=True,
        )
    finally:
        client.camera._frames = None
        mailbox.close()
        dashboard._capture(False)
        dashboard._update_vision(None)
        dashboard.activity_state = None
        dashboard._sync_core()


def main():
    provider = OllamaProvider()
    if "installed and unloaded" not in provider.status():
        raise SystemExit("Start the workspace's local Ollama server with the installed Qwen model before benchmarking.")
    with application_lock():
        root = tk.Tk()
        client = ApplicationController(command_loop)
        dashboard = Dashboard(root, client)
        try:
            measure(root, dashboard, client, "Camera + waveform + HUD", lambda: time.sleep(4),
                    objects=False, waveform=True)
            model = Conversation(provider)
            measure(root, dashboard, client, "Camera + Whisper", transcribe, objects=True)
            listener.release_model()
            measure(root, dashboard, client, "Camera + Ollama",
                    lambda: model.reply("Reply with only the number. What is 2 plus 3?", "en"), objects=True)
        finally:
            listener.release_model()
            dashboard.close()


if __name__ == "__main__":
    main()
