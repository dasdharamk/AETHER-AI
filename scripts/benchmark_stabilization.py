"""Compare the verified pre-stabilization checkpoint on fresh local speech samples."""

import io
import statistics
import sys
from contextlib import redirect_stdout
from pathlib import Path
from time import perf_counter
from types import ModuleType
from zipfile import ZipFile

import numpy as np
import win32process

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.benchmark_phase8c3 import error_rate, render
from voice import listener

CASES = (
    ("English A", (("en", "I left my blue umbrella beside the office door."),)),
    ("English B", (("en", "She go to the store yesterday and buy some bread."),)),
    ("Nepali A", (("ne", "म आज बिहान बजार गएँ।"),)),
    ("Nepali B", (("ne", "कृपया झ्याल बन्द गर्नुहोस्।"),)),
    ("Japanese formal", (("ja", "あすの かいぎは ごご にじに はじまります。"),)),
    ("Japanese learner", (("ja", "わたしは きのう ほんを よむしました。"),)),
    ("Japanese–English", (("ja", "すこし まって ください。"), ("en", "I need to find my keys."))),
    ("Nepali–English", (("ne", "एक छिन पर्खनुहोस्।"), ("en", "I need to find my keys."))),
)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    archived = ModuleType("voice.pre_stabilization_listener")
    with ZipFile(ROOT / "checkpoints/aether-phase-8c3-pre-stabilization.zip") as archive:
        source = archive.read("voice/listener.py")
    exec(compile(source, "checkpoint/voice/listener.py", "exec"), archived.__dict__)
    # A single warm CPU model keeps latency comparable and avoids loading two copies.
    archived._load_model = listener._load_model
    listener._load_model()
    timings = {"before": [], "after": [], "explicit": []}
    previous = {"before": None, "after": None, "explicit": None}
    silence = np.zeros(10_400, dtype=np.float32)
    for name, phrases in CASES:
        clips = [listener._whisper_audio(*render(code, text)) for code, text in phrases]
        audio = np.concatenate([silence, *[np.concatenate((clip, silence)) for clip in clips]])
        pcm = (np.clip(audio, -.999, .999) * 32768).astype("<i2").tobytes()
        reference = " ".join(text for _, text in phrases)
        checks = [("before", archived, None), ("after", listener, None)]
        if len(phrases) == 1:
            checks.append(("explicit", listener, phrases[0][0]))
        for label, module, language in checks:
            started = perf_counter()
            with redirect_stdout(io.StringIO()):
                text, detected = module.transcribe_pcm(pcm, 16_000, language, live=True,
                                                       prior_language=previous[label])
            elapsed = perf_counter() - started
            timings[label].append(elapsed)
            if text and detected in ("en", "ne", "ja"):
                previous[label] = detected
            print(f"{name} | {label} | {detected or '-'} | {error_rate(reference, text):.0%} | "
                  f"{elapsed:.2f}s | {text}", flush=True)
    for label, values in timings.items():
        print(f"{label} median: {statistics.median(values):.2f}s", flush=True)
    usage = win32process.GetProcessMemoryInfo(win32process.GetCurrentProcess())
    print(f"Peak working set: {usage['PeakWorkingSetSize'] / 2**20:.0f} MiB", flush=True)


if __name__ == "__main__":
    main()
