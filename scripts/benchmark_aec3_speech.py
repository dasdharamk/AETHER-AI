"""Evaluate speech-preserving echo cancellation on in-memory multilingual fixtures."""

import argparse
import io
import json
import sys
from contextlib import redirect_stdout
from pathlib import Path
from time import perf_counter, process_time
from unicodedata import category, normalize

import numpy as np
from faster_whisper.vad import get_vad_model

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.benchmark_aec3 import memory
from scripts.benchmark_phase8c3 import error_rate, render
from voice import listener
from voice.duplex_prototype import FRAME, RATE, DuplexFrame, ReferenceTimeline, StreamingVad


UTTERANCES = (
    (("en", "Please close the window before dinner."),),
    (("en", "Could you tell me what time the train leaves?"),),
    (("ja", "明日は何時に駅で会いますか。"),),
    (("ja", "昨日、図書館で本を借りました。"),),
    (("ne", "मलाई एक गिलास पानी दिनुहोस्।"),),
    (("ne", "रेल कति बजे छुट्छ?"),),
    (("ja", "今朝は雨でした。"), ("en", "Please send me the meeting notes.")),
    (("ne", "आज मौसम राम्रो छ।"), ("en", "What time does the train leave?")),
)
ONSET = 3 * RATE
MODES = ("raw", "aec3", "blend", "filter", "hybrid")
JAPANESE_INPUT = {
    "明日は何時に駅で会いますか。": "あしたはなんじにえきであいますか。",
    "昨日、図書館で本を借りました。": "きのう、としょかんでほんをかりました。",
    "今朝は雨でした。": "けさはあめでした。",
}


def spoken(parts):
    blocks = []
    for code, text in parts:
        pcm, rate = render(code, JAPANESE_INPUT.get(text, text))
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
        samples = np.trim_zeros(samples)
        at = np.arange(round(len(samples) * RATE / rate)) * rate / RATE
        blocks.append(np.interp(at, np.arange(len(samples)), samples).astype(np.float32))
    silence = np.zeros(RATE // 5, dtype=np.float32)
    return np.concatenate([block for i, sample in enumerate(blocks)
                           for block in ((silence, sample) if i else (sample,))])


def fixture(playback, phrase, index, echo_only=False):
    rng = np.random.default_rng(831 + index)
    quiet = bool(index % 2)
    moving = index in (3, 7)
    positions = np.arange(len(playback))
    adc_scale, dac_scale = 1.00018, .99987
    lead = 582.25
    playback_positions = (positions * adc_scale - lead) / dac_scale
    echo = np.zeros(len(playback), dtype=np.float32)
    for lag, gain in ((362.4, .53), (885.2, -.16), (1297.8, .24)):
        echo += gain * np.interp(playback_positions - lag, positions, playback, left=0, right=0)
    if moving:
        change_at = ONSET - RATE // 4
        shifted = .25 * np.interp(playback_positions - 1650, positions, playback, left=0, right=0)
        echo[change_at:] += shifted[change_at:]
    near = np.zeros_like(echo)
    if not echo_only:
        near[ONSET:ONSET + len(phrase)] = phrase * (.2 if quiet else .7)
    noise = rng.normal(0, .003 if quiet else .001, len(echo)).astype(np.float32)
    capture = near + echo + noise
    return near, capture, lead, adc_scale, dac_scale


def calibrate(rendered, capture, taps=1536):
    """Fit an FIR after playback starts, then freeze it through possible double-talk."""
    size = 4096
    starts = range(0, len(rendered) - size + 1, size // 2)
    window = np.hanning(size)
    far = np.stack([rendered[i:i + size] * window for i in starts])
    microphone = np.stack([capture[i:i + size] * window for i in starts])
    far = np.fft.rfft(far, axis=1)
    microphone = np.fft.rfft(microphone, axis=1)
    power = np.sum(abs(far) ** 2, axis=0)
    cross = np.sum(far.conj() * microphone, axis=0)
    weights = np.fft.irfft(cross / (power + max(power.max() * 1e-6, 1e-10)))[:taps]
    return weights.astype(np.float32)


def power(signal):
    return float(np.mean(np.square(signal, dtype=np.float64)))


def db_ratio(num, denom):
    return round(10 * np.log10(max(num, 1e-12) / max(denom, 1e-12)), 2)


def paired_speech_alignment(target, incremental, search=960):
    """Measure speech transfer after accounting for the cleaner's sample delay."""
    window = target[search:-search]
    size = 1 << (len(incremental) + len(window) - 1).bit_length()
    cross = np.fft.irfft(np.fft.rfft(incremental, size) * np.fft.rfft(window[::-1], size), size)
    scores = cross[len(window) - 1:len(window) + 2 * search]
    start = int(np.argmax(abs(scores)))
    aligned = incremental[start:start + len(window)]
    signal_power = power(window)
    gain = float(window @ aligned) / max(float(window @ window), 1e-12)
    return dict(speech_transfer_lag_samples=start - search,
                lag_adjusted_gain_db=db_ratio(gain ** 2, 1.),
                lag_adjusted_error_db=db_ratio(power(aligned - window), signal_power))


def canonical(text):
    return "".join(c for c in normalize("NFKC", text).casefold() if category(c)[0] in "LMN")


def decode(signal, parts, *, gain=False):
    # Benchmark a bounded recognizer-only level adjustment. The detector still sees its original signal.
    if gain:
        level = np.percentile(abs(signal), 98)
        signal = signal * np.clip(.25 / max(level, 1e-6), .5, 4.)
    pcm = (np.clip(signal, -1, .9999695) * 32768).astype("<i2").tobytes()
    started = perf_counter()
    with redirect_stdout(io.StringIO()) as trace:
        text, _ = listener.transcribe_pcm(pcm, RATE, parts[0][0] if len(parts) == 1 else None, live=True)
    first = canonical(parts[0][1])
    opening_length = min(len(first), 8 if parts[0][0] != "ja" else 4)
    return dict(cer=round(error_rate(" ".join(text for _, text in parts), text), 3),
                opening=canonical(text).startswith(first[:opening_length]), accepted=bool(text),
                entered_whisper="Transcribing locally" in trace.getvalue(),
                mixed_scripts_retained=set(code for code, _ in parts) <= listener._script(text) if len(parts) > 1 else None,
                decode_ms=round((perf_counter() - started) * 1000))


def evaluate(mode, playback, phrase, parts, index, model, *, echo_only=False):
    near, raw, lead, adc_scale, dac_scale = fixture(playback, phrase, index, echo_only)
    aligned, detected, recognition = (np.zeros_like(raw) for _ in range(3))
    timeline = ReferenceTimeline()
    vad = StreamingVad(model)
    canceller = None
    if mode in ("aec3", "blend", "hybrid"):
        from pywebrtc_audio import EchoCanceller
        canceller = EchoCanceller(sample_rate=RATE, num_channels=1)
    uses_filter = mode in ("filter", "hybrid")
    weights = None
    hot = 0
    trigger = None
    timing = []
    calibration_ms = None
    cpu_start = process_time()
    for at in range(0, len(raw), FRAME):
        began = perf_counter()
        stop = at + FRAME
        current = raw[at:stop]
        jitter = (0., .0008, -.0008, 0.)[at // FRAME % 4]
        packet = DuplexFrame(at * adc_scale / RATE + jitter, (at * dac_scale + lead) / RATE - jitter,
                             current, playback[at:stop], at)
        reference = timeline.align(packet, 0)
        if reference is not None:
            aligned[at:stop] = reference
            if uses_filter and at == 2 * RATE:
                calibration_start = perf_counter()
                weights = calibrate(aligned[RATE:at], raw[RATE:at])
                calibration_ms = round((perf_counter() - calibration_start) * 1000, 3)
            cleaned = canceller.process(current, reference) if canceller is not None else current
            if mode == "blend":
                cleaned = .7 * cleaned + .3 * current
            linear = cleaned
            if weights is not None:
                history = aligned[at - len(weights) + 1:stop]
                linear = current - np.convolve(history, weights, mode="valid")
            detected[at:stop] = linear if mode == "filter" else cleaned
            recognition[at:stop] = linear
            # All modes start scoring after the same two-second startup interval.
            if at >= 2 * RATE:
                score = vad.feed(detected[at:stop])
                if score is not None:
                    hot = hot + 1 if score >= .5 else 0
                    if hot == 2 and trigger is None:
                        trigger = stop
        timing.append((perf_counter() - began) * 1000)
    cpu = process_time() - cpu_start
    warm = slice(2 * RATE, ONSET - RATE // 4)
    region = slice(ONSET, ONSET + len(phrase))
    false_trigger = trigger is not None and (echo_only or trigger <= ONSET)
    correct = not echo_only and trigger is not None and not false_trigger and trigger <= region.stop
    result = dict(index=index, language="+".join(code for code, _ in parts), quiet=bool(index % 2),
                  changed_path=index in (3, 7), echo_only=echo_only, false_trigger=false_trigger,
                  missed=not echo_only and not correct, onset_ms=round((trigger - ONSET) * 1000 / RATE) if correct else None,
                  echo_reduction_db=db_ratio(power(raw[warm]), power(detected[warm])),
                  decoder_echo_reduction_db=db_ratio(power(raw[warm]), power(recognition[warm])),
                  p95_ms=round(float(np.percentile(timing, 95)), 3), cpu_seconds=round(cpu, 3),
                  calibration_ms=calibration_ms)
    if echo_only:
        late = slice(ONSET, ONSET + len(phrase))
        result["late_echo_reduction_db"] = db_ratio(power(raw[late]), power(detected[late]))
    if not echo_only:
        target = near[region]
        signal = recognition[region]
        projected_gain = float(target @ signal) / max(float(target @ target), 1e-12)
        result.update(raw_speech_snr_db=db_ratio(power(target), power(raw[region] - target)),
                      clean_speech_snr_db=db_ratio(power(target), power(signal - target)),
                      speech_gain_db=db_ratio(projected_gain ** 2, 1.),
                      aligned_render_rms_db=db_ratio(power(aligned[region]), 1.))
    return result, recognition, trigger if correct else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=(*MODES, "clean"))
    parser.add_argument("--lag-only", action="store_true", help="Measure paired speech transfer without decoding")
    args = parser.parse_args()
    if args.lag_only and args.mode == "clean":
        parser.error("--lag-only needs an echo processing mode")
    sys.stdout.reconfigure(encoding="utf-8")
    phrases = [spoken(parts) for parts in UTTERANCES]
    render_signal = spoken((("en", "A bicycle moves when the rider turns the pedals. "
                                   "The chain carries motion to the back wheel."),))
    samples = (ONSET + max(map(len, phrases)) + RATE + FRAME - 1) // FRAME * FRAME
    playback = np.resize(render_signal, samples)
    baseline, _ = memory()
    model = get_vad_model().session
    reports = []
    for index, (parts, phrase) in enumerate(zip(UTTERANCES, phrases)):
        if args.mode == "clean":
            clip = np.pad(phrase, (RATE // 4, RATE // 2))
            reports.append((dict(index=index, language="+".join(code for code, _ in parts)), clip, None))
            continue
        for echo_only in (True, False):
            result, cleaned, trigger = evaluate(args.mode, playback, phrase, parts, index, model, echo_only=echo_only)
            if echo_only:
                echo_baseline = cleaned
                reports.append((result, None, None))
            else:
                region = slice(ONSET, ONSET + len(phrase))
                target = phrase * (.2 if index % 2 else .7)
                incremental = cleaned[region] - echo_baseline[region]
                if args.lag_only:
                    print(json.dumps(dict(index=index, **paired_speech_alignment(target, incremental))))
                    continue
                gain = float(target @ incremental) / max(float(target @ target), 1e-12)
                result.update(incremental_speech_gain_db=db_ratio(gain ** 2, 1.),
                              incremental_speech_error_db=db_ratio(power(incremental - target), power(target)))
                # Also decode a scripted-onset clip after a miss so detection and recognition are separable.
                start = trigger - 30 * FRAME if trigger else ONSET - 30 * FRAME
                end = ONSET + len(phrase) + RATE // 2
                result.update(prefix_300ms_retains_onset=bool(trigger and start <= ONSET),
                              prefix_150ms_retains_onset=bool(trigger and trigger - 15 * FRAME <= ONSET),
                              scripted_decode_window=trigger is None)
                reports.append((result, cleaned[start:end], cleaned[trigger - 15 * FRAME:end] if trigger else None))
    if args.lag_only:
        return
    current, peak = memory()
    print(json.dumps(dict(mode=args.mode, dsp_peak_delta_mib=round((peak - baseline) / 2**20, 2),
                          dsp_working_delta_mib=round((current - baseline) / 2**20, 2))), flush=True)
    for result, clip, short in reports:
        if clip is not None:
            parts = UTTERANCES[result["index"]]
            result["recognition"] = decode(clip, parts)
            if args.mode in ("aec3", "hybrid") and result["index"] % 2 == 0:
                result["gain_ablation"] = decode(clip, parts, gain=True)
                if short is not None:
                    result["short_preroll_ablation"] = decode(short, parts)
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
