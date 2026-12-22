"""Device-free tests of Academy capture, echo guard, and interruptible playback."""

from contextlib import contextmanager
from time import monotonic
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from core.controller import AcademyVoiceJob
from voice import academy
from voice.live import Utterance
from voice.speaker import LocalSentenceVoice


class AcademyVoiceTests(unittest.TestCase):
    def test_capture_waits_for_echo_guard_before_opening_input(self):
        events = []
        states = []
        ended = monotonic()
        job = AcademyVoiceJob("ja", device_id=3, recovering=True)
        pcm = b"\x00\x01" * 48_000

        def capture(stop, device, rate, name, *, on_ready, status):
            self.assertEqual((device, rate, name), (3, 48_000, "in-memory"))
            now = monotonic()
            self.assertGreaterEqual(now - ended, academy.ECHO_GUARD - .005)
            self.assertFalse(stop.is_set())
            on_ready(now)
            status("Listening", "synthetic")
            return Utterance(pcm, now, now - .3)

        with (patch.object(academy, "capture_utterance", side_effect=capture),
              patch.object(academy.listener, "input_device", return_value={
                  "default_samplerate": 48_000, "name": "in-memory",
              }),
              patch.object(academy.listener, "transcribe_pcm",
                           return_value=("毎朝勉強します。", "ja")) as transcribe,
              patch.object(academy.listener, "release_model") as release):
            result = academy.capture_review(job, ended, lambda *row: states.append(row),
                                            lambda *row: events.append(row))
        self.assertEqual(result, "毎朝勉強します。")
        self.assertEqual([stage for stage, _ in states], ["Standby", "Listening", "Understanding"])
        self.assertEqual([name for _, (name, _) in events], ["listening recovery", "speech recognition"])
        self.assertEqual(transcribe.call_args.args[:3], (pcm, 48_000, "ja"))
        self.assertTrue(transcribe.call_args.kwargs["editable_review"])
        release.assert_called_once()

    def test_short_verified_candidate_with_low_confidence_goes_to_editor(self):
        recognizer = academy.listener
        info = SimpleNamespace(language="ja")
        model = Mock()
        pcm = bytes(16_000)
        audio = recognizer._whisper_audio(pcm, 16_000)
        segment = SimpleNamespace(text="で", avg_logprob=-1.0, no_speech_prob=.2, start=.10, end=.22)
        model.transcribe.return_value = ([segment], info)
        with (patch.object(recognizer, "_prepare_audio", return_value=(audio, 0, 10)),
              patch.object(recognizer, "get_speech_timestamps", return_value=[{"start": 1600, "end": 3520}]) as vad,
              patch.object(recognizer, "_load_model", return_value=model),
              patch.object(recognizer, "confirm") as confirm):
            self.assertEqual(recognizer.transcribe_pcm(pcm, 16_000, "ja", live=True, editable_review=True),
                             ("で", "ja"))
            self.assertLess(vad.call_args.args[1].min_speech_duration_ms, 120)
            self.assertEqual(model.transcribe.call_args.kwargs["language"], "ja")
            self.assertEqual(model.transcribe.call_args.kwargs["beam_size"], 5)
            segment.no_speech_prob = .9
            self.assertEqual(recognizer.transcribe_pcm(pcm, 16_000, "ja", live=True, editable_review=True),
                             ("", "ja"))
            confirm.assert_not_called()

    def test_cancelled_and_wrong_language_candidates_are_not_reviewable(self):
        job = AcademyVoiceJob("en")
        with (patch.object(academy.listener, "input_device", return_value={
                  "default_samplerate": 16_000, "name": "synthetic",
              }) as device,
              patch.object(academy, "capture_utterance", return_value=Utterance(b"", 0, 0)),
              patch.object(academy.listener, "transcribe_pcm", return_value=("こんにちは", "ja")),
              patch.object(academy.listener, "release_model")):
            self.assertFalse(academy.capture_review(job, None, Mock(), Mock()))
            job.stop.set()
            device.reset_mock()
            self.assertFalse(academy.capture_review(job, monotonic(), Mock(), Mock()))
            device.assert_not_called()

    def test_local_speech_text_fallback_and_manual_stop(self):
        timings = []
        voice = Mock()
        voice.render.return_value = ("memory stream", b"")
        interrupt = None

        @contextmanager
        def scope(callback):
            nonlocal interrupt
            interrupt = callback
            yield

        def play(stream, stop, on_started, poll):
            self.assertEqual(stream, "memory stream")
            on_started()
            self.assertTrue(interrupt())
            self.assertTrue(stop.is_set())

        voice.play.side_effect = play
        job = AcademyVoiceJob("ja", speech=(("ne", "व्याकरण"), ("ja", "勉強しました。"), ("en", "Explanation")))
        with (patch.object(academy, "LocalSentenceVoice", return_value=voice) as create,
              patch.object(academy, "reply_interrupt_scope", side_effect=scope)):
            result = academy.play_feedback(job, Mock(), lambda *row: timings.append(row))
        create.assert_called_once_with("ja")
        voice.render.assert_called_once_with("勉強しました。")
        self.assertTrue(result.attempted)
        self.assertTrue(result.interrupted)
        self.assertEqual(result.unavailable, ("ne",))
        self.assertEqual([name for _, (name, _) in timings], ["playback readiness", "playback onset"])

    def test_practice_playback_failure_reports_route_without_counting_explanation_as_recovery(self):
        japanese, english = Mock(), Mock()
        for voice in (japanese, english):
            voice.output_name.return_value = "Test speakers"
            voice.render.return_value = ("memory stream", b"audio")
        japanese.play.side_effect = RuntimeError("device disconnected")
        job = AcademyVoiceJob("ja", speech=(("ja", "代表者です。"), ("en", "The representative.")))
        with patch.object(academy, "LocalSentenceVoice", side_effect=(japanese, english)):
            result = academy.play_feedback(job, Mock(), Mock())
        self.assertTrue(result.attempted)
        self.assertFalse(result.played)
        self.assertEqual(result.failures, ("ja: playback on Test speakers: device disconnected",))
        english.play.assert_called_once()

    def test_sapi_async_output_error_is_raised_even_when_wait_finishes(self):
        voice = LocalSentenceVoice.__new__(LocalSentenceVoice)
        voice.player = Mock()
        voice.player.Status.RunningState = 1
        voice.player.Status.LastHResult = -2147467259
        voice.player.WaitUntilDone.return_value = True
        with self.assertRaisesRegex(RuntimeError, "0x80004005"):
            voice.play("memory stream", AcademyVoiceJob("ja").stop, Mock(), Mock())
        voice.player.Speak.assert_called_once_with("", 19)
