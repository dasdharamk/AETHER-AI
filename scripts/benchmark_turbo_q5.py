"""Compare the installed Small model and pinned whisper.cpp Turbo Q5 without audio I/O."""

import argparse
import ctypes as c
import hashlib
import json
import os
import sys
from contextlib import nullcontext
from pathlib import Path
from threading import Event, Thread
from time import monotonic, perf_counter, process_time
from unicodedata import normalize

import numpy as np
import win32api
from faster_whisper.vad import get_vad_model

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.ollama import OllamaProvider
from scripts.benchmark_aec3 import memory
from scripts.benchmark_aec3_speech import db_ratio, power
from scripts.benchmark_double_talk import CASES, fixture, phrase_for, run, stress, synth
from scripts.benchmark_phase8c3 import error_rate
from voice import listener
from voice.duplex_prototype import FRAME, RATE

ROOT = Path(__file__).resolve().parents[1]
ISOLATED = ROOT / ".models/benchmark-whisper-turbo-q5"


def bind(dll, name, returns, *args):
    function = getattr(dll, name)
    function.restype = returns
    function.argtypes = args
    return function


class ContextParams(c.Structure):
    _fields_ = [("use_gpu", c.c_bool), ("flash_attn", c.c_bool), ("gpu_device", c.c_int),
                ("dtw", c.c_bool), ("preset", c.c_int), ("top", c.c_int),
                ("heads_count", c.c_size_t), ("heads", c.c_void_p), ("dtw_memory", c.c_size_t)]


class VadParams(c.Structure):
    _fields_ = [("threshold", c.c_float), ("min_speech", c.c_int), ("min_silence", c.c_int),
                ("max_speech", c.c_float), ("pad", c.c_int), ("overlap", c.c_float)]


class FullParams(c.Structure):
    # C ABI pinned to whisper.cpp v1.9.2/include/whisper.h.
    _fields_ = [
        *((name, c.c_int) for name in ("strategy", "threads", "context", "offset", "duration")),
        *((name, c.c_bool) for name in ("translate", "no_context", "no_timestamps", "single_segment",
                                      "print_special", "print_progress", "print_realtime",
                                      "print_timestamps", "token_timestamps")),
        ("thold_pt", c.c_float), ("thold_ptsum", c.c_float), ("max_len", c.c_int),
        ("split_on_word", c.c_bool), ("max_tokens", c.c_int), ("debug_mode", c.c_bool),
        ("audio_ctx", c.c_int), ("tdrz", c.c_bool), ("regex", c.c_char_p),
        ("prompt", c.c_char_p), ("carry_prompt", c.c_bool), ("prompt_tokens", c.c_void_p),
        ("prompt_count", c.c_int), ("language", c.c_char_p), ("detect_language", c.c_bool),
        ("suppress_blank", c.c_bool), ("suppress_nst", c.c_bool),
        *((name, c.c_float) for name in ("temperature", "max_initial_ts", "length_penalty",
                                        "temperature_inc", "entropy", "logprob", "no_speech")),
        ("best_of", c.c_int), ("beam_size", c.c_int), ("patience", c.c_float),
        *[(f"callback_{i}", c.c_void_p) for i in range(10)],
        ("grammar_rules", c.c_void_p), ("grammar_count", c.c_size_t), ("grammar_start", c.c_size_t),
        ("grammar_penalty", c.c_float), ("vad", c.c_bool), ("vad_model", c.c_char_p),
        ("vad_params", VadParams),
    ]


class Turbo:
    def __init__(self, max_samples):
        # Whisper encoder frames represent 20 ms. Pad the longest benchmark
        # fixture by at least 640 ms before rounding to a graph-friendly size.
        frames = (max_samples + 319) // 320 + 32
        self.audio_context = min(1500, max(192, ((frames + 31) // 32) * 32))

    def __enter__(self):
        path, = (ISOLATED / "runtime").rglob("whisper.dll")
        with os.add_dll_directory(str(path.parent)):
            ggml = c.CDLL(str(path.with_name("ggml.dll")))
            bind(ggml, "ggml_backend_load_all_from_path", None, c.c_char_p)(os.fsencode(path.parent))
            dll = c.CDLL(str(path))
            version = bind(dll, "whisper_version", c.c_char_p)().decode()
            if version != "1.9.2":
                raise RuntimeError(f"Unexpected whisper.cpp ABI version: {version}")
            defaults = bind(dll, "whisper_context_default_params", ContextParams)()
            defaults.use_gpu = False
            init = bind(dll, "whisper_init_from_file_with_params", c.c_void_p, c.c_char_p, ContextParams)
            self.ctx = init(os.fsencode(ISOLATED / "ggml-large-v3-turbo-q5_0.bin"), defaults)
        if not self.ctx:
            raise RuntimeError("Unable to load the pinned Turbo Q5 model")
        self.free = bind(dll, "whisper_free", None, c.c_void_p)
        self.params = bind(dll, "whisper_full_default_params", FullParams, c.c_int)(0)
        self.params.threads = 4
        self.params.language = b"auto"
        self.params.no_context = True
        self.params.print_progress = self.params.print_realtime = self.params.print_timestamps = False
        self.params.suppress_nst = True
        self.params.temperature = 0.
        self.params.temperature_inc = 0.
        self.params.best_of = 1
        self.params.audio_ctx = self.audio_context
        self.full = bind(dll, "whisper_full", c.c_int, c.c_void_p, FullParams, c.POINTER(c.c_float), c.c_int)
        self.num = bind(dll, "whisper_full_n_segments", c.c_int, c.c_void_p)
        self.text = bind(dll, "whisper_full_get_segment_text", c.c_char_p, c.c_void_p, c.c_int)
        self.language_id = bind(dll, "whisper_full_lang_id", c.c_int, c.c_void_p)
        self.language = bind(dll, "whisper_lang_str", c.c_char_p, c.c_int)
        return self

    def __exit__(self, *_):
        self.free(self.ctx)

    def decode(self, audio):
        if self.full(self.ctx, self.params, audio.ctypes.data_as(c.POINTER(c.c_float)), len(audio)):
            raise RuntimeError("whisper_full failed")
        language = self.language(self.language_id(self.ctx))
        parts = [self.text(self.ctx, i) for i in range(self.num(self.ctx))]
        return b" ".join(parts).decode("utf-8", errors="replace").strip(), language.decode() if language else None


class Small:
    def __enter__(self):
        self.model = listener._load_model()
        return self

    def __exit__(self, *_):
        listener._load_model.cache_clear()

    def decode(self, audio):
        chunks, info = self.model.transcribe(audio, language=None, task="transcribe", beam_size=1,
                                             temperature=0., condition_on_previous_text=False)
        return " ".join(chunk.text.strip() for chunk in chunks), info.language


class Words:
    """Use the Windows ICU word iterator, including Japanese dictionary boundaries."""

    def __init__(self):
        dll = c.WinDLL("icu.dll")
        self.open = bind(dll, "ubrk_open", c.c_void_p, c.c_int, c.c_char_p, c.c_void_p,
                         c.c_int32, c.POINTER(c.c_int))
        self.next = bind(dll, "ubrk_next", c.c_int32, c.c_void_p)
        self.rule = bind(dll, "ubrk_getRuleStatus", c.c_int32, c.c_void_p)
        self.close = bind(dll, "ubrk_close", None, c.c_void_p)

    def split(self, text, locale):
        encoded = normalize("NFKC", text).casefold().encode("utf-16-le")
        if not encoded:
            return []
        status = c.c_int()
        data = c.create_string_buffer(encoded)
        iterator = self.open(1, locale.encode(), data, len(encoded) // 2, c.byref(status))
        if not iterator or status.value > 0:
            raise RuntimeError(f"ICU word iterator failed: {status.value}")
        words, start = [], 0
        try:
            while (end := self.next(iterator)) >= 0:
                if self.rule(iterator) >= 100:
                    words.append(encoded[2 * start:2 * end].decode("utf-16-le"))
                start = end
        finally:
            self.close(iterator)
        return words


def edit_distance(expected, actual):
    row = list(range(len(actual) + 1))
    for i, wanted in enumerate(expected, 1):
        next_row = [i]
        for j, found in enumerate(actual, 1):
            next_row.append(min(next_row[-1] + 1, row[j] + 1, row[j - 1] + (wanted != found)))
        row = next_row
    return row[-1]


def render_fixtures():
    phrases = [phrase_for(parts) for parts in CASES]
    render = synth("en", "The community center opens at seven. The first meeting is upstairs.", None)
    length = (6 * RATE + max(len(pcm) for pcm, _ in phrases) + FRAME - 1) // FRAME * FRAME
    return np.resize(render, length), phrases


def audio_fixtures():
    model = get_vad_model().session
    render, phrases = render_fixtures()
    for index, (parts, (speech, _)) in enumerate(zip(CASES, phrases)):
        incoming = fixture(render, speech, index, True)
        _, onset, strength, *_ = incoming
        cleaned, _ = run("early", incoming, render, model, onset, len(speech))
        pad = RATE // 4
        clean = np.pad(strength * speech, (pad, RATE // 2))
        noise = np.random.default_rng(71 + index).normal(0, .005, len(clean)).astype(np.float32)
        for name, signal in (("clean", clean), ("noisy", clean + noise),
                             ("overlap", cleaned[onset - pad:onset + len(speech) + RATE // 2])):
            pcm = (np.clip(signal, -1, .9999695) * 32768).astype("<i2")
            audio = np.ascontiguousarray(listener._whisper_audio(pcm.tobytes(), RATE), dtype=np.float32)
            yield index, parts, name, audio


def detector_benchmark():
    render, phrases = render_fixtures()
    vad = get_vad_model().session
    for index, (speech, _) in enumerate(phrases):
        for overlap in (False, True):
            incoming = fixture(render, speech, index, overlap)
            raw, onset, *_ = incoming
            for mode in ("baseline", "early", "adaptive"):
                cleaned, row = run(mode, incoming, render, vad, onset, len(speech))
                trigger = row["trigger"]
                region = slice(onset, onset + len(speech))
                row.update(mode=mode, case=index, overlap=overlap, quiet=index % 3 != 0,
                           delay_ms=round((trigger - onset) * 1000 / RATE)
                           if overlap and row["standard_start"] is not None else None,
                           false_trigger=trigger is not None and (not overlap or trigger <= onset),
                           echo_reduction_db=db_ratio(power(raw[region]), power(cleaned[region]))
                           if not overlap else None,
                           update_window_contains_speech=sum(at > onset and at - RATE < region.stop
                                                             for at, _ in row["updates"]) if overlap else 0)
                print(json.dumps(row), flush=True)
    stress(render, phrases, vad)


class OllamaLoad:
    def __enter__(self):
        self.stop, self.ready = Event(), Event()
        self.windows, self.chunks = [], []
        self.error = None
        self.thread = Thread(target=self.generate, daemon=True)
        self.thread.start()
        if not self.ready.wait(45) or self.error:
            self.__exit__()
            raise RuntimeError(f"Ollama did not generate: {self.error}")
        return self

    def generate(self):
        provider = OllamaProvider(timeout=45)
        try:
            request = 0
            while not self.stop.is_set():
                chunks = []
                self.windows.append(chunks)
                request += 1
                prompt = f"Write a detailed numbered explanation of how a bicycle works, example {request}."
                for chunk in provider.stream([{"role": "user", "content": prompt}], self.stop, warm=True):
                    if chunk.strip():
                        chunks.append(monotonic())
                        self.chunks.append(chunks[-1])
                        self.ready.set()
        except Exception as error:
            self.error = str(error)
            self.ready.set()

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join(5)


def availability():
    return round(win32api.GlobalMemoryStatusEx()["AvailPhys"] / 2**20, 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", choices=("small", "turbo", "detector"))
    parser.add_argument("--ollama", action="store_true")
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    if args.model == "detector":
        detector_benchmark()
        return
    initial, _ = memory()
    fixtures = list(audio_fixtures())
    words = Words()
    timings = []
    with (OllamaLoad() if args.ollama else nullcontext()) as load:
        initial_available = availability()
        start, cpu_start, load_begin = perf_counter(), process_time(), monotonic()
        with (Turbo(max(len(fixture[-1]) for fixture in fixtures)) if args.model == "turbo" else Small()) as recognizer:
            loaded = dict(load_ms=round((perf_counter() - start) * 1000),
                          load_cpu_seconds=round(process_time() - cpu_start, 3),
                          available_at_start_mib=initial_available)
            if args.model == "turbo":
                loaded["audio_context_frames"] = recognizer.audio_context
            intervals = []
            for order, (index, parts, condition, audio) in enumerate(fixtures[:2] if args.smoke else fixtures):
                before, cpu = monotonic(), process_time()
                text, detected = recognizer.decode(audio)
                end = monotonic()
                elapsed_cpu = process_time() - cpu
                intervals.append((before, end))
                expected = " ".join(part[1] for part in parts)
                locale = parts[0][0]
                want, got = words.split(expected, locale), words.split(text, locale)
                timings.append(dict(case=index, languages=[part[0] for part in parts], condition=condition,
                                    fixture_sha256=hashlib.sha256(audio).hexdigest(), cold=order == 0,
                                    decode_ms=round((end - before) * 1000), cpu_seconds=round(elapsed_cpu, 3),
                                    cer=round(error_rate(expected, text), 3),
                                    wer=round(edit_distance(want, got) / len(want), 3),
                                    opening=bool(got) and want[0] == got[0], detected=detected,
                                    both_scripts=({p[0] for p in parts} <= listener._script(text)) if len(parts) > 1 else None,
                                    available_ram_mib=availability()))
                if order == 0 or (order + 1) % 6 == 0:
                    print(f"{args.model}: scored {order + 1} fixtures, last decode {(end-before):.2f}s",
                          file=sys.stderr, flush=True)
            _, peak = memory()
        if load:
            load.__exit__()
            if load.error:
                raise RuntimeError(f"Ollama benchmark workload failed: {load.error}")
            for row, (before, end) in zip(timings, intervals):
                seconds = sum(max(0., min(end, w[-1]) - max(before, w[0])) for w in load.windows if len(w) >= 2)
                row["ollama_stream_coverage"] = round(seconds / (end - before), 3)
                row["ollama_chunks"] = sum(before <= at <= end for at in load.chunks)
            loaded["ollama_chunks"] = len(load.chunks)
            loaded["ollama_chunks_during_load"] = sum(load_begin <= at < intervals[0][0] for at in load.chunks)
    print(json.dumps(dict(model=args.model, ollama=args.ollama, peak_process_mib=round(peak / 2**20, 1),
                          peak_delta_mib=round((peak - initial) / 2**20, 1), cases=timings, **loaded)))


if __name__ == "__main__":
    main()
