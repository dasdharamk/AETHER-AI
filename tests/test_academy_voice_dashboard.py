"""Windows desktop Academy voice acceptance with all physical I/O substituted."""

import json
import time
import tkinter as tk
import unittest
from collections import deque
from threading import Event
from unittest.mock import Mock, patch
from uuid import uuid4

from core.controller import ApplicationController
from core.learning import Feedback, Issue
from gui import Dashboard
from interface.learning import INTERVIEW, OPEN_PRACTICE
from voice.live import ECHO_GUARD, Utterance


class AcademyVoiceDashboardTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("core.controller.APPLICATION_MUTEX", rf"Local\AETHER-Voice-Academy-{uuid4().hex}"))
        self.enterContext(patch("core.controller.refresh_microphones"))
        self.enterContext(patch("core.controller.require_memory"))
        self.enterContext(patch("voice.academy.require_memory"))
        self.enterContext(patch("voice.academy.listener.release_model"))
        self.enterContext(patch("voice.academy.listener.input_device", return_value={
            "default_samplerate": 16_000, "name": "synthetic",
        }))
        self.texts = deque()
        self.played = []
        self.captures = []
        self.paused_playback = Event()
        self.hold = False
        self.output_error = None

        def capture(stop, _device, _rate, _name, *, on_ready, status):
            self.assertFalse(stop.is_set())
            now = time.monotonic()
            self.captures.append(now)
            on_ready(now)
            status("Listening", "Synthetic input")
            return Utterance(b"\x00\x01" * 16_000, now, now - .2)

        class Voice:
            def __init__(_, language):
                self.played.append(("voice", language))

            def render(_, text):
                self.played.append(("render", text))
                return text, b""

            def output_name(_):
                return "Simulated Windows output"

            def play(_, stream, stop, on_started, poll):
                if self.output_error:
                    raise self.output_error
                self.played.append(("play", stream))
                on_started()
                if self.hold:
                    self.paused_playback.set()
                    self.assertTrue(stop.cancelled.wait(4))
                    self.hold = False
                self.played.append(("ended", time.monotonic()))

        self.enterContext(patch("voice.academy.capture_utterance", side_effect=capture))
        self.enterContext(patch("voice.academy.listener.transcribe_pcm", side_effect=lambda *a, **k: self.texts.popleft()))
        self.enterContext(patch("voice.academy.LocalSentenceVoice", Voice))
        self.consent = self.enterContext(patch("interface.learning.messagebox.askyesno", return_value=True))

        def dispatch(**_kwargs):
            while True:
                self.controller.next_command(lambda: (_ for _ in ()).throw(RuntimeError("Desktop test")))

        self.root = tk.Tk()
        self.controller = ApplicationController(dispatch)
        self.dashboard = Dashboard(self.root, self.controller)
        self.addCleanup(self.shutdown)
        self.dashboard.open_learning()
        self.window = self.dashboard.learning
        self.window.window.geometry("480x400")
        self.root.update()
        self.controller.start()

    def shutdown(self):
        self.dashboard.close()
        self.controller._thread.join(5)
        self.controller._telemetry.join(5)
        try:
            self.root.update()
        except tk.TclError:
            pass

    def select(self, widget, value):
        widget.set(value)
        widget.event_generate("<<ComboboxSelected>>")
        self.root.update()

    def wait_for(self, predicate, seconds=6):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.root.update()
            if predicate():
                return
            time.sleep(.01)
        self.fail(f"Desktop voice state did not settle: {self.window.voice_status.cget('text')}")

    def log(self):
        return self.window.log.get("1.0", "end")

    def reviewed_voice(self, text, language):
        self.texts.append((text, language))
        self.window.listen_button.invoke()
        self.wait_for(lambda: self.window.voice_review and self.window.voice_job is None)
        self.assertEqual(self.window.entry.get(), text)

    def test_japanese_introduction_speaks_teacher_reply_after_editing_the_transcript(self):
        w = self.window
        self.select(w.practice, "Japanese")
        self.select(w.level, OPEN_PRACTICE)
        self.select(w.exercise, "JLPT-aligned N5 introduction")
        self.select(w.mode, "Teacher")
        for draft, answer, reply, question in (
            ("ネパルから来ました。今は京都でITを勉強しています。",
             "ネパールから来ました。今は京都でITを勉強しています。",
             "京都でITを勉強しているんですね。", "どうして京都を選んだのですか。"),
            ("台湾出身です。今は大阪で勉強しています。", "台湾出身です。今は大阪で働いています。",
             "大阪で働いているんですね。", "どうして大阪を選んだのですか。"),
        ):
            with self.subTest(answer=answer):
                self.played.clear()
                w.start.invoke()
                w.speech_toggle.invoke()
                self.reviewed_voice(draft, "ja")
                self.assertFalse(w.session.history)
                self.assertEqual(w.send_button.cget("text"), "Submit transcript")
                w.entry.delete(0, "end")
                w.entry.insert(0, answer)
                self.texts.append(("", "ja"))
                requests = []

                def stream(messages, _stop, *, structured):
                    requests.append(json.loads(messages[-1]["content"]))
                    response = {"reply": "こんにちは。", "next_prompt": "どこから来ましたか。"}
                    if "issues" in structured["properties"]:
                        response.update(issues=[], model_sentence="")
                    yield json.dumps(response, ensure_ascii=False)

                with patch("core.controller.OllamaProvider", return_value=Mock(stream=stream)):
                    w.send_button.invoke()
                    self.wait_for(lambda: "No reliable transcript" in w.voice_status.cget("text"), seconds=45)
                self.assertEqual(len(requests), 1)
                self.assertEqual(requests[0]["learner_text"], answer)
                self.assertEqual(requests[0]["opening_question"], w.session.exercise.prompt)
                self.assertEqual(list(w.session.history), [(answer, f"{reply}\n{question}")])
                submitted_log = self.log().split("You\n", 1)[1]
                self.assertTrue(submitted_log.startswith(f"{answer}\n"))
                self.assertIn(reply, submitted_log)
                self.assertIn(question, submitted_log)
                self.assertNotIn("どこから来ましたか。", submitted_log)
                self.assertEqual([line for kind, line in self.played if kind == "play"], [reply, question])
                w.end.invoke()

    def test_review_stop_speaking_echo_safe_recovery_and_repetition(self):
        w = self.window
        self.select(w.practice, "Japanese")
        self.select(w.level, INTERVIEW)
        self.select(w.explanation, "Nepali")
        w.start.invoke()
        stages = []
        state = w._voice_state

        def observe(stage, detail):
            stages.append(stage)
            state(stage, detail)

        with patch.object(w, "_voice_state", side_effect=observe):
            self.consent.return_value = False
            w.listen_button.invoke()
            self.assertIsNone(w.voice_job)
            self.assertEqual(self.captures, [])
            self.consent.return_value = True
            w.speech_toggle.invoke()
            self.reviewed_voice("昨年、HTMLを勉強します。", "ja")
            self.assertNotIn("भाषाको शुद्धता", self.log())
            self.assertEqual(len(w.session.history), 0)
            w.entry.delete(0, "end")
            w.entry.insert(0, "昨年、Pythonを勉強します。")
            self.texts.append(("昨年、Pythonを勉強しました。", "ja"))
            self.hold = True
            w.send_button.invoke()
            self.wait_for(lambda: self.paused_playback.is_set() and w.voice_stage == "Speaking")
            self.assertIn("भाषाको शुद्धता: 3/4", self.log())
            self.assertEqual(len(self.captures), 1)
            self.assertIn(("render", "昨年、Pythonを勉強しました。"), self.played)
            self.controller.conversation_stop.set()
            self.assertEqual(self.dashboard._stop_speaking_shortcut("F8"), "break")
            self.wait_for(lambda: w.voice_review and w.voice_job is None)
            self.assertGreaterEqual(self.captures[1] - next(at for kind, at in self.played if kind == "ended"),
                                    ECHO_GUARD - .005)
            self.assertEqual(set(stages), {"Listening", "Understanding", "Teaching", "Speaking", "Standby"})
            self.assertEqual(w.entry.get(), "昨年、Pythonを勉強しました。")
            history = tuple(w.session.history)
            w.repeat_button.invoke()
            self.assertEqual(tuple(w.session.history), history)
            self.assertIn("Repetition reviewed", w.voice_status.cget("text"))
            self.assertNotIn("pronunciation score", self.log().lower())
            self.assertIn("speech recognition", w.voice_timings)
            self.assertIn("feedback", w.voice_timings)
            self.assertIn("playback readiness", w.voice_timings)
            self.assertGreaterEqual(w.voice_timings["listening recovery"], 345)
            for key, value in w.voice_timings.items():
                print(f"Academy voice desktop (simulated devices) {key}: {value:.2f} ms")
            w.speech_toggle.invoke()
            w.entry.insert(0, "品質管理に関心があります。")
            w.send_button.invoke()
            self.assertTrue(w.interview.complete)
            self.assertIn("उत्तरको संरचना: 2/2", self.log())
            w.end.invoke()
            self.assertFalse(w.mic_consent)
            self.assertFalse(w.speech_enabled.get())
            self.assertEqual(w.voice_timings, {})

    def test_jlpt_workplace_keigo_and_english_accept_reviewed_voice(self):
        w = self.window
        self.select(w.practice, "Japanese")
        for track, category, text, expected in (
            ("N5", None, "で", "Correct. Activity complete."),
            ("Business Japanese", None, "はじめまして、企画の佐藤と申します。", "Conversation objective met."),
            ("Keigo", None, "お客様、この資料をご覧ください。", "Conversation objective met."),
        ):
            self.select(w.level, track)
            if category:
                self.select(w.exercise, category)
            w.start.invoke()
            self.reviewed_voice(text, "ja")
            self.assertEqual(len(w.session.history), 0)
            w.send_button.invoke()
            self.assertIn(expected, w.status.cget("text"))
            w.end.invoke()
        self.select(w.practice, "English")
        w.start.invoke()
        self.reviewed_voice("Yesterday I go to the park.", "en")
        w.speech_toggle.invoke()
        result = Feedback("Thanks for sharing.", (Issue("grammar", "go", "went", "Use the past tense.", "en"),),
                          "Yesterday I went to the park.", "")
        # A feedback stub isolates the review/transport test from the model server.
        with patch("core.controller.generate_feedback", return_value=result):
            self.texts.append(("", "en"))
            w.send_button.invoke()
            self.wait_for(lambda: "No reliable transcript" in w.voice_status.cget("text"))
        self.assertIn(("voice", "en"), self.played)
        self.assertIn(("render", "Thanks for sharing."), self.played)
        self.assertIn(("render", "Yesterday I went to the park."), self.played)
        self.assertIn(("render", "Use the past tense."), self.played)
        self.assertEqual(len(w.session.history), 1)
        self.assertFalse(w.voice_review)

    def test_reading_speaks_japanese_with_nepali_text_and_replays_the_model(self):
        w = self.window
        self.select(w.practice, "Japanese")
        self.select(w.level, "N3")
        self.select(w.explanation, "Nepali")
        w.start.invoke()
        w.speech_toggle.invoke()
        model = "代表者が資料を印刷します。"
        self.reviewed_voice(model, "ja")
        self.assertEqual(w.academy.attempts, 0)
        self.texts.append(("", "ja"))
        w.send_button.invoke()
        self.wait_for(lambda: "No reliable transcript" in w.voice_status.cget("text"))
        self.assertIn("Correct. Activity complete.", w.status.cget("text"))
        self.assertIn("Text-only explanation: Nepali.", self.log())
        self.assertIn(w.academy.activity.explanations["ne"], self.log())
        self.assertEqual([value for kind, value in self.played if kind == "play"], [model])

        previous_capture_count = len(self.captures)
        self.texts.append(("代表者", "ja"))
        w.repeat_button.invoke()
        self.wait_for(lambda: w.voice_review and w.voice_job is None)
        self.assertEqual([value for kind, value in self.played if kind == "play"], [model, model])
        self.assertEqual([value for kind, value in self.played if kind == "voice"], ["ja", "ja"])
        last_playback_end = [value for kind, value in self.played if kind == "ended"][-1]
        self.assertGreaterEqual(self.captures[previous_capture_count] - last_playback_end, ECHO_GUARD - .005)
        w.send_button.invoke()
        self.assertEqual(w.academy.attempts, 1)
        self.assertIn("Repetition reviewed", w.voice_status.cget("text"))

    def test_output_failure_is_visible_and_keeps_microphone_closed(self):
        w = self.window
        self.select(w.practice, "Japanese")
        self.select(w.level, "N3")
        self.select(w.explanation, "Nepali")
        w.start.invoke()
        w.speech_toggle.invoke()
        self.reviewed_voice("代表者", "ja")
        self.output_error = RuntimeError("Simulated device failure")
        w.send_button.invoke()
        self.wait_for(lambda: "Offline speech failed" in w.voice_status.cget("text"))
        self.assertIn("playback on Simulated Windows output: Simulated device failure", self.log())
        self.assertIn("Text-only explanation: Nepali.", self.log())
        self.assertEqual(len(self.captures), 1)
        self.assertEqual(w.academy.attempts, 1)
