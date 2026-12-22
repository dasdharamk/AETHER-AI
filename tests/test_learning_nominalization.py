import json
import unittest
from unittest.mock import Mock

from core.learning import EXERCISES, LearningSession, generate_feedback


def answer(reply="そうなんですね。", question="どんな活動が好きですか。", *, issues=None):
    def stream(*args, **kwargs):
        response = {"reply": reply, "next_prompt": question}
        if issues is not None:
            response.update(issues=issues, model_sentence="")
        yield json.dumps(response, ensure_ascii=False)

    return Mock(stream=stream)


class NominalizationAndDialogueTests(unittest.TestCase):
    def test_nominalizers_generalize_with_localized_reasons(self):
        for text, expected, language, evidence in (
            ("私は絵を描くが好きです。", "私は絵を描くのが好きです。", "ne", "शब्दकोश"),
            ("人前で歌うが得意です。", "人前で歌うのが得意です。", "ja", "辞書形"),
            ("子供は一人で泳ぐができます。", "子供は一人で泳ぐことができます。", "en", "dictionary form"),
        ):
            with self.subTest(text=text):
                session = LearningSession(EXERCISES[1])
                turn = session.begin(text, "Teacher", language)
                feedback = generate_feedback(answer(), turn)
                self.assertEqual(feedback.model_sentence, expected)
                self.assertEqual(len(feedback.issues), 1)
                self.assertEqual(feedback.issues[0].category, "grammar")
                self.assertIn(evidence, feedback.issues[0].reason)

    def test_existing_nominalizers_and_conjunction_ga_are_preserved(self):
        for text in ("猫と遊ぶのが好きです。", "休日に読むことが好きです。",
                     "犬と泳ぐことができます。", "コーヒーを飲むが、砂糖は入れません。"):
            turn = LearningSession(EXERCISES[1]).begin(text, "Teacher", "ne")
            self.assertIsNone(turn.authored_correction(), text)
        turn = LearningSession(EXERCISES[1]).begin("休日に読むことが好きです。", "Teacher", "ne")
        issue = dict(category="grammar", original="読むことが好き", alternative="読むのが好き",
                     reason="यो रूप सुधार्नुहोस्।", language="ja")
        feedback = generate_feedback(answer(issues=[issue]), turn)
        self.assertEqual(feedback.issues, ())
        self.assertEqual(feedback.model_sentence, "")

    def test_drink_topic_takes_priority_over_movie_history(self):
        session = LearningSession(EXERCISES[1])
        session.history.append(("映画を見ました。", "どんな映画が好きですか。"))
        turn = session.begin("最近は家で紅茶を飲みます。", "Teacher", "ne")
        feedback = generate_feedback(answer("映画はいいですね。", "また映画を見たいですか。", issues=[]), turn)
        self.assertNotIn("映画", feedback.reply)
        self.assertRegex(feedback.next_prompt, "飲|紅茶")

    def test_reply_has_one_statement_and_followup_rejects_recent_duplicate(self):
        session = LearningSession(EXERCISES[1])
        session.history.append(("コーヒーが好きです。", "そうなんですね。\nどんな飲み物が好きですか。"))
        turn = session.begin("紅茶もよく飲みます。", "Teacher", "ne")
        feedback = generate_feedback(answer(
            "どんな飲み物が好きですか？紅茶もいいですね。よく飲みますか？",
            "どんな飲み物が好きですか？家でも飲みますか？", issues=[]
        ), turn)
        self.assertEqual(feedback.reply, "紅茶もいいですね。")
        self.assertNotIn("どんな飲み物が好き", feedback.next_prompt)
        self.assertRegex(feedback.next_prompt, r"飲.+か。$")
