import io
import queue
import re
import tkinter as tk
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import numpy as np

import gui
from core.controller import ApplicationController, _frontend, capture_scope, publish_audio
from voice import listener
from voice.meter import WAVEFORM_BINS, measure_block
from voice.speaker import _run_speech


class AudioVisualizationTests(unittest.TestCase):
    def test_envelope_uses_real_min_max_and_silence_level(self):
        captured = np.tile(np.array([-0.2, 0.4, 0.1], dtype=np.float32), WAVEFORM_BINS)
        level = measure_block(captured, -13.0, 0.2, 10, "Test input")
        self.assertEqual(len(level.envelope), WAVEFORM_BINS)
        np.testing.assert_allclose(level.envelope, [(-0.2, 0.4)] * WAVEFORM_BINS)
        self.assertAlmostEqual(level.peak_dbfs, -7.9588, places=3)
        self.assertEqual((level.signal, level.elapsed, level.device), ("Strong signal", 0.2, "Test input"))
        silent = measure_block(np.zeros(256), -100, 0.2, 10, "Test input")
        self.assertEqual(silent.signal, "Quiet / silence")
        self.assertEqual(set(silent.envelope), {(0, 0)})

    def test_only_latest_audio_is_retained_and_capture_failure_clears_it(self):
        controller = ApplicationController(Mock())
        token = _frontend.set(controller)
        try:
            with self.assertRaises(RuntimeError), capture_scope():
                publish_audio("first frame")
                publish_audio("latest frame")
                self.assertEqual(controller.take_audio(), "latest frame")
                self.assertIsNone(controller.take_audio())
                publish_audio("unread frame")
                raise RuntimeError("capture failed")
            self.assertIsNone(controller.take_audio())
            self.assertEqual(controller.events.get_nowait(), ("capture", True))
            self.assertEqual(controller.events.get_nowait(), ("capture", False))
            self.assertTrue(controller.events.empty())
        finally:
            _frontend.reset(token)

    def test_listener_meter_is_measured_from_captured_pcm(self):
        controller = ApplicationController(Mock())
        token = _frontend.set(controller)
        stream = Mock()
        stream.__exit__ = Mock(return_value=False)
        rate = 16000
        def make_stream(**settings):
            def enter():
                count = settings["blocksize"]
                pcm = np.tile(np.array([4000, -4000], dtype=np.int16), count // 2).tobytes()
                for _ in range(5):
                    settings["callback"](pcm, count, None, SimpleNamespace(input_overflow=False))
                return stream
            stream.__enter__ = Mock(side_effect=enter)
            return stream

        try:
            with (
                patch.object(listener, "input_device", return_value={"name": "Known input", "default_samplerate": rate}),
                patch.object(listener.sd, "RawInputStream", side_effect=make_stream),
                patch.object(listener, "publish_audio", wraps=publish_audio) as readings,
                redirect_stdout(io.StringIO()),
            ):
                pcm, sample_rate = listener._record(2, 1)
            self.assertEqual((len(pcm), sample_rate), (rate * 2, rate))
            self.assertEqual(readings.call_count, 5)
            last = readings.call_args.args[0]
            self.assertAlmostEqual(last.dbfs, -18.2678, places=3)
            self.assertEqual(last.elapsed, 1)
            self.assertEqual(last.device, "Known input")
            self.assertIsNone(controller.take_audio())
            stream.__exit__.assert_called_once()
        finally:
            _frontend.reset(token)

    def test_speaking_event_requires_actual_driver_callback_and_cleans_up_on_error(self):
        for error in (False, True):
            with self.subTest(error=error):
                signal = Mock()
                engine = Mock()
                callbacks = {}
                def attach(event, callback):
                    callbacks[event] = callback
                    return event
                def playback():
                    signal.assert_not_called()
                    callbacks["started-utterance"](name=None)
                    if error:
                        raise RuntimeError("speech interrupted")
                    callbacks["finished-utterance"](name=None, completed=True)
                engine.connect.side_effect = attach
                engine.runAndWait.side_effect = playback
                with patch("voice.speaker.activity_notifier", return_value=signal):
                    if error:
                        with self.assertRaises(RuntimeError):
                            _run_speech(engine, "こんにちは")
                    else:
                        _run_speech(engine, "こんにちは")
                self.assertEqual(signal.call_args_list, [call("speaking"), call(None)])
                self.assertEqual(engine.disconnect.call_args_list, [call("started-utterance"), call("finished-utterance")])


class NativeVoiceChatTests(unittest.TestCase):
    def test_dashboard_chat_copy_clear_choices_and_waveform(self):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(f"Tk desktop unavailable: {error}")
        controller = Mock()
        controller.events = queue.Queue()
        controller.submit.return_value = True
        controller.alive.return_value = False
        controller.take_audio.return_value = None
        dashboard = gui.Dashboard(root, controller)
        dashboard.visual.set_quality("Off")
        try:
            root.update_idletasks()
            for event in (
                ("user", "मेरो प्रश्न"),
                ("transcript", ("こんにちは", "ja")),
                ("assistant", "こんにちは。"),
                ("microphones", [(2, "Test input")]),
                ("microphone_selected", 2),
                ("language_selected", "ne"),
                ("capture", True),
            ):
                controller.events.put(event)
            controller.take_audio.return_value = measure_block(np.ones(160) * 0.1, -20, 0.2, 10, "Test input")
            dashboard._poll()
            content = dashboard.chat.get("1.0", "end")
            self.assertRegex(content, re.compile(r"\d{2}:\d{2}:\d{2}  ·  You"))
            self.assertIn("मेरो प्रश्न", content)
            self.assertIn("Recognized speech [ja]", content)
            self.assertIn("こんにちは。", content)
            self.assertEqual(dashboard.mic_choice.get(), "2: Test input")
            self.assertEqual(dashboard.language_choice.get(), "नेपाली")
            self.assertIn("-20.0 dBFS", dashboard.meter.cget("text"))
            self.assertEqual(len(dashboard.waveform.envelope), WAVEFORM_BINS)
            dashboard._select_language(None)
            dashboard.entry.insert(0, "नमस्ते, तपाईंलाई कस्तो छ?")
            dashboard._send_entry()
            controller.events.put(("capture", False))
            dashboard._poll()
            dashboard.mic()
            self.assertEqual([call.args for call in controller.submit.call_args_list], [
                ("/language ne",), ("नमस्ते, तपाईंलाई कस्तो छ?",), ("/talk",),
            ])
            controller.submit.reset_mock()
            with patch.object(root, "clipboard_clear"), patch.object(root, "clipboard_append") as copy:
                dashboard.copy_reply()
            copy.assert_called_once_with("こんにちは。")
            controller.events.put(("capture", True))
            dashboard._poll()
            dashboard.stop_mic()
            controller.capture_stop.set.assert_called_once()
            dashboard.clear_chat()
            controller.submit.assert_called_once_with("/reset")
            controller.events.put(("capture", False))
            controller.events.put(("conversation_reset", None))
            dashboard._poll()
            self.assertEqual(dashboard.chat.get("1.0", "end").strip(), "")
            self.assertIsNone(dashboard.last_reply)
            self.assertEqual(dashboard.waveform.envelope, ())
            self.assertEqual(dashboard.copy_button.cget("state"), "disabled")
        finally:
            dashboard.close()
