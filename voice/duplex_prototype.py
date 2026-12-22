"""Isolated timestamped duplex prototype. The dashboard does not start it."""

from collections import deque
from dataclasses import dataclass
from queue import Empty, Full, Queue
from threading import Event

import numpy as np
import sounddevice as sd

RATE = 48_000
FRAME = RATE // 100


@dataclass(frozen=True)
class DuplexFrame:
    adc_time: float
    dac_time: float
    capture: np.ndarray
    render: np.ndarray
    sample_position: int | None = None


class DuplexTransport:
    """Keep the callback bounded and pass the actual rendered samples to a worker."""

    def __init__(self):
        self.output = Queue(maxsize=32)
        self.frames = Queue(maxsize=32)
        self.fault = Event()
        self.sample_position = 0

    def queue_render(self, mono):
        if mono.shape != (FRAME,):
            raise ValueError("Render must contain 480 mono samples")
        self.output.put_nowait(np.array(mono, dtype=np.float32, copy=True))

    def callback(self, indata, outdata, count, timing, status):
        outdata.fill(0)
        if status or count != FRAME or self.fault.is_set():
            self.fault.set()
            return
        try:
            mono = self.output.get_nowait()
        except Empty:
            pass
        else:
            outdata[:] = mono[:, None]
        try:
            self.frames.put_nowait(DuplexFrame(timing.inputBufferAdcTime, timing.outputBufferDacTime,
                                             indata[:, 0].copy(), outdata[:, 0].copy(),
                                             self.sample_position))
            self.sample_position += FRAME
        except Full:
            self.fault.set()
            outdata.fill(0)

    def stream(self, input_device, output_device):
        """Construct only in a separately approved physical diagnostic."""
        return sd.Stream(device=(input_device, output_device), channels=(1, 2),
                         samplerate=RATE, blocksize=FRAME, dtype="float32", latency="low",
                         callback=self.callback)


class ReferenceTimeline:
    """Align known playback to capture timestamps and reject missing reference."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.render = deque(maxlen=40)
        self.clock_offsets = deque(maxlen=128)
        self.origin = self.position = None
        self.last_adc = self.last_dac = None

    def align(self, frame, delay_samples):
        if not np.isfinite(frame.adc_time) or not np.isfinite(frame.dac_time):
            self.reset()
            return None

        position = frame.sample_position
        if position is None:
            position = 0 if self.position is None else self.position + FRAME
        discontinuity = False
        if self.position is not None:
            adc_step = frame.adc_time - self.last_adc
            dac_step = frame.dac_time - self.last_dac
            maximum_step = 1.8 * FRAME / RATE
            discontinuity = (position != self.position + FRAME
                             or not 0 < adc_step < maximum_step
                             or not 0 < dac_step < maximum_step)
            if discontinuity:
                self.reset()

        if self.origin is None:
            self.origin = frame.dac_time - position / RATE
        self.last_adc, self.last_dac = frame.adc_time, frame.dac_time
        self.position = position
        self.render.append(frame.render)
        self.clock_offsets.append(((frame.adc_time - self.origin) * RATE - position,
                                   (frame.dac_time - self.origin) * RATE - position))
        if discontinuity:
            return None

        offsets = np.asarray(self.clock_offsets)
        drift = np.zeros(2)
        if len(offsets) >= 48:
            # Compare window medians to limit the influence of isolated timestamp jitter.
            window = len(offsets) // 3
            drift = np.median(offsets[-window:], axis=0) - np.median(offsets[:window], axis=0)
            drift /= (len(offsets) - window) * FRAME
            drift = np.clip(drift, -.002, .002)
        distance = np.arange(len(offsets) - 1, -1, -1)[:, None] * FRAME
        adc_offset, dac_offset = np.median(offsets + distance * drift, axis=0)
        start = (adc_offset - dac_offset - delay_samples) / (1 + drift[1])
        stride = (1 + drift[0]) / (1 + drift[1])
        points = np.round(start + np.arange(FRAME) * stride, 7)

        first, last = int(np.floor(points[0])), int(np.ceil(points[-1]))
        oldest = -(len(self.render) - 1) * FRAME
        if first < oldest or last >= FRAME:
            return None
        begin_block, end_block = (first - oldest) // FRAME, (last - oldest) // FRAME
        blocks = [self.render[index] for index in range(begin_block, end_block + 1)]
        samples = blocks[0] if len(blocks) == 1 else np.concatenate(blocks)
        indices = points - (oldest + begin_block * FRAME)
        return np.interp(indices, np.arange(len(samples)), samples).astype(np.float32)


def estimate_echo_delay(capture, reference, max_delay_samples):
    """Estimate additional acoustic delay from time-aligned playback-only PCM."""
    length = len(reference)
    if capture.shape != reference.shape or not 0 <= max_delay_samples < length // 2:
        raise ValueError("Delay search requires equal-length PCM and at least twice the search span")
    # Every candidate uses the same capture samples. Normalize for render level.
    target = capture[max_delay_samples:].astype(np.float64)
    source = reference.astype(np.float64)
    target -= target.mean()
    target_energy = target @ target
    if target_energy < 1e-9:
        return None
    fft_size = 1 << (2 * length - 1).bit_length()
    correlation = np.fft.irfft(np.fft.rfft(source, fft_size)
                               * np.fft.rfft(target[::-1], fft_size), fft_size)
    size = len(target)
    starts = np.arange(max_delay_samples + 1)
    squares = np.concatenate(([0.], np.cumsum(source ** 2)))
    sums = np.concatenate(([0.], np.cumsum(source)))
    energy = squares[starts + size] - squares[starts]
    energy -= (sums[starts + size] - sums[starts]) ** 2 / size
    scores = abs(correlation[size - 1:size + max_delay_samples]) / np.sqrt(
        np.maximum(energy * target_energy, 1e-12))
    peak = int(scores.argmax())
    if scores[peak] < .35:
        return None
    fraction = 0.
    if 0 < peak < max_delay_samples:
        left, center, right = scores[peak - 1:peak + 2]
        curvature = left - 2 * center + right
        if curvature < 0:
            fraction = .5 * (left - right) / curvature
    return max_delay_samples - peak - fraction


class StreamingVad:
    """Stream the already-installed faster-whisper Silero ONNX model."""

    def __init__(self, session):
        self.session = session
        self.reset()

    def reset(self):
        self.hidden = np.zeros((1, 1, 128), dtype=np.float32)
        self.cell = self.hidden.copy()
        self.context = np.zeros((1, 64), dtype=np.float32)
        self.pending = np.empty(0, dtype=np.float32)

    def feed(self, cleaned):
        downsampled = cleaned.reshape(-1, 3).mean(axis=1, dtype=np.float32)
        self.pending = np.concatenate((self.pending, downsampled))
        if len(self.pending) < 512:
            return None
        data = self.pending[:512].reshape(1, 512)
        self.pending = self.pending[512:]
        score, self.hidden, self.cell = self.session.run(
            None, {"input": np.concatenate((self.context, data), axis=1), "h": self.hidden, "c": self.cell},
        )
        self.context = data[:, -64:]
        return float(score.item())


class DuplexDetector:
    """Accept a cleaned capture backend and retain 300 ms of its audio for handoff."""

    def __init__(self, clean, vad, *, delay_samples, reset_cleaner=None):
        self.clean = clean
        self.vad = vad
        self.delay_samples = delay_samples
        self.reset_cleaner = reset_cleaner
        self.reference_ready = False
        self.reference = ReferenceTimeline()
        self.preroll = deque(maxlen=30)
        self.hot = 0
        self.triggered = False

    def feed(self, frame):
        reference = self.reference.align(frame, self.delay_samples)
        if reference is None:
            if self.reference_ready and self.reset_cleaner is not None:
                self.reset_cleaner()
            self.reference_ready = False
            self.preroll.clear()
            self.vad.reset()
            self.hot = 0
            return None
        self.reference_ready = True
        cleaned = self.clean(frame.capture, reference)
        self.preroll.append((frame.adc_time, cleaned))
        score = self.vad.feed(cleaned)
        if score is None or self.triggered:
            return None
        self.hot = self.hot + 1 if score >= .5 else 0
        if self.hot >= 2:
            self.triggered = True
            return tuple(self.preroll)
        return None
