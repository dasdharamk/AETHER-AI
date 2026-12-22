import json
import time
import tkinter as tk
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from core.controller import ApplicationController
from core.conversation import ConversationError
from core.ollama import STARTUP_NOTICE
from gui import Dashboard


class AcademyDashboardTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("core.controller.APPLICATION_MUTEX", rf"Local\AETHER-Academy-Test-{uuid4().hex}"))
        self.root = tk.Tk()
        self.commands = []

        def diagnostics():
            raise RuntimeError("Diagnostics excluded from the device-free dashboard test")

        def dispatch(**_kwargs):
            while True:
                self.commands.append(self.controller.next_command(diagnostics))

        self.controller = ApplicationController(dispatch)
        self.dashboard = Dashboard(self.root, self.controller)
        self.addCleanup(self.dashboard.close)
        self.root.geometry("820x560")
        self.root.update()
        self.button(self.root, "Learning").invoke()
        self.window = self.dashboard.learning
        self.window.window.geometry("480x400")
        self.root.update()

    def button(self, parent, label):
        for widget in parent.winfo_children():
            if isinstance(widget, tk.Button) and widget.cget("text") == label:
                return widget
            match = self.button(widget, label)
            if match is not None:
                return match
        return None

    def select(self, widget, value):
        widget.set(value)
        widget.event_generate("<<ComboboxSelected>>")
        self.root.update()

    def open_level(self, level):
        self.select(self.window.practice, "Japanese")
        self.select(self.window.level, level)
        self.window.start.invoke()

    def log(self):
        return self.window.log.get("1.0", "end")

    def send(self, text):
        self.window.entry.delete(0, "end")
        self.window.entry.insert(0, text)
        self.window.send_button.invoke()

    def wait_for_turn(self):
        deadline = time.monotonic() + 4
        while self.window.session.pending is not None and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.01)
        self.assertIsNone(self.window.session.pending)

    def test_compact_dashboard_filter_local_feedback_retry_and_progression(self):
        window = self.window
        self.assertEqual(window.practice.get(), "English")
        self.assertTrue(window.level.instate(("disabled",)))
        with patch.object(self.controller, "submit_learning") as submit:
            self.open_level("N5")
            self.assertIn("A day at school", self.log())
            self.assertLessEqual(window.exercise.winfo_x() + window.exercise.winfo_width(),
                                 window.exercise.master.winfo_width())
            self.assertEqual(window.next.cget("state"), "disabled")
            self.select(window.explanation, "Nepali")
            self.send("に")
            self.assertIn(window.academy.activity.explanations["ne"], self.log())
            self.assertEqual(window.next.cget("state"), "disabled")
            window.retry.invoke()
            self.assertEqual(window.entry.get(), "に")
            self.send("で。")
            window.next.invoke()
            self.select(window.explanation, "Japanese")
            window.skip.invoke()
            self.assertIn(window.academy.activity.explanations["ja"], self.log())
            self.send("昨日")
            window.next.invoke()
            self.select(window.explanation, "English")
            self.send("読みました")
            self.assertIn(window.academy.activity.explanations["en"], self.log())
            window.next.invoke()
            self.send("の")
            self.assertEqual(window.status.cget("text"), "Lesson complete.")
            window.next.invoke()
            self.assertIn("Change a meeting plan", self.log())
            self.assertEqual(window.practice.get(), "Japanese")
            self.assertEqual(window.explanation.get(), "English")
            self.assertIn("4 complete", window.progress.cget("text"))
            submit.assert_not_called()
        for level, answers in (
            ("N4", ("ので", "駅の中の本屋の前", "送って", "電車")),
            ("N3", ("代表者", "A")),
            ("N2", ("A", "B", "A")),
            ("N1", ("B", "C")),
        ):
            window.end.invoke()
            self.assertEqual(self.log().strip(), "")
            self.select(window.level, level)
            window.start.invoke()
            self.assertEqual(window.academy.lesson.level, level)
            for index, answer in enumerate(answers, start=1):
                self.send(answer)
                self.assertEqual(len(window.academy.completed), index)
                if index < len(answers):
                    window.next.invoke()

    def test_startup_notice_and_fixed_answer_when_ollama_is_offline(self):
        # Launching the dashboard in this state should still work with a stopped controller.
        with patch.dict("os.environ", {STARTUP_NOTICE: "Ollama was unavailable at startup."}):
            offline = Dashboard(tk.Toplevel(self.root), self.controller)
        self.addCleanup(offline.close)
        self.assertIn("Ollama was unavailable", offline.chat.get("1.0", "end"))
        offline.open_learning()
        self.window = offline.learning
        with patch.object(self.controller, "submit_learning") as submit:
            self.open_level("N5")
            self.send("で。")
            self.assertTrue(self.window.academy.activity_complete)
            submit.assert_not_called()

    def test_roleplay_controller_unavailable_retry_and_follow_up(self):
        reply = json.dumps({"reply": "日曜日なら大丈夫です。", "issues": [],
                            "model_sentence": "", "next_prompt": "何時に会いましょうか。"})
        requests = []

        def stream(messages, *_args, **_kwargs):
            requests.append(json.loads(messages[1]["content"]))
            if len(requests) == 1:
                raise ConversationError("server_unavailable")
            yield reply

        with patch("core.controller.refresh_microphones"), patch("core.controller.require_memory"), \
                patch("core.controller.available_memory_gib", return_value=16), \
                patch("core.controller.OllamaProvider", return_value=Mock(stream=stream)):
            self.controller.start()
            try:
                window = self.window
                self.open_level("N3")
                for text in ("代表者", "Ａ"):
                    self.send(text)
                    window.next.invoke()
                self.select(window.mode, "Friend")
                self.select(window.explanation, "Nepali")
                draft = "日曜日なら勉強できます。"
                self.send(draft)
                self.wait_for_turn()
                self.assertIn("Catalog example", self.log())
                self.assertEqual(window.entry.get(), draft)
                self.assertEqual(window.next.cget("state"), "disabled")
                window.send_button.invoke()
                self.wait_for_turn()
                self.assertIn("Local AI conversation", self.log())
                self.assertIn("何時に会いましょうか。", self.log())
                self.assertIn("Lesson complete.", window.status.cget("text"))
                self.send("午前十時はどうですか。")
                self.wait_for_turn()
                self.assertIn("Nepali", requests[-1]["explanation_language"])
                self.assertIn("partner: a classmate", requests[-1]["rubric"])
                self.assertIn("午後三時", requests[-1]["exercise"])
                self.assertEqual(len(window.academy.completed), 3)
                self.assertEqual(self.commands, [])
                window.next.invoke()
                self.assertEqual(window.academy.lesson.level, "N2")
            finally:
                self.controller.close()
                self.controller._thread.join(timeout=5)

    def test_roleplay_completion_uses_learner_evidence_even_with_misleading_model_reply(self):
        def stream(*_args, **_kwargs):
            yield json.dumps({
                "reply": "午後五時は都合が悪いんですね。", "issues": [],
                "model_sentence": "", "next_prompt": "何時なら会えますか。",
            })

        with patch("core.controller.refresh_microphones"), patch("core.controller.require_memory"), \
                patch("core.controller.available_memory_gib", return_value=16), \
                patch("core.controller.OllamaProvider", return_value=Mock(stream=stream)):
            self.controller.start()
            try:
                self.open_level("N3")
                for text in ("代表者", "A"):
                    self.send(text)
                    self.window.next.invoke()
                self.send("昨日は楽しかったです。")
                self.wait_for_turn()
                self.assertEqual(len(self.window.academy.completed), 2)
                self.assertEqual(self.window.next.cget("state"), "disabled")
                self.send("午後三時も午後六時も都合が悪いです。")
                self.wait_for_turn()
                self.assertEqual(self.window.next.cget("state"), "disabled")
                self.send("すみません。午後三時は都合が悪いです。午後五時はどうですか。")
                self.wait_for_turn()
                self.assertIn("午後五時を提案してくれたんですね。", self.log())
                self.assertNotIn("午後五時は都合が悪いんですね。", self.log())
                self.assertEqual(len(self.window.academy.completed), 3)
                self.assertEqual(self.window.next.cget("state"), "normal")
            finally:
                self.controller.close()
                self.controller._thread.join(timeout=5)
