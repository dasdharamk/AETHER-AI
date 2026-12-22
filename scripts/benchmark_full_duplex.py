"""Synthetic Phase 8C.3C benchmark. Requires the workspace's loopback Ollama."""

import hashlib
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext, redirect_stdout
from pathlib import Path
from threading import Event
from time import monotonic, perf_counter, process_time, sleep
from unittest.mock import patch

import numpy as np
from faster_whisper.vad import get_vad_model

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.benchmark_aec3 import memory
from scripts.benchmark_double_talk import phrase_for, synth
from scripts.benchmark_phase8c3 import error_rate
from scripts.benchmark_turbo_q5 import OllamaLoad, Words, availability, edit_distance
from voice import listener
from voice.duplex_prototype import FRAME, RATE, DuplexFrame
from voice.full_duplex_prototype import FullDuplexTurn

CASES = (
    (("en", "Put the blue folder on the lowest shelf.", None),),
    (("ja", "窓を少し開けてください。", "まどを すこし あけて ください。"),),
    (("ne", "कृपया झ्याल बन्द गर्नुहोस्।", None),),
    (("en", "Bring the receipt tomorrow morning.", None),),
    (("ja", "電車が遅れています。", "でんしゃが おくれて います。"),
     ("en", "Please call the station.", None)),
    (("ne", "म भोलि आउँछु।", None), ("en", "Wait by the library.", None)),
)


def simulated_turn(session, far, near, index, overlap):
    onset = (210 + 11 * (index % 3)) * FRAME
    end = onset + len(near)
    length = ((end + RATE + FRAME - 1) // FRAME) * FRAME
    far = np.resize(far, length)
    played = np.zeros(length, dtype=np.float32)
    adc_rate, dac_rate, lead = 1.00019, .99989, 785.4
    positions = np.arange(length)
    points = (positions * adc_rate - lead) / dac_rate
    rng = np.random.default_rng(7801 + index)
    capture = rng.normal(0, .0015 + .0006 * (index % 3), length).astype(np.float32)
    if overlap:
        capture[onset:end] += (.65, .30, .22)[index % 3] * near
    cancelled = Event()
    turn = FullDuplexTurn(session, cancelled.set)
    timings = []
    output = None
    muted_at = None
    pace_start = perf_counter()
    for at in range(0, length, FRAME):
        due = pace_start + at / RATE
        remaining = due - perf_counter()
        if remaining > 0:
            sleep(remaining)
        stop = at + FRAME
        if not cancelled.is_set():
            played[at:stop] = far[at:stop]
        elif muted_at is None:
            muted_at = at
        mic = capture[at:stop].copy()
        for delay, gain in ((287.7, .48), (701.3, -.16), (1109.4, .24)):
            mic += gain * np.interp(points[at:stop] - delay, positions, played, left=0, right=0)
        jitter = (0, .00058, -.00053, .00021)[at // FRAME % 4]
        packet = DuplexFrame(at * adc_rate / RATE + jitter, (at * dac_rate + lead) / RATE - jitter,
                             mic, played[at:stop], at)
        began = perf_counter()
        utterance = turn.feed(packet, calibration_allowed=at < 2 * RATE)
        timings.append((perf_counter() - began) * 1000)
        if utterance is not None:
            output = utterance
            # Confirm the render sink sees the cancellation even for an early endpoint.
            if muted_at is not None:
                break
    trigger = turn.trigger_at
    return output, dict(
        case=index, overlap=overlap, trigger_ms=None if trigger is None else (trigger - onset) / 48,
        false_trigger=trigger is not None and (not overlap or not onset < trigger <= end),
        opening_retained=output is not None and output.start <= onset,
        endpoint_ms=None if output is None else round((output.end - end) / 48, 1),
        max_capture=output.limit_reached if output else False,
        cancel_to_render_ms=None if muted_at is None else (muted_at - trigger) / 48,
        reference_losses=turn.reference_losses, p95_frame_ms=round(float(np.percentile(timings, 95)), 3),
        max_frame_ms=round(max(timings), 3), over_10ms=sum(item > 10 for item in timings),
    )


def decode(utterance, parts):
    start, cpu = perf_counter(), process_time()
    text, detected = listener.transcribe_pcm(utterance.pcm, RATE, live=True)
    seconds = perf_counter() - start
    expected = " ".join(part[1] for part in parts)
    words = Words()
    want = words.split(expected, parts[0][0])
    got = words.split(text, parts[0][0])
    return dict(text=text, language=detected, cer=round(error_rate(expected, text), 4),
                wer=round(edit_distance(want, got) / len(want), 4),
                opening=bool(got) and want[0] == got[0],
                both_scripts=({part[0] for part in parts} <= listener._script(text)) if len(parts) > 1 else None,
                decode_ms=round(seconds * 1000), cpu_seconds=round(process_time() - cpu, 3),
                available_ram_mib=availability(), pcm_sha256=hashlib.sha256(utterance.pcm).hexdigest())


def run_policy(threads, concurrent, jobs):
    rows = []
    with ((OllamaLoad() if concurrent else nullcontext())) as load, ThreadPoolExecutor(max_workers=1) as worker:
        start = perf_counter()
        if threads == 4:
            model = worker.submit(listener._load_model).result()
        else:
            model = worker.submit(listener.WhisperModel, str(listener.MODEL_DIR), device="cpu",
                                  compute_type="int8", cpu_threads=threads, num_workers=1,
                                  local_files_only=True).result()
        load_ms = round((perf_counter() - start) * 1000)
        try:
            # Run the unchanged verifier, language policy, beam settings, and decoder.
            with patch.object(listener, "_load_model", return_value=model):
                for index, utterance in jobs(load) if callable(jobs) else jobs:
                    began = monotonic()
                    future = worker.submit(decode, utterance, CASES[index])
                    row = future.result()
                    ended = monotonic()
                    row.update(case=index, ollama_chunks=sum(began <= at <= ended for at in load.chunks) if load else 0)
                    rows.append(row)
        finally:
            listener._load_model.cache_clear()
        del model
    if load and load.error:
        raise RuntimeError(load.error)
    return dict(threads=threads, ollama=concurrent, load_ms=load_ms, cases=rows,
                ollama_chunks=len(load.chunks) if load else 0)


def main():
    vad = get_vad_model().session
    phrases = [phrase_for(parts)[0] for parts in CASES]
    far = synth("en", "The museum has a new exhibition. Visitors can read the schedule in the lobby.", None)
    dsp, jobs = [], []

    def collect(load):
        for index, near in enumerate(phrases):
            for overlap in (False, True):
                began = monotonic()
                output, row = simulated_turn(vad, far, near, index, overlap)
                ended = monotonic()
                row["ollama_chunks"] = sum(began <= at <= ended for at in load.chunks)
                dsp.append(row)
                print(f"case {index} overlap={overlap}: {row['trigger_ms']} ms", file=sys.stderr, flush=True)
                if overlap and output is not None and not row["false_trigger"]:
                    jobs.append((index, output))
                    yield index, output

    with redirect_stdout(sys.stderr):
        # Capture, endpoint and decode under load, then reuse the exact PCM for the ablations.
        loaded = run_policy(4, True, collect)
        solo = run_policy(4, False, jobs)
        lower = run_policy(2, True, jobs)
    _, peak = memory()
    print(json.dumps(dict(detector=dsp, policies=[solo, loaded, lower], peak_process_mib=round(peak / 2**20, 1)),
                     ensure_ascii=True))


if __name__ == "__main__":
    main()
