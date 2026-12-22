"""Opt-in local WASAPI duplex trials. Only metrics leave the in-memory audio path."""

import ctypes as c
import json
import sys
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Event, Thread
from time import monotonic, process_time
from uuid import UUID

import numpy as np
import pythoncom
import sounddevice as sd
import win32process
from faster_whisper.vad import get_vad_model

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.ollama import OllamaProvider
from scripts.benchmark_duplex_prototype import REQUEST, samples
from scripts.benchmark_nepali_refinement import system_usage
from scripts.benchmark_phase8c3 import error_rate
from voice import listener
from voice.duplex_prototype import FRAME, RATE, DuplexTransport, ReferenceTimeline, StreamingVad

AEC = "6f64adbe-8211-11e2-8c70-2c27d7f001fa"
EFFECTS_MANAGER = "4460b3ae-4b44-4527-8676-7548a8acd260"
TRIALS = (
    ("Echo only, native default", False, False, False),
    ("Speak over playback, native default", True, False, False),
    ("Speak over playback with Ollama active", True, True, False),
    ("Echo only, AEC off if writable", False, False, True),
    ("Speak over playback, AEC off if writable", True, False, True),
)


class Guid(c.Structure):
    _fields_ = [("data", c.c_ubyte * 16)]

    @classmethod
    def from_string(cls, value):
        return cls.from_buffer_copy(UUID(value).bytes_le)


class Effect(c.Structure):
    _fields_ = [("id", Guid), ("writable", c.c_int32), ("state", c.c_int32)]


def method(obj, slot, returns, *args):
    vtable = c.cast(obj, c.POINTER(c.POINTER(c.c_void_p))).contents
    return c.WINFUNCTYPE(returns, c.c_void_p, *args)(vtable[slot])


def checked(hr, operation):
    if hr < 0:
        raise OSError(f"{operation}: HRESULT 0x{hr & 0xffffffff:08x}")


def effect_manager(stream):
    get_client = c.CDLL(sd._libname).PaWasapi_GetAudioClient
    get_client.argtypes = (c.c_void_p, c.POINTER(c.c_void_p), c.c_int)
    get_client.restype = c.c_int
    client = c.c_void_p()
    pointer = int(sd._ffi.cast("uintptr_t", stream._ptr))
    result = get_client(pointer, c.byref(client), 0)
    if result or not client:
        raise OSError(f"PortAudio returned no capture IAudioClient ({result})")
    manager = c.c_void_p()
    service = method(client, 14, c.c_long, c.POINTER(Guid), c.POINTER(c.c_void_p))
    checked(service(client, c.byref(Guid.from_string(EFFECTS_MANAGER)), c.byref(manager)), "GetService")
    return manager


def aec_state(manager):
    effects = c.POINTER(Effect)()
    count = c.c_uint32()
    get_effects = method(manager, 5, c.c_long, c.POINTER(c.POINTER(Effect)), c.POINTER(c.c_uint32))
    checked(get_effects(manager, c.byref(effects), c.byref(count)), "GetAudioEffects")
    try:
        for effect in effects[:count.value]:
            if str(UUID(bytes_le=bytes(effect.id.data))) == AEC:
                return {"present": True, "on": effect.state == 1, "writable": bool(effect.writable)}
        return {"present": False, "on": False, "writable": False}
    finally:
        c.windll.ole32.CoTaskMemFree(c.cast(effects, c.c_void_p))


def set_aec(manager, enabled):
    change = method(manager, 6, c.c_long, Guid, c.c_int32)
    checked(change(manager, Guid.from_string(AEC), int(enabled)), "SetAudioEffectState")


def device_pair():
    host = next(api for api in sd.query_hostapis() if "WASAPI" in api["name"])
    return host["default_input_device"], host["default_output_device"]


def run_trial(index, stop, announce):
    title, overlap, use_ollama, off = TRIALS[index]
    model = get_vad_model().session
    rendered = samples("A bicycle moves when the rider turns the pedals. The chain carries that motion "
                       "to the rear wheel. The rider changes gears to climb a hill more easily. "
                       "Brakes slow the bicycle by pressing against the moving wheel. "
                       "A person can steer the bicycle by turning the handlebars.") * .65
    count = 800
    rendered = np.resize(rendered, count * FRAME)
    transport = DuplexTransport()
    capture = []
    rms = []
    scores = []
    spans = []
    callback_cost = []
    callback_flags = []
    detector = StreamingVad(model)
    timeline = ReferenceTimeline()
    aligned = 0
    input_device, output_device = device_pair()
    output_index = 0
    render_started = Event()
    generation_chunks = []

    def callback(indata, outdata, frames, timing, status):
        nonlocal output_index
        began = monotonic()
        if status:
            callback_flags.append(str(status))
        if render_started.is_set() and output_index < count and frames == FRAME:
            start = output_index * FRAME
            transport.queue_render(rendered[start:start + FRAME])
            output_index += 1
        transport.callback(indata, outdata, frames, timing, status)
        callback_cost.append((monotonic() - began) * 1000)

    def generate():
        provider = OllamaProvider()
        if "installed" not in (status := provider.status()) and "loaded" not in status:
            raise RuntimeError(f"Local Ollama unavailable: {status}")
        started = monotonic()
        for chunk in provider.stream(
            [{"role": "user", "content": "Give a detailed explanation of how a bicycle works."}], stop
        ):
            if chunk.strip():
                generation_chunks.append(monotonic())
        return {"chunks": len(generation_chunks), "seconds": round(monotonic() - started, 2)}

    before = system_usage()
    cpu_started = process_time()
    peak_ram = before[2]
    cue = None
    manager = None
    baseline = None
    effect_status = None
    received_at = []
    res = {"trial": title, "input": sd.query_devices(input_device)["name"],
           "output": sd.query_devices(output_device)["name"], "off_requested": off}
    with ThreadPoolExecutor(max_workers=1) as worker:
        future = None
        try:
            with sd.Stream(device=(input_device, output_device), samplerate=RATE, blocksize=FRAME,
                           channels=(1, 2), dtype="float32", latency="low", callback=callback) as stream:
                try:
                    manager = effect_manager(stream)
                    baseline = aec_state(manager)
                    if off and baseline["on"]:
                        if not baseline["writable"]:
                            return {**res, "aec": baseline, "skipped": "stream AEC is read-only"}
                        set_aec(manager, False)
                    effect_status = aec_state(manager)
                except (OSError, AttributeError) as error:
                    effect_status = {"error": str(error)}
                if off and (effect_status.get("on") is not False or not baseline or not baseline["on"]):
                    return {**res, "aec": effect_status, "skipped": "no verified on-to-off stream comparison"}
                if use_ollama:
                    future = worker.submit(generate)
                announce("Playback starting. Stay quiet until the next instruction.")
                render_started.set()
                start = monotonic()
                while not stop.is_set() and not transport.fault.is_set() and monotonic() - start < 8.45:
                    try:
                        frame = transport.frames.get(timeout=.1)
                    except Empty:
                        continue
                    elapsed = monotonic() - start
                    if elapsed >= 2.7 and overlap and cue is None:
                        cue = frame.adc_time
                        announce(f"Speak now while playback continues. Say once: {REQUEST}")
                    if elapsed >= 6.4 and overlap:
                        announce("Stay quiet. Finishing the stability measurement.")
                        overlap = False
                    aligned += timeline.align(frame, 0) is not None
                    spans.append((frame.adc_time, frame.dac_time))
                    capture.append(frame.capture)
                    if use_ollama:
                        received_at.append(monotonic())
                    score = detector.feed(frame.capture)
                    if score is not None:
                        scores.append((len(capture) - 1, score))
                    if 1.0 <= elapsed <= 2.6:
                        rms.append(float(frame.capture @ frame.capture) / FRAME)
                    if len(capture) % 25 == 0:
                        peak_ram = max(peak_ram, system_usage()[2])
                if off and manager and baseline and baseline["on"] and effect_status.get("on") is False:
                    set_aec(manager, True)
                    res["aec_restored"] = aec_state(manager)["on"]
        finally:
            if manager:
                method(manager, 2, c.c_ulong)(manager)
        if future is not None:
            try:
                res["ollama"] = future.result(timeout=50)
            except Exception as error:
                res["ollama"] = {"error": str(error)}
    # Frame receipt and observed content arrivals share the host monotonic clock.
    res["frames_received_during_ollama_stream"] = 0
    if generation_chunks:
        first, last = generation_chunks[0], generation_chunks[-1]
        res["frames_received_during_ollama_stream"] = sum(first <= at <= last for at in received_at)
        res["ollama"].update(first_content_after_capture_start_ms=round((first - start) * 1000, 1),
                             last_content_after_capture_start_ms=round((last - start) * 1000, 1))
    now_cpu = process_time() - cpu_started
    end = system_usage()
    memory = win32process.GetProcessMemoryInfo(win32process.GetCurrentProcess())
    res.update(aec=effect_status, cancelled=stop.is_set(), frames=len(capture), render_frames=output_index,
               aligned_frames=aligned, stream_fault=transport.fault.is_set(), callback_flags=callback_flags[:10],
               cpu_seconds=round(now_cpu, 3), system_cpu_percent=round(100*(end[0]-before[0])/max(1,end[1]-before[1]), 1),
               peak_system_ram_gib=round(max(peak_ram, end[2])/2**30, 2),
               process_peak_mib=round(memory["PeakWorkingSetSize"]/2**20, 1))
    if not spans:
        return res
    clocks = np.asarray(spans)
    offset = (clocks[:, 1] - clocks[:, 0]) * 1000
    step = np.diff(clocks, axis=0) * 1000 - 10
    res.update(dac_minus_adc_median_ms=round(float(np.median(offset)), 3),
               dac_minus_adc_span_ms=round(float(np.ptp(offset)), 3),
               clock_step_p95_error_ms=np.round(np.percentile(abs(step), 95, axis=0), 3).tolist() if len(step) else [],
               timestamp_nonmonotonic=np.sum(step <= -10, axis=0).tolist(),
               callback_p95_ms=round(float(np.percentile(callback_cost, 95)), 3),
               echo_window_rms_dbfs=round(10*np.log10(max(np.mean(rms), 1e-12)), 1) if rms else None)
    hot = 0
    hits = []
    for i, score in scores:
        hot = hot + 1 if score >= .5 else 0
        if hot == 2:
            hits.append(i)
    res["vad_hits_before_speak"] = sum(cue is None or spans[i][0] < cue for i in hits)
    if cue is not None:
        after_cue = [i for i in hits if spans[i][0] >= cue]
        res["vad_hits_after_speak"] = len(after_cue)
        if after_cue:
            first = after_cue[0]
            pcm = np.concatenate(capture[max(0, first-29):])
            signal = np.clip(pcm * 32768, -32768, 32767).astype("<i2").tobytes()
            announce("Microphone closed. Checking the captured opening locally.")
            transcript, language = listener.transcribe_pcm(signal, RATE, "en", live=True, should_stop=stop.is_set)
            res.update(cue_to_vad_ms=round((spans[first][0] - cue) * 1000, 1),
                       opening_exact=transcript.casefold().startswith("please bring"),
                       character_error=round(error_rate(REQUEST, transcript), 3), language=language)
    return res


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    root = tk.Tk()
    root.title("AETHER Phase 8C.3B | Native Windows AEC diagnostic")
    root.geometry("750x330")
    root.attributes("-topmost", True)
    status = tk.StringVar()
    heading = tk.StringVar()
    tk.Label(root, textvariable=heading, font=("Segoe UI", 16, "bold"), wraplength=710).pack(pady=20)
    tk.Label(root, textvariable=status, font=("Segoe UI", 13), wraplength=710, justify="left").pack(pady=10)
    events = SimpleQueue()
    index = 0
    worker = None
    stop = Event()
    closing = False

    def show_trial():
        heading.set(f"Trial {index+1} of {len(TRIALS)} — {TRIALS[index][0]}")
        status.set("Click Start for this trial. Stay quiet until prompted. Keep the same speaker volume throughout.")
        start.configure(text="Start trial", command=launch, state="normal")

    def launch():
        nonlocal worker
        start.configure(state="disabled")
        status.set("Preparing the local diagnostic.")
        def run():
            pythoncom.CoInitialize()
            try:
                result = run_trial(index, stop, lambda message: events.put(("status", message)))
            except Exception as error:
                result = {"trial": TRIALS[index][0], "error": str(error)}
            finally:
                pythoncom.CoUninitialize()
            print(json.dumps(result), flush=True)
            events.put(("done", result))
        worker = Thread(target=run, name="AEC diagnostic")
        worker.start()

    def advance():
        nonlocal index
        index += 1
        if index >= len(TRIALS):
            heading.set("Diagnostics complete")
            status.set("Close the window to finish. No audio was saved.")
            start.configure(state="disabled")
        else:
            show_trial()

    def close():
        nonlocal closing
        closing = True
        stop.set()

    def poll():
        if closing and (worker is None or not worker.is_alive()):
            root.destroy()
            return
        while not events.empty():
            kind, value = events.get_nowait()
            if kind == "status":
                status.set(value)
            else:
                status.set(value.get("error") or value.get("skipped") or
                           ("Audio stream fault. Result is incomplete." if value.get("stream_fault") else
                            "Trial recorded. Wait for the next instruction before continuing."))
                start.configure(text="Next trial", command=advance, state="normal")
        root.after(35, poll)

    start = tk.Button(root, font=("Segoe UI", 12), padx=16)
    start.pack(pady=20)
    tk.Button(root, text="Stop and close", command=close).pack()
    root.protocol("WM_DELETE_WINDOW", close)
    show_trial()
    root.after(35, poll)
    print("Ready: no audio streams open. Wait for the Start button.", flush=True)
    root.mainloop()


if __name__ == "__main__":
    main()
