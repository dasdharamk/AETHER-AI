"""Half-duplex Academy turns using existing capture, Whisper, and Windows speech."""

from dataclasses import dataclass
from time import monotonic

from core.controller import activity_scope, reply_interrupt_scope, require_memory
from core.learning import MAX_INPUT
from voice import listener
from voice.live import ECHO_GUARD, capture_utterance
from voice.realtime import TurnStop
from voice.speaker import LocalSentenceVoice


LISTEN_SECONDS = 15


@dataclass(frozen=True)
class PlaybackResult:
    attempted: bool
    played: bool
    ended_at: float
    interrupted: bool
    unavailable: tuple[str, ...]
    failures: tuple[str, ...]


class CaptureDeadline:
    def __init__(self, stop):
        self.stop = stop
        self.deadline = monotonic() + LISTEN_SECONDS

    def is_set(self):
        return self.stop.is_set() or monotonic() >= self.deadline


def capture_review(job, playback_end, state, publish):
    require_memory("Whisper")
    if playback_end is not None:
        remaining = playback_end + ECHO_GUARD - monotonic()
        if remaining > 0:
            state("Standby", "Waiting for playback echo to clear · microphone off")
            if job.stop.wait(remaining):
                return ""
    if job.stop.is_set():
        return ""
    device = listener.input_device(job.device_id)
    rate = int(device["default_samplerate"])

    def ready(timestamp):
        if job.recovering and playback_end is not None:
            publish("timing", ("listening recovery", (timestamp - playback_end) * 1000))

    utterance = capture_utterance(
        CaptureDeadline(job.stop), device.get("index", job.device_id), rate, device["name"],
        on_ready=ready, status=state,
    )
    if utterance is None or job.stop.is_set():
        return ""
    state("Understanding", "Transcribing locally · microphone off")
    # Verified candidates go through the Academy editor before they can be submitted.
    started = monotonic()
    try:
        text, detected = listener.transcribe_pcm(
            utterance.pcm, rate, job.language, live=True, should_stop=job.stop.is_set, editable_review=True,
        )
        publish("timing", ("speech recognition", (monotonic() - started) * 1000))
    finally:
        del utterance
        listener.release_model()
    if job.stop.is_set() or detected != job.language or len(text) > MAX_INPUT:
        return ""
    return text.strip()


def play_feedback(job, state, publish):
    voices = {}
    unavailable = set()
    failures = {}
    attempted = False
    completed_playback = False
    queued_at = monotonic()
    turn = TurnStop(job.stop)
    heard_start = False
    practice_started = False

    def started(language):
        nonlocal heard_start, practice_started
        practice_started |= language == job.language
        if not heard_start:
            heard_start = True
            publish("timing", ("playback onset", (monotonic() - queued_at) * 1000))

    ready = False
    with reply_interrupt_scope(turn.interrupt):
        for language, text in job.speech:
            if turn.is_set():
                break
            if language not in ("en", "ja"):
                unavailable.add(language)
                continue
            if language in failures:
                continue
            stage = "voice selection"
            output = ""
            try:
                if language not in voices:
                    voices[language] = LocalSentenceVoice(language)
                voice = voices[language]
                stage = "synthesis"
                stream, _ = voice.render(text)
                if turn.is_set():
                    break
                stage = "output routing"
                output = voice.output_name()
                if not ready:
                    publish("timing", ("playback readiness", (monotonic() - queued_at) * 1000))
                    ready = True
                state("Speaking", f"{output} · microphone off")
                stage = "playback"
                with activity_scope("speaking"):
                    attempted = True
                    voice.play(stream, turn, lambda: started(language), lambda: None)
                    completed_playback |= language == job.language and not turn.is_set()
            except Exception as error:
                route = f" on {output}" if output else ""
                failures[language] = f"{stage}{route}: {error or type(error).__name__}"
    played = job.language not in failures and (completed_playback or turn.manual and practice_started)
    return PlaybackResult(attempted, played, monotonic(), turn.manual,
                          tuple(sorted(unavailable)),
                          tuple(f"{language}: {reason}" for language, reason in failures.items()))
