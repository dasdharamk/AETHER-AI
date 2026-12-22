"""Stream a local reply into bounded sentence playback with interruptible turns."""

import re
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from difflib import SequenceMatcher
from queue import Empty, Full, Queue
from threading import Event, Thread
from time import monotonic

from sounddevice import PortAudioError

from core.commands import reply_for
from core.conversation import ConversationError, nepali_reply
from core.controller import (
    acoustic_interruption_enabled, activity_scope, assistant_reply, capture_scope,
    emit_event, recognized_speech, reply_interrupt_scope, require_memory,
)
from core.intent import LANGUAGES, recognize_intent
from voice import listener
from voice.barge import BargeInputLost, BargeMonitor
from voice.live import ECHO_GUARD, END_SILENCE, _status, capture_utterance
from voice.speaker import LocalSentenceVoice

_BOUNDARY = re.compile(r"[。！？।॥]+|[.!?]+(?=\s)")
_ABBREVIATION = re.compile(r"\b(?:Mr|Mrs|Ms|Dr|Prof|e\.g|i\.e)\.$", re.IGNORECASE)


def resembles_playback(text, playback):
    def normalized(value):
        return "".join(char for char in value.casefold() if char.isalnum())

    text, playback = normalized(text), normalized(playback)
    if len(text) < 6 or not playback:
        return False
    common = SequenceMatcher(None, text, playback, autojunk=False).find_longest_match().size
    return common / len(text) >= .82


class Sentences:
    def __init__(self):
        self.pending = ""

    def feed(self, text, *, final=False):
        self.pending += text
        words = []
        while end := next((match.end() for match in _BOUNDARY.finditer(self.pending)
                           if not _ABBREVIATION.search(self.pending[:match.end()])), 0):
            words.append(self.pending[:end].strip())
            self.pending = self.pending[end:]
        if final and self.pending.strip():
            words.append(self.pending.strip())
            self.pending = ""
        return words


class TurnStop:
    def __init__(self, session):
        self.session = session
        self.cancelled = Event()
        self.manual = False

    def is_set(self):
        return self.session.is_set() or self.cancelled.is_set()

    def interrupt(self):
        if self.is_set():
            return False
        self.manual = True
        self.cancelled.set()
        return True


@contextmanager
def _screened_input(device_id, rate, turn):
    with capture_scope(), BargeMonitor(device_id, rate, turn.session) as monitor:
        yield monitor


def stream_reply(chat, messages, stop, *, language, device_id, input_rate, warm, handoff=None,
                 metrics=None, acoustic=True, local_reply=None):
    """Return the completed or spoken answer and measurements for a single turn."""
    pending = Queue(maxsize=24)
    turn = TurnStop(stop)
    prefix = ()
    first_audio = None
    playback_ms = None
    started = monotonic()
    generation_end = None
    answer, spoken, playback_text = [], [], []
    sentence_buffer = Sentences()
    metrics = {} if metrics is None else metrics

    def publish(item):
        while not turn.is_set():
            try:
                pending.put(item, timeout=.04)
                return
            except Full:
                pass

    def generate():
        nonlocal generation_end
        try:
            if local_reply is not None:
                publish(("text", local_reply))
            elif language == "ne":
                def collect(request):
                    return "".join(chat.provider.stream(request, turn, warm=warm))

                publish(("text", nepali_reply(messages, collect, cancelled=turn.is_set)))
            else:
                for chunk in chat.provider.stream(messages, turn, warm=warm):
                    publish(("text", chunk))
            generation_end = monotonic()
            publish(("done", None))
        except Exception as error:
            publish(("error", error))

    worker = Thread(target=generate, name="AETHER local reply stream")
    monitor = None
    voice = None
    voice_attempted = False
    monitor_attempted = False

    with ExitStack() as cleanup:
        cleanup.enter_context(reply_interrupt_scope(turn.interrupt))
        _status("Thinking", "Streaming local reply · microphone off")
        worker.start()

        def play_sentence(text):
            nonlocal voice, monitor, voice_attempted, monitor_attempted, prefix, first_audio, playback_ms
            if not text or turn.is_set():
                return
            try:
                if not voice_attempted:
                    voice_attempted = True
                    voice = LocalSentenceVoice(language)
                if voice is None:
                    return
                stream, pcm = voice.render(text)
            except Exception as error:
                voice = None
                emit_event("output", f"Offline voice unavailable: {error}")
                return
            if acoustic and not monitor_attempted and not turn.is_set():
                monitor_attempted = True
                try:
                    monitor = cleanup.enter_context(_screened_input(device_id, input_rate, turn))
                except (OSError, RuntimeError, PortAudioError) as error:
                    emit_event("output", f"Barge-in input unavailable: {error}. Reply playback continues.")
            if turn.is_set():
                return
            _status("Speaking", "Echo-screened microphone on" if monitor is not None else "Microphone off")
            queued_at = monotonic()
            screening = False

            def on_started():
                nonlocal first_audio, screening
                started_at = monotonic()
                if first_audio is None:
                    first_audio = started_at
                if monitor is not None:
                    monitor.begin(pcm, voice.sample_rate, started_at)
                    screening = True

            def poll():
                nonlocal prefix
                if screening and not turn.is_set() and (candidate := monitor.poll()) and not turn.is_set():
                    prefix = candidate
                    metrics["interruption_onset"] = monitor.gate.onset
                    turn.cancelled.set()
                    _status("Interrupted", "Cancelling playback and generation")

            with activity_scope("speaking"):
                playback_text.append(text)
                voice.play(stream, turn, on_started, poll)
            ended = monotonic()
            metrics["playback_end"] = ended
            playback_ms = (playback_ms or 0) + (ended - queued_at) * 1000
            onset = metrics.get("interruption_onset")
            if isinstance(onset, (int, float)):
                emit_event("live_recovery", ("Interruption", (ended - onset) * 1000))
            if not turn.is_set():
                spoken.append(text)

        try:
            while not turn.is_set():
                try:
                    kind, data = pending.get(timeout=.04)
                except Empty:
                    continue
                if turn.is_set():
                    break
                if kind == "error":
                    raise data
                if kind == "text":
                    answer.append(data)
                for sentence in sentence_buffer.feed(data or "", final=kind == "done"):
                    play_sentence(sentence)
                if kind == "done":
                    break
            if prefix and handoff is not None and not turn.manual and not stop.is_set():
                purged_at = metrics["playback_end"]
                _status("Resuming Listening", "Keeping your interruption on the open microphone")
                try:
                    metrics["utterance"] = handoff(
                        prefix + monitor.before_purge(purged_at),
                        lambda timeout: monitor.continuation(purged_at, timeout), purged_at,
                    )
                except BargeInputLost:
                    metrics["handoff_lost"] = True
                    _status("Resuming Listening", "Input overflowed. Reopening the microphone for a fresh turn.")
        finally:
            gate = getattr(monitor, "gate", None)
            if gate is not None and isinstance(getattr(gate, "screened", None), int):
                metrics["barge_screening"] = (gate.screened, gate.echo_blocks, gate.voiced_blocks,
                                               gate.highest_run, gate.gap_resets)
                metrics["barge_candidate_resets"] = (gate.echo_resets, gate.weak_resets, gate.window_resets)
            turn.cancelled.set()
            worker.join()

    finished = generation_end if generation_end is not None else monotonic()
    metrics["manual_interruption"] = turn.manual
    if turn.manual:
        prefix = ()
    final = "" if turn.manual else " ".join(spoken) if prefix else "".join(answer).strip()
    if not stop.is_set() and not turn.manual and not prefix and not final:
        raise ConversationError("invalid_response")
    return final, prefix, first_audio, (finished - started) * 1000, playback_ms, " ".join(playback_text)


def _listen(stop, device_id, rate, name, *, prefix=(), read_block=None, resumed_at=None, manual=False):
    def ready(now):
        if resumed_at is not None:
            emit_event("live_recovery", ("Listening recovery", (now - resumed_at) * 1000))

    for delay in (.12, .25, None):
        try:
            readiness = {"announce_ready": True} if manual else {}
            return capture_utterance(stop, device_id, rate, name, prefix=prefix,
                                     read_block=read_block, on_ready=ready, **readiness)
        except PortAudioError:
            if delay is None or read_block is not None:
                raise
            _status("Resuming Listening", "Waiting for the microphone device")
            if stop.wait(delay):
                return None


def run_realtime(stop, chat, *, language=None, device_id=None, can_keep_models, memories):
    if stop.is_set():
        return
    device = listener.input_device(device_id)
    rate = int(device["default_samplerate"])
    prior_language = None
    prefix = ()
    carried = None
    resumed_at = None
    manual_recovery = False
    interrupt_playback = ""
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="AETHER Whisper warmup") as loader:
        warmup = loader.submit(listener._load_model) if can_keep_models() else None
        while not stop.is_set():
            utterance = carried or _listen(stop, device_id, rate, device["name"], prefix=prefix,
                                           resumed_at=resumed_at, manual=manual_recovery)
            carried = None
            resumed_at = None
            prefix = ()
            manual_recovery = False
            if utterance is None or stop.is_set():
                return
            _status("Understanding", "Checking speech · microphone off")
            began = monotonic()
            if warmup is not None:
                warmup.result()
                warmup = None
            if stop.is_set():
                return
            text, detected = listener.transcribe_pcm(utterance.pcm, rate, language, live=True,
                                                     prior_language=prior_language, should_stop=stop.is_set)
            echo_reference, interrupt_playback = interrupt_playback, ""
            stt_ms = (monotonic() - began) * 1000
            last_speech = utterance.last_speech_at
            if last_speech is None:
                last_speech = utterance.ended_at - END_SILENCE
            del utterance
            if stop.is_set():
                return
            if not text or detected not in LANGUAGES:
                if text:
                    emit_event("output", f"Auto estimated {detected}. Select a supported language to guide recognition.")
                continue
            if echo_reference and resembles_playback(text, echo_reference):
                emit_event("output", "Playback echo discarded. Listening again.")
                continue
            prior_language = detected
            recognized_speech(text, detected)
            warm = can_keep_models()
            if not warm:
                listener.release_model()
            if detected == "ne" and recognize_intent(text, detected) == "greeting":
                messages, used_memory = [], False
                local = {"local_reply": reply_for("greeting", detected)}
            else:
                require_memory("Ollama")
                messages, used_memory = chat.messages(text, detected, memories=memories(text), spoken=True)
                local = {}
            measures = {}

            def continue_on_monitor(blocks, read, purged_at):
                return _listen(stop, device_id, rate, device["name"], prefix=blocks, read_block=read,
                               resumed_at=purged_at)

            with activity_scope("thinking"):
                answer, prefix, first_audio, ai_ms, playback_ms, playback_text = stream_reply(
                    chat, messages, stop, language=detected, device_id=device_id, input_rate=rate, warm=warm,
                    handoff=continue_on_monitor, metrics=measures, acoustic=acoustic_interruption_enabled(),
                    **local,
                )
            if stop.is_set():
                return
            if answer:
                chat.commit(text, answer, used_memory)
                assistant_reply(answer)
            manual_recovery = measures.get("manual_interruption", False)
            interrupt_playback = playback_text if prefix or manual_recovery else ""
            if measures.get("handoff_lost"):
                prefix = ()
            emit_event("live_timings", (stt_ms, ai_ms, playback_ms, (monotonic() - last_speech) * 1000,
                                       (first_audio - last_speech) * 1000 if first_audio is not None else None))
            carried = measures.get("utterance")
            resumed_at = measures.get("playback_end", monotonic())
            if carried is not None:
                continue
            if manual_recovery:
                _status("Interrupted", "Reply cancelled")
            _status("Resuming Listening", "Waiting for the microphone")
            guard = .08 if prefix else ECHO_GUARD
            if manual_recovery and first_audio is None and "playback_end" not in measures:
                guard = 0
            if stop.wait(guard):
                return
