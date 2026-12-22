import threading
import time
import tkinter as tk
import unittest
from queue import Empty, Queue
from types import SimpleNamespace
from unittest.mock import Mock, patch

from core.controller import ApplicationController, _frontend, acoustic_interruption_enabled
from gui import Dashboard
from voice import live, realtime


class ManualInterruptionTests(unittest.TestCase):
    def setUp(self):
        self.client = ApplicationController(Mock())
        token = _frontend.set(self.client)
        self.addCleanup(_frontend.reset, token)

    def test_acoustic_interruption_requires_explicit_opt_in(self):
        self.assertFalse(acoustic_interruption_enabled())
        self.client.set_acoustic_interruption(True)
        self.assertTrue(acoustic_interruption_enabled())
        self.client.set_acoustic_interruption(False)
        self.assertFalse(acoustic_interruption_enabled())

    def test_manual_stop_cancels_playback_generation_and_queued_sentences(self):
        queued = threading.Event()
        generation_cancelled = threading.Event()
        played = []
        metrics = {}

        def stream(messages, turn, *, warm):
            yield "First sentence. "
            yield "Queued sentence. "
            queued.set()
            if turn.cancelled.wait(2):
                generation_cancelled.set()

        voice = Mock()
        voice.render.side_effect = lambda text: (text, b"pcm")

        def play(text, turn, on_started, poll):
            played.append(text)
            on_started()
            self.assertTrue(queued.wait(2))
            self.assertTrue(self.client.interrupt_reply())
            self.assertTrue(turn.is_set())
            self.assertFalse(self.client.interrupt_reply())
            poll()

        voice.play.side_effect = play
        chat = SimpleNamespace(provider=SimpleNamespace(stream=stream))
        with (
            patch.object(realtime, "LocalSentenceVoice", return_value=voice),
            patch.object(realtime, "_screened_input") as screen,
        ):
            answer, prefix, *_ = realtime.stream_reply(
                chat, [], self.client.conversation_stop, language="en", device_id=None,
                input_rate=48_000, warm=False, acoustic=False, metrics=metrics,
            )
        self.assertEqual((answer, prefix), ("", ()))
        self.assertEqual(played, ["First sentence."])
        self.assertTrue(generation_cancelled.is_set())
        self.assertTrue(metrics["manual_interruption"])
        self.assertFalse(self.client.conversation_stop.is_set())
        self.assertFalse(self.client.interrupt_reply())
        screen.assert_not_called()

    def test_manual_stop_before_first_token_is_a_valid_cancelled_turn(self):
        def stream(messages, turn, *, warm):
            self.assertTrue(self.client.interrupt_reply())
            self.assertTrue(turn.is_set())
            yield from ()

        chat = SimpleNamespace(provider=SimpleNamespace(stream=stream))
        metrics = {}
        with patch.object(realtime, "LocalSentenceVoice") as voice:
            result = realtime.stream_reply(chat, [], self.client.conversation_stop, language="en",
                                           device_id=None, input_rate=48_000, warm=False,
                                           acoustic=False, metrics=metrics)
        self.assertEqual(result[:3], ("", (), None))
        self.assertTrue(metrics["manual_interruption"])
        self.assertFalse(self.client.conversation_stop.is_set())
        voice.assert_not_called()

    def test_manual_stop_reopens_fresh_capture_and_next_turn_completes(self):
        stop = self.client.conversation_stop
        utterance = live.Utterance(b"pcm", time.monotonic())
        chat = Mock()
        chat.messages.return_value = ([], False)

        def interrupted(*args, metrics, **kwargs):
            metrics["manual_interruption"] = True
            return "", (), None, 5, None, ""

        replies = [interrupted, lambda *args, **kwargs: ("Completed.", (), None, 5, None, "")]
        with (
            patch.object(realtime.listener, "input_device",
                         return_value={"default_samplerate": 48_000, "name": "synthetic"}),
            patch.object(realtime.listener, "release_model"),
            patch.object(realtime.listener, "transcribe_pcm",
                         side_effect=[("First question", "en"), ("Next question", "ja")]),
            patch.object(realtime, "require_memory"),
            patch.object(realtime, "capture_utterance", side_effect=[utterance, utterance, None]) as capture,
            patch.object(realtime, "stream_reply", side_effect=lambda *a, **kw: replies.pop(0)(*a, **kw))
            as reply,
            patch.object(realtime, "_status") as status,
            patch.object(realtime, "ECHO_GUARD", 0),
        ):
            realtime.run_realtime(stop, chat, can_keep_models=lambda: False, memories=lambda _: [])

        self.assertFalse(stop.is_set())
        self.assertEqual(capture.call_count, 3)
        self.assertEqual(capture.call_args_list[1].kwargs["prefix"], ())
        self.assertTrue(capture.call_args_list[1].kwargs["announce_ready"])
        self.assertEqual([call.kwargs["language"] for call in reply.call_args_list], ["en", "ja"])
        self.assertTrue(all(not call.kwargs["acoustic"] for call in reply.call_args_list))
        chat.commit.assert_called_once_with("Next question", "Completed.", False)
        self.assertEqual([call.args[0] for call in status.call_args_list if call.args[0] != "Understanding"][:2],
                         ["Interrupted", "Resuming Listening"])

    def test_speak_now_waits_for_first_capture_block(self):
        stop = threading.Event()
        statuses = []
        blocks = iter([Empty, bytes(2880)])

        def read(timeout):
            self.assertEqual(statuses, [])
            block = next(blocks)
            if block is Empty:
                raise Empty
            return block

        with patch.object(live, "_status", side_effect=lambda stage, detail: statuses.append(stage)):
            live.capture_utterance(stop, None, 48_000, "synthetic", read_block=read,
                                   on_ready=lambda _: stop.set(), announce_ready=True)
        self.assertEqual(statuses, ["Speak Now"])

    def test_dashboard_shortcut_respects_selection_and_displays_interruption(self):
        dashboard = Dashboard.__new__(Dashboard)
        dashboard.controller = Mock()
        dashboard.controller.interrupt_reply.return_value = True
        dashboard.stop_speaking_key = Mock()
        dashboard.stop_speaking_button = Mock()
        dashboard._show_live_state = Mock()

        dashboard.stop_speaking_key.get.return_value = "F9"
        dashboard._update_stop_speaking_label()
        dashboard.stop_speaking_button.configure.assert_called_once_with(text="Stop Speaking (F9)")
        self.assertIsNone(dashboard._stop_speaking_shortcut("F8"))
        dashboard.controller.interrupt_reply.assert_not_called()
        self.assertEqual(dashboard._stop_speaking_shortcut("F9"), "break")
        dashboard.controller.interrupt_reply.assert_called_once()
        dashboard._show_live_state.assert_called_once_with("Interrupted", "Cancelling the current reply")

        dashboard.stop_speaking_key.get.return_value = "Disabled"
        self.assertIsNone(dashboard._stop_speaking_shortcut("F9"))
        dashboard.controller.interrupt_reply.assert_called_once()

    def test_dashboard_keeps_distinct_stop_buttons_visible_in_live_states(self):
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("No Tk display")
        controller = Mock(events=Queue())
        controller.alive.return_value = False
        controller.take_audio.return_value = None
        dashboard = Dashboard(root, controller)
        self.addCleanup(dashboard.close)
        speaking = dashboard.stop_speaking_button
        conversation = dashboard.live_stop_button
        dashboard.stop_speaking_key.set("Ctrl+Shift+S")
        dashboard._update_stop_speaking_label()

        sizes = ((min(1180, root.winfo_screenwidth() - 34), min(760, root.winfo_screenheight() - 95)),
                 (755, 540))
        for width, height in sizes:
            root.geometry(f"{width}x{height}")
            root.update()
            for stage, interruptible in (("Standby", False), ("Thinking", True), ("Speaking", True),
                                         ("Interrupted", False), ("Resuming Listening", False),
                                         ("Speak Now", False), ("Standby", False)):
                with self.subTest(width=width, stage=stage):
                    controller.events.put(("live_reply_interruptible", interruptible))
                    controller.events.put(("live_state", (stage, "Test state")))
                    dashboard._poll()
                    root.update_idletasks()
                    for button in (speaking, conversation):
                        self.assertTrue(button.winfo_ismapped())
                        self.assertGreaterEqual(button.winfo_width(), button.winfo_reqwidth())
                        self.assertLessEqual(button.winfo_rootx() + button.winfo_width(),
                                             root.winfo_rootx() + root.winfo_width())
                        self.assertLessEqual(button.winfo_rooty() + button.winfo_height(),
                                             root.winfo_rooty() + root.winfo_height())
                    self.assertLessEqual(speaking.winfo_rootx() + speaking.winfo_width(),
                                         conversation.winfo_rootx())
                    self.assertEqual(speaking.cget("state"), "normal" if interruptible else "disabled")
                    self.assertEqual(conversation.cget("state"), "disabled" if stage == "Standby" else "normal")
