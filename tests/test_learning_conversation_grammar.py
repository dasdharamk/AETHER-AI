import json
import unittest
from unittest.mock import Mock

from core.learning import EXERCISES, LearningSession, generate_feedback


def model_answer(reply="そうなんですね。", next_prompt="どこから来ましたか。", *, grammar=False):
    def stream(*args, **kwargs):
        record = {"reply": reply, "next_prompt": next_prompt}
        if grammar:
            record.update(issues=[], model_sentence="")
        yield json.dumps(record, ensure_ascii=False)
    return Mock(stream=stream)


class ConversationGrammarTests(unittest.TestCase):
    def test_teacher_introduction_acknowledges_current_detail_and_moves_past_origin(self):
        for answer, detail, question in (
            ("ネパールから来ました。今は京都でITを勉強しています。", "京都でITを勉強しているんですね。",
             "どうして京都を選んだのですか。"),
            ("台湾出身です。今は大阪で働いています。", "大阪で働いているんですね。",
             "どうして大阪を選んだのですか。"),
            ("カナダから来ました。", "カナダから来たんですね。", "今はどこに住んでいますか。"),
        ):
            with self.subTest(answer=answer):
                session = LearningSession(EXERCISES[1])
                turn = session.begin(answer, "Teacher", "en")
                fields = json.loads(turn.messages()[1]["content"])
                self.assertEqual(fields["opening_question"], session.exercise.prompt)
                feedback = generate_feedback(
                    model_answer(reply=answer, grammar=not turn.dialogue_only()), turn,
                )
                self.assertEqual((feedback.reply, feedback.next_prompt), (detail, question))
                self.assertTrue(session.finish(turn, feedback))
                followup = session.begin("学校が好きです。", "Teacher", "en")
                fields = json.loads(followup.messages()[1]["content"])
                self.assertEqual(fields["previous_question"], question)
                self.assertEqual(fields["recent_learner_turns"], [answer])
                result = generate_feedback(
                    model_answer(next_prompt=question, grammar=not followup.dialogue_only()), followup,
                )
                self.assertNotEqual(result.next_prompt, question)

    def test_teacher_can_follow_origin_and_current_activity_across_turns(self):
        session = LearningSession(EXERCISES[1])
        turn = session.begin("カナダ出身です。", "Teacher", "en")
        self.assertTrue(session.finish(turn, generate_feedback(model_answer(), turn)))
        turn = session.begin("今は福岡で日本語を勉強しています。", "Teacher", "en")
        result = generate_feedback(model_answer(grammar=not turn.dialogue_only()), turn)
        self.assertEqual(result.reply, "福岡で日本語を勉強しているんですね。")
        self.assertEqual(result.next_prompt, "どうして福岡を選んだのですか。")

    def test_japanese_followup_no_longer_contains_the_introduction_rubric_or_examples(self):
        session = LearningSession(EXERCISES[1])
        session.history.append(("昨日、映画を見ました。", "はじめまして。\nどこから来ましたか。"))
        turn = session.begin("アクション映画を見ました。", "Teacher", "ne")
        fields = json.loads(turn.messages()[1]["content"])
        self.assertEqual(fields["learner_text"], turn.text)
        self.assertEqual(fields["recent_learner_turns"], ["昨日、映画を見ました。"])
        self.assertNotIn("previous_question", fields)
        self.assertTrue({"exercise", "example", "rubric"}.isdisjoint(fields))

    def test_movie_context_avoids_repeated_and_intro_questions_then_follows_new_topic(self):
        session = LearningSession(EXERCISES[1])
        session.history.append(("映画を見ました。", "そうなんですね。\nどんな映画が好きですか。"))
        movie = session.begin("また友達と映画を見たいです。", "Teacher", "ne")
        feedback = generate_feedback(model_answer(reply="はじめまして。", next_prompt="どんな映画が好きですか。",
                                                  grammar=True), movie)
        self.assertNotIn("はじめまして", feedback.reply)
        self.assertIn("場面", feedback.next_prompt)
        self.assertTrue(session.finish(movie, feedback))
        topic_change = session.begin("最近、料理を始めました。", "Teacher", "ne")
        feedback = generate_feedback(model_answer(next_prompt="どんな映画が好きですか。", grammar=True), topic_change)
        self.assertIn("料理", feedback.next_prompt)

    def test_general_adjective_verb_and_particle_patterns_have_localized_explanations(self):
        for text, expected in (
            ("宿題は難しいでした。今日は休みです。", "宿題は難しかったです。今日は休みです。"),
            ("水を飲みましたです。", "水を飲みました。"),
            ("図書館に雑誌を読みました。", "図書館で雑誌を読みました。"),
        ):
            with self.subTest(text=text):
                turn = LearningSession(EXERCISES[1]).begin(text, "Teacher", "ne")
                feedback = generate_feedback(model_answer(), turn)
                self.assertEqual(feedback.model_sentence, expected)
                self.assertEqual(len(feedback.issues), 1)
                self.assertEqual(feedback.issues[0].category, "grammar")
                self.assertRegex(feedback.issues[0].reason, r"[\u0900-\u097f]")

    def test_similar_valid_forms_are_not_rewritten_by_authored_rules(self):
        for text in (
            "映画は面白かったです。", "部屋はきれいでした。", "図書館に本を読みに行きます。",
            "カフェでコーヒーを飲みました。", "明日は友達に会います。",
        ):
            with self.subTest(text=text):
                turn = LearningSession(EXERCISES[1]).begin(text, "Strict", "ja")
                self.assertIsNone(turn.authored_correction())
                result = generate_feedback(model_answer(grammar=True), turn)
                self.assertEqual(result.issues, ())
                self.assertEqual(result.model_sentence, "")
