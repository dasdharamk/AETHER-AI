import io
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from unittest.mock import Mock, patch

import main
from core.commands import EXIT_CONFIRMATION, REPLIES, reply_for
from core.intent import recognize_intent, typed_language


class IntentTests(unittest.TestCase):
    def test_variations_in_each_language(self):
        cases = {
            "en": {
                "greeting": ["HELLO, Aether!", "Good morning."],
                "time": ["What time it is?", "Aether, could you tell me the local time, please?", "What’s the time?"],
                "date": ["What's today's date?", "What date it is today?"],
                "identity": ["Who you are?", "What’s your name?"],
                "exit": ["Please close the app.", "Goodbye!"],
                "unknown": ["Don't stop.", "I read the date on the label."],
            },
            "ne": {
                "greeting": ["नमस्कार।"],
                "time": ["कृपया, अहिले कति बज्यो?", "समय बताउनुहोस्।"],
                "date": ["आज कति गते हो?", "आजको मिति के छ?"],
                "identity": ["तपाईं को हुनुहुन्छ?", "तिम्रो नाम के हो?"],
                "exit": ["एथर बन्द गर्नुहोस्।"],
                "unknown": ["बन्द नगर।"],
            },
            "ja": {
                "greeting": ["おはようございます！"],
                "time": ["エーテル、今 は何時ですか？", "今何時か教えてください。", "今日は何時ですか"],
                "date": ["今日の日付は何ですか？", "今日は何日？", "今日は何月何日ですか？", "今日の日付は？"],
                "identity": ["お名前は？", "あなたは誰ですか？"],
                "exit": ["アプリを閉じてください。"],
                "unknown": ["終了しないでください。", "今日の会議は何時ですか？", "次の会議は何月何日ですか？"],
            },
        }
        for language, intents in cases.items():
            for expected, phrases in intents.items():
                for text in phrases:
                    with self.subTest(text=text):
                        self.assertEqual(typed_language(text), language)
                        self.assertEqual(recognize_intent(text, language), expected)

    def test_localized_time_and_date(self):
        with patch("core.commands.datetime") as clock:
            clock.now.return_value.astimezone.return_value = datetime(
                2026, 11, 24, 8, 5, tzinfo=timezone.utc
            )
            self.assertEqual(reply_for("time", "en"), "It is 08:05.")
            self.assertIn("08:05", reply_for("time", "ne"))
            self.assertIn("8時5分", reply_for("time", "ja"))
            self.assertIn("November 24, 2026", reply_for("date", "en"))
            self.assertIn("2026 साल 11 महिना 24 गते", reply_for("date", "ne"))
            self.assertIn("2026年11月24日", reply_for("date", "ja"))

    def test_repeated_requests_in_each_language(self):
        for language, text, expected in (
            ("en", "What time is it? What time is it?", "time"),
            ("en", "WHAT TIME IS IT?! Do you have the time?", "time"),
            ("en", "What time is it what time is it", "time"),
            ("ne", "अहिले कति बज्यो?! अहिले कति बज्यो।", "time"),
            ("ne", "आज कति गते हो आज कति गते हो", "date"),
            ("ja", "今何時ですか？？今何時か教えてくれる？", "time"),
            ("ja", "お名前はお名前は", "identity"),
        ):
            with self.subTest(language=language, text=text):
                self.assertEqual(recognize_intent(text, language), expected)

    def test_unrelated_and_mixed_clauses_do_not_trigger_commands(self):
        for language, text in (
            ("en", "What time is it? What time is it? I am quoting a movie."),
            ("en", "She said, 'stop, stop.'"),
            ("en", "Stop! Do not stop!"),
            ("ne", "अहिले कति बज्यो? म कथा पढ्दै छु।"),
            ("ja", "「終了、終了」と言いました。"),
            ("ja", "今何時？今日は何日？"),
        ):
            with self.subTest(language=language, text=text):
                self.assertEqual(recognize_intent(text, language), "unknown")


class CommandLoopTests(unittest.TestCase):
    def test_nepali_selection_on_typed_and_mic_paths(self):
        greeting = "नमस्ते, तपाईंलाई कस्तो छ?"
        question = "बिहान नियमित हिँड्दा के फाइदा हुन्छ?"
        answer = "नियमित हिँड्दा शरीर बलियो हुन्छ र मन हलुका हुन्छ।"
        for spoken in (False, True):
            with self.subTest(spoken=spoken):
                provider = Mock()
                provider.reply.side_effect = ["नमस्ते, आप कैसे हैं?", answer]
                inputs = ["/language ne", "/talk", "y", "/talk", "exit"] if spoken else [
                    "/language ne", greeting, question, "exit",
                ]
                with (
                    patch("builtins.input", side_effect=inputs),
                    patch("main.speak_offline"),
                    patch("main.recognized_speech") as recognized,
                    patch("voice.listener.listen", side_effect=[(greeting, "ne"), (question, "ne")]) as listen,
                    redirect_stdout(io.StringIO()) as output,
                ):
                    main.command_loop(local_provider=provider, memory_store=Mock(search=Mock(return_value=[])))
                self.assertIn(REPLIES["ne"]["greeting"], output.getvalue())
                self.assertIn(answer, output.getvalue())
                self.assertNotIn("आप कैसे हैं", output.getvalue())
                self.assertEqual(provider.reply.call_count, 2)
                for request in provider.reply.call_args_list:
                    messages = request.args[0]
                    self.assertIn("Nepali", messages[0]["content"])
                    self.assertIn("नेपाली", messages[0]["content"])
                    self.assertEqual(messages[-1]["content"], question)
                if spoken:
                    self.assertEqual([item.args for item in listen.call_args_list], [("ne",), ("ne",)])
                    self.assertEqual([item.args for item in recognized.call_args_list],
                                     [(greeting, "ne"), (question, "ne")])
                else:
                    listen.assert_not_called()
                    recognized.assert_not_called()

    def test_local_clock_routing_for_typed_and_recognized_text(self):
        cases = (
            ("今日は何月何日ですか？", "ja", "今日は2026年12月12日です。"),
            ("今日の日付は？", "ja", "今日は2026年12月12日です。"),
            ("今、何時ですか？", "ja", "現在の時刻は4時39分です。"),
            ("今日は何時ですか", "ja", "現在の時刻は4時39分です。"),
            ("What's today's date?", "en", "Today is December 12, 2026."),
            ("What time is it?", "en", "It is 04:39."),
            ("今日の会議は何時ですか？", "ja", "会議について教えてください。"),
        )
        for text, language, expected in cases:
            for spoken in (False, True):
                with self.subTest(text=text, spoken=spoken):
                    scheduled = text == "今日の会議は何時ですか？"
                    inputs = ["/talk", "y", "exit"] if spoken else [text, "exit"]
                    with (
                        patch("builtins.input", side_effect=inputs),
                        patch("voice.listener.listen", return_value=(text, language)) as listen,
                        patch("main.recognized_speech") as transcript,
                        patch("main.speak_offline"),
                        patch("main.Conversation") as conversation,
                        patch("main.MemoryStore", return_value=Mock(search=Mock(return_value=[]))),
                        patch("core.commands.datetime") as clock,
                        redirect_stdout(io.StringIO()) as output,
                    ):
                        clock.now.return_value.astimezone.return_value = datetime(2026, 12, 12, 4, 39)
                        conversation.return_value.reply.return_value = expected
                        main.command_loop()
                    self.assertIn(expected, output.getvalue().splitlines())
                    if spoken:
                        listen.assert_called_once_with(None)
                        transcript.assert_called_once_with(text, language)
                    else:
                        listen.assert_not_called()
                        transcript.assert_not_called()
                    if scheduled:
                        conversation.return_value.reply.assert_called_once_with(text, language, memories=[])
                        clock.now.assert_not_called()
                    else:
                        conversation.return_value.reply.assert_not_called()
                        clock.now.assert_called_once_with()

    def run_loop(self, inputs, transcript):
        with (
            patch("builtins.input", side_effect=inputs) as prompt,
            patch("main.speak_offline"),
            patch("voice.listener.listen", return_value=transcript) as listen,
            redirect_stdout(io.StringIO()) as output,
        ):
            main.command_loop()
        return prompt, listen, output.getvalue()

    def test_spoken_exit_cancelled_and_confirmed_in_all_languages(self):
        for language, command, yes in (
            ("en", "Stop! Stop!", "YES!"),
            ("ne", "बन्द गर। बन्द गर।", "हो।"),
            ("ja", "終了して。終了して。", "はい。"),
        ):
            with self.subTest(language=language):
                prompt, listen, output = self.run_loop(
                    [f"/language {language}", "/talk", "y", "", "/talk", yes],
                    (command, language),
                )
                self.assertEqual([call.args for call in listen.call_args_list], [(language,), (language,)])
                self.assertEqual(prompt.call_args.args, (EXIT_CONFIRMATION[language][0],))
                self.assertIn(EXIT_CONFIRMATION[language][1], output)
                self.assertEqual(output.count(REPLIES[language]["exit"]), 1)

    def test_time_from_automatic_transcript_and_typed_exit(self):
        prompt, listen, output = self.run_loop(
            ["/talk", "y", "終了"], ("What time is it? What time is it?", "en")
        )
        listen.assert_called_once_with(None)
        self.assertRegex(output, r"It is \d{2}:\d{2}\.")
        self.assertEqual(output.count("It is "), 1)
        self.assertIn(REPLIES["ja"]["exit"], output)
        self.assertEqual(prompt.call_count, 3)
