import unittest

from core.academy import AcademyProgress, load_catalog
from core.academy_roleplay import assess_scheduling, meets_policy_objective
from core.learning import LearningSession


class RoleplayEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.lessons = load_catalog().lessons
        self.prompt = self.lessons[2].activities[-1].question

    def test_rejected_and_proposed_slots_follow_their_own_predicates(self):
        for text, rejected, proposal in (
            ("すみません。午後三時は都合が悪いです。午後五時はどうですか。", "午後三時", "午後五時"),
            ("午前９時は空いていませんが、１１時半なら会えます。", "午前9時", "11時半"),
            ("金曜日の夕方はバイトがあるので、日曜の朝にしませんか。", "金曜日の夕方", "日曜の朝"),
            ("18:30は難しい。20:00なら予定がありません。", "18:30", "20:00"),
            ("午後六時なら無理ではないです。午後四時は行けません。", "午後四時", "午後六時"),
            ("夕方は会えません。でも明日なら大丈夫です。", "夕方", "明日"),
        ):
            with self.subTest(text=text):
                result = assess_scheduling(self.prompt, text)
                self.assertEqual(result.rejected, (rejected,))
                self.assertEqual(result.proposed, proposal)
                self.assertIn(proposal, result.dialogue()[0])

    def test_only_an_affirmative_distinct_time_completes(self):
        for text in (
            "はい、分かりました。", "予定があります。", "また連絡します。",
            "土曜の15:00なら会えます。", "午後五時も都合がよくないです。",
            "午後７時以外なら大丈夫です。", "午後五時は会えませんか。",
            "「午後五時はどうですか」と聞かれました。", "午後五時は難しいかもしれません。",
        ):
            with self.subTest(text=text):
                self.assertFalse(assess_scheduling(self.prompt, text).complete)
        self.assertTrue(assess_scheduling(self.prompt, "日曜日なら勉強できます。").complete)

    def test_context_keeps_rejections_until_an_explicit_revision(self):
        previous = ("日曜日の午後四時は難しいです。",)
        self.assertFalse(assess_scheduling(self.prompt, "午後４時はどうですか。", previous).complete)
        self.assertTrue(assess_scheduling(self.prompt, "午後六時はどうですか。", previous).complete)
        self.assertTrue(assess_scheduling(self.prompt, "やっぱり午後四時なら行けます。", previous).complete)
        history = ("午後七時なら会えます。", "やっぱりその時間は無理です。")
        self.assertFalse(assess_scheduling(self.prompt, "午後7時はどうですか。", history).complete)
        confirmed = assess_scheduling(self.prompt, "はい、その時間なら大丈夫です。", history[:1])
        self.assertIn("午後七時で大丈夫", confirmed.dialogue()[0])
        self.assertFalse(confirmed.complete)
        grouped = ("午後四時も午後六時も都合が悪いです。",)
        result = assess_scheduling(self.prompt, "午後四時はどうですか。", grouped)
        self.assertFalse(result.complete)

    def test_policy_activity_requires_benefit_alternative_and_reason(self):
        progress = AcademyProgress(self.lessons, self.lessons[-1])
        for answer in ("B", "C"):
            self.assertTrue(progress.assess(answer))
            self.assertTrue(progress.advance())
        session = LearningSession(progress.exercise())
        valid = "待ち時間は減りますが、ネットを使えない人もいるので、窓口でも受け付けるべきです。"
        for text in (
            "そうですね。", "便利ですが、電話予約も残すべきです。",
            "便利ですが、使えない人もいるので、電話予約を残す必要はないと思います。",
        ):
            self.assertFalse(meets_policy_objective(text))
            self.assertFalse(progress.assess_conversation(session.begin(text, "Friend", "en")))
            session.cancel()
        self.assertFalse(progress.assess_conversation(session.begin(valid, "Friend", "en", detail=True)))
        session.cancel()
        self.assertTrue(progress.assess_conversation(session.begin(valid, "Friend", "en")))
        self.assertTrue(progress.lesson_complete)
