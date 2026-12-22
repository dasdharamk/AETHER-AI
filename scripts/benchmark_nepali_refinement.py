"""Compare Nepali decoding settings using fresh, in-memory synthetic speech."""

import ctypes
from ctypes import wintypes
from pathlib import Path
from statistics import median
import sys
from time import perf_counter, process_time

import numpy as np
import win32api
import win32process

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.benchmark_phase8c3 import error_rate, render
from voice import listener


REFERENCES = (
    "तिमीलाई फुर्सद भए पछि मलाई फोन गर है।",
    "माफ गर्नुहोस्, यो बस अस्पतालसम्म जान्छ?",
    "आज पानी पर्‍यो, त्यसैले हामी बाहिर गएनौँ।",
    "यो कति पर्छ? अर्को रङमा पनि पाइन्छ?",
)
CONFIGURATIONS = (
    ("auto-1", None, 1, True, False),
    ("ne-1", "ne", 1, True, False),
    ("ne-3", "ne", 3, True, False),
    ("ne-5", "ne", 5, True, False),
    ("raw-ne-3", "ne", 3, False, False),
    ("segmented-ne-3", "ne", 3, True, True),
)


def system_usage():
    """Return cumulative busy/total CPU ticks and current system RAM in use."""
    idle, kernel, user = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
    if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
        raise ctypes.WinError()
    def ticks(value):
        return (value.dwHighDateTime << 32) | value.dwLowDateTime
    total = ticks(kernel) + ticks(user)
    memory = win32api.GlobalMemoryStatusEx()
    return total - ticks(idle), total, memory["TotalPhys"] - memory["AvailPhys"]


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    model = listener._load_model()
    scores = {name: [] for name, *_ in CONFIGURATIONS}
    times = {name: [] for name in scores}
    cpu_times = {name: [] for name in scores}
    initial = system_usage()
    maximum_ram = initial[2]
    for index, text in enumerate(REFERENCES, 1):
        speech = listener._whisper_audio(*render("ne", text))
        audio = np.pad(speech, (12_800, 16_000))
        normalized, *_ = listener._prepare_audio(audio)
        spans = listener.get_speech_timestamps(normalized, listener.SPEECH_OPTIONS)
        first = max(0, spans[0]["start"] - 4800)
        last = spans[-1]["end"] + 4800
        for name, code, beam, normalize, segment in CONFIGURATIONS:
            clip = normalized if normalize else audio
            started, cpu_started = perf_counter(), process_time()
            segments, info = model.transcribe(
                clip[first:last], language=code, beam_size=beam, multilingual=code is None,
                condition_on_previous_text=False, temperature=0, vad_filter=segment,
                vad_parameters=listener.SPEECH_OPTIONS if segment else None,
            )
            transcript = " ".join(item.text.strip() for item in segments)
            elapsed, cpu = perf_counter() - started, process_time() - cpu_started
            error = error_rate(text, transcript)
            scores[name].append(error)
            times[name].append(elapsed)
            cpu_times[name].append(cpu)
            maximum_ram = max(maximum_ram, system_usage()[2])
            print(f"{index} | {name} | {info.language} | {error:.0%} | {elapsed:.2f} s | {transcript}", flush=True)
    final = system_usage()
    for name in scores:
        print(f"{name}: median error {median(scores[name]):.0%} · "
              f"wall {median(times[name]):.2f} s · CPU {median(cpu_times[name]):.2f} s", flush=True)
    memory = win32process.GetProcessMemoryInfo(win32process.GetCurrentProcess())
    print(f"Python peak working set {memory['PeakWorkingSetSize'] / 2**20:.0f} MiB · "
          f"system RAM maximum at sample boundaries {maximum_ram / 2**30:.2f} GiB · "
          f"system CPU {(final[0] - initial[0]) / (final[1] - initial[1]):.0%}", flush=True)


if __name__ == "__main__":
    main()
