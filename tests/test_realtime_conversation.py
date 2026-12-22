import json
import threading
import time
import unittest
from collections import deque
from contextlib import nullcontext
from unittest.mock import Mock, patch

import numpy as np
from sounddevice import PortAudioError

from core.commands import reply_for
from core.conversation import Conversation
from core.ollama import OllamaProvider
from voice.barge import BargeInputLost, BargeMonitor, EchoGate
from voice.live import Utterance
from voice.realtime import Sentences, resembles_playback, run_realtime, stream_reply


class SentenceTests(unittest.TestCase):
    def test_live_nepali_greeting_uses_the_local_reply(self):
        stop = threading.Event()
        chat = Mock()
        utterance = Utterance(b"pcm", time.monotonic())
        with (
            patch("voice.realtime.listener.input_device", return_value={"default_samplerate": 16000, "name": "test"}),
            patch("voice.realtime.capture_utterance", side_effect=[utterance, None]),
            patch("voice.realtime.listener._load_model"),
            patch("voice.realtime.listener.transcribe_pcm", return_value=("नमस्ते, तपाईंलाई कस्तो छ?", "ne")) as decode,
            patch("voice.realtime.LocalSentenceVoice", side_effect=RuntimeError("No offline voice for ne")),
            patch("voice.realtime.ECHO_GUARD", 0),
            patch("voice.realtime.assistant_reply") as display,
        ):
            run_realtime(stop, chat, language="ne", can_keep_models=lambda: True, memories=lambda _: [])
        self.assertEqual(decode.call_args.args[2], "ne")
        chat.messages.assert_not_called()
        chat.provider.stream.assert_not_called()
        display.assert_called_once_with(reply_for("greeting", "ne"))

    def test_nepali_stream_checks_language_before_speech(self):
        provider = Mock()
        provider.stream.side_effect = [
            iter(["यह आपकी मदद करता है।"]),
            iter(["यसले ", "तपाईंलाई मद्दत गर्छ।"]),
        ]
        chat = Conversation(provider)
        messages, _ = chat.messages("यसबाट के फाइदा हुन्छ?", "ne", spoken=True)
        with patch("voice.realtime.LocalSentenceVoice") as voice:
            voice.return_value.render.return_value = ("stream", b"audio")
            answer, *_ = stream_reply(chat, messages, threading.Event(), language="ne", device_id=None,
                                      input_rate=16_000, warm=False, acoustic=False)
        self.assertEqual(answer, "यसले तपाईंलाई मद्दत गर्छ।")
        voice.assert_called_once_with("ne")
        voice.return_value.render.assert_called_once_with(answer)

    def test_split_stream_keeps_decimal_abbreviation_and_multilingual_boundaries(self):
        sentences = Sentences()
        self.assertEqual(sentences.feed("Dr. Sato said 3."), [])
        self.assertEqual(sentences.feed("5 is the answer. 次です。ठीक छ।"),
                         ["Dr. Sato said 3.5 is the answer.", "次です。", "ठीक छ।"])
        self.assertEqual(sentences.feed("Trailing fragment", final=True), ["Trailing fragment"])

    def test_recent_assistant_transcript_echo_is_rejected(self):
        self.assertTrue(resembles_playback("月には大気がほとんどありません", "月には大気がほとんどありません。"))
        self.assertFalse(resembles_playback("Wait, that's not what I asked.", "The Moon orbits Earth."))


class EchoGateTests(unittest.TestCase):
    def test_window_bridges_separated_weak_blocks_without_lowering_evidence_count(self):
        pattern = [True, True, False, True, False, True, False, True, True, True]
        with patch.object(self.gate, "_screen", side_effect=[(strong, False) for strong in pattern]):
            outcomes = [self.gate.feed(bytes([i]), .40 + i * .03) for i in range(len(pattern))]
        self.assertTrue(all(not prefix for prefix in outcomes[:-1]))
        self.assertEqual(outcomes[-1], tuple(bytes([i]) for i in range(len(pattern))))

    def test_echo_resets_the_candidate_and_cannot_accumulate_evidence(self):
        pattern = [(True, False)] * 5 + [(False, True)] + [(True, False)] * 5
        with patch.object(self.gate, "_screen", side_effect=pattern):
            for i in range(len(pattern)):
                self.assertFalse(self.gate.feed(b"block", .40 + i * .03))
        self.assertEqual(self.gate.echo_resets, 1)
        self.assertEqual(self.gate.highest_run, 5)

    def setUp(self):
        rng = np.random.default_rng(7)
        self.rate = 48_000
        self.reference = rng.integers(-10_000, 10_000, 2 * self.rate, dtype=np.int16)
        self.gate = EchoGate(self.rate)
        self.gate.begin(self.reference.tobytes(), self.rate, 0)

    def test_delayed_playback_alone_cannot_trigger_barge_in(self):
        for index in range(10, 43):
            start = (index - 3) * 1440
            echo = (self.reference[start:start + 1440] * .35).astype(np.int16)
            self.assertFalse(self.gate.feed(echo.tobytes(), index * .03))

    def test_sustained_dominant_non_echo_input_returns_prefix(self):
        source = np.round(9_000 * np.sin(np.arange(1440) * .067)).astype(np.int16)
        for index in range(6):
            self.assertFalse(self.gate.feed(source.tobytes(), .4 + index * .03))
        self.assertEqual(len(self.gate.feed(source.tobytes(), .58)), 7)

    def test_handoff_keeps_weak_non_echo_leading_and_internal_speech(self):
        with patch.object(self.gate, "_screen", side_effect=[
            (False, False), (False, True), (False, False), (True, False), (False, False),
            *([(True, False)] * 6),
        ]):
            blocks = [b"discard", b"echo", b"opening", b"first", b"weak", *([b"voice"] * 6)]
            results = [self.gate.feed(block, .4 + i * .03) for i, block in enumerate(blocks)]
        self.assertTrue(all(not prefix for prefix in results[:-1]))
        self.assertEqual(results[-1], (b"opening", b"first", b"weak", *([b"voice"] * 6)))

    def test_bursty_capture_keeps_contiguous_candidate_but_stall_resets_it(self):
        source = np.round(9_000 * np.sin(np.arange(1440) * .067)).astype(np.int16).tobytes()
        for when in (.40, .43, .46, .65, .66, .67):
            self.assertFalse(self.gate.feed(source, when))
        self.assertEqual(len(self.gate.feed(source, .68)), 7)
        self.assertFalse(self.gate.feed(source, .98))

    def test_louder_speech_mixed_with_correlated_playback_can_interrupt(self):
        # Echo is detectable by correlation, but the unmatched speech dominates.
        source = 8_000 * np.sin(np.arange(1440) * .067)
        for index in range(10, 17):
            start = (index - 3) * 1440
            echo = self.reference[start:start + 1440] * .5
            mixed = (source + echo).astype(np.int16)
            prefix = self.gate.feed(mixed.tobytes(), index * .03)
            self.assertEqual(len(prefix), 7 if index == 16 else 0)


class BargeMonitorTests(unittest.TestCase):
    def test_keeps_speech_captured_while_playback_is_stopping(self):
        monitor = BargeMonitor.__new__(BargeMonitor)
        monitor.stop = threading.Event()
        monitor.queue_overflowed = threading.Event()
        monitor.pending = deque([(b"voice", 1.03), (b"echo", 1.06), (b"next", 1.09)])
        monitor.gate = Mock()
        monitor.gate._screen.side_effect = [(True, False), (False, True), (True, False)]

        self.assertEqual(monitor.before_purge(1.08), (b"voice", bytes(4)))
        self.assertEqual(monitor.continuation(1.08, .04), b"next")


class OllamaStreamTests(unittest.TestCase):
    def test_stream_uses_local_ndjson_and_yields_incrementally(self):
        stop = threading.Event()
        connection = Mock()
        response = Mock(status=200)
        response.readline.side_effect = [
            b'{"message":{"content":"One."},"done":false}\n',
            b'{"message":{"content":" Two."},"done":true}\n',
        ]
        connection.getresponse.return_value = nullcontext(response)
        with patch("core.ollama.HTTPConnection", return_value=connection) as http:
            stream = OllamaProvider().stream([], stop, warm=True)
            self.assertEqual(next(stream), "One.")
            response.readline.assert_called_once()
            self.assertEqual(list(stream), [" Two."])
        self.assertEqual(http.call_args.args[:2], ("127.0.0.1", 11434))
        payload = json.loads(connection.request.call_args.args[2])
        self.assertTrue(payload["stream"])
        self.assertEqual(payload["keep_alive"], "30s")
        connection.close.assert_called_once()

    def test_stop_unblocks_a_pending_stream_read(self):
        stop, reading, released = threading.Event(), threading.Event(), threading.Event()
        connection = Mock()
        connection.sock.shutdown.side_effect = lambda _: released.set()
        response = Mock(status=200)

        def blocked(_):
            reading.set()
            if not released.wait(2):
                raise AssertionError("socket did not unblock")
            raise OSError("closed")

        response.readline.side_effect = blocked
        connection.getresponse.return_value = nullcontext(response)
        results = []
        with patch("core.ollama.HTTPConnection", return_value=connection):
            worker = threading.Thread(target=lambda: results.append(list(OllamaProvider().stream([], stop))))
            worker.start()
            self.assertTrue(reading.wait(1))
            stop.set()
            worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(results, [[]])
        connection.close.assert_called_once()


class StreamingPlaybackTests(unittest.TestCase):
    def test_interruption_buffer_overflow_preserves_cancellation_and_allows_reopen(self):
        provider, voice, monitor = Mock(), Mock(sample_rate=48000), Mock()
        provider.stream.return_value = iter(["A long reply."])
        voice.render.return_value = ("stream", b"pcm")
        voice.play.side_effect = lambda _stream, _turn, started, poll: (started(), poll())
        monitor.poll.return_value = (b"voice",) * 7
        monitor.gate.onset = time.monotonic() - .21
        monitor.before_purge.side_effect = BargeInputLost("input overflow")
        handoff = Mock()
        metrics = {}
        with (patch("voice.realtime.LocalSentenceVoice", return_value=voice),
              patch("voice.realtime.BargeMonitor", return_value=nullcontext(monitor))):
            answer, prefix, *_ = stream_reply(Conversation(provider), [], threading.Event(), language="en",
                                               device_id=None, input_rate=48000, warm=False,
                                               handoff=handoff, metrics=metrics)
        self.assertEqual(answer, "")
        self.assertTrue(prefix)
        self.assertTrue(metrics["handoff_lost"])
        handoff.assert_not_called()

    def test_interruption_handoff_keeps_input_open_until_new_utterance_is_collected(self):
        provider, voice, monitor = Mock(), Mock(sample_rate=48000), Mock()
        prefix = (b"voice",) * 7
        active = set()
        cancelled = threading.Event()

        def stream(_messages, turn, **_options):
            yield "First sentence. "
            if turn.cancelled.wait(2):
                cancelled.set()

        class Input:
            def __enter__(self):
                active.add("mic")
                return monitor

            def __exit__(self, *_):
                active.remove("mic")

        def handoff(blocks, read, purged_at):
            self.assertEqual(active, {"mic"})
            self.assertEqual(blocks, prefix + (b"during purge",))
            self.assertTrue(cancelled.wait(1))
            self.assertEqual(read(.04), b"rest of speech")
            monitor.continuation.assert_called_once_with(purged_at, .04)
            return Utterance(b"complete turn", purged_at)

        provider.stream.side_effect = stream
        voice.render.return_value = ("stream", b"pcm")
        voice.play.side_effect = lambda _stream, _turn, started, poll: (started(), poll())
        monitor.poll.return_value = prefix
        monitor.before_purge.return_value = (b"during purge",)
        monitor.gate.onset = time.monotonic() - .21
        monitor.continuation.return_value = b"rest of speech"
        metrics = {}
        with (patch("voice.realtime.LocalSentenceVoice", return_value=voice),
              patch("voice.realtime.BargeMonitor", return_value=Input()),
              patch("voice.realtime.emit_event") as emit):
            stream_reply(Conversation(provider), [], threading.Event(), language="en", device_id=None,
                         input_rate=48000, warm=False, handoff=handoff, metrics=metrics)
        self.assertFalse(active)
        self.assertEqual(metrics["utterance"].pcm, b"complete turn")
        name, duration = next(call.args[1] for call in emit.call_args_list if call.args[0] == "live_recovery")
        self.assertEqual(name, "Interruption")
        self.assertGreaterEqual(duration, 210)

    def test_normal_reply_reopens_input_and_times_first_new_block_after_retry(self):
        stop = threading.Event()
        chat = Mock()
        chat.messages.return_value = ([], False)
        now = time.monotonic()
        utterance = Utterance(b"pcm", now)
        calls = []

        def capture(*args, on_ready, **kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                return utterance
            if len(calls) == 2:
                raise PortAudioError("device busy")
            on_ready(now + .52)
            stop.set()
            return None

        def reply(*args, metrics, **kwargs):
            metrics["playback_end"] = now
            return "Completed reply.", (), now, 50, 100, "Completed reply."

        with (
            patch("voice.realtime.listener.input_device",
                  return_value={"default_samplerate": 48000, "name": "synthetic"}),
            patch("voice.realtime.capture_utterance", side_effect=capture),
            patch("voice.realtime.listener.transcribe_pcm", return_value=("Question", "en")),
            patch("voice.realtime.listener.release_model"),
            patch("voice.realtime.stream_reply", side_effect=reply),
            patch("voice.realtime.ECHO_GUARD", 0),
            patch("voice.realtime.emit_event") as emit,
        ):
            run_realtime(stop, chat, can_keep_models=lambda: False, memories=lambda _: [])
        self.assertEqual(len(calls), 3)
        self.assertIsNone(calls[-1]["read_block"])
        chat.commit.assert_called_once_with("Question", "Completed reply.", False)
        recovery = next(call.args[1] for call in emit.call_args_list if call.args[0] == "live_recovery")
        self.assertEqual(recovery[0], "Listening recovery")
        self.assertAlmostEqual(recovery[1], 520, places=3)

    def test_interruption_prefix_reaches_next_capture_and_echo_never_enters_chat(self):
        stop = threading.Event()
        chat = Mock()
        chat.messages.return_value = ([], False)
        prefix = (b"interruption",) * 7
        utterance = Utterance(b"pcm", time.monotonic())
        with (
            patch("voice.realtime.listener.input_device",
                  return_value={"default_samplerate": 48000, "name": "synthetic"}),
            patch("voice.realtime.capture_utterance", side_effect=[utterance, utterance, None]) as capture,
            patch("voice.realtime.listener.transcribe_pcm",
                  side_effect=[("Question", "en"), ("The moon orbits Earth.", "en")]),
            patch("voice.realtime.listener.release_model"),
            patch("voice.realtime.stream_reply",
                  return_value=("", prefix, time.monotonic(), 50, 100, "The moon orbits Earth.")) as reply,
            patch("voice.realtime.recognized_speech") as recognized,
        ):
            run_realtime(stop, chat, can_keep_models=lambda: False, memories=lambda _: [])
        self.assertEqual(capture.call_args_list[1].kwargs["prefix"], prefix)
        self.assertEqual(capture.call_args_list[2].kwargs["prefix"], ())
        reply.assert_called_once()
        recognized.assert_called_once_with("Question", "en")
        chat.commit.assert_not_called()

    def test_first_sentence_plays_before_next_model_chunk(self):
        playing = threading.Event()
        generated = []
        provider = Mock()

        def stream(_messages, _stop, **_options):
            yield "First sentence. "
            if not playing.wait(1.5):
                raise AssertionError("playback waited for the entire model reply")
            generated.append(True)
            yield "Second sentence."

        provider.stream.side_effect = stream
        voice = Mock(sample_rate=48000)
        voice.render.side_effect = lambda text: (text, b"pcm")
        heard = []

        def play(text, stop, on_started, poll):
            heard.append(text)
            on_started()
            playing.set()

        voice.play.side_effect = play
        with (patch("voice.realtime.LocalSentenceVoice", return_value=voice),
              patch("voice.realtime.BargeMonitor", side_effect=RuntimeError("no duplex input"))):
            answer, prefix, first, _, duration, _ = stream_reply(
                Conversation(provider), [], threading.Event(), language="en", device_id=None, input_rate=48000, warm=False,
            )
        self.assertEqual(heard, ["First sentence.", "Second sentence."])
        self.assertEqual(generated, [True])
        self.assertEqual(answer, "First sentence. Second sentence.")
        self.assertFalse(prefix)
        self.assertIsNotNone(first)
        self.assertIsNotNone(duration)

    def test_barge_in_cancels_playback_and_generation_and_keeps_prefix(self):
        provider, voice, monitor = Mock(), Mock(sample_rate=48000), Mock()
        cancelled = []

        def stream(_messages, turn, **_options):
            yield "Interrupt this sentence. "
            self.assertTrue(turn.cancelled.wait(2))
            cancelled.append(turn.is_set())

        provider.stream.side_effect = stream
        voice.render.return_value = ("stream", b"pcm")
        monitor.poll.return_value = (b"voice",) * 7

        def play(stream, turn, started, poll):
            poll()
            monitor.poll.assert_not_called()
            monitor.begin.assert_not_called()
            started()
            monitor.begin.assert_called_once_with(b"pcm", 48000, unittest.mock.ANY)
            poll()
            self.assertTrue(turn.is_set())

        voice.play.side_effect = play
        with (patch("voice.realtime.LocalSentenceVoice", return_value=voice),
              patch("voice.realtime.BargeMonitor", return_value=nullcontext(monitor))):
            answer, prefix, _, _, _, playback = stream_reply(
                Conversation(provider), [], threading.Event(), language="en", device_id=None, input_rate=48000, warm=False,
            )
        self.assertEqual(cancelled, [True])
        self.assertEqual(prefix, (b"voice",) * 7)
        self.assertEqual(answer, "")
        self.assertIn("Interrupt this sentence.", playback)
