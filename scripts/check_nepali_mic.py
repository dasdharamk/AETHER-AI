"""Record opt-in Nepali microphone samples and compare local recognizers."""

import argparse
from pathlib import Path
from statistics import median
import sys
from time import perf_counter
from unittest.mock import patch
import wave

import numpy as np

from scripts.benchmark_phase8c3 import error_rate
from scripts.benchmark_turbo_q5 import Turbo
from voice import listener
from voice.model_files import MODEL_DIR


PHRASES = {
    "greeting": "नमस्ते, तपाईंलाई कस्तो छ?",
    "walking": "बिहान नियमित हिँड्दा के फाइदा हुन्छ?",
    "bus": "माफ गर्नुहोस्, यो बस अस्पतालसम्म जान्छ?",
    "rain": "आज पानी पर्‍यो, त्यसैले हामी बाहिर गएनौँ।",
}
RECORD_SECONDS = 7


def record(folder, device):
    folder.mkdir(parents=True, exist_ok=True)
    for name, phrase in PHRASES.items():
        path = folder / f"{name}.wav"
        if path.exists():
            print(f"Keeping {path.name}.")
            continue
        print(f"\n{phrase}")
        input("Press Enter to start. Wait one second after Recording appears, then speak once and wait. ")
        pcm, rate = listener._record(device, RECORD_SECONDS)
        if len(pcm) != rate * RECORD_SECONDS * 2:
            print(f"Incomplete capture. Run record again to retry {name}.wav.")
            return 1
        with path.open("xb") as output, wave.open(output, "wb") as clip:
            clip.setparams((1, 2, rate, 0, "NONE", "not compressed"))
            clip.writeframes(pcm)
        print(f"Saved {path.name}.")
    return 0


def load_samples(folder):
    for name, phrase in PHRASES.items():
        with wave.open(str(folder / f"{name}.wav"), "rb") as clip:
            if clip.getnchannels() != 1 or clip.getsampwidth() != 2:
                raise ValueError(f"{name}.wav must be 16-bit mono PCM.")
            rate = clip.getframerate()
            pcm = clip.readframes(clip.getnframes())
        yield name, phrase, pcm, rate


def inspect_audio(pcm, rate):
    raw = np.frombuffer(pcm, dtype=np.int16)
    if not len(raw):
        raise ValueError("Cannot benchmark an empty recording.")
    full_scale = np.count_nonzero((raw == -32768) | (raw == 32767))
    audio = listener._whisper_audio(pcm, rate)
    sample_rate = listener.WHISPER_SAMPLE_RATE
    loudest = listener._dbfs(np.max(np.abs(raw.astype(np.float32))) / 32768)
    prepared = listener._prepare_audio(audio)
    print(f"  duration {len(raw) / rate:.2f}s | peak {loudest:.1f} dBFS | full-scale samples {full_scale}")
    if prepared is None:
        print("  Audio level or speech contrast too low for preparation.")
        return audio
    audio, _, _ = prepared
    spans = listener.get_speech_timestamps(audio, listener.SPEECH_OPTIONS) or listener.get_speech_timestamps(
        audio, listener.QUIET_SPEECH_OPTIONS,
    )
    if not spans:
        print("  VAD found no speech boundaries.")
        return audio
    start, end = spans[0]["start"], spans[-1]["end"]
    print(f"  audio outside padded VAD: {(start / sample_rate):.2f}s leading, "
          f"{(len(audio) - end) / sample_rate:.2f}s trailing")
    padding = int(.3 * sample_rate)
    return np.ascontiguousarray(audio[max(0, start - padding):end + padding])


def benchmark(folder, *, small_only):
    samples = list(load_samples(folder))
    scores = {}

    def measure(label, phrase, decode):
        started = perf_counter()
        text, language = decode()
        elapsed = perf_counter() - started
        error = error_rate(phrase, text)
        scores.setdefault(label, []).append((error, elapsed))
        print(f"  {label}: {error:.0%} CER, {elapsed:.2f}s, [{language}] {text}", flush=True)

    clips = []
    try:
        started = perf_counter()
        listener._load_model()
        print(f"Small model load: {perf_counter() - started:.2f}s")
        for name, phrase, pcm, rate in samples:
            print(f"\n{name}: {phrase}")
            clips.append((name, phrase, inspect_audio(pcm, rate)))
            measure("Small dashboard baseline", phrase, lambda: listener.transcribe_pcm(pcm, rate, "ne"))
            measure("Small with extra speech context", phrase,
                    lambda: listener.transcribe_pcm(pcm, rate, "ne", live=True))
            with patch.object(listener, "NEPALI_TRANSCRIPTION_PROMPT", ""):
                measure("Small without Nepali prompt", phrase, lambda: listener.transcribe_pcm(pcm, rate, "ne"))
    finally:
        listener.release_model()

    if not small_only:
        started = perf_counter()
        with Turbo(max(len(audio) for _, _, audio in clips)) as recognizer:
            recognizer.params.language = b"ne"
            recognizer.params.audio_ctx = 0
            print(f"\nTurbo Q5 model load: {perf_counter() - started:.2f}s")
            for name, phrase, audio in clips:
                print(name)
                measure("Turbo Q5, forced Nepali", phrase, lambda: recognizer.decode(audio))

    print("\nMedian character error rate and decode time")
    for label, results in scores.items():
        errors, timings = zip(*results)
        print(f"  {label}: {median(errors):.0%}, {median(timings):.2f}s")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("record", "benchmark"))
    parser.add_argument("--folder", type=Path, default=MODEL_DIR.parent / "nepali-mic-check")
    parser.add_argument("--device", type=int, help="Use the same input device index as the dashboard.")
    parser.add_argument("--small-only", action="store_true", help="Skip the optional installed Turbo model.")
    args = parser.parse_args()
    if args.mode == "record":
        return record(args.folder, args.device)
    benchmark(args.folder, small_only=args.small_only)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
