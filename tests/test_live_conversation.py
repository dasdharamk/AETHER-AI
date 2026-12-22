import queue
import threading
import time
import tkinter as tk
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

import main
from core.conversation import Conversation
from core.controller import ApplicationController
from gui import Dashboard
from voice import live, speaker


class EndpointTests(unittest.TestCase):
    def test_calibrated_quiet_room_accepts_low_level_modulated_speech(self):
        detector = live.SpeechDetector()
        for _ in range(10):
            self.assertIsNone(detector.feed(b"q", .000015))
        for level in (.00027, .00039, .00031, .00042):
            self.assertIsNone(detector.feed(b"s", level))
        self.assertEqual(detector.state, "Speech detected")
        for _ in range(44):
            self.assertIsNone(detector.feed(b"q", .000015))
        self.assertIn(b"ssss", detector.feed(b"q", .000015))

    def test_quiet_room_does_not_trigger_on_silence_clicks_or_steady_noise(self):
        detector = live.SpeechDetector()
        for level in ([0.0] * 10 + [.0008] + [0.0] * 10
                      + [.00041, .00042, .00039, .00041] * 60):
            self.assertIsNone(detector.feed(b"x", level))
        self.assertEqual(detector.state, "Waiting for speech")

    def test_isolated_click_does_not_restart_endpoint_timer(self):
        detector = live.SpeechDetector()
        for level in [.001] * 12 + [.025] * 20:
            self.assertIsNone(detector.feed(b"x", level))
        for level in [.001] * 30 + [.06] + [.001] * 13:
            self.assertIsNone(detector.feed(b"x", level))
        self.assertIsNotNone(detector.feed(b"x", .001))

    def test_two_consecutive_audible_blocks_extend_a_turn(self):
        detector = live.SpeechDetector()
        for level in [.001] * 12 + [.025] * 20 + [.001] * 44 + [.025] * 2 + [.001] * 44:
            self.assertIsNone(detector.feed(b"x", level))
        self.assertIsNotNone(detector.feed(b"x", .001))

    def test_quiet_end_of_sentence_does_not_trigger_early_endpoint(self):
        detector = live.SpeechDetector()
        for _ in range(30):
            self.assertIsNone(detector.feed(b"r", .0003))
        for _ in range(10):
            self.assertIsNone(detector.feed(b"a", .0093))
        for _ in range(22):
            self.assertIsNone(detector.feed(b"p", .0003))
        for _ in range(45):
            self.assertIsNone(detector.feed(b"b", .0024))
        for _ in range(44):
            self.assertIsNone(detector.feed(b"r", .0003))
        self.assertIn(b"a"*10 + b"p"*22 + b"b"*45, detector.feed(b"r", .0003))

    def test_sentence_pause_stays_in_one_utterance(self):
        detector = live.SpeechDetector()
        for block, level, count in ((b"q", .001, 10), (b"a", .03, 15), (b"p", .001, 30), (b"b", .03, 10)):
            for _ in range(count):
                self.assertIsNone(detector.feed(block, level))
        for _ in range(44):
            self.assertIsNone(detector.feed(b"q", .001))
        pcm = detector.feed(b"q", .001)
        self.assertIn(b"a" * 15 + b"p" * 30 + b"b" * 10, pcm)
        self.assertEqual(detector.state, "Waiting for speech")

    def test_short_noise_and_overlong_speech_do_not_make_turns(self):
        detector = live.SpeechDetector()
        for level in (.08, .08, *([.001] * 60)):
            self.assertIsNone(detector.feed(b"x", level))
        with patch("voice.live.MAX_UTTERANCE", .6):
            for _ in range(30):
                self.assertIsNone(detector.feed(b"x", .08))
            self.assertIn("too long", detector.state)
            for _ in range(45):
                self.assertIsNone(detector.feed(b"x", .001))
        self.assertEqual(detector.state, "Waiting for speech")


class LiveConversationTests(unittest.TestCase):
    def test_low_auto_confidence_survives_forced_retry_and_requires_review(self):
        initial = SimpleNamespace(language="ne", language_probability=.32, all_language_probs=[("ne", .32)])
        forced = SimpleNamespace(language="ne", language_probability=1.0)
        model = Mock()
        phrase = "म हिजो जान्छ।"
        with (
            patch.object(live.listener, "_prepare_audio", return_value=(np.zeros(16_000), 3, 14)),
            patch.object(live.listener, "get_speech_timestamps", return_value=[{"start": 0, "end": 12_000}]),
            patch.object(live.listener, "_load_model", return_value=model),
            patch.object(live.listener, "confirm") as confirm,
        ):
            for enabled, reply, expected in ((False, "yes", ""), (True, "no", ""), (True, "yes", phrase)):
                with self.subTest(enabled=enabled, reply=reply):
                    model.transcribe.side_effect = [([], initial), ([SimpleNamespace(text=phrase)], forced)]
                    confirm.reset_mock()
                    confirm.return_value = reply
                    token = live.listener.transcript_review.set(enabled)
                    try:
                        result = live.listener.transcribe_pcm(bytes(32_000), 16_000, live=True)
                    finally:
                        live.listener.transcript_review.reset(token)
                    self.assertEqual(result, (expected, "ne"))
                    self.assertEqual(confirm.call_count, int(enabled))
    def test_incomplete_two_clause_decode_requests_repeat_without_same_language_retry(self):
        info = SimpleNamespace(language="en", language_probability=.80, all_language_probs=[("en", .80)])
        model = Mock()
        model.transcribe.return_value = ([SimpleNamespace(text="Keep this door open.", start=2.0, end=3.0)], info)
        speech = [{"start": 0, "end": 16_000}, {"start": 32_000, "end": 48_000}]
        with (
            patch.object(live.listener, "_prepare_audio", return_value=(np.zeros(48_000), 3, 14)),
            patch.object(live.listener, "get_speech_timestamps", return_value=speech),
            patch.object(live.listener, "_load_model", return_value=model),
            patch.object(live.listener, "print") as output,
        ):
            self.assertEqual(live.listener.transcribe_pcm(bytes(96_000), 16_000, live=True), ("", "en"))
        model.transcribe.assert_called_once()
        self.assertIn("Please repeat", output.call_args.args[0])

    def test_two_clause_decode_keeps_original_grammar_and_both_scripts(self):
        info = SimpleNamespace(language="ja", language_probability=.78, all_language_probs=[("ja", .78)])
        model = Mock()
        model.transcribe.return_value = ([
            SimpleNamespace(text="きのう行くしました。", start=.0, end=.9),
            SimpleNamespace(text="She go there.", start=2.0, end=3.0),
        ], info)
        speech = [{"start": 0, "end": 16_000}, {"start": 32_000, "end": 48_000}]
        with (
            patch.object(live.listener, "_prepare_audio", return_value=(np.zeros(48_000), 3, 14)),
            patch.object(live.listener, "get_speech_timestamps", return_value=speech),
            patch.object(live.listener, "_load_model", return_value=model),
        ):
            self.assertEqual(live.listener.transcribe_pcm(bytes(96_000), 16_000, live=True),
                             ("きのう行くしました。 She go there.", "ja"))
        model.transcribe.assert_called_once()

    def test_weak_auto_decode_retries_plausible_alternative_without_editing_grammar(self):
        initial = SimpleNamespace(language="ja", language_probability=.49,
                                  all_language_probs=[("ja", .49), ("en", .39)])
        second = SimpleNamespace(language="en")
        model = Mock()
        model.transcribe.side_effect = [
            ([SimpleNamespace(text="これは違う", avg_logprob=-.95)], initial),
            ([SimpleNamespace(text="She go to the store yesterday.", avg_logprob=-.40)], second),
        ]
        with (
            patch.object(live.listener, "_prepare_audio", return_value=(np.zeros(16_000), 10, 14)),
            patch.object(live.listener, "get_speech_timestamps", return_value=[{"start": 0, "end": 10_000}]),
            patch.object(live.listener, "_load_model", return_value=model),
        ):
            result = live.listener.transcribe_pcm(bytes(32_000), 16_000, live=True, prior_language="ja")
        self.assertEqual(result, ("She go to the store yesterday.", "en"))

    def test_segment_filter_keeps_supported_speech_and_drops_unreliable_output(self):
        speech = [{"start": 4000, "end": 10_000}]
        usable = live.listener._usable_segment
        self.assertTrue(usable(SimpleNamespace(start=.30, end=.60, avg_logprob=-.45), speech, 0))
        self.assertFalse(usable(SimpleNamespace(start=1.10, end=1.70, avg_logprob=-.20), speech, 0))
        self.assertFalse(usable(SimpleNamespace(avg_logprob=-.95, no_speech_prob=.8), speech, 0))
        self.assertFalse(usable(SimpleNamespace(avg_logprob=-.40, compression_ratio=3), speech, 0))

    def test_uncertain_unsupported_estimate_does_not_promote_weak_english_prior(self):
        info = SimpleNamespace(language="km", all_language_probs=[("km", .19), ("en", .12), ("ne", .08)])
        self.assertIsNone(live.listener._retry_language(info, "en"))
    def test_auto_language_windows_split_once_and_keep_short_pauses_together(self):
        speech = [
            {"start": 4000, "end": 17_000},
            {"start": 18_000, "end": 32_000},
            {"start": 36_000, "end": 55_000},
            {"start": 59_500, "end": 73_000},
        ]
        self.assertEqual(live.listener._language_windows(speech[:2], 2000), "0")
        boundary = (57_250 - 2000) / 16_000
        self.assertEqual(live.listener._language_windows(speech, 2000), [0.0, boundary, boundary])

    def test_auto_retries_plausible_supported_language_and_keeps_verified_padding(self):
        pcm = bytes(48_000 * 2)
        audio = np.zeros(16_000, dtype=np.float32)
        initial = SimpleNamespace(language="hi", language_probability=.48,
                                  all_language_probs=[("hi", .48), ("ne", .31), ("en", .12)])
        retry = SimpleNamespace(language="ne")
        model = Mock()
        model.transcribe.side_effect = [([], initial), ([SimpleNamespace(text="नमस्ते")], retry)]
        with (
            patch.object(live.listener, "_prepare_audio", return_value=(audio, 18, 12)),
            patch.object(live.listener, "get_speech_timestamps", return_value=[{"start": 6000, "end": 11_000}]),
            patch.object(live.listener, "_load_model", return_value=model),
        ):
            result = live.listener.transcribe_pcm(pcm, 48_000, live=True, prior_language="ne")
        self.assertEqual(result, ("नमस्ते", "ne"))
        first, second = model.transcribe.call_args_list
        self.assertEqual(first.args[0].size, 14_600)
        self.assertIsNone(first.kwargs["language"])
        self.assertTrue(first.kwargs["multilingual"])
        self.assertEqual(second.kwargs["language"], "ne")
        self.assertFalse(second.kwargs["multilingual"])
        self.assertEqual(second.kwargs["beam_size"], 3)

    def test_auto_does_not_force_language_when_unsupported_result_is_dominant(self):
        pcm = bytes(32_000)
        info = SimpleNamespace(language="es", language_probability=.92,
                               all_language_probs=[("es", .92), ("en", .04), ("ja", .02)])
        model = Mock()
        model.transcribe.return_value = ([SimpleNamespace(text="Hola")], info)
        with (
            patch.object(live.listener, "_prepare_audio", return_value=(np.zeros(16_000), 10, 14)),
            patch.object(live.listener, "get_speech_timestamps", return_value=[{"start": 0, "end": 10_000}]),
            patch.object(live.listener, "_load_model", return_value=model),
        ):
            self.assertEqual(live.listener.transcribe_pcm(pcm, 16_000, live=True), ("Hola", "es"))
        model.transcribe.assert_called_once()

    def test_stop_during_decode_prevents_language_retry(self):
        info = SimpleNamespace(language="en", language_probability=.98, all_language_probs=[("en", .98)])
        model = Mock()
        stop = threading.Event()

        def segments():
            stop.set()
            yield SimpleNamespace(text="")
            self.fail("Stopped recognition must leave remaining segments undecoded")

        model.transcribe.return_value = (segments(), info)
        with (
            patch.object(live.listener, "_prepare_audio", return_value=(np.zeros(16_000), 16, 14)),
            patch.object(live.listener, "get_speech_timestamps", return_value=[{"start": 0, "end": 10_000}]),
            patch.object(live.listener, "_load_model", return_value=model),
        ):
            self.assertEqual(live.listener.transcribe_pcm(bytes(32_000), 16_000, live=True,
                                                         should_stop=stop.is_set), ("", "en"))
        model.transcribe.assert_called_once()

    def test_device_rates_resample_to_expected_duration_and_preserve_steady_level(self):
        for rate in (44_100, 48_000):
            with self.subTest(rate=rate):
                phase = np.arange(rate) * (2 * np.pi * 440 / rate)
                pcm = np.round(431 * np.sin(phase)).astype(np.int16).tobytes()
                audio = live.listener._whisper_audio(pcm, rate)
                self.assertEqual(audio.size, 16_000)
                self.assertEqual(audio.dtype, np.float32)
                self.assertAlmostEqual(live.listener._dbfs(float(np.std(audio))), -40.6, delta=.2)

    def test_reply_context_and_playback_run_with_input_stream_closed(self):
        rate = 16_000
        signal = (np.sin(np.arange(480) * .19) * 4500).astype(np.int16).tobytes()
        silence = bytes(960)
        active = []
        stop = threading.Event()
        provider = Mock()
        provider.reply.side_effect = ["First reply.", "Second reply."]
        conversation = Conversation(provider)

        class Stream:
            def __init__(self, **options):
                self.callback = options["callback"]
                self.done = threading.Event()

            def __enter__(self):
                active.append(self)

                def pump():
                    for block in [signal] * 13 + [silence] * 45:
                        if self.done.wait(.003):
                            return
                        self.callback(block, 480, None, SimpleNamespace(input_overflow=False))

                self.thread = threading.Thread(target=pump)
                self.thread.start()
                return self

            def __exit__(self, *_):
                self.done.set()
                self.thread.join()
                active.remove(self)

        transcripts = iter([("First spoken turn.", "en"), ("Second spoken turn.", "ja")])

        def transcribe(*_, **_options):
            self.assertFalse(active)
            return next(transcripts)

        def reply(text, language):
            self.assertFalse(active)
            return conversation.reply(text, language, spoken=True)

        def play(text, *_):
            self.assertFalse(active)
            if text == "Second reply.":
                stop.set()

        with (
            patch.object(live.sd, "RawInputStream", side_effect=Stream) as stream,
            patch.object(live.listener, "input_device", return_value={"default_samplerate": rate, "name": "test"}),
            patch.object(live.listener, "transcribe_pcm", side_effect=transcribe),
            patch.object(live, "speak_conversation", side_effect=play) as playback,
            patch.object(live, "emit_event") as event,
            patch.object(live, "ECHO_GUARD", 0),
        ):
            live.run_live(stop, reply)
        self.assertEqual(stream.call_count, 2)
        self.assertEqual(playback.call_count, 2)
        self.assertIn({"role": "assistant", "content": "First reply."}, provider.reply.call_args.args[0])
        self.assertTrue(any(call.args[0] == "live_timings" for call in event.call_args_list))
        self.assertFalse(active)

    def test_stop_during_inference_suppresses_playback_and_reopen(self):
        stop = threading.Event()

        def reply(*_):
            stop.set()
            return "Late answer."

        with (
            patch.object(live.listener, "input_device", return_value={"default_samplerate": 16000, "name": "test"}),
            patch.object(live, "capture_utterance", return_value=live.Utterance(b"test", time.monotonic())) as capture,
            patch.object(live.listener, "transcribe_pcm", return_value=("नमस्ते", "ne")),
            patch.object(live, "recognized_speech") as transcript,
            patch.object(live, "assistant_reply") as answer,
            patch.object(live, "speak_conversation") as speak,
        ):
            live.run_live(stop, reply)
        capture.assert_called_once()
        transcript.assert_called_once_with("नमस्ते", "ne")
        answer.assert_not_called()
        speak.assert_not_called()

    def test_stop_closes_an_idle_stream_without_transcribing(self):
        stop = threading.Event()
        closed = threading.Event()

        class Stream:
            def __enter__(self):
                stop.set()

            def __exit__(self, *_):
                closed.set()

        with patch.object(live.sd, "RawInputStream", return_value=Stream()):
            self.assertIsNone(live.capture_utterance(stop, None, 16000, "test"))
        self.assertTrue(closed.is_set())

    def test_dispatcher_requires_consent_and_routes_spoken_text_only_to_local_chat(self):
        for allowed in (False, True):
            with self.subTest(allowed=allowed):
                provider, store = Mock(), Mock()
                provider.reply.return_value = "A local reply."
                store.search.return_value = []
                stop = threading.Event()
                camera = Mock()
                camera.running.return_value = False

                def turn(_stop, reply, **_):
                    self.assertIs(_stop, stop)
                    self.assertEqual(reply("/camera", "en"), "A local reply.")

                with (
                    patch.object(main, "next_command", side_effect=["/conversation", EOFError]),
                    patch.object(main, "live_conversation_scope", return_value=nullcontext(stop)),
                    patch.object(main, "confirm", return_value="yes" if allowed else "no"),
                    patch.object(main, "available_memory_gib", return_value=6),
                    patch.object(main, "recognize_camera") as camera_route,
                    patch.object(main, "execute_action") as action,
                    patch("voice.live.run_live", side_effect=turn) as run,
                    patch("voice.listener.release_model"),
                    self.assertRaises(EOFError),
                ):
                    main.command_loop(provider, memory_store=store, camera_session=nullcontext(camera))
                self.assertEqual(run.call_count, int(allowed))
                camera_route.assert_not_called()
                action.assert_not_called()

    def test_controller_stop_cancels_queued_session_and_exit_signals_stop(self):
        controller = ApplicationController(Mock())
        with patch.object(controller._thread, "is_alive", return_value=True):
            self.assertTrue(controller.submit("/conversation"))
            self.assertFalse(controller.submit("/talk"))
        controller.stop_conversation()
        self.assertTrue(controller.conversation_stop.is_set())
        controller.conversation_stop.clear()
        controller.close()
        self.assertTrue(controller.conversation_stop.is_set())

    def test_offline_sapi_uses_plain_text_and_purges_on_stop(self):
        stop = threading.Event()
        voice = Mock()
        token = Mock()
        token.GetAttribute.return_value = "411"
        voice.GetVoices.return_value = [token]

        def wait(_):
            stop.set()
            return False

        voice.WaitUntilDone.side_effect = wait
        with patch.object(speaker, "Dispatch", return_value=voice):
            speaker.speak_conversation("<not-markup>", "ja", stop)
        self.assertEqual(voice.Rate, 0)
        self.assertEqual([call.args for call in voice.Speak.call_args_list], [("<not-markup>", 17), ("", 19)])


class NativeLiveControlsTests(unittest.TestCase):
    def test_controls_and_diagnostics_at_compact_size(self):
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("No Tk display")
        controller = Mock(events=queue.Queue())
        controller.alive.return_value = False
        dashboard = Dashboard(root, controller)
        self.addCleanup(dashboard.close)
        root.geometry("755x540")
        root.update()
        for button in (dashboard.live_start_button, dashboard.live_stop_button):
            self.assertGreaterEqual(button.winfo_width(), button.winfo_reqwidth())
        self.assertEqual(dashboard.live_stop_button.cget("state"), "disabled")
        dashboard.live_start_button.invoke()
        controller.submit.assert_called_once_with("/conversation")
        dashboard._show_live_state("Listening", "Speech detected")
        dashboard._capture(True)
        self.assertIn("MIC ON", dashboard.meter.cget("text"))
        dashboard._capture(False)
        dashboard._show_live_state("Speaking", "Microphone off")
        dashboard._update_live_timings((100, 200, 300, 1950))
        self.assertIn("Total 1950 ms", dashboard.live_feedback.cget("text"))
        dashboard.live_stop_button.invoke()
        controller.stop_conversation.assert_called_once()
        self.assertIn("Paused", dashboard.live_feedback.cget("text"))
        dashboard._show_live_state("Standby", "Microphone off")
        self.assertEqual(dashboard.live_start_button.cget("state"), "normal")
