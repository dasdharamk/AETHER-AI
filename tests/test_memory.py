import io
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, Mock, patch

import main
from memory.store import MemoryStore


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "memories.sqlite3"
        self.store = MemoryStore(self.path)

    def run_loop(self, inputs, local=None, cloud=None):
        with (
            patch("builtins.input", side_effect=inputs) as prompt,
            patch("main.speak_offline"),
            patch("voice.cloud_speaker.available_voices", new=AsyncMock(return_value={"en": "test-voice"})),
            patch("voice.cloud_speaker.speak_cloud") as speech,
            redirect_stdout(io.StringIO()) as output,
        ):
            main.command_loop(local, cloud, memory_store=self.store)
        return output.getvalue(), prompt, speech

    def test_persists_across_processes_and_searches_three_languages(self):
        english = "I prefer unsweetened coffee."
        nepali = "मेरो लक्ष्य जापानी भाषा सिक्नु हो।"
        japanese = "好きな色は青です。"
        self.store.remember("preference", english)
        self.store.remember("goal", nepali)
        self.store.remember("fact", japanese)
        child = (
            "from pathlib import Path; import sys; from memory.store import MemoryStore; "
            "print(*(row.text for row in MemoryStore(Path(sys.argv[1])).list_page()), sep=chr(10))"
        )
        result = subprocess.check_output(
            [sys.executable, "-X", "utf8", "-c", child, str(self.path)], encoding="utf-8"
        )
        self.assertEqual(result.splitlines(), [japanese, nepali, english])
        for query, expected in (
            ("What coffee do I prefer?", english),
            ("मेरो भाषा सिक्ने लक्ष्य के हो?", nepali),
            ("私の好きな色は何ですか？", japanese),
        ):
            with self.subTest(query=query):
                self.assertEqual(self.store.search(query)[0].text, expected)
        self.assertEqual(self.store.search("unrelated"), [])

    def test_save_and_delete_require_confirmation(self):
        output, _, _ = self.run_loop([
            "/remember goal: Learn Japanese", "",
            "/remember project: AETHER memory", "yes",
            "/recall #1", "/memories",
            "/forget 1", "no", "/recall 1",
            "/forget 1", "yes", "/recall 1", "stop",
        ])
        self.assertIn("Memory not saved.", output)
        self.assertIn("Saved memory #1.", output)
        self.assertIn("Deletion cancelled.", output)
        self.assertGreaterEqual(output.count("#1 [project] AETHER memory"), 4)
        self.assertIn("Deleted memory #1.", output)
        self.assertEqual(self.store.list_page(), [])

    def test_sensitive_content_is_blocked_before_confirmation(self):
        for secret in (
            "My password is example",
            "API_KEY=test-example",
            "カードの番号は 4111 1111 1111 1111",
            "मेरो पासवर्ड उदाहरण हो",
            "暗証番号は1234",
        ):
            with self.subTest(secret=secret):
                with self.assertRaises(ValueError):
                    self.store.remember("fact", secret)
        output, prompt, _ = self.run_loop(["/remember My password is example", "stop"])
        self.assertEqual(prompt.call_count, 2)
        self.assertIn("sensitive information", output)
        self.assertNotIn("My password is example", output)
        self.assertFalse(self.path.exists())

    def test_normal_conversation_and_spoken_text_never_create_memories(self):
        local = Mock()
        local.reply.return_value = "Thanks."
        with patch("voice.listener.listen", return_value=("/remember My name is Kai", "en")):
            self.run_loop(["My name is Kai.", "/talk", "yes", "stop"], local)
        self.assertFalse(self.path.exists())
        local.reply.assert_called_once()

    def test_relevant_memory_only_reaches_local_chat_and_stays_out_of_cloud_voice(self):
        self.store.remember("preference", "I like matcha coffee.")
        self.store.remember("project", "Project Aurora uses SQLite.")
        local, cloud = Mock(), Mock()
        local.reply.side_effect = ["PRIVATE ANSWER", "PRIVATE FOLLOW-UP", "PUBLIC ANSWER"]
        cloud.reply.return_value = "CLOUD ANSWER"
        _, _, speech = self.run_loop([
            "/cloud", "yes", "What coffee do I like?", "Why is that?",
            "/chat-cloud What coffee do I like?", "yes",
            "/reset", "Why is the sky blue?", "stop",
        ], local, cloud)
        first, second, third = [call.args[0] for call in local.reply.call_args_list]
        self.assertIn("matcha coffee", first[0]["content"])
        self.assertNotIn("Project Aurora", repr(first))
        self.assertIn("PRIVATE ANSWER", repr(second))
        self.assertNotIn("matcha coffee", repr(third))
        self.assertNotIn("matcha coffee", repr(cloud.reply.call_args.args[0]))
        self.assertNotIn("PRIVATE ANSWER", repr(cloud.reply.call_args.args[0]))
        self.assertEqual([call.args[0] for call in speech.call_args_list], [
            "CLOUD ANSWER", "PUBLIC ANSWER", "Goodbye!"
        ])

    def test_forgetting_clears_memory_from_conversation(self):
        memory_id = self.store.remember("preference", "I like matcha coffee.")
        local = Mock()
        local.reply.side_effect = ["Matcha coffee.", "I do not know."]
        self.run_loop([
            "What coffee do I like?", f"/forget {memory_id}", "yes", "What coffee do I like?", "stop"
        ], local)
        self.assertNotIn("matcha", repr(local.reply.call_args.args[0]).lower())
        self.assertIsNone(self.store.get(memory_id))
