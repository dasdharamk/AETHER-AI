import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

from core.learning import EXERCISES, LearningSession, generate_feedback, parse_feedback
from gui import build_info
from interface.learning import LearningWindow


class LearningWorkspaceTests(unittest.TestCase):
    def test_loaded_build_reports_workspace_modules(self):
        info = build_info()
        root = Path(__file__).resolve().parents[1]
        self.assertEqual(Path(info["checkout"]), root)
        self.assertEqual(info["python"], sys.executable)
        self.assertEqual(Path(info["loaded_code_paths"]["learning_generation"]), root / "core" / "learning.py")
        self.assertEqual(Path(info["loaded_code_paths"]["learning_voice_recognizer"]), root / "voice" / "listener.py")
        self.assertRegex(info["build"], r"^8C\.4-[a-f0-9]{12}$")
        self.assertEqual(info["build"], build_info()["build"])

    def test_past_adverb_produces_grammar_feedback_and_nepali_reason(self):
        session = LearningSession(EXERCISES[1])
        session.history.append(("映画が好きです。", "何をしましたか。"))
        for text, alternative in (("昨日、友達と映画を見ます。", "見ました"),
                                  ("先週、公園に行きます。今、大阪に住んでいます。", "行きました")):
            turn = session.begin(text, "Teacher", "ne")

            def stream(*args, **kwargs):
                yield json.dumps({"reply": "そうなんですね。", "next_prompt": "どんなことが楽しかったですか。"})

            feedback = generate_feedback(Mock(stream=stream), turn)
            self.assertEqual([(item.category, item.alternative) for item in feedback.issues],
                             [("grammar", alternative)])
            self.assertIn("भूतकाल", feedback.issues[0].reason)
            self.assertTrue(session.finish(turn, feedback))
        self.assertTrue(feedback.model_sentence.endswith("今、大阪に住んでいます。"))

    def test_valid_past_and_present_forms_stay_available(self):
        session = LearningSession(EXERCISES[1])
        for text in ("昨日、映画を見ました。", "毎週、映画を見ます。", "明日、映画を見ます。"):
            turn = session.begin(text, "Teacher", "ne")
            self.assertIsNone(turn.authored_correction())
            session.cancel()
        turn = session.begin("私はネパール出身です。", "Teacher", "ne")
        issue = {"category": "grammar", "language": "ja", "original": "出身です", "alternative": "来ました",
                 "reason": "यो वाक्य सही छैन।"}
        response = json.dumps(dict(reply="そうなんですね。", issues=[issue], model_sentence="", next_prompt=""))
        self.assertFalse(parse_feedback(response, turn).issues)

    def test_obvious_mismatches_suggest_switching_and_leave_session_uncommitted(self):
        for exercise, text, expected in ((EXERCISES[1], "I live in Tokyo.", "choose English"),
                                         (EXERCISES[0], "日本に住んでいます。", "choose Japanese"),
                                         (EXERCISES[1], "म जापानमा बस्छु।", "Nepali is available for explanations")):
            session = LearningSession(exercise)
            with self.assertRaisesRegex(ValueError, expected):
                session.begin(text, "Teacher", "ne")
            self.assertIsNone(session.pending)
            self.assertFalse(session.history)

    def test_failure_details_are_visible_in_status_without_erasing_draft(self):
        session = LearningSession(EXERCISES[1])
        turn = session.begin("昨日、友達と映画を見ます。", "Teacher", "ne")
        window = Mock(session=session)
        detail = "The local model returned invalid feedback in reply (too long)."
        LearningWindow.receive(window, turn, None, detail)
        self.assertEqual(window.status.configure.call_args.kwargs["text"], f"{detail} Draft kept.")
        window.entry.delete.assert_not_called()

    def test_unsupported_model_suggestion_does_not_discard_valid_conversation(self):
        turn = LearningSession(EXERCISES[1]).begin("猫が好きです。", "Teacher", "ne")
        issue = {"category": "grammar", "language": "ja", "original": "previous turn", "alternative": "好きでした",
                 "reason": "यो वाक्य सही छैन।"}
        response = json.dumps(dict(reply="そうなんですね。", issues=[issue],
                                   model_sentence="", next_prompt="どんな猫が好きですか。"))

        def stream(*args, **kwargs):
            yield response

        feedback = generate_feedback(Mock(stream=stream), turn)
        self.assertFalse(feedback.issues)
        self.assertIn("omitted", feedback.notice)
        self.assertEqual(feedback.next_prompt, "どんな猫が好きですか。")
