"""Offline double-talk and Whisper ablations on unseen, deterministic utterances."""

import argparse
import io
import json
import sys
from collections import deque
from contextlib import redirect_stdout
from pathlib import Path
from time import perf_counter, process_time

import numpy as np
from faster_whisper.vad import get_vad_model

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.benchmark_aec3 import memory
from scripts.benchmark_aec3_speech import calibrate, canonical, db_ratio, power
from scripts.benchmark_phase8c3 import error_rate, render
from voice import listener
from voice.duplex_prototype import FRAME, RATE, DuplexFrame, ReferenceTimeline, StreamingVad


CASES = (
    (("en", "Leave the umbrella beside the door.", None),),
    (("ja", "来週の火曜日は空いていますか。", "らいしゅうのかようびはあいていますか。"),),
    (("ne", "कृपया ढोका बन्द गर्नुहोस्।", None),),
    (("en", "I will call you after lunch.", None),),
    (("ja", "鍵を机の上に置きました。", "かぎをつくえのうえにおきました。"),
     ("en", "Can you check the front desk?", None)),
    (("ne", "आज धेरै चिसो छ।", None), ("en", "Could you turn down the fan?", None)),
)
MODES = ("baseline", "early", "adaptive")
NORMAL, EXTENDED = 30, 180


class SpeechPreroll:
    """Cap PCM history and pin plausible opening audio until confirmation or expiry."""

    def __init__(self):
        self.frames = deque(maxlen=EXTENDED)
        self.pinned = None

    def append(self, at, block):
        self.frames.append((at, block.copy()))
        if self.pinned is not None and at + FRAME - self.pinned > EXTENDED * FRAME:
            self.pinned = None

    def mark(self, end):
        if self.pinned is None:
            self.pinned = max(self.frames[0][0], end - NORMAL * FRAME)

    def recover(self, end):
        start = end - NORMAL * FRAME
        if self.pinned is not None:
            start = min(start, self.pinned)
        return tuple((at, block) for at, block in self.frames if at >= start)


def synth(code, text, reading):
    pcm, rate = render(code, reading or text, words_per_minute=155)
    samples = np.trim_zeros(np.frombuffer(pcm, dtype="<i2")).astype(np.float32) / 32768
    return np.interp(np.arange(round(len(samples) * RATE / rate)) * rate / RATE,
                     np.arange(len(samples)), samples).astype(np.float32)


def phrase_for(parts):
    clips = [synth(*part) for part in parts]
    if len(clips) == 1:
        return clips[0], None
    gap = np.zeros(RATE // 4, dtype=np.float32)
    return np.concatenate((clips[0], gap, clips[1])), len(clips[0]) + len(gap) // 2


def fixture(rendered, near, case, overlap, *, gain_step=False):
    rng = np.random.default_rng(4201 + case)
    points = np.arange(len(rendered), dtype=np.float64)
    capture_rate, render_rate = 1.00014, .99988
    lead = 601.5
    far_positions = (points * capture_rate - lead) / render_rate
    reflection_changes = case % 3 != 0
    strength = (.8, .28, .19)[case % 3]

    def reflection(lag):
        return np.interp(far_positions - lag, points, rendered, left=0, right=0).astype(np.float32)

    lag = 95 if case >= len(CASES) else 0
    echo = .53 * reflection(324.5 + lag) - .14 * reflection(775.2) + .22 * reflection(1189.7 - lag)
    if reflection_changes:
        change = int(2.35 * RATE)
        echo[change:] += (.06 if case % 2 else .13) * reflection(1432.8)[change:]
    if gain_step:
        echo[int(2.35 * RATE):] *= 1.65
    onset = (400 + 13 * (case % 3)) * FRAME
    noise = rng.normal(0, .0015 if case % 3 == 0 else .0035, len(echo)).astype(np.float32)
    capture = echo + noise
    if overlap:
        capture[onset:onset + len(near)] += strength * near
    return capture, onset, strength, capture_rate, render_rate, lead


def residual(capture, aligned, weights, start, end):
    return capture[start:end] - np.convolve(aligned[start - len(weights) + 1:end], weights, mode="valid")


def refit(capture, aligned, weights, start, split, end):
    """Validate a limited gain correction and a full refit on disjoint past audio."""
    observed = capture[start:split]
    predicted = observed - residual(capture, aligned, weights, start, split)
    gain = float(predicted @ observed) / max(float(predicted @ predicted), 1e-9)
    old_error = power(residual(capture, aligned, weights, split, end))
    for kind in ("gain", "fir"):
        candidate = weights * np.clip(gain, .5, 2.) if kind == "gain" else calibrate(aligned[start:split], observed)
        updated = .25 * weights + .75 * candidate
        if power(residual(capture, aligned, updated, split, end)) < .85 * old_error:
            return kind, updated
    return None, weights


def run(mode, incoming, rendered, model, onset, speech_length):
    from pywebrtc_audio import EchoCanceller

    capture, _, _, adc_rate, dac_rate, lead = incoming
    aec = EchoCanceller(sample_rate=RATE, num_channels=1)
    timeline = ReferenceTimeline()
    primary, linear = StreamingVad(model), StreamingVad(model)
    aligned, cleaned = np.zeros_like(capture), np.zeros_like(capture)
    history, noise = SpeechPreroll(), deque(maxlen=30)
    weights = None
    last_speech, hot, trigger = 2 * RATE, 0, None
    first_trigger_pin = None
    timings, updates = [], []
    eligible_updates = 0
    cpu_start = process_time()
    for at in range(0, len(capture), FRAME):
        began = perf_counter()
        end = at + FRAME
        jitter = (0, .00065, -.00065, 0)[at // FRAME % 4]
        mic = capture[at:end]
        packet = DuplexFrame(at * adc_rate / RATE + jitter, (at * dac_rate + lead) / RATE - jitter,
                             mic, rendered[at:end], at)
        far = timeline.align(packet, 0)
        if far is None:
            continue
        aligned[at:end] = far
        suppress = aec.process(mic, far)
        if at == 2 * RATE:
            weights = calibrate(aligned[RATE:at], capture[RATE:at])
        if weights is None:
            continue
        block = residual(capture, aligned, weights, at, end)
        cleaned[at:end] = block
        aec_score = primary.feed(suppress)
        linear_score = linear.feed(block) if mode != "baseline" else None
        history.append(at, block)
        level = power(block)
        floor = np.median(noise) if noise else level
        if aec_score is not None:
            strong = aec_score >= .5
            weak = aec_score >= .18
            if linear_score is not None:
                strong |= linear_score >= .55 and aec_score >= .12 and level >= 1.3 * floor
                weak |= linear_score >= .40 and level >= 1.5 * floor
            if aec_score >= .18 or (linear_score is not None and linear_score >= .40):
                last_speech = end
            if weak:
                history.mark(end)
            elif aec_score < .10 and (linear_score is None or linear_score < .30):
                noise.append(level)
            hot = hot + 1 if strong else 0
            if hot >= 2 and trigger is None:
                trigger = end
                opening = history.recover(end)
                first_trigger_pin = opening[0][0] if opening else None
        # AEC3 and residual VAD both have to stay quiet over the full fit and validation window.
        if mode == "adaptive" and at >= 3 * RATE and at % (RATE // 5) == 0 and at - last_speech >= RATE:
            start = at - RATE
            split = at - RATE // 5
            if power(aligned[start:split]) >= 1e-4:
                eligible_updates += 1
                kind, weights = refit(capture, aligned, weights, start, split, at)
                if kind is not None:
                    updates.append((at, kind))
        timings.append((perf_counter() - began) * 1000)

    correct = trigger is not None and onset < trigger <= onset + speech_length
    standard = trigger - NORMAL * FRAME if correct else None
    extended = min(standard, first_trigger_pin) if correct and first_trigger_pin is not None else standard
    return cleaned, dict(trigger=trigger, standard_start=standard, extended_start=extended,
                         p95_ms=round(float(np.percentile(timings, 95)), 3),
                         max_frame_ms=round(max(timings), 3), cpu_seconds=round(process_time() - cpu_start, 3),
                         updates=updates, eligible_updates=eligible_updates)


def asr_metrics(text, expected, parts, milliseconds, detected_language=None):
    return dict(cer=round(error_rate(expected, text), 3),
                opening=canonical(text).startswith(canonical(parts[0][1])[:6]),
                accepted=bool(text), language=detected_language,
                both_scripts=(set(part[0] for part in parts) <= listener._script(text)) if len(parts) > 1 else None,
                decode_ms=round(milliseconds))


def decode(signal, parts, boundary, settings):
    begin = perf_counter()
    expected = " ".join(part[1] for part in parts)
    pcm = (np.clip(signal, -1, .9999695) * 32768).astype("<i2").tobytes()
    if settings == "live":
        with redirect_stdout(io.StringIO()):
            text, code = listener.transcribe_pcm(pcm, RATE, None, live=True)
    else:
        audio = listener._whisper_audio(pcm, RATE)
        model = listener._load_model()
        code = None
        if settings == "gain":
            prepared = listener._prepare_audio(audio)
            if prepared is not None:
                audio = prepared[0]
        if settings == "split" and boundary is not None:
            chunks = np.split(audio, [round(boundary / 3)])
            languages = [p[0] for p in parts]
        else:
            chunks = [audio]
            languages = [parts[0][0] if settings == "force" and len(parts) == 1 else None]
        texts = []
        for part, language in zip(chunks, languages):
            segments, info = model.transcribe(part, language=language, task="transcribe", temperature=0.,
                                              condition_on_previous_text=False, beam_size=3 if settings == "beam" else 1)
            texts.extend(segment.text.strip() for segment in segments)
            code = info.language if len(chunks) == 1 else "+".join(languages)
        text = " ".join(texts)
    return asr_metrics(text, expected, parts, (perf_counter() - begin) * 1000, code)


def stress(rendered, phrases, vad):
    rng = np.random.default_rng(73)
    reference = rng.normal(0, .1, 2 * RATE).astype(np.float32)
    microphone = .8 * reference
    previous = np.zeros(1536, dtype=np.float32)
    previous[0] = .5
    start, split, end = RATE, int(1.8 * RATE), 2 * RATE
    kind, new = refit(microphone, reference, previous, start, split, end)
    print(json.dumps(dict(positive_control=kind, before=power(residual(microphone, reference, previous, split, end)),
                          after=power(residual(microphone, reference, new, split, end)))))
    # A gain step gives the guard an opportunity to act without near-end speech.
    for index, (speech, _) in enumerate(phrases[:3]):
        for overlap in (False, True):
            incoming = fixture(rendered, speech, index, overlap, gain_step=True)
            raw, onset, *_ = incoming
            for mode in ("early", "adaptive"):
                cleaned, result = run(mode, incoming, rendered, vad, onset, len(speech))
                late = slice(onset, onset + len(speech))
                print(json.dumps(dict(case=index, overlap=overlap, mode=mode, **result,
                                      late_echo_reduction_db=db_ratio(power(raw[late]), power(cleaned[late]))
                                      if not overlap else None)))
    # Isolate the buffering behavior under delayed confirmation from acoustic classification.
    for confirm_ms in (250, 850, 1700, 2000):
        ring = SpeechPreroll()
        onset = RATE
        for at in range(0, onset + confirm_ms * RATE // 1000, FRAME):
            ring.append(at, np.full(FRAME, at, dtype=np.float32))
            if at == onset + 5 * FRAME:
                ring.mark(at + FRAME)
        end = onset + confirm_ms * RATE // 1000
        recovered = ring.recover(end)
        assert all(samples[0] == at for at, samples in recovered)
        print(json.dumps(dict(confirmation_ms=confirm_ms, standard_retains_onset=end - NORMAL * FRAME <= onset,
                              pinned_retains_onset=recovered[0][0] <= onset,
                              peak_pcm_bytes=len(ring.frames) * FRAME * 4)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("dsp", "asr", "stress"))
    args = parser.parse_args()
    phrases = [phrase_for(parts) for parts in CASES]
    far = synth("en", "The market opens early on Saturday. Several stalls sell bread and fruit.", None)
    length = (6 * RATE + max(len(p) for p, _ in phrases) + FRAME - 1) // FRAME * FRAME
    far = np.resize(far, length)
    initial, _ = memory()
    vad = get_vad_model().session
    if args.stage == "stress":
        stress(far, phrases, vad)
        return
    rows = []
    for index, ((speech, boundary), parts) in enumerate(zip(phrases, CASES)):
        for variant in ((index, index + len(CASES)) if args.stage == "dsp" else (index,)):
            for overlap in ((False, True) if args.stage == "dsp" else (True,)):
                incoming = fixture(far, speech, variant, overlap)
                raw, onset, strength, *_ = incoming
                for mode in (MODES if args.stage == "dsp" else ("early",)):
                    cleaned, metrics = run(mode, incoming, far, vad, onset, len(speech))
                    if args.stage == "dsp":
                        trigger = metrics.pop("trigger")
                        standard = metrics.pop("standard_start")
                        extended = metrics.pop("extended_start")
                        late = slice(onset, onset + len(speech))
                        metrics.update(mode=mode, case=variant, overlap=overlap, quiet=strength < .5,
                                       false_trigger=trigger is not None and (not overlap or trigger <= onset),
                                       delay_ms=round((trigger - onset) * 1000 / RATE) if overlap and standard is not None else None,
                                       standard_opening=overlap and standard is not None and standard <= onset,
                                       extended_opening=overlap and extended is not None and extended <= onset,
                                       updates_using_speech=sum(at > onset and at - RATE < onset + len(speech)
                                                                for at, _ in metrics["updates"]) if overlap else 0,
                                       late_echo_reduction_db=db_ratio(power(raw[late]), power(cleaned[late])) if not overlap else None)
                        print(json.dumps(metrics), flush=True)
                    else:
                        # Same known time window and speech level isolate recognition from interruption timing.
                        pad = RATE // 4
                        clean = np.pad(speech * strength, (pad, RATE // 2))
                        echo = cleaned[onset - pad:onset + len(speech) + RATE // 2]
                        for label, audio in (("clean", clean), ("echo", echo)):
                            rows.append((index, parts, label, audio, boundary + pad if boundary is not None else None))
    working, peak = memory()
    print(json.dumps(dict(stage=args.stage, peak_delta_mib=round((peak - initial) / 2**20, 2),
                          working_delta_mib=round((working - initial) / 2**20, 2))), flush=True)
    if args.stage == "asr":
        listener._load_model()
        for index, parts, label, audio, boundary in rows:
            variants = ("auto", "beam", "gain", "live", "split" if boundary is not None else "force")
            for settings in variants:
                result = decode(audio, parts, boundary, settings)
                print(json.dumps(dict(case=index, condition=label, settings=settings, **result)), flush=True)


if __name__ == "__main__":
    main()
