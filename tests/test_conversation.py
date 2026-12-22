import io
import json
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

import main
from core.conversation import Conversation, ConversationError, NEPALI_UNAVAILABLE
from core.ollama import OllamaProvider
from core.routing import route


class ConversationTests(unittest.TestCase):
    def test_repeated_hindi_reply_gets_nepali_fallback_without_committing_hindi(self):
        provider = Mock()
        provider.reply.return_value = "आप सुबह चल सकते हैं।"
        chat = Conversation(provider)
        question = "बिहान हिँड्न मिल्छ?"
        self.assertEqual(chat.reply(question, "ne"), NEPALI_UNAVAILABLE)
        self.assertEqual(list(chat.turns), [(question, NEPALI_UNAVAILABLE)])
        self.assertEqual(provider.reply.call_count, 2)

    def test_context_language_and_reset(self):
        provider = Mock()
        provider.reply.return_value = "answer"
        session = Conversation(provider)
        for index in range(4):
            session.reply(f"question {index}", "en")
        session.reply("続けて", "ja")
        messages = provider.reply.call_args.args[0]
        self.assertIn("Japanese", messages[0]["content"])
        self.assertEqual([m["content"] for m in messages[1::2]], [
            "question 1", "question 2", "question 3", "続けて"
        ])
        session.reset()
        session.reply("थप भन्नुहोस्", "ne")
        messages = provider.reply.call_args.args[0]
        self.assertEqual([m["role"] for m in messages], ["system", "user"])
        self.assertIn("Nepali", messages[0]["content"])

    def test_context_budget_and_failed_turns(self):
        provider = Mock()
        provider.reply.side_effect = ["a" * 580, ConversationError("timeout"), "ok"]
        session = Conversation(provider)
        session.reply("first", "en")
        with self.assertRaisesRegex(ConversationError, "timeout"):
            session.reply("second", "en")
        with self.assertRaisesRegex(ConversationError, "message_too_long"):
            session.reply("x" * 601, "en")
        session.reply("third question uses up the remaining context", "en")
        self.assertEqual(len(provider.reply.call_args.args[0]), 2)
        self.assertEqual([user for user, _ in session.turns], ["first", "third question uses up the remaining context"])

    def test_spoken_followup_keeps_correction_and_latest_request_in_order(self):
        session = Conversation(Mock())
        session.commit("My flight leaves Monday.", "Your flight leaves Monday.", False)
        session.commit("Actually, it leaves Tuesday.", "Tuesday.", False)

        messages, _ = session.messages("What day is it again?", "en", spoken=True)

        self.assertIn("Apply the user's latest corrections", messages[0]["content"])
        self.assertIn("one or two short sentences", messages[0]["content"])
        self.assertEqual([message["content"] for message in messages[1:] if message["role"] == "user"], [
            "My flight leaves Monday.", "Actually, it leaves Tuesday.", "What day is it again?",
        ])

    def test_spoken_context_keeps_latest_exchange_when_memory_would_crowd_it_out(self):
        session = Conversation(Mock())
        latest_user = "Correction: my flight leaves Tuesday."
        latest_answer = "Tuesday. " + "a" * 340
        session.commit(latest_user, latest_answer, False)

        messages, used_memory = session.messages(
            "What day is it again?", "en", memories=("m" * 240, "I prefer direct answers."), spoken=True,
        )

        self.assertTrue(used_memory)
        self.assertIn("I prefer direct answers.", messages[0]["content"])
        self.assertNotIn("m" * 240, messages[0]["content"])
        self.assertEqual([message["content"] for message in messages[1:]], [
            latest_user, latest_answer, "What day is it again?",
        ])

    def test_routing_in_three_languages(self):
        for language, built_in, question, ambiguous in (
            ("en", "What time is it? What time is it?", "Why is the sky blue?", "Stop. What time is it?"),
            ("ne", "अहिले कति बज्यो?", "आकाश किन निलो हुन्छ?", "मिति? बन्द गर।"),
            ("ja", "今何時ですか？", "空はなぜ青いですか？", "今何時？今日は何日？"),
        ):
            with self.subTest(language=language):
                self.assertEqual(route(built_in, language), "time")
                self.assertEqual(route(question, language), "chat")
                self.assertEqual(route(ambiguous, language), "unknown")


class OllamaTests(unittest.TestCase):
    @patch("core.ollama.HTTPConnection")
    def test_loopback_request_and_response(self, connect):
        connection = connect.return_value
        response = connection.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps({"message": {"content": " नमस्ते "}}).encode()
        messages = [{"role": "user", "content": "नमस्ते"}]
        self.assertEqual(OllamaProvider().reply(messages), "नमस्ते")
        connect.assert_called_once_with("127.0.0.1", 11434, timeout=45)
        method, path, payload, _ = connection.request.call_args.args
        self.assertEqual((method, path), ("POST", "/api/chat"))
        body = json.loads(payload)
        self.assertEqual(body["messages"], messages)
        self.assertEqual(body["model"], "qwen2.5:3b")
        self.assertEqual(body["options"]["num_ctx"], 2048)
        self.assertEqual(body["options"]["num_gpu"], 0)
        connection.close.assert_called_once()

    @patch("core.ollama.HTTPConnection")
    def test_provider_errors(self, connect):
        connection = connect.return_value
        response = connection.getresponse.return_value
        for status, raw, error, code in (
            (404, b"", None, "model_missing"),
            (500, b"", None, "server_error"),
            (200, b"{}", None, "invalid_response"),
            (200, b"", TimeoutError(), "timeout"),
            (200, b"", ConnectionRefusedError(), "server_unavailable"),
        ):
            with self.subTest(code=code):
                response.status, response.read.return_value = status, raw
                connection.request.side_effect = error
                with self.assertRaisesRegex(ConversationError, code):
                    OllamaProvider().reply([])


class ConversationLoopTests(unittest.TestCase):
    def test_local_chat_releases_whisper_after_a_voice_turn(self):
        provider = Mock()
        with (
            patch("builtins.input", side_effect=["/talk", "y", "Why is the sky blue?", "stop"]),
            patch("main.speak_offline"),
            patch("voice.listener.listen", return_value=("time", "en")),
            patch("voice.listener.release_model") as release,
            redirect_stdout(io.StringIO()),
        ):
            def reply(messages):
                release.assert_called_once()
                return "Because air scatters blue light."

            provider.reply.side_effect = reply
            main.command_loop(provider)
        provider.reply.assert_called_once()

    def test_local_failure_cloud_consent_and_model_text_cannot_exit(self):
        local, cloud = Mock(), Mock()
        local.reply.side_effect = ConversationError("server_unavailable")
        cloud.reply.return_value = "stop"
        inputs = [
            "Why is the sky blue?", "time", "/chat-cloud cancel this", "n",
            "/language ja", "/chat-cloud Explain the sky", "はい",
            "/reset", "stop",
        ]
        with (
            patch("builtins.input", side_effect=inputs) as prompt,
            patch("main.speak_offline"),
            redirect_stdout(io.StringIO()) as output,
        ):
            main.command_loop(local, cloud)
        self.assertEqual(prompt.call_count, len(inputs))
        local.reply.assert_called_once()
        cloud.reply.assert_called_once()
        messages = cloud.reply.call_args.args[0]
        self.assertIn("Japanese", messages[0]["content"])
        self.assertEqual(messages[-1]["content"], "Explain the sky")
        self.assertIn("local Ollama is not reachable", output.getvalue())
        self.assertRegex(output.getvalue(), r"It is \d{2}:\d{2}\.")
        self.assertIn("Goodbye!", output.getvalue())
