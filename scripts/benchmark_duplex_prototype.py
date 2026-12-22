"""Use synthesized PCM and local Ollama to evaluate the duplex prototype silently."""

import argparse
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from time import perf_counter, process_time, sleep
from types import SimpleNamespace

import numpy as np
import win32process
from faster_whisper.vad import get_vad_model

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.ollama import OllamaProvider
from scripts.benchmark_nepali_refinement import system_usage
from scripts.benchmark_phase8c3 import error_rate, render
from voice import listener
from voice.duplex_prototype import FRAME, RATE, DuplexDetector, DuplexTransport, StreamingVad

REQUEST = "Please bring me the blue notebook."
RENDER_LEAD = 1200
ECHO_DELAY = 360
ECHO_AMPLITUDE = .55


def samples(text):
    pcm, rate = render("en", text, words_per_minute=150)
    signal = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
    return np.interp(np.arange(round(len(signal) * RATE / rate)) * rate / RATE,
                     np.arange(len(signal)), signal).astype(np.float32)


def evaluate(rendered, speech, model, *, cancel_echo, pace=False, reference_error=0, reflection=0):
    onset = round(1.2 * RATE)
    near = np.zeros_like(rendered)
    if speech is not None:
        near[onset:onset + len(speech)] = speech
    delay = RENDER_LEAD + ECHO_DELAY
    echo = np.pad(rendered, (delay, 0))[:len(rendered)] * ECHO_AMPLITUDE
    if reflection:
        echo += np.pad(rendered, (delay + 960, 0))[:len(rendered)] * reflection
    received = echo + near
    cleaned_after_trigger = []
    prefix = None
    trigger_at = None
    input_power = output_power = 0.0
    # Calibrate a single-tap synthetic echo path before the scripted speech starts.
    # The Windows endpoint would supply its own cleaned capture instead.
    dot = energy = 0.0

    def clean(capture, reference):
        nonlocal dot, energy, input_power, output_power
        if index * FRAME < onset:
            dot += float(reference @ capture)
            energy += float(reference @ reference)
        gain = dot / energy if cancel_echo and energy > 1e-9 else 0
        cleaned = capture - gain * reference
        if index * FRAME < onset:
            input_power += float(capture @ capture)
            output_power += float(cleaned @ cleaned)
        if prefix is not None:
            cleaned_after_trigger.append(cleaned)
        return cleaned

    detector = DuplexDetector(clean, StreamingVad(model), delay_samples=ECHO_DELAY + reference_error)
    transport = DuplexTransport()
    output = np.empty((FRAME, 2), dtype=np.float32)
    times = []
    start = perf_counter()
    cpu_start = process_time()
    system_start = system_usage()
    max_ram = system_start[2]
    for index in range(len(rendered) // FRAME):
        at = index * FRAME
        began = perf_counter()
        transport.queue_render(rendered[at:at + FRAME])
        timing = SimpleNamespace(inputBufferAdcTime=at / RATE, outputBufferDacTime=(at + RENDER_LEAD) / RATE)
        transport.callback(received[at:at + FRAME, None], output, FRAME, timing, False)
        recovered = detector.feed(transport.frames.get_nowait())
        times.append((perf_counter() - began) * 1000)
        if recovered is not None:
            prefix, trigger_at = recovered, (at + FRAME) / RATE
        if pace:
            if index % 25 == 0:
                max_ram = max(max_ram, system_usage()[2])
            sleep(max(0, start + (index + 1) / 100 - perf_counter()))
    wall = perf_counter() - start
    cpu = process_time() - cpu_start
    final = system_usage()
    erle = 10 * np.log10(input_power / max(output_power, 1e-12))
    detect_ms = round((trigger_at - onset/RATE)*1000) if trigger_at is not None and speech is not None else None
    print(f"cancel={cancel_echo} near_speech={speech is not None} triggered={prefix is not None}"
          f" alignment_error_samples={reference_error} reflection_gain={reflection}"
          f" onset-to-VAD={detect_ms} ms"
          f" DSP median/p95={np.median(times):.3f}/{np.percentile(times, 95):.3f} ms"
          f" synthetic echo reduction={erle:.1f} dB"
          f" wall={wall:.2f} s process_CPU={cpu:.3f} s"
          f" system_CPU={(final[0]-system_start[0])/max(1, final[1]-system_start[1]):.1%}"
          f" sampled_system_RAM={max(max_ram, final[2])/2**30:.2f} GiB", flush=True)
    if prefix and speech is not None:
        first_sample = round(prefix[0][0] * RATE)
        print(f"Retained synthetic request opening: {first_sample <= onset}; "
              f"prefix starts {(onset-first_sample)*1000/RATE:.0f} ms before injected request", flush=True)
        captured = np.concatenate([x for _, x in prefix] + cleaned_after_trigger)
        return (np.clip(captured * 32768, -32768, 32767).astype("<i2")).tobytes()
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ollama", action="store_true", help="Overlap DSP with installed loopback Ollama")
    args = parser.parse_args()
    before = win32process.GetProcessMemoryInfo(win32process.GetCurrentProcess())["WorkingSetSize"]
    model = get_vad_model().session
    reference = np.resize(samples("A bicycle moves when the rider turns the pedals. "
                                  "The chain carries that motion to the back wheel."), 12 * RATE)
    speech = samples(REQUEST)
    evaluate(reference, None, model, cancel_echo=False)
    evaluate(reference, None, model, cancel_echo=True)
    evaluate(reference, None, model, cancel_echo=True, reference_error=96)
    evaluate(reference, None, model, cancel_echo=True, reflection=.25)
    if args.ollama:
        provider = OllamaProvider()
        status = provider.status()
        if "installed" not in status and "loaded" not in status:
            raise RuntimeError(f"Existing local Ollama model unavailable: {status}")
        with ThreadPoolExecutor(max_workers=1) as worker:
            def generate():
                began = perf_counter()
                chunks = list(provider.stream([{"role": "user", "content": "Describe how bicycles work in detail."}],
                                              Event()))
                return len(chunks), perf_counter() - began

            generation = worker.submit(generate)
            clip = evaluate(reference, speech, model, cancel_echo=True, pace=True)
            chunks, duration = generation.result()
            print(f"Concurrent local Ollama completed: {chunks} chunks in {duration:.2f} s", flush=True)
    else:
        clip = evaluate(reference, speech, model, cancel_echo=True)
    after = win32process.GetProcessMemoryInfo(win32process.GetCurrentProcess())
    print(f"Prototype working set delta {(after['WorkingSetSize']-before)/2**20:.1f} MiB; "
          f"process peak before Whisper {after['PeakWorkingSetSize']/2**20:.1f} MiB", flush=True)
    if clip:
        transcript, language = listener.transcribe_pcm(clip, RATE, "en", live=True)
        print(f"Opening words match: {transcript.casefold().startswith('please bring')}; "
              f"language={language}; request character error={error_rate(REQUEST, transcript):.0%}", flush=True)


if __name__ == "__main__":
    main()
