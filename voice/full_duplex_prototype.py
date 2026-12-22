"""Phase 8C.3C frame-in/utterance-out prototype. No device or dashboard entry point."""

from collections import deque
from dataclasses import dataclass

import numpy as np

from scripts.benchmark_aec3_speech import calibrate, power
from scripts.benchmark_double_talk import SpeechPreroll
from voice.duplex_prototype import FRAME, RATE, ReferenceTimeline, StreamingVad

CALIBRATION_FRAMES = 100
ENDPOINT_FRAMES = 70
MAX_UTTERANCE_FRAMES = 800


@dataclass(frozen=True)
class Utterance:
    start: int
    end: int
    pcm: bytes
    limit_reached: bool


class FullDuplexTurn:
    """Process one armed turn. The caller owns playback and the transcription worker."""

    def __init__(self, session, cancel_playback, *, delay_samples=0):
        self.reference = ReferenceTimeline()
        self.primary = StreamingVad(session)
        self.residual_vad = StreamingVad(session)
        self.cancel_playback = cancel_playback
        self.delay_samples = delay_samples
        self.trigger_at = None
        self.finished = False
        self.reference_losses = 0
        self._reset_dsp()

    def _reset_dsp(self):
        from pywebrtc_audio import EchoCanceller

        self.aec = EchoCanceller(sample_rate=RATE, num_channels=1)
        self.primary.reset()
        self.residual_vad.reset()
        self.calibration = deque(maxlen=CALIBRATION_FRAMES)
        self.weights = None
        self.far_tail = np.zeros(1535, dtype=np.float32)
        self.history = SpeechPreroll()
        self.noise = deque(maxlen=30)
        self.hot = 0
        self.blocks = []
        self.last_voice = None
        self.had_reference = False

    def feed(self, frame, *, calibration_allowed=False):
        """Return a capped utterance after endpoint. Cancel playback at confirmation."""
        if self.finished:
            return None
        far = self.reference.align(frame, self.delay_samples)
        if far is None:
            if self.had_reference:
                self.reference_losses += 1
                self._reset_dsp()
                if self.trigger_at is not None:
                    self.finished = True
            return None
        self.had_reference = True
        at = self.reference.position
        end = at + FRAME
        aec_audio = self.aec.process(frame.capture, far)
        far_window = np.concatenate((self.far_tail, far))
        self.far_tail = far_window[-len(self.far_tail):].copy()
        if self.weights is None:
            if not calibration_allowed:
                self.calibration.clear()
                return None
            self.calibration.append((far, frame.capture.copy()))
            if len(self.calibration) == CALIBRATION_FRAMES:
                render, capture = map(np.concatenate, zip(*self.calibration))
                if power(render) >= 1e-4:
                    self.weights = calibrate(render, capture)
                    self.calibration.clear()
            return None

        residual = frame.capture - np.convolve(far_window, self.weights, mode="valid")
        aec_score = self.primary.feed(aec_audio)
        linear_score = self.residual_vad.feed(residual)
        level = power(residual)
        floor = np.median(self.noise) if self.noise else level
        if self.trigger_at is None:
            self.history.append(at, residual)
        if aec_score is not None:
            strong = aec_score >= .5 or (linear_score >= .55 and aec_score >= .12 and level >= 1.3 * floor)
            weak = strong or aec_score >= .18 or (linear_score >= .40 and level >= 1.5 * floor)
            if weak:
                self.last_voice = end
                if self.trigger_at is None:
                    self.history.mark(end)
            elif aec_score < .10 and linear_score < .30:
                self.noise.append(level)
            self.hot = self.hot + 1 if strong else 0

        if self.trigger_at is None:
            if self.hot < 2:
                return None
            self.trigger_at = end
            self.cancel_playback()
            opening = self.history.recover(end)
            self.start = opening[0][0]
            self.blocks = [block for _, block in opening]
        else:
            self.blocks.append(residual)

        limit = len(self.blocks) >= MAX_UTTERANCE_FRAMES
        if not limit and end - self.last_voice < ENDPOINT_FRAMES * FRAME:
            return None
        self.finished = True
        audio = np.concatenate(self.blocks)
        self.blocks.clear()
        return Utterance(self.start, end, (np.clip(audio, -1, .9999695) * 32768).astype("<i2").tobytes(), limit)
