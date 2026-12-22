import json
import unittest
from unittest.mock import Mock

from core.learning import EXERCISES, LearningSession, generate_feedback, parse_feedback


def payload(issues=(), prompt="", model_sentence=""):
    return json.dumps({"reply": "こんにちは。", "issues": list(issues),
                       "model_sentence": model_sentence, "next_prompt": prompt}, ensure_ascii=False)


class MultilingualLearningTests(unittest.TestCase):
    def test_arrival_rules_cover_new_places_and_preserve_correct_clauses(self):
        for mode, language, marker in (("Teacher", "ne", "भूतकाल"),
                                       ("Friend", "ja", "過去形"),
                                       ("Strict", "en", "polite past")):
            with self.subTest(mode=mode):
                text = "私はブラジルから来ます。今、大阪に住んでいます。"
                session = LearningSession(EXERCISES[1])
                session.history.append(("はじめまして。", "自己紹介をお願いします。"))
                turn = session.begin(text, mode, language)

                def stream(*args, **kwargs):
                    yield '{"reply":"大阪に住んでいるんですね。","next_prompt":"大阪で何をするのが好きですか。"}'

                result = generate_feedback(Mock(stream=stream), turn)
                self.assertEqual(result.model_sentence, "私はブラジルから来ました。今、大阪に住んでいます。")
                self.assertEqual([issue.original for issue in result.issues], ["来ます"])
                self.assertIn(marker, result.issues[0].reason)
                self.assertTrue(result.next_prompt.endswith("か。"))

    def test_present_and_explicit_future_or_habit_are_not_authored_errors(self):
        for text in ("今、日本に住んでいます。", "明日、東京から来ます。", "毎日学校から来ます。",
                     "明日の予定です。京都から来ます。", "友達が京都から来ます。",
                     "カナダから来ました。今、神戸に住んでいます。"):
            turn = LearningSession(EXERCISES[1]).begin(text, "Teacher", "ne")
            self.assertIsNone(turn.authored_correction(), text)
        future = LearningSession(EXERCISES[1]).begin("明日、東京から来ます。", "Strict", "ja")
        issue = dict(category="grammar", language="ja", original="来ます", alternative="来ました",
                     reason="過去形を使います。")
        self.assertEqual(parse_feedback(payload([issue]), future).issues, ())

    def test_protected_residence_survives_false_grammar_claim_and_model_rewrite(self):
        text = "今、日本に住んでいます。猫が好きです。"
        turn = LearningSession(EXERCISES[1]).begin(text, "Strict", "ne")
        issue = dict(category="grammar", language="ja", original="日本に住んでいます",
                     alternative="日本に住んでいました", reason="यो वाक्यमा भूतकाल प्रयोग गर्नुहोस्।")
        result = parse_feedback(payload([issue], "Tell me more.", issue["alternative"]), turn)
        self.assertEqual(result.issues, ())
        self.assertEqual(result.model_sentence, "")
        self.assertIn("町", result.next_prompt)

    def test_wrong_explanation_language_omits_issue_but_keeps_follow_up(self):
        turn = LearningSession(EXERCISES[1]).begin("犬が好きでしたです。", "Teacher", "ne")
        issue = dict(category="grammar", language="ja", original="でしたです", alternative="でした",
                     reason="日本語では「でした」を使います。")
        prompt = "どんな犬が好きですか。"
        result = parse_feedback(payload([issue], prompt), turn)
        self.assertEqual(result.issues, ())
        self.assertEqual(result.next_prompt, prompt)

    def test_style_is_optional_and_never_rewrites_the_learner_sentence(self):
        issue = dict(category="style", language="en", original="met a friend", alternative="caught up with a friend",
                     reason="This is another natural phrase for an informal chat.")
        for mode in ("Friend", "Teacher", "Strict"):
            with self.subTest(mode=mode):
                turn = LearningSession(EXERCISES[0]).begin("I took the bus and met a friend yesterday.", mode, "en")
                result = parse_feedback(payload([issue], "Where did you meet?", issue["alternative"]), turn)
                self.assertEqual(len(result.issues), int(mode == "Strict"))
                self.assertEqual(result.model_sentence, "")
