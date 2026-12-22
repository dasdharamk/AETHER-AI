"""Shared verification for Japanese time anchors and mixed technical text."""

import json
import unittest

from core.interview import BY_SKILL, InterviewPractice
from core.japanese_grammar import tense_corrections
from core.learning import (
    EXERCISES, LearningSession, authored_feedback, interview_feedback, parse_feedback, workplace_feedback,
)
from test_interview import exercise_for as interview_exercise
from test_workplace_grammar import REQUEST, SELF, exercise_for as workplace_exercise


class JapaneseTenseTests(unittest.TestCase):
    def test_shared_tense_repairs_and_scoring(self):
        examples = (
            ("昨年、PythonとHTMLを勉強します。", "昨年、PythonとHTMLを勉強しました。"),
            ("昨日、SQLを使いません。", "昨日、SQLを使いませんでした。"),
            ("去年はJavaScriptを学びます。", "去年はJavaScriptを学びました。"),
            ("先週、資料を確認します。", "先週、資料を確認しました。"),
            ("以前、HTMLを教えます。", "以前、HTMLを教えました。"),
            ("以前はJavaScriptを使います。", "以前はJavaScriptを使いました。"),
            ("明日、資料を送付しました。", "明日、資料を送付します。"),
            ("来年はSQLを勉強しませんでした。", "来年はSQLを勉強しません。"),
            ("現在、Pythonで開発していました。", "現在、Pythonで開発しています。"),
            ("昨年、Python, HTML, JavaScriptを勉強します.", "昨年、Python, HTML, JavaScriptを勉強しました."),
        )
        interview = interview_exercise("introduction")
        business, keigo, jlpt = workplace_exercise(REQUEST), workplace_exercise(SELF), EXERCISES[1]
        for text, expected in examples:
            with self.subTest(text=text):
                for exercise in (business, keigo, interview, jlpt):
                    turn = LearningSession(exercise).begin(text, "Teacher", "ne")
                    if exercise is interview:
                        practice = InterviewPractice(BY_SKILL[exercise.skill], "Beginner")
                        feedback = interview_feedback(practice, turn)
                        self.assertIn("3/4" if expected else "4/4", feedback.coaching)
                    elif exercise is jlpt:
                        feedback = authored_feedback(turn)
                    else:
                        feedback = workplace_feedback(turn)
                    self.assertEqual(feedback.model_sentence if feedback else "", expected)
                    if expected:
                        self.assertEqual(feedback.issues[0].category, "grammar")
                        self.assertIn("रूप", feedback.issues[0].reason)

    def test_preserve_contexts_and_correct_variants(self):
        for text in (
            "昨年、Pythonを勉強しました。",
            "去年はSQLを毎日使っていました。",
            "現在、JavaScriptを学んでいます。",
            "今、資料の確認が終わりました。",
            "今、休憩していました。",
            "明日、ミーティングが入っていました。",
            "昨日からHTMLを勉強しています。",
            "以前からPythonを使います。",
            "先週買った本を読みます。",
            "昨日なら会議に出席できました。",
            "昨日、SQLを使うと決めました。",
            "昨日は会議でしたが、明日も参加します。",
            "明日までに資料を提出しました。",
            "明日、仕事が終わったら映画を見ます。",
            "明日はSQLを使います。",
            "来年はJavaScriptを学びます。",
            "彼は「昨年、Pythonを勉強します。」という文を読みました。",
            "誤文の例です。「昨日、SQLを使います。\n先週、資料を送ります。」",
            "「翌日、資料を送りました。」",
            "映画の中で、主人公は昨日の出来事を話します。",
        ):
            with self.subTest(text=text):
                self.assertEqual(list(tense_corrections(text, "en")), [])

    def test_jlpt_protects_valid_and_quoted_tense_from_model_edits(self):
        for text in ("先週買った本を読みます。", "「もっと本を読みます。」と答えました。"):
            turn = LearningSession(EXERCISES[1]).begin(text, "Teacher", "en")
            raw = json.dumps({
                "reply": "ありがとうございます。", "next_prompt": "どんな本ですか。", "model_sentence": "",
                "issues": [{"category": "grammar", "language": "ja", "original": "読みます",
                            "alternative": "読みました", "reason": "Use the polite past tense."}],
            })
            self.assertFalse(parse_feedback(raw, turn).issues)
