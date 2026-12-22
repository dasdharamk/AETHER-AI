import json
import unittest
from unittest.mock import Mock, patch

from core.controller import ApplicationController, _frontend
from core.conversation import ConversationError
from core.learning import EXERCISES, InvalidFeedback, LearningSession, generate_feedback
from interface.learning import LearningWindow


class DesktopLearningTests(unittest.TestCase):
    def setUp(self):
        self.session = LearningSession(EXERCISES[0])
        self.turn = self.session.begin("Yesterday I go to school.", "Teacher", "en")

    def test_local_correction_is_independent_of_model_dialogue(self):
        def stream(messages, stop, *, structured):
            self.assertEqual(set(structured["properties"]), {"reply", "next_prompt"})
            fields = json.loads(messages[1]["content"])
            self.assertEqual(fields["learner_text"], "Yesterday I went to school.")
            yield '{"reply":"I hope school went well.",'
            yield '"next_prompt":"What did you study?"}'

        feedback = generate_feedback(Mock(stream=stream), self.turn)
        self.assertEqual(feedback.model_sentence, "Yesterday I went to school.")
        self.assertEqual((feedback.issues[0].original, feedback.issues[0].alternative), ("go", "went"))
        self.assertIn("past tense", feedback.issues[0].reason)
        self.assertTrue(self.session.finish(self.turn, feedback))
        self.assertIn(feedback.next_prompt, self.session.history[0][1])

    def test_controller_exposes_validation_details_and_distinct_provider_failures(self):
        controller = ApplicationController(Mock())
        for failure, expected in (
            (InvalidFeedback("reply", "too long"), "reply (too long)"),
            (ConversationError("timeout"), "timed out"),
            (ConversationError("response_truncated"), "output limit"),
            (ConversationError("model_missing"), "qwen2.5:3b"),
        ):
            with self.subTest(expected=expected), patch("core.controller.generate_feedback", side_effect=failure):
                controller._run_learning(self.turn)
                _, (turn, feedback, error) = next(
                    event for event in list(controller.events.queue) if event[0] == "learning"
                )
                self.assertIs(turn, self.turn)
                self.assertIsNone(feedback)
                self.assertIn(expected, error)
                while not controller.events.empty():
                    controller.events.get_nowait()

    def test_failed_dialogue_shows_local_correction_without_clearing_draft(self):
        window = Mock(session=self.session)
        LearningWindow.receive(window, self.turn, None, "The local model returned invalid feedback in reply (empty).")
        window.entry.delete.assert_not_called()
        window.entry.insert.assert_not_called()
        self.assertIn("reply (empty)", window._append.call_args_list[0].args[0])
        self.assertIn("Yesterday I went to school.", window._append.call_args_list[1].args[0])
        self.assertEqual(window._issues.call_args.args[0][0].alternative, "went")
        self.assertFalse(self.session.history)

    def test_dashboard_allows_brief_memory_recovery_without_lowering_floor(self):
        controller = ApplicationController(Mock())
        token = _frontend.set(controller)
        try:
            with (patch("core.controller.available_memory_gib", side_effect=[2.38, 4.2, 4.2]),
                  patch("core.controller.generate_feedback", return_value=None) as generate):
                controller._run_learning(self.turn)
                generate.assert_called_once()
        finally:
            _frontend.reset(token)
