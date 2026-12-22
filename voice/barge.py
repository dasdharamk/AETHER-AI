"""Conservative local playback-reference screening for barge-in."""

from collections import deque
from queue import Empty
from threading import Event
from time import monotonic

import numpy as np
import sounddevice as sd

from voice.live import BLOCK_SECONDS

REFERENCE_RATE = 4_000
# MME can deliver contiguous blocks in bursts. Overflow still resets the candidate.
CALLBACK_GAP_LIMIT = .25
MAX_CANDIDATE_SECONDS = .45
MAX_CANDIDATE_BLOCKS = 11


class BargeInputLost(RuntimeError):
    """The buffered interruption can no longer be handed off intact."""


def _reference_samples(pcm, rate):
    samples = np.frombuffer(pcm, dtype=np.int16)
    if not samples.size:
        return np.empty(0, dtype=np.float32)
    indexes = np.arange(samples.size * REFERENCE_RATE // rate) * (rate / REFERENCE_RATE)
    return np.interp(indexes, np.arange(samples.size), samples).astype(np.float32) / 32768


class EchoGate:
    def __init__(self, input_rate):
        self.input_rate = input_rate
        self.leading = deque(maxlen=3)
        self.candidate = deque(maxlen=MAX_CANDIDATE_BLOCKS + self.leading.maxlen)
        self.screened = self.echo_blocks = self.voiced_blocks = self.highest_run = self.gap_resets = 0
        self.echo_resets = self.weak_resets = self.window_resets = 0

    def begin(self, pcm, output_rate, started):
        self.reference = _reference_samples(pcm, output_rate)
        self.started = started
        self.echo_level = 0.0
        self.last = None
        self.clear_candidate()

    def clear_candidate(self):
        self.leading.clear()
        self.candidate.clear()
        self.voiced = 0
        self.weak = 0
        self.candidate_blocks = 0
        self.onset = None

    def _screen(self, pcm, received):
        elapsed = received - self.started
        signal = _reference_samples(pcm, self.input_rate)
        if elapsed < .20 or signal.size < 40 or self.reference.size < signal.size:
            return False, True
        signal -= signal.mean()
        level = float(np.sqrt(np.mean(signal ** 2)))
        center = round((elapsed - BLOCK_SECONDS) * REFERENCE_RATE)
        margin = round(.35 * REFERENCE_RATE)
        low = max(0, center - margin)
        high = min(self.reference.size, center + margin + signal.size)
        reference = self.reference[low:high]
        if reference.size < signal.size:
            return False, True
        sums = np.r_[0, np.cumsum(reference, dtype=np.float64)]
        squares = np.r_[0, np.cumsum(reference ** 2, dtype=np.float64)]
        n = signal.size
        power = squares[n:] - squares[:-n] - (sums[n:] - sums[:-n]) ** 2 / n
        denominator = np.sqrt(np.maximum(power * (level * level * n), 1e-12))
        similarity = min(1.0, float(np.max(np.abs(np.correlate(reference, signal, mode="valid")) / denominator)))
        residual = level * np.sqrt(1.0 - similarity ** 2)
        matched_level = level * similarity
        # A moderate match can come from playback mixed with a louder speaker.
        # Learn the echo floor only from blocks in which the match dominates.
        echo = similarity >= .38 and residual <= 1.15 * matched_level
        if echo:
            self.echo_level = max(self.echo_level * .94, matched_level)
        floor = max(.008, 2.6 * self.echo_level, .15 * float(np.std(reference)))
        return residual >= floor, echo

    def feed(self, pcm, received):
        if self.last is not None and received - self.last > CALLBACK_GAP_LIMIT:
            self.gap_resets += 1
            self.clear_candidate()
        elif self.onset is not None and (received - self.onset > MAX_CANDIDATE_SECONDS
                                         or self.candidate_blocks >= MAX_CANDIDATE_BLOCKS):
            self.window_resets += 1
            self.clear_candidate()
        self.last = received
        audible, echo = self._screen(pcm, received)
        self.screened += 1
        self.echo_blocks += int(echo)
        if audible and not echo:
            if not self.candidate:
                self.onset = received - BLOCK_SECONDS
                self.candidate.extend(self.leading)
                self.leading.clear()
            self.candidate.append(pcm)
            self.candidate_blocks += 1
            self.voiced += 1
            self.weak = 0
            self.voiced_blocks += 1
            self.highest_run = max(self.highest_run, self.voiced)
        elif not echo and self.candidate and self.weak < 2:
            self.candidate.append(pcm)
            self.candidate_blocks += 1
            self.weak += 1
        elif not echo and not self.candidate:
            self.leading.append(pcm)
        else:
            if self.candidate:
                self.echo_resets += int(echo)
                self.weak_resets += int(not echo)
            self.clear_candidate()
        return tuple(self.candidate) if self.voiced >= 7 else ()


class BargeMonitor:
    def __init__(self, device_id, rate, stop):
        self.stop = stop
        self.pending = deque(maxlen=16)
        self.queue_overflowed = Event()
        self.gate = EchoGate(rate)

        def callback(data, frames, _time, status):
            if stop.is_set():
                raise sd.CallbackAbort
            if len(self.pending) == self.pending.maxlen:
                self.queue_overflowed.set()
            if status.input_overflow:
                self.pending.append((None, monotonic()))
            if frames:
                self.pending.append((bytes(data), monotonic()))

        self.stream = sd.RawInputStream(device=device_id, samplerate=rate, channels=1, dtype="int16",
                                        blocksize=round(rate * BLOCK_SECONDS), callback=callback)

    def __enter__(self):
        try:
            self.stream.__enter__()
        except BaseException:
            self.stream.close()
            raise
        return self

    def __exit__(self, *exc):
        self.stream.__exit__(*exc)
        self.pending.clear()

    def begin(self, pcm, rate, now):
        self.pending.clear()
        self.queue_overflowed.clear()
        self.gate.begin(pcm, rate, now)

    def poll(self):
        while self.pending:
            if self.queue_overflowed.is_set():
                self.pending.clear()
                self.queue_overflowed.clear()
                self.gate.clear_candidate()
                break
            block, received = self.pending.popleft()
            if block is None:
                self.gate.clear_candidate()
                continue
            prefix = self.gate.feed(block, received)
            if prefix:
                return prefix
        return ()

    def before_purge(self, purged_at):
        """Keep audio queued after detection and before the speaker stopped."""
        blocks = []
        if self.queue_overflowed.is_set():
            raise BargeInputLost("Microphone input overflowed during interruption.")
        while self.pending and self.pending[0][1] < purged_at:
            block, received = self.pending.popleft()
            if block is None:
                raise BargeInputLost("Microphone input overflowed during interruption.")
            blocks.append(self._screen_tail(block, received))
        return tuple(blocks)

    def _screen_tail(self, block, received):
        return bytes(len(block)) if self.gate._screen(block, received)[1] else block

    def continuation(self, purged_at, timeout):
        """Read from the same device after purge, screening the short speaker tail."""
        deadline = monotonic() + timeout
        while not self.stop.is_set():
            if self.queue_overflowed.is_set():
                raise BargeInputLost("Microphone input overflowed during interruption.")
            if self.pending:
                block, received = self.pending.popleft()
                if block is None:
                    raise BargeInputLost("Microphone input overflowed during interruption.")
                if received < purged_at:
                    continue
                if received <= purged_at + .18:
                    return self._screen_tail(block, received)
                return block
            remaining = deadline - monotonic()
            if remaining <= 0:
                break
            self.stop.wait(min(.005, remaining))
        raise Empty
