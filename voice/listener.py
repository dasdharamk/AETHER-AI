"""Record one push-to-talk clip and transcribe it locally."""

import msvcrt
import re
import threading
from difflib import SequenceMatcher
from functools import lru_cache
from math import log10
from queue import Empty, Full, Queue
from time import monotonic

import av
import numpy as np
import sounddevice as sd
from faster_whisper import WhisperModel
from faster_whisper.vad import VadOptions, get_speech_timestamps

from core.controller import (
    activity_scope, capture_scope, capture_should_stop, confirm, output as print, publish_audio, require_memory,
    session_closing, transcript_review,
)
from core.intent import LANGUAGES
from voice.meter import QUIET_PEAK_DBFS, measure_block
from voice.model_files import MODEL_DIR, missing_model_files
MAX_SECONDS = 10
WHISPER_SAMPLE_RATE = 16_000
SPEECH_OPTIONS = VadOptions(min_speech_duration_ms=160, min_silence_duration_ms=550, speech_pad_ms=200)
QUIET_SPEECH_OPTIONS = VadOptions(threshold=0.40, min_speech_duration_ms=240,
                                  min_silence_duration_ms=550, speech_pad_ms=200)
REVIEW_SPEECH_OPTIONS = VadOptions(min_speech_duration_ms=96, min_silence_duration_ms=550, speech_pad_ms=200)
QUIET_REVIEW_SPEECH_OPTIONS = VadOptions(threshold=0.40, min_speech_duration_ms=128,
                                         min_silence_duration_ms=550, speech_pad_ms=200)
MICROPHONE_STALL_SECONDS = 1.5
NEPALI_TRANSCRIPTION_PROMPT = "यो नेपाली भाषामा भएको कुराकानी हो। कृपया स्पष्टसँग बोल्नुहोस्।"


def input_devices(selected: int | None = None) -> list[str]:
    """Describe input devices and mark the Windows default used by AETHER."""
    default_input = sd.default.device[0]
    host_apis = sd.query_hostapis()
    return [
        f"{index}: {' '.join(device['name'].split())} "
        f"({host_apis[device['hostapi']]['name']}, {int(device['default_samplerate'])} Hz)"
        f"{' [default]' if index == default_input else ''}"
        f"{' [selected]' if index == selected else ''}"
        for index, device in enumerate(sd.query_devices())
        if device["max_input_channels"] > 0
    ]


def input_device(index: int | None = None):
    device = sd.query_devices(index, kind="input")
    if device["max_input_channels"] < 1:
        raise ValueError("This device has no microphone input.")
    return device


def _dbfs(amplitude: float) -> float:
    return 20 * log10(max(float(amplitude), 1e-5))


@lru_cache(maxsize=1)
def _load_model() -> WhisperModel:
    missing = missing_model_files()
    if missing:
        raise FileNotFoundError(
            f"Local speech model missing files in {MODEL_DIR}: {', '.join(missing)}. "
            "See 'Optional microphone setup' in README.md."
        )
    return WhisperModel(
        str(MODEL_DIR), device="cpu", compute_type="int8", cpu_threads=4, num_workers=1, local_files_only=True,
    )


def model_status() -> str:
    if _load_model.cache_info().currsize:
        return "loaded (CPU INT8)"
    return "model missing" if missing_model_files() else "available, unloaded"


def release_model() -> None:
    """Release the speech model before starting local conversation inference."""
    if _load_model.cache_info().currsize:
        _load_model().model.unload_model()
        _load_model.cache_clear()


def _whisper_audio(pcm: bytes, sample_rate: int) -> np.ndarray:
    """Convert mono signed 16-bit microphone samples to Whisper's input format."""
    samples = np.frombuffer(pcm, dtype=np.int16)
    if sample_rate == WHISPER_SAMPLE_RATE:
        return samples.astype(np.float32) / 32768.0

    frame = av.AudioFrame.from_ndarray(samples.reshape(1, -1), format="s16", layout="mono")
    frame.sample_rate = sample_rate
    resampler = av.AudioResampler(format="flt", layout="mono", rate=WHISPER_SAMPLE_RATE)
    frames = resampler.resample(frame) + resampler.resample(None)
    return np.concatenate([frame.to_ndarray().reshape(-1) for frame in frames])


def _record(device_id: int | None, seconds: int, *, quiet_first: bool = False) -> tuple[bytes, int]:
    device = input_device(device_id)
    sample_rate = int(device["default_samplerate"])
    block_size = max(1, sample_rate // 5)
    chunks = bytearray()
    pending: Queue[bytes] = Queue(maxsize=6)
    overflow = threading.Event()

    def on_audio(samples, frames, time_info, status):
        try:
            if status.input_overflow:
                raise Full
            if frames:
                pending.put_nowait(bytes(samples))
        except Full:
            overflow.set()
            raise sd.CallbackAbort

    print(f"Microphone: {device['name']} ({sample_rate} Hz).")
    if capture_should_stop():
        return b"", sample_rate
    show_waveform = capture_should_stop() is not None
    with capture_scope(), sd.RawInputStream(
        device=device_id, samplerate=sample_rate, blocksize=block_size,
        channels=1, dtype="int16", callback=on_audio,
    ):
        stop_hint = "Space" if capture_should_stop() is None else "Stop mic"
        print(f"Recording. Use {stop_hint} to stop, or wait up to {seconds} seconds.", flush=True)
        if quiet_first:
            print("Stay quiet for the first second.", flush=True)
        remaining = sample_rate * seconds
        last_input = monotonic()
        try:
            while remaining:
                stop_capture = capture_should_stop()
                if stop_capture or (stop_capture is None and msvcrt.kbhit() and msvcrt.getwch() == " "):
                    break
                if overflow.is_set():
                    raise RuntimeError("Microphone input overflowed. Please try again.")
                try:
                    samples = pending.get(timeout=0.1)
                except Empty:
                    if monotonic() - last_input >= MICROPHONE_STALL_SECONDS:
                        raise RuntimeError("The microphone stopped delivering audio. Recheck /mic, then retry.")
                    continue
                last_input = monotonic()
                samples = samples[:remaining * 2]
                frames = len(samples) // 2
                chunks.extend(samples)
                remaining -= frames
                block = np.frombuffer(samples, dtype=np.int16).astype(np.float32) / 32768
                level = _dbfs(np.sqrt(np.mean(block ** 2)))
                if show_waveform:
                    publish_audio(measure_block(block, level, seconds - remaining / sample_rate, seconds, device["name"]))
                else:
                    print(f"\r{remaining / sample_rate:4.1f}s left | Input {level:6.1f} dBFS", end="", flush=True)
                if quiet_first and sample_rate * (seconds - 1) - frames < remaining <= sample_rate * (seconds - 1):
                    print("\nSpeak now at your usual volume.", flush=True)
        finally:
            print()

    return bytes(chunks), sample_rate


def _rms(audio: np.ndarray) -> float:
    return float(np.sqrt(np.mean(audio ** 2)))


def calibrate(device_id: int | None = None) -> None:
    """Measure ambient and voice levels without running speech recognition."""
    pcm, rate = _record(device_id, 4, quiet_first=True)
    audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768
    if audio.size < rate * 2:
        print("Calibration too short. Try /mic test again and wait for both prompts.")
        return
    ambient = _dbfs(_rms(audio[:rate]))
    voice = _dbfs(_rms(audio[rate:]))
    peak = _dbfs(np.max(np.abs(audio[rate:])))
    print(f"Ambient {ambient:.1f} dBFS | Speaking average {voice:.1f} dBFS | Speaking peak {peak:.1f} dBFS")
    if peak >= -1:
        print("Input is near clipping. Lower the Windows microphone input volume.")
    elif peak < -30 or voice - ambient < 8:
        print("Try moving closer, raising the Windows input volume, or choosing a quieter microphone.")
    else:
        print("The speaking level is above the room noise. Try /talk.")


def _prepare_audio(audio: np.ndarray) -> tuple[np.ndarray, float, float] | None:
    # Remove DC and very low-frequency rumble using a 20 ms moving average.
    half_window = WHISPER_SAMPLE_RATE // 100
    padded = np.pad(audio, half_window, mode="edge")
    sums = np.concatenate(([0.0], np.cumsum(padded, dtype=np.float64)))
    width = 2 * half_window + 1
    audio = (audio - (sums[width:] - sums[:-width]) / width).astype(np.float32)
    peak = float(np.max(np.abs(audio)))
    if _dbfs(peak) < QUIET_PEAK_DBFS:
        return None

    frame_size = WHISPER_SAMPLE_RATE // 40
    frames = audio[:audio.size // frame_size * frame_size].reshape(-1, frame_size)
    levels = np.sqrt(np.mean(frames ** 2, axis=1))
    noise_floor = float(np.percentile(levels, 20))
    active_count = min(6, len(levels))
    active = float(np.median(np.partition(levels, -active_count)[-active_count:]))
    contrast = _dbfs(active) - _dbfs(noise_floor)
    if contrast < 4:
        return None

    # Boost modestly while reserving headroom. A single loud peak limits gain.
    gain = min(10.0, 0.08 / max(active, 1e-5), 0.84 / peak)
    return audio * gain, _dbfs(gain), contrast


def listen(language: str | None = None, *, device_id: int | None = None) -> tuple[str, str]:
    """Return the transcript and detected language code for one recording."""
    print(f"Speech recognition language: {language or 'auto'}.")
    pcm, sample_rate = _record(device_id, MAX_SECONDS)
    if session_closing():
        return "", ""
    duration = len(pcm) / (2 * sample_rate)
    if duration < 0.25:
        print("Recording too short. Wait until you finish speaking before pressing Space.")
        return "", ""
    raw = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768
    peak = _dbfs(np.max(np.abs(raw)))
    level = _dbfs(np.sqrt(np.mean(raw ** 2)))
    print(f"Captured {duration:.1f}s | Average {level:.1f} dBFS | Peak {peak:.1f} dBFS")
    if peak < QUIET_PEAK_DBFS:
        print("Silent or very quiet recording. Check /mic or use /mic test to check your input level.")
        return "", ""
    if np.any((raw == -1) | (raw >= 32767 / 32768)):
        print("Input reached full scale. Lower the microphone level if speech sounds distorted.")

    return transcribe_pcm(pcm, sample_rate, language)


def _retry_language(info, preferred, *, exclude=None):
    probabilities = dict(info.all_language_probs or ())
    supported = [(code, score) for code, score in probabilities.items() if code in LANGUAGES and code != exclude]
    if not supported:
        return info.language if info.language in LANGUAGES and info.language != exclude else None
    top = max(probabilities.values())

    def plausible(code, probability):
        # A weak multilingual posterior plus Latin text can promote phonetic
        # guesses to English. Require stronger independent acoustic evidence.
        minimum = .20 if code == "en" and info.language not in LANGUAGES else .16
        if code == preferred and code in {"ja", "ne"} and top <= .25:
            minimum = .08
        return probability >= max(minimum, .45 * top)

    viable = dict((code, score) for code, score in supported if plausible(code, score))
    if not viable:
        return None
    best = max(viable, key=viable.get)
    if viable.get(preferred, 0) >= .9 * viable[best]:
        return preferred
    return best


def _script(text):
    scripts = set()
    if re.search(r"[\u3041-\u30ff\u3400-\u9fff]", text):
        scripts.add("ja")
    if re.search(r"[\u0900-\u097f]", text):
        scripts.add("ne")
    if re.search(r"[a-zA-Z]", text):
        scripts.add("en")
    return scripts


def _usable_segment(segment, speech, trim_start):
    score = getattr(segment, "avg_logprob", 0.0)
    if score < -1.25 or (score < -.85 and getattr(segment, "no_speech_prob", 0) > .6):
        return False
    if getattr(segment, "compression_ratio", 0) > 2.4:
        return False
    if hasattr(segment, "start") and hasattr(segment, "end"):
        start = segment.start * WHISPER_SAMPLE_RATE + trim_start
        end = segment.end * WHISPER_SAMPLE_RATE + trim_start
        edge = .25 * WHISPER_SAMPLE_RATE
        if not any(start < span["end"] + edge and end > span["start"] - edge for span in speech):
            return False
    return True


def _language_windows(speech, start):
    """Allow one additional Auto window when VAD finds a clear clause break."""
    candidates = [
        (right["start"] - left["end"], (left["end"] + right["start"]) // 2)
        for left, right in zip(speech, speech[1:])
        if left["end"] - speech[0]["start"] >= WHISPER_SAMPLE_RATE * .7
        and speech[-1]["end"] - right["start"] >= WHISPER_SAMPLE_RATE * .7
    ]
    gap, midpoint = max(candidates, default=(0, 0))
    if gap < WHISPER_SAMPLE_RATE * .12:
        return "0"
    boundary = (midpoint - start) / WHISPER_SAMPLE_RATE
    return [0.0, boundary, boundary]


def transcribe_pcm(pcm: bytes, sample_rate: int, language: str | None = None, *,
                   live: bool = False, prior_language: str | None = None, should_stop=None,
                   editable_review: bool = False) -> tuple[str, str]:
    """Apply the local speech verifier and Whisper to a bounded in-memory utterance."""
    if len(pcm) < sample_rate * 0.5:
        return "", ""
    prepared = _prepare_audio(_whisper_audio(pcm, sample_rate))
    if prepared is None:
        print("No clear speech above the background. Try /mic test, move closer, or choose another input.")
        return "", ""
    audio, gain_db, contrast = prepared
    print(f"Audio adjustment {gain_db:+.1f} dB | Signal contrast {contrast:.1f} dB")
    speech = get_speech_timestamps(audio, REVIEW_SPEECH_OPTIONS if editable_review else SPEECH_OPTIONS)
    if not speech and gain_db > 3 and contrast >= 8:
        speech = get_speech_timestamps(audio, QUIET_REVIEW_SPEECH_OPTIONS if editable_review else QUIET_SPEECH_OPTIONS)
    if not speech:
        print("No speech detected. Try a quieter room, speak closer, or check your levels with /mic test.")
        return "", ""
    if should_stop is not None and should_stop():
        return "", ""
    # Keep verified speech context around the edges of quiet live utterances.
    padding = WHISPER_SAMPLE_RATE * 3 // 10 if live else 0
    first = max(0, speech[0]["start"] - padding)
    last = speech[-1]["end"] + padding
    audio = audio[first:last]
    windows = _language_windows(speech, first) if language is None else "0"
    boundary = windows[1] if isinstance(windows, list) else None
    print("Transcribing locally…", flush=True)
    require_memory("Whisper")

    def cancelled():
        return should_stop is not None and should_stop()

    with activity_scope("processing"):
        model = _load_model()

        def decode(code, beam_size):
            guidance = {"initial_prompt": NEPALI_TRANSCRIPTION_PROMPT} if language == code == "ne" else {}
            segments, info = model.transcribe(
                audio, language=code, task="transcribe", beam_size=beam_size,
                condition_on_previous_text=False, temperature=0.0,
                multilingual=code is None,
                clip_timestamps=windows if code is None else "0",
                **guidance,
            )
            segments = iter(segments)
            text, scores = [], []
            first_window = second_window = False
            while not cancelled() and (segment := next(segments, None)) is not None:
                if segment.text.strip() and _usable_segment(segment, speech, first):
                    text.append(segment.text.strip())
                    scores.append(getattr(segment, "avg_logprob", 0.0))
                    if boundary is not None and hasattr(segment, "start") and hasattr(segment, "end"):
                        first_window |= segment.start < boundary - .10
                        second_window |= segment.end > boundary + .10
            joined = " ".join(text)
            complete = boundary is None or (first_window and second_window)
            return joined, info, sum(scores) / len(scores) if scores else -float("inf"), complete

        beam_size = 5 if editable_review and language is not None else 1
        text, info, score, complete = decode(language, beam_size)
        original = info
        if language is None:
            print(f"Auto language estimate: {info.language} ({info.language_probability:.0%}).")
        scripts = _script(text) if language is None else set()
        disagreement = False
        # Mixed transcripts keep both scripts. A retry can only replace a weak single-language result.
        script_conflict = bool(scripts and info.language not in scripts)
        suspect = (language is None and info.language in LANGUAGES and len(scripts) <= 1
                   and info.language_probability < .65
                   and (score < -.70 or script_conflict))
        needs_retry = (not text or suspect) if complete else False
        if language is None and info.language not in LANGUAGES:
            needs_retry = True
        if not cancelled() and not session_closing() and needs_retry:
            excluded = info.language if suspect and text else None
            retry = language or _retry_language(info, prior_language, exclude=excluded)
            if retry is not None and (retry != language or beam_size == 1):
                print(f"Retrying verified speech in {retry}.")
                candidate, retried_info, retry_score, retry_complete = decode(retry, 3)
                candidate_scripts = _script(candidate)
                if (candidate and retry_complete and (language is not None or retry in candidate_scripts)
                        and (len(scripts) <= 1 or scripts <= candidate_scripts)
                        and (not suspect or not text or retry_score >= score + .20)):
                    disagreement = (
                        language is None and bool(text) and original.language_probability < .55
                        and bool(scripts & candidate_scripts)
                        and SequenceMatcher(None, text.casefold(), candidate.casefold(), autojunk=False).ratio() < .50
                    )
                    text, info = candidate, retried_info
                    score = retry_score
                    complete = True
                    script_conflict = False
        if not complete or (suspect and script_conflict):
            text = ""
    if text and info.language in LANGUAGES and not cancelled() and not session_closing():
        mixed = boundary is not None and len(_script(text)) > 1
        # A forced retry reports certainty by construction. Keep the original Auto evidence.
        weak_auto = (language is None and original.language_probability < .40 and not mixed)
        if not editable_review and (score < -.90 or weak_auto or disagreement):
            accepted = False
            if transcript_review.get():
                try:
                    accepted = confirm(f"Uncertain speech. Use this transcript? {text!r} [y/N] "
                                       ).strip().casefold() in {"y", "yes"}
                except UnicodeEncodeError:
                    print("This terminal cannot display the candidate transcript.")
            if not accepted or cancelled() or session_closing():
                text = ""
    if cancelled() or session_closing():
        return "", info.language
    if not text:
        prompts = {
            "ja": "音声をはっきり聞き取れませんでした。もう一度お願いします。",
            "ne": "बोली स्पष्ट रूपमा बुझ्न सकिएन। कृपया फेरि भन्नुहोस्।",
        }
        repeat = "I couldn't reliably understand that. Please repeat it."
        try:
            print(prompts.get(language or info.language, repeat))
        except UnicodeEncodeError:
            print(repeat)
    return text, info.language
