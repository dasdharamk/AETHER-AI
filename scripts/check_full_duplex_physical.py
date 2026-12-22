"""Run one explicitly consented physical trial, retaining measurements only."""

import argparse
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext, redirect_stdout
from math import isfinite
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event
from time import monotonic, perf_counter, process_time

import numpy as np
import sounddevice as sd
from faster_whisper.vad import get_vad_model

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.benchmark_aec3 import memory
from scripts.benchmark_double_talk import synth
from scripts.benchmark_full_duplex import decode
from scripts.benchmark_turbo_q5 import OllamaLoad, availability
from voice import listener
from voice.duplex_prototype import FRAME, RATE, DuplexFrame
from voice.full_duplex_prototype import FullDuplexTurn

PROMPTS = {
    2: ("en", "Please put the blue folder on the table."),
    3: ("en", "Could you close the window please?"),
    4: ("ja", "窓を少し開けてください。"),
    5: ("ne", "कृपया झ्याल बन्द गर्नुहोस्।"),
    6: ("en", "Please bring the notebook tomorrow."),
}


class PhysicalTrial:
    def __init__(self, playback):
        self.playback = playback
        self.frames = Queue(maxsize=32)
        self.cancelled = Event()
        self.fault = None
        self.position = 0
        self.stop_at = self.first_capture_at = self.first_silent_dac = self.first_fresh_adc = None
        self.dropped = 0
        self.queue_peak = 0

    def cancel(self):
        self.stop_at = perf_counter()
        self.cancelled.set()

    def callback(self, input_data, output_data, count, clock, status):
        output_data.fill(0)
        if self.fault is not None:
            return
        if count != FRAME or status:
            self.fault = str(status) or f"unexpected block size {count}"
            return
        stamp = perf_counter()
        at = self.position
        rendered = output_data[:, 0]
        if self.cancelled.is_set():
            if self.first_capture_at is None:
                self.first_capture_at = stamp
                self.first_silent_dac = (clock.outputBufferDacTime - clock.currentTime) + stamp
            capture_at = (clock.inputBufferAdcTime - clock.currentTime) + stamp
            if self.first_fresh_adc is None and capture_at >= self.stop_at:
                self.first_fresh_adc = capture_at
        elif at < len(self.playback):
            rendered[:] = self.playback[at:at + FRAME]
            output_data[:, 1] = rendered
        try:
            self.frames.put_nowait(DuplexFrame(clock.inputBufferAdcTime, clock.outputBufferDacTime,
                                             input_data[:, 0].copy(), rendered.copy(), at))
        except Full:
            self.dropped += 1
            self.fault = "capture queue overrun"
            output_data.fill(0)
        self.queue_peak = max(self.queue_peak, self.frames.qsize())
        self.position += FRAME


def wasapi_preflight():
    host = next((api for api in sd.query_hostapis() if api["name"] == "Windows WASAPI"), None)
    if host is None or min(host["default_input_device"], host["default_output_device"]) < 0:
        raise RuntimeError("WASAPI default pair unavailable in this Windows session")
    pair = host["default_input_device"], host["default_output_device"]
    return pair, {
        "session": os.environ.get("SESSIONNAME"),
        "portaudio": sd.get_portaudio_version()[1],
        "input": sd.query_devices(pair[0]),
        "output": sd.query_devices(pair[1]),
        "sample_rate_hz": RATE,
        "blocksize": FRAME,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=int, choices=range(1, 7), nargs="?")
    parser.add_argument("--preflight", action="store_true", help="Check WASAPI endpoints and formats without opening a stream")
    parser.add_argument("--consent", action="store_true")
    args = parser.parse_args()
    if args.preflight and (args.trial is not None or args.consent):
        parser.error("--preflight is a standalone check")
    if not args.preflight and (args.trial is None or not args.consent):
        parser.error("Explicit microphone and speaker consent is required for this trial")

    pair, device_info = wasapi_preflight()
    if not args.preflight:
        print(json.dumps(device_info), file=sys.stderr, flush=True)
    for direction, check, device, channels in (
        ("input", sd.check_input_settings, pair[0], 1),
        ("output", sd.check_output_settings, pair[1], 2),
    ):
        try:
            check(device=device, channels=channels, dtype="float32", samplerate=RATE)
        except sd.PortAudioError as exc:
            raise RuntimeError(f"WASAPI {direction} format check failed: {exc.args!r}") from exc
    if args.preflight:
        print(json.dumps(dict(device_info, formats_supported=True)))
        return

    opening = synth("en", "The weather report predicts rain this afternoon. The public gardens close at sunset.", None)
    cue = synth("en", "Speak now.", None) if args.trial != 1 else np.empty(0, dtype=np.float32)
    lead = np.resize(opening, 3 * RATE)
    playback = np.concatenate((lead, cue, np.resize(opening, 9 * RATE - len(cue)))) * .30
    trial = PhysicalTrial(playback)
    turn = FullDuplexTurn(get_vad_model().session, trial.cancel)
    context = OllamaLoad() if args.trial == 6 else nullcontext()
    timings, utterance = [], None
    first_calibration_sample = first_reference_loss = previous_frame = None
    stop_reason = None
    mics_done = None
    begin = perf_counter()
    cpu = process_time()
    ram = availability()
    with redirect_stdout(sys.stderr), ThreadPoolExecutor(max_workers=1) as worker:
        if args.trial != 1:
            worker.submit(listener._load_model).result()
        with context as load:
            active_start = monotonic()
            try:
                stream = sd.Stream(device=pair, channels=(1, 2), samplerate=RATE, blocksize=FRAME,
                                   dtype="float32", latency="low", callback=trial.callback)
            except sd.PortAudioError as exc:
                raise RuntimeError(f"WASAPI duplex stream open failed: {exc.args!r}") from exc
            with stream:
                instruction = "Stay silent throughout." if args.trial == 1 else "Stay silent until the cue."
                print(f"Playback starting. {instruction}", file=sys.stderr, flush=True)
                deadline = monotonic() + 12.5
                while monotonic() < deadline and trial.fault is None:
                    try:
                        frame = trial.frames.get(timeout=.2)
                    except Empty:
                        continue
                    started = perf_counter()
                    utterance = turn.feed(frame, calibration_allowed=frame.sample_position < 2 * RATE)
                    timings.append((perf_counter() - started) * 1000)
                    if first_calibration_sample is None and turn.weights is not None:
                        first_calibration_sample = frame.sample_position
                    if first_reference_loss is None and turn.reference_losses:
                        adc_step = (frame.adc_time - previous_frame.adc_time) * 1000
                        dac_step = (frame.dac_time - previous_frame.dac_time) * 1000
                        first_reference_loss = {
                            "sample": frame.sample_position,
                            "adc_step_ms": adc_step if isfinite(adc_step) else None,
                            "dac_step_ms": dac_step if isfinite(dac_step) else None,
                            "sample_step": frame.sample_position - previous_frame.sample_position,
                        }
                    previous_frame = frame
                    if args.trial == 1:
                        if turn.reference_losses:
                            stop_reason = "playback reference lost"
                        elif frame.sample_position >= 2 * RATE and turn.weights is None:
                            stop_reason = "calibration window expired"
                        elif trial.first_fresh_adc is not None:
                            stop_reason = "false interruption"
                    if stop_reason or turn.finished:
                        break
            mics_done = monotonic()
            result = None
            if utterance is not None and args.trial != 1:
                language, expected = PROMPTS[args.trial]
                metrics = worker.submit(decode, utterance, ((language, expected, None),)).result()
                result = {key: metrics[key] for key in ("language", "cer", "wer", "opening", "decode_ms")}
            if load and load.error:
                raise RuntimeError(load.error)
    _, peak = memory()
    delta = lambda stamp: round((stamp - trial.stop_at) * 1000, 1) if stamp is not None else None
    print(json.dumps(dict(trial=args.trial, dsp_confirmed=turn.trigger_at is not None,
                          dsp_trigger_sample=turn.trigger_at, calibrated=turn.weights is not None,
                          first_calibration_sample=first_calibration_sample,
                          first_reference_loss=first_reference_loss,
                          stop_reason=stop_reason,
                          completed_capture=utterance is not None,
                          callback_mute_ms=delta(trial.first_capture_at),
                          estimated_dac_silence_ms=delta(trial.first_silent_dac),
                          estimated_fresh_capture_ms=delta(trial.first_fresh_adc),
                          audible_stop_ms=None, speech_onset_ms=None,
                          reference_losses=turn.reference_losses, fault=trial.fault,
                          overruns=trial.dropped, queue_peak=trial.queue_peak,
                          p95_frame_ms=float(np.percentile(timings, 95)) if timings else None,
                          max_frame_ms=max(timings, default=None),
                          ollama_chunks_during_stream=sum(active_start <= at <= mics_done for at in load.chunks)
                          if load else 0, elapsed_ms=round((perf_counter() - begin) * 1000),
                          cpu_seconds=round(process_time() - cpu, 3), peak_process_mib=round(peak / 2**20, 1),
                          available_ram_start_mib=ram, available_ram_end_mib=availability(), recognition=result)))


if __name__ == "__main__":
    main()
