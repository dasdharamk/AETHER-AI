import json
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

from core.controller import ApplicationController
from core.conversation import ConversationError
from core.learning import EXERCISES, LearningSession, generate_feedback, parse_feedback
from gui import Dashboard


def answer(issues=()):
    return json.dumps({
        "reply": "That sounds like a good afternoon.", "issues": list(issues),
        "model_sentence": "", "next_prompt": "What happened next?",
    })


CORRECTION = {"category": "grammar", "original": "go", "alternative": "went",
              "reason": "Use the past tense.", "language": "en"}


class LearningTests(unittest.TestCase):
    def test_mode_budgets_and_source_evidence(self):
        for mode, limit in (("Friend", 1), ("Teacher", 2), ("Strict", 4)):
            turn = LearningSession(EXERCISES[0]).begin("I go yesterday.", mode, "en")
            self.assertEqual(len(parse_feedback(answer([CORRECTION] * limit), turn).issues), limit)
            with self.assertRaises(ConversationError):
                parse_feedback(answer([CORRECTION] * (limit + 1)), turn)
        for bad in ({**CORRECTION, "original": "gone"}, {**CORRECTION, "language": "ja"}):
            with self.assertRaises(ConversationError):
                parse_feedback(answer([bad]), turn)
        with self.assertRaises(ConversationError):
            parse_feedback("invalid JSON", turn)

    def test_valid_variant_and_explanation_language(self):
        session = LearningSession(EXERCISES[1])
        turn = session.begin("ネパール出身です。", "Teacher", "ne")
        messages = json.loads(turn.messages()[1]["content"])
        self.assertEqual(messages["explanation_language"], "Nepali")
        self.assertEqual(messages["practice_language"], "Japanese")
        self.assertIn("～出身です", messages["rubric"])
        response = json.dumps({"reply": "いいですね。", "issues": [], "model_sentence": "", "next_prompt": ""})
        self.assertEqual(parse_feedback(response, turn).issues, ())

    def test_cancel_and_duplicate_completion_do_not_commit(self):
        session = LearningSession(EXERCISES[0])
        canceled = session.begin("I went home.", "Teacher", "en")
        session.cancel()
        feedback = parse_feedback(answer(), canceled)
        self.assertFalse(session.finish(canceled, feedback))
        turn = session.begin("I went home.", "Teacher", "en")
        self.assertTrue(session.finish(turn, feedback))
        self.assertFalse(session.finish(turn, feedback))
        self.assertEqual(len(session.history), 1)

    def test_cancel_closes_local_response(self):
        session = LearningSession(EXERCISES[0])
        turn = session.begin("I went home.", "Teacher", "en")
        closed = []

        def stream(messages, stop, *, structured):
            self.assertTrue(structured)
            try:
                stop.set()
                yield answer()
            finally:
                closed.append(True)

        self.assertIsNone(generate_feedback(Mock(stream=stream), turn))
        self.assertEqual(closed, [True])

    def test_learning_queue_never_dispatches_learner_text(self):
        dispatch = Mock()
        controller = ApplicationController(dispatch)
        turn = LearningSession(EXERCISES[0]).begin("/camera", "Friend", "ne")
        controller.commands.put(turn)
        controller.commands.put("/help")
        def stream(*args, **kwargs):
            yield answer()
        with patch("core.controller.OllamaProvider", return_value=Mock(stream=stream)):
            self.assertEqual(controller.next_command(lambda: {}), "/help")
        dispatch.assert_not_called()
        events = list(controller.events.queue)
        self.assertNotIn(("user", "/camera"), events)
        self.assertTrue(any(kind == "learning" for kind, _ in events))

    def test_dashboard_text_flow_and_unavailable_feedback(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        controller = ApplicationController(Mock())
        controller.submit_learning = Mock(return_value=True)
        dashboard = Dashboard(root, controller)
        dashboard.open_learning()
        window = dashboard.learning
        window.start_session()
        window.entry.insert(0, "I go yesterday.")
        window.send()
        turn = window.session.pending
        window.receive(turn, None, "Local model unavailable.")
        self.assertEqual(window.entry.get(), "I go yesterday.")
        self.assertIn("Exercise example", window.log.get("1.0", "end"))
        window.send()
        turn = window.session.pending
        window.receive(turn, parse_feedback(answer([CORRECTION]), turn), None)
        self.assertIn("Use the past tense.", window.log.get("1.0", "end"))
        window.end_session()
        self.assertIsNone(window.session)
        self.assertEqual(window.log.get("1.0", "end").strip(), "")
        window.close()
