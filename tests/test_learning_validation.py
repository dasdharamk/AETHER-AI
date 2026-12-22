import json
import unittest

from core.learning import EXERCISES, MAX_RESPONSE, InvalidFeedback, LearningSession, parse_feedback


def response(**fields):
    defaults = {"reply": "Two more books sounds good.", "issues": [],
                "model_sentence": "", "next_prompt": "What did you borrow?"}
    return json.dumps(defaults | fields)


class LearningValidationTests(unittest.TestCase):
    def setUp(self):
        self.turn = LearningSession(EXERCISES[0]).begin("Then I borrow two more.", "Teacher", "ne")

    def test_reply_failure_identifies_exact_reason_without_including_content(self):
        for value, reason in (("x" * 301, "too long"), ([], "expected string"), (" ", "empty")):
            with self.subTest(reason=reason), self.assertRaises(InvalidFeedback) as error:
                parse_feedback(response(reply=value), self.turn)
            self.assertEqual((error.exception.field, error.exception.problem), ("reply", reason))
        with self.assertRaises(InvalidFeedback) as error:
            parse_feedback('{"issues":[],"model_sentence":"","next_prompt":""}', self.turn)
        self.assertEqual((error.exception.field, error.exception.problem), ("reply", "missing"))

    def test_untrusted_structure_and_excessive_nesting_are_rejected(self):
        for raw in (response(extra="unexpected"), response() + "{}", " " * (MAX_RESPONSE + 1),
                    response().replace('"reply":', '"reply":"older","reply":'),
                    "[" * 1100 + "]" * 1100, response(reply="bad\x00value")):
            with self.subTest(size=len(raw)), self.assertRaises(InvalidFeedback):
                parse_feedback(raw, self.turn)

    def test_nepali_reason_and_source_span_are_preserved(self):
        issue = dict(category="grammar", original=" borrow ", alternative="borrowed",
                     reason="भूतकालमा ‘borrowed’ प्रयोग गर्नुहोस्।", language="en")
        result = parse_feedback(response(issues=[issue]), self.turn)
        self.assertEqual(result.issues[0].original, " borrow ")
        self.assertEqual(result.issues[0].reason, issue["reason"])
        self.assertTrue(result.next_prompt.endswith("?"))
        schema = self.turn.response_schema()
        self.assertEqual(schema["properties"]["reply"]["maxLength"], 300)
        self.assertEqual(schema["properties"]["issues"]["maxItems"], 2)

    def test_next_turn_includes_the_actual_displayed_follow_up(self):
        session = LearningSession(EXERCISES[0])
        turn = session.begin("I borrowed two books.", "Friend", "en")
        feedback = parse_feedback(response(), turn)
        self.assertTrue(session.finish(turn, feedback))
        follow_up = session.begin("A novel and a cookbook.", "Teacher", "ne")
        history = json.loads(follow_up.messages()[1]["content"])["recent"]
        self.assertEqual(history, [[turn.text, f"{feedback.reply}\n{feedback.next_prompt}"]])

    def test_authored_examples_constrain_meaning_and_selected_explanation(self):
        english = LearningSession(EXERCISES[0])
        english.history.append(("Yesterday I returned two books.", "What did you do next?"))
        japanese = LearningSession(EXERCISES[1])
        for turn, expected in (
            (english.begin("Then I borrow two more.", "Teacher", "en"), ("borrow", "borrowed")),
            (japanese.begin("ネパールから来ましたです。", "Teacher", "ne"), ("来ましたです", "来ました")),
        ):
            original, alternative, sentence, reason = turn.authored_correction()
            self.assertEqual((original, alternative), expected)
            issue = dict(category="grammar", original=original, alternative=alternative,
                         reason=reason, language=turn.exercise.language)
            self.assertEqual(parse_feedback(response(issues=[issue], model_sentence=sentence), turn).issues[0].reason,
                             reason)
            with self.assertRaises(InvalidFeedback):
                parse_feedback(response(issues=[issue | {"alternative": "return"}], model_sentence=sentence), turn)
