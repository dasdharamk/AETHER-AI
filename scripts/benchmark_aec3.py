"""Compare offline echo cancellers using deterministic, in-memory synthesized PCM."""

import argparse
import json
import sys
from pathlib import Path
from time import perf_counter, process_time
from types import SimpleNamespace

import numpy as np
import win32process
from faster_whisper.vad import get_vad_model

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.benchmark_duplex_prototype import REQUEST, samples
from scripts.benchmark_phase8c3 import error_rate
from voice import listener
from voice.duplex_prototype import (
    FRAME, RATE, DuplexDetector, DuplexTransport, ReferenceTimeline, StreamingVad, estimate_echo_delay,
)


def fixture(rendered, speech, *, stressed, overlap):
    positions = np.arange(len(rendered))
    lead, delay = 582.0, 360.0
    adc_scale, dac_scale = (1.00018, .99987) if stressed else (1., 1.)

    def echo(extra):
        at = (positions * adc_scale - lead - delay - extra) / dac_scale
        return np.interp(at, positions, rendered, left=0, right=0).astype(np.float32)

    capture = .55 * echo(0)
    if stressed:
        capture += .28 * echo(960)
        capture += np.random.default_rng(831).normal(0, .001, len(capture)).astype(np.float32)
    onset = 3 * RATE
    if overlap:
        capture[onset:onset + len(speech)] += speech * (.7 if stressed else 1.)

    def timestamps(at):
        # Deterministic bounded timestamp jitter, independent of physical sample clocks.
        jitter = (0., .0008, -.0008, 0.)[at // FRAME % 4] if stressed else 0.
        return SimpleNamespace(inputBufferAdcTime=at / RATE * adc_scale + jitter,
                               outputBufferDacTime=(at * dac_scale + lead) / RATE - jitter)

    return capture, onset, timestamps


def calibrated_delay(render, capture, timestamps):
    reference = ReferenceTimeline()
    heard, playback = [], []
    from voice.duplex_prototype import DuplexFrame

    for at in range(0, 2 * RATE, FRAME):
        timing = timestamps(at)
        packet = DuplexFrame(timing.inputBufferAdcTime, timing.outputBufferDacTime,
                             capture[at:at + FRAME], render[at:at + FRAME], at)
        aligned = reference.align(packet, 0)
        if aligned is not None and at >= RATE:
            playback.append(aligned)
            heard.append(packet.capture)
    return estimate_echo_delay(np.concatenate(heard), np.concatenate(playback), 1440)


def memory():
    info = win32process.GetProcessMemoryInfo(win32process.GetCurrentProcess())
    return info["WorkingSetSize"], info["PeakWorkingSetSize"]


def evaluate(backend, model, rendered, speech, stressed, overlap):
    capture, onset, timestamps = fixture(rendered, speech, stressed=stressed, overlap=overlap)
    delay = calibrated_delay(rendered, capture, timestamps)
    if delay is None:
        raise RuntimeError("Playback-only calibration did not recover an echo delay")
    dot = energy = 0.
    index = 0
    cleaned_frames = []
    input_power = output_power = 0.
    vad = StreamingVad(model)

    if backend == "aec3":
        from pywebrtc_audio import EchoCanceller

        # Remove endpoint clock skew while allowing AEC3 to find the remaining echo lag.
        canceller = EchoCanceller(sample_rate=RATE, num_channels=1)
        cancel = canceller.process
        reset = canceller.reset
        alignment_delay = 0.
    else:
        def cancel(near, far):
            nonlocal dot, energy
            if index * FRAME < onset:
                dot += float(far @ near)
                energy += float(far @ far)
            return near - (dot / max(energy, 1e-9)) * far

        reset = None
        alignment_delay = delay

    def clean(near, far):
        nonlocal input_power, output_power
        result = cancel(near, far)
        if RATE <= index * FRAME < onset:
            input_power += float(near @ near)
            output_power += float(result @ result)
        cleaned_frames.append(result)
        return result

    detector = DuplexDetector(clean, vad, delay_samples=alignment_delay, reset_cleaner=reset)
    transport = DuplexTransport()
    output = np.empty((FRAME, 2), dtype=np.float32)
    timings = []
    trigger = prefix_at = None
    cpu_start = process_time()
    for index, at in enumerate(range(0, len(rendered), FRAME)):
        began = perf_counter()
        transport.queue_render(rendered[at:at + FRAME])
        transport.callback(capture[at:at + FRAME, None], output, FRAME, timestamps(at), False)
        prefix = detector.feed(transport.frames.get_nowait())
        timings.append((perf_counter() - began) * 1000)
        if prefix is not None:
            trigger = (at + FRAME) / RATE
            prefix_at = len(cleaned_frames) - len(prefix)
            prefix_time = prefix[0][0]
    cpu = process_time() - cpu_start
    onset_time = onset / RATE
    detected = trigger is not None and overlap and trigger >= onset_time
    result = dict(stressed=stressed, overlap=overlap, calibrated_delay_samples=round(delay, 2),
                  false_trigger=trigger is not None and (not overlap or trigger < onset_time),
                  overlap_detected=detected, aligned_frames=len(cleaned_frames),
                  echo_reduction_db=round(10 * np.log10(input_power / max(output_power, 1e-12)), 2),
                  dsp_p95_ms=round(float(np.percentile(timings, 95)), 3), cpu_seconds=round(cpu, 3),
                  onset_to_vad_ms=round((trigger - onset_time) * 1000) if detected else None,
                  prefix_retains_onset=bool(prefix_time <= onset_time) if detected else None)
    clip = np.concatenate(cleaned_frames[prefix_at:]) if detected else None
    return result, clip


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backend", choices=("prototype", "aec3"))
    args = parser.parse_args()
    render = np.resize(samples("A bicycle moves when the rider turns the pedals. "
                               "The chain carries that motion to the back wheel."), 8 * RATE)
    speech = samples(REQUEST)
    before, _ = memory()
    model = get_vad_model().session
    results = [evaluate(args.backend, model, render, speech, stressed, overlap)
               for stressed in (False, True) for overlap in (False, True)]
    working, peak = memory()
    print(json.dumps(dict(backend=args.backend, dsp_working_set_delta_mib=round((working - before)/2**20, 2),
                          dsp_peak_above_baseline_mib=round((peak - before)/2**20, 2))), flush=True)
    for result, clip in results:
        if clip is not None:
            pcm = (np.clip(clip, -1, .9999695) * 32768).astype("<i2").tobytes()
            started = perf_counter()
            transcript, language = listener.transcribe_pcm(pcm, RATE, "en", live=True)
            result.update(opening_exact=transcript.casefold().startswith("please bring"),
                          character_error=round(error_rate(REQUEST, transcript), 3), language=language,
                          recognition_ms=round((perf_counter() - started) * 1000))
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
