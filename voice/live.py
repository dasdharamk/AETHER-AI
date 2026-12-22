"""Listen in bounded turns, closing the input stream before inference or speech."""

from collections import deque
from contextlib import ExitStack
from dataclasses import dataclass
from queue import Empty, Full, Queue
from threading import Event
from time import monotonic

import numpy as np
import sounddevice as sd

from core.controller import activity_scope, assistant_reply, capture_scope, emit_event, publish_audio, recognized_speech
from core.intent import LANGUAGES
from voice import listener
from voice.meter import AudioLevel
from voice.speaker import speak_conversation

BLOCK_SECONDS = 0.03
ONSET_BLOCKS = 3
ONSET_FLOOR = .002
CONTINUATION_FLOOR = .0012
QUIET_CALIBRATION_BLOCKS = 10
QUIET_ROOM_CEILING = .00020
QUIET_ONSET_FLOOR = .00026
QUIET_CONTINUATION_FLOOR = .00016
QUIET_ONSET_BLOCKS = 4
END_SILENCE = 1.35
MAX_UTTERANCE = 30
ECHO_GUARD = 0.35


@dataclass(frozen=True)
class Utterance:
    pcm: bytes
    ended_at: float
    last_speech_at: float | None = None


class SpeechDetector:
    """Energy gate for endpoints. Whisper's existing VAD still verifies speech."""

    def __init__(self):
        self.preroll = deque(maxlen=18)
        self.chunks = []
        self.noise = .0015
        self.room_levels = deque(maxlen=QUIET_CALIBRATION_BLOCKS)
        self.quiet_onset = deque(maxlen=QUIET_ONSET_BLOCKS)
        self.room_floor = None
        self.hot = self.quiet = self.continuing = 0
        self.state = "Waiting for speech"

    def feed(self, block, level) -> bytes | None:
        # A confirmed speaker can trail off without having to cross the onset gate again.
        if self.chunks:
            audible = level >= max(CONTINUATION_FLOOR, 1.6 * self.noise)
            if self.room_floor is not None:
                audible |= level >= max(QUIET_CONTINUATION_FLOOR, 2.5 * self.room_floor)
        else:
            audible = level >= max(ONSET_FLOOR, 2.6 * self.noise)
        if self.chunks or self.state == "Speech too long · pause before trying again":
            # A single click during a pause must not restart the endpoint timer.
            if audible:
                self.continuing += 1
                if self.continuing >= 2:
                    self.quiet = 0
            else:
                self.quiet += 1 + (self.continuing == 1)
                self.continuing = 0
        else:
            self.quiet = 0
        if self.state == "Speech too long · pause before trying again":
            if self.quiet >= round(END_SILENCE / BLOCK_SECONDS):
                self.state = "Waiting for speech"
            return None
        if not self.chunks:
            self.preroll.append(block)
            self.hot = self.hot + 1 if audible else 0
            quiet_candidate = (self.room_floor is not None
                               and level >= max(QUIET_ONSET_FLOOR, 4 * self.room_floor))
            if quiet_candidate:
                self.quiet_onset.append(level)
            else:
                self.quiet_onset.clear()
            if not audible and not quiet_candidate:
                self.noise = .98 * self.noise + .02 * level
                self.room_levels.append(level)
                if len(self.room_levels) == QUIET_CALIBRATION_BLOCKS:
                    self.room_floor = max(self.room_levels)
                    if self.room_floor > QUIET_ROOM_CEILING:
                        self.room_floor = None
            quiet_speech = (len(self.quiet_onset) == QUIET_ONSET_BLOCKS
                            and max(self.quiet_onset) >= 1.4 * min(self.quiet_onset))
            if self.hot >= ONSET_BLOCKS or quiet_speech:
                self.chunks = list(self.preroll)
                self.preroll.clear()
                self.quiet_onset.clear()
                self.continuing = ONSET_BLOCKS
                self.state = "Speech detected"
            return None

        self.chunks.append(block)
        if self.quiet >= round(END_SILENCE / BLOCK_SECONDS):
            # Keep room tone for level estimation and verification. Whisper is trimmed later.
            pcm = b"".join(self.chunks)
            self.chunks.clear()
            self.hot = 0
            self.state = "Waiting for speech"
            return pcm
        if len(self.chunks) >= round(MAX_UTTERANCE / BLOCK_SECONDS):
            self.chunks.clear()
            self.hot = self.quiet = self.continuing = 0
            self.state = "Speech too long · pause before trying again"
        return None


def _status(stage, detail):
    emit_event("live_state", (stage, detail))


def capture_utterance(stop, device_id, rate, device_name, *, prefix=(), read_block=None,
                      on_ready=None, announce_ready=False, status=None):
    status = status if status is not None else _status
    detector = SpeechDetector()
    pending = Queue(maxsize=12)
    fault = Event()

    def feed(block):
        samples = np.frombuffer(block, dtype=np.int16)
        level = float(np.std(samples, dtype=np.float32)) / 32768
        return samples, level, detector.feed(block, level)

    def callback(data, frames, _time, status):
        if stop.is_set():
            raise sd.CallbackAbort
        try:
            if status.input_overflow:
                raise Full
            if frames:
                pending.put_nowait(bytes(data))
        except Full:
            fault.set()
            raise sd.CallbackAbort

    for block in prefix:
        feed(block)
    if stop.is_set():
        return None
    with ExitStack() as stream:
        if read_block is None:
            stream.enter_context(capture_scope())
            stream.enter_context(sd.RawInputStream(device=device_id, samplerate=rate, channels=1, dtype="int16",
                                                   blocksize=round(rate * BLOCK_SECONDS), callback=callback))
            read_block = lambda timeout: pending.get(timeout=timeout)
        if stop.is_set():
            return None
        if not announce_ready:
            status("Listening", detector.state)
        last_input = last_meter = monotonic()
        while not stop.is_set():
            if fault.is_set():
                raise RuntimeError("Microphone input overflowed.")
            try:
                block = read_block(.04)
            except Empty:
                if monotonic() - last_input >= listener.MICROPHONE_STALL_SECONDS:
                    raise RuntimeError("The microphone stopped delivering audio.")
                continue
            last_input = monotonic()
            if announce_ready and not stop.is_set():
                status("Speak Now", "Listening for your next request")
                announce_ready = False
            if on_ready is not None and not stop.is_set():
                on_ready(last_input)
                on_ready = None
            previous = detector.state
            samples, level, pcm = feed(block)
            if stop.is_set() or fault.is_set():
                continue
            if pcm is not None:
                return Utterance(pcm, last_input, last_input - detector.quiet * BLOCK_SECONDS)
            if detector.state != previous:
                status("Listening", detector.state)
            if last_input - last_meter >= .10:
                peak = max(-int(samples.min()), int(samples.max())) / 32768
                publish_audio(AudioLevel((), listener._dbfs(level), listener._dbfs(peak), 0, 0, device_name))
                last_meter = last_input
    return None


def run_live(stop, reply, *, language=None, device_id=None):
    if stop.is_set():
        return
    device = listener.input_device(device_id)
    rate = int(device["default_samplerate"])
    prior_language = None
    while not stop.is_set():
        utterance = capture_utterance(stop, device_id, rate, device["name"])
        if utterance is None or stop.is_set():
            return
        seconds = len(utterance.pcm) / (rate * 2)
        _status("Understanding", f"Checking {seconds:.1f}s of audio · microphone off")
        start = monotonic()
        text, detected = listener.transcribe_pcm(
            utterance.pcm, rate, language, live=True, prior_language=prior_language, should_stop=stop.is_set,
        )
        transcribe_ms = (monotonic() - start) * 1000
        last_speech_at = utterance.last_speech_at
        if last_speech_at is None:
            last_speech_at = utterance.ended_at - END_SILENCE
        del utterance
        if stop.is_set():
            return
        if not text:
            continue
        if detected not in LANGUAGES:
            emit_event("output", f"Auto estimated {detected}. No supported language could be verified. "
                       "You can select English, Nepali, or Japanese to guide the next attempt.")
            continue
        prior_language = detected
        recognized_speech(text, detected)
        _status("Thinking", "Local conversation · microphone off")
        start = monotonic()
        answer = reply(text, detected)
        ai_ms = (monotonic() - start) * 1000
        if stop.is_set():
            return
        assistant_reply(answer)
        _status("Speaking", "Offline Windows voice · microphone off")
        start = monotonic()
        try:
            with activity_scope("speaking"):
                speak_conversation(answer, detected, stop)
        except Exception as error:
            emit_event("output", f"Offline voice unavailable: {error}")
            playback_ms = None
        else:
            playback_ms = (monotonic() - start) * 1000
        if stop.is_set():
            return
        emit_event("live_timings", (transcribe_ms, ai_ms, playback_ms,
                                    (monotonic() - last_speech_at) * 1000))
        detail = "Offline voice unavailable · microphone off" if playback_ms is None else (
            "Waiting for playback echo to clear · microphone off"
        )
        _status("Paused", detail)
        if stop.wait(ECHO_GUARD):
            return
