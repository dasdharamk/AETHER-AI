"""Acceptance tests on the real Tk dashboard with fictional workplace replies."""

import time
import tkinter as tk
import unittest
from statistics import median
from unittest.mock import patch
from uuid import uuid4

from core.controller import ApplicationController
from gui import Dashboard


class WorkplaceDashboardTests(unittest.TestCase):
    def test_keigo_customer_request_and_actor_clarification_offline(self):
        self.enterContext(patch("core.controller.APPLICATION_MUTEX", rf"Local\AETHER-Keigo-{uuid4().hex}"))
        self.enterContext(patch.dict("os.environ", {"AETHER_OLLAMA_STARTUP_NOTICE": "Offline Keigo test"}))
        root = tk.Tk()
        controller = ApplicationController(lambda **_kwargs: None)
        dashboard = Dashboard(root, controller)
        self.addCleanup(dashboard.close)
        dashboard.open_learning()
        root.update()
        window = dashboard.learning
        timings = []

        for widget, value in ((window.practice, "Japanese"), (window.level, "Keigo"), (window.explanation, "Nepali")):
            widget.set(value)
            widget.event_generate("<<ComboboxSelected>>")
            root.update()
        self.assertEqual(window.exercise.get(), "Three forms of keigo")
        self.assertEqual(window.mode.get(), "Teacher")
        window.start.invoke()

        def send(text):
            offset = window.log.index("end-1c")
            window.entry.insert(0, text)
            start = time.perf_counter()
            window.send_button.invoke()
            root.update()
            timings.append((time.perf_counter() - start) * 1000)
            return window.log.get(offset, "end")

        with patch.object(controller, "submit_learning", side_effect=AssertionError("Unexpected model request")):
            log = send("お客様、この資料を拝見してください。")
            self.assertIn("拝見してください → ご覧ください", log)
            self.assertIn("お客様、この資料をご覧ください。", log)
            self.assertIn("सुन्ने व्यक्तिले", log)
            self.assertIn("मूल क्रिया नम्र रूप (謙譲語)", log)
            self.assertFalse(window.academy.activity_complete)
            self.assertIn("どう言い直しますか", log)
            log = send("拝見します。")
            self.assertIn("動作をするのは、ご自身", log)
            self.assertNotIn(" → ", log)
            self.assertFalse(window.academy.activity_complete)
            log = send("お客様、この資料をご覧ください。")
            self.assertIn("資料はどちらにありますか", log)
            self.assertNotIn(" → ", log)
            self.assertTrue(window.academy.activity_complete)
            log = send("受付の机の上に置いてあります。")
            self.assertIn("承知しました。ありがとうございます。", log)
            self.assertLessEqual(len(window.session.history), 2)
        print(f"Keigo desktop acceptance: {len(timings)} sends, median {median(timings):.2f} ms, "
              f"max {max(timings):.2f} ms.")

    def test_teacher_correction_and_review_without_replaying_roleplay(self):
        self.enterContext(patch("core.controller.APPLICATION_MUTEX", rf"Local\AETHER-Workplace-Grammar-{uuid4().hex}"))
        self.enterContext(patch.dict("os.environ", {"AETHER_OLLAMA_STARTUP_NOTICE": "Offline acceptance test"}))
        root = tk.Tk()
        controller = ApplicationController(lambda **_kwargs: None)
        dashboard = Dashboard(root, controller)
        self.addCleanup(dashboard.close)
        dashboard.open_learning()
        root.update()
        window = dashboard.learning
        timings = []

        def select(widget, value):
            widget.set(value)
            widget.event_generate("<<ComboboxSelected>>")
            root.update()

        def send(text):
            window.entry.insert(0, text)
            started = time.perf_counter()
            window.send_button.invoke()
            root.update()
            timings.append((time.perf_counter() - started) * 1000)
            return window.log.get("1.0", "end")

        select(window.practice, "Japanese")
        select(window.level, "Business Japanese")
        select(window.explanation, "Nepali")
        with patch.object(controller, "submit_learning", side_effect=AssertionError("Unexpected model request")):
            window.start.invoke()
            send("はじめまして。調達担当の西村と申します。")
            window.next.invoke()
            self.assertEqual(window.mode.get(), "Teacher")
            log = send("すみません。この資料を確認していただけますですか。")
            self.assertIn("ますです → ます", log)
            self.assertIn("すみません。この資料を確認していただけますか。", log)
            self.assertIn("क्रियालाई पहिल्यै विनम्र", log)
            self.assertIn("いつまでにお返事すればよろしいでしょうか。", log)
            self.assertTrue(window.academy.activity_complete)

            window.end.invoke()
            window.start.invoke()
            send("初めまして。購買の川端と申します。")
            window.next.invoke()
            select(window.mode, "Friend")
            log = send("この書類をを確認していただけますですか。")
            self.assertIn("をを → を", log)
            self.assertNotIn("ますです → ます", log)
            self.assertIn("いつまでにお返事", log)
            history = tuple(window.session.history)
            progress = window.academy.completed.copy()
            select(window.explanation, "English")
            window.entry.insert(0, "明日までにお願いします。")
            offset = window.log.index("end-1c")
            started = time.perf_counter()
            window.more.invoke()
            root.update()
            review_ms = (time.perf_counter() - started) * 1000
            review = window.log.get(offset, "end")
            self.assertIn("ますです → ます", review)
            self.assertIn("already makes the verb polite", review)
            self.assertIn("この書類を確認していただけますか。", review)
            self.assertNotIn("いつまでにお返事", review)
            self.assertEqual(tuple(window.session.history), history)
            self.assertEqual(window.academy.completed, progress)
            self.assertEqual(window.entry.get(), "明日までにお願いします。")

            window.end.invoke()
            select(window.level, "Keigo")
            select(window.exercise, "ウチ and ソト")
            select(window.mode, "Strict")
            select(window.explanation, "Japanese")
            window.start.invoke()
            send("森部長は大会議室にいらっしゃいます。")
            window.next.invoke()
            log = send("弊社の森さんが御社にお越しになります。報告書をを確認しましたです。")
            for pair in ("森さん → 森", "お越しになります → 伺います", "をを → を", "ましたです → ました"):
                self.assertIn(pair, log)
            self.assertIn("謙譲語の「伺います」", log)
            self.assertFalse(window.academy.activity_complete)
            log = send("弊社の森が御社の受付に伺います。")
            self.assertIn("この回答に該当する確実な修正はありません", log)
            self.assertTrue(window.academy.activity_complete)
        print(f"Grammar desktop acceptance: {len(timings)} sends, median {median(timings):.2f} ms, "
              f"max {max(timings):.2f} ms, More feedback {review_ms:.2f} ms.")

    def test_both_tracks_with_unseen_replies(self):
        self.enterContext(patch("core.controller.APPLICATION_MUTEX", rf"Local\AETHER-Workplace-Test-{uuid4().hex}"))
        root = tk.Tk()
        controller = ApplicationController(lambda **_kwargs: None)
        dashboard = Dashboard(root, controller)
        self.addCleanup(dashboard.close)
        root.geometry("820x560")
        root.update()
        dashboard.open_learning()
        window = dashboard.learning
        window.window.geometry("480x400")
        timings = []

        def select(widget, value):
            self.assertIn(value, widget.cget("values"))
            widget.set(value)
            widget.event_generate("<<ComboboxSelected>>")
            root.update()

        def send(text, expected):
            self.assertNotEqual(text, window.academy.activity.example)
            window.entry.insert(0, text)
            started = time.perf_counter()
            window.send_button.invoke()
            root.update()
            timings.append((time.perf_counter() - started) * 1000)
            log = window.log.get("1.0", "end")
            self.assertIn(expected, log)
            self.assertLessEqual(len(window.session.history), 2)
            self.assertEqual(window.entry.get(), "")
            return log

        def advance():
            self.assertEqual(window.next.cget("state"), "normal")
            window.next.invoke()
            root.update()

        def start(track):
            select(window.level, track)
            window.start.invoke()
            root.update()
            self.assertIn(track, window.progress.cget("text"))
            self.assertLessEqual(window.exercise.winfo_x() + window.exercise.winfo_width(),
                                 window.exercise.master.winfo_width())

        select(window.practice, "Japanese")
        with patch.object(controller, "submit_learning", side_effect=AssertionError("Unexpected model request")):
            start("Business Japanese")
            send("よろしくお願いします。", "初対面の挨拶")
            self.assertEqual(window.next.cget("state"), "disabled")
            send("はじめまして、製品企画の黒田と申します。", "本日はどのようなご用件")
            send("新製品の納期についてご相談に参りました。", "承知しました。ありがとうございます。")
            advance()
            send("恐れ入りますが、新しい見積書をご確認いただけないでしょうか。", "いつまでにお返事")
            advance()
            select(window.explanation, "Nepali")
            send("森さんはただ今不在です。伝言を承りましょうか。", "बाहिरी व्यक्तिसँग")
            send("森はただ今不在です。ご伝言をお預かりできます。", "復唱していただけますか")
            self.assertEqual(window.next.cget("state"), "disabled")
            send("折り返しは不要ですね。", "復唱していただけますか")
            send("お見積りの件で、青木様に折り返しですね。", "はい、そのとおりです")
            advance()
            send("微熱があるため、本日は欠勤いたします。", "引き継ぎが必要な業務")
            advance()
            send("バスが遅れていて遅れます。", "何時ごろ到着する")
            self.assertEqual(window.next.cget("state"), "disabled")
            log = send("１０時２０分に出社する予定です。", "朝の打ち合わせ")
            self.assertIn("到着の目安は10時20分ですね。", log)
            advance()
            send("会議を延期できますか。来週の午後５時は都合が悪いです。", "候補日と時間")
            log = send("金曜日の午前１１時半はいかがですか。", "お返事はいつまで")
            self.assertIn("金曜日の午前11時半ですね。", log)
            self.assertEqual(window.status.cget("text"), "Lesson complete.")
            window.end.invoke()
            self.assertFalse(window.log.get("1.0", "end").strip())

            start("Keigo")
            select(window.explanation, "English")
            send("お客様がこちらのパンフレットをお読みになった後、お客様が拝見します。", "customer's action")
            send("こちらの契約書をご覧ください。", "資料はどちらに")
            advance()
            select(window.explanation, "Japanese")
            send("明後日の午後２時に私はいらっしゃいます。", "自分が取引先を訪問")
            send("本日１６時ごろ御社に伺いたいのですが。", "受付でどなたを")
            advance()
            send("梱包が終わった。", "過去の丁寧形")
            send("発送の準備が完了しました。", "確認が必要な箇所")
            advance()
            send("森部長が第一会議室に参ります。", "部長の動作に尊敬語")
            send("森部長は第二会議室にお越しになります。", "会議室の準備")
            advance()
            send("弊社の森部長が御社に参ります。", "役職や敬称を付けずに")
            send("森が貴社の大阪支店に参ります。", "何時ごろ到着")
            self.assertEqual(window.status.cget("text"), "Lesson complete.")
        print(f"Workplace desktop acceptance: {len(timings)} turns, "
              f"median {median(timings):.2f} ms, max {max(timings):.2f} ms")
