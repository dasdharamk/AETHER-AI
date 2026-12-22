"""Exercise interview practice on the actual Windows Tk dashboard."""

import time
import tkinter as tk
import unittest
from statistics import median
from unittest.mock import patch
from uuid import uuid4

from core.controller import ApplicationController
from gui import Dashboard
from interface.learning import INTERVIEW


class InterviewDashboardTests(unittest.TestCase):
    def test_offline_categories_difficulty_feedback_and_progression(self):
        self.enterContext(patch("core.controller.APPLICATION_MUTEX", rf"Local\AETHER-Interview-{uuid4().hex}"))
        self.enterContext(patch.dict("os.environ", {"AETHER_OLLAMA_STARTUP_NOTICE": "Offline interview test"}))
        root = tk.Tk()
        controller = ApplicationController(lambda **_kwargs: None)
        dashboard = Dashboard(root, controller)
        self.addCleanup(dashboard.close)
        root.geometry("820x560")
        dashboard.open_learning()
        root.update()
        window = dashboard.learning
        window.window.geometry("480x400")
        timings = []

        def select(widget, value):
            self.assertIn(value, widget.cget("values"))
            widget.set(value)
            widget.event_generate("<<ComboboxSelected>>")
            root.update()

        def send(text):
            window.entry.insert(0, text)
            started = time.perf_counter()
            window.send_button.invoke()
            root.update()
            timings.append((time.perf_counter() - started) * 1000)
            turn, feedback = window.response
            self.assertEqual(turn.text, text)
            self.assertLessEqual(len(window.session.history), 2)
            self.assertLessEqual(feedback.next_prompt.count("。"), 1)
            return feedback

        def log():
            return window.log.get("1.0", "end")

        with patch.object(controller, "submit_learning", side_effect=AssertionError("Unexpected model request")):
            self.assertFalse(window.difficulty.winfo_ismapped())
            select(window.practice, "Japanese")
            select(window.level, INTERVIEW)
            self.assertTrue(window.difficulty.winfo_ismapped())
            self.assertEqual(len(window.exercise.cget("values")), 10)
            self.assertLessEqual(window.exercise.winfo_x() + window.exercise.winfo_width(),
                                 window.exercise.master.winfo_width())
            select(window.explanation, "Nepali")
            window.start.invoke()
            self.assertIn("面接官", log())
            self.assertIn("自己紹介", log())
            self.assertTrue(window.difficulty.instate(("disabled",)))
            first = send("昨年、PythonとHTMLを勉強します。")
            self.assertIn("関心のある分野", first.next_prompt)
            self.assertEqual("昨年、PythonとHTMLを勉強しました。", first.model_sentence)
            self.assertIn("भूतकाल", log())
            self.assertIn("भाषाको शुद्धता: 3/4", log())
            self.assertIn("उत्तरको संरचना: 1/2", log())

            select(window.explanation, "English")
            snapshot = tuple(window.session.history)
            window.entry.insert(0, "品質管理に関心があります。")
            window.more.invoke()
            self.assertIn("Language accuracy: 3/4", log())
            self.assertEqual(tuple(window.session.history), snapshot)
            self.assertEqual(window.entry.get(), "品質管理に関心があります。")
            window.entry.delete(0, "end")
            second = send("品質管理に関心があります。")
            self.assertFalse(second.next_prompt)
            self.assertIn("Answer structure: 2/2", log())
            self.assertTrue(window.interview.complete)
            self.assertEqual(window.send_button.cget("state"), "disabled")
            self.assertEqual(window.next.cget("state"), "normal")
            window.next.invoke()
            self.assertIn("自己PR", log())
            self.assertEqual(len(window.session.history), 0)

            window.end.invoke()
            self.assertEqual(log().strip(), "")
            select(window.exercise, "ITエンジニア")
            select(window.mode, "Friend")
            select(window.difficulty, "Intermediate")
            window.start.invoke()
            answer = send("映画を見ました。")
            self.assertIn("大丈夫です", answer.reply)
            self.assertIn("最初にどの情報", answer.next_prompt)
            answer = send("再現条件をそろえ、ログを比較します。")
            self.assertIn("どの数値や基準", answer.next_prompt)
            answer = send("平均応答時間とエラー率を確認します。")
            self.assertFalse(answer.next_prompt)
            self.assertIn("Answer structure: 3/3", log())

            window.end.invoke()
            select(window.exercise, "学生時代に力を入れたこと")
            select(window.mode, "Strict")
            select(window.explanation, "Japanese")
            select(window.difficulty, "Advanced")
            window.start.invoke()
            seen = set()
            for text in ("ゼミでの活動です。", "アンケート集計の担当になりました。",
                         "回答形式を整理して集計表を作成しました。", "作業時間を短縮できました。"):
                answer = send(text)
                if answer.next_prompt:
                    self.assertNotIn(answer.next_prompt, seen)
                    seen.add(answer.next_prompt)
            self.assertEqual(len(seen), 3)
            self.assertTrue(window.interview.complete)
            self.assertIn("回答の構成：4/4", log())
            self.assertIn("S [状況] → T [課題・目標]", log())
            window.end.invoke()
            self.assertIsNone(window.interview)
            self.assertIsNone(window.session)
            self.assertEqual(log().strip(), "")

        print(f"Interview desktop acceptance: {len(timings)} sends, median {median(timings):.2f} ms, "
              f"max {max(timings):.2f} ms.")
