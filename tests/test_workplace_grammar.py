"""Held-out examples for offline workplace correction and abstention."""

import unittest

from core.academy import WORKPLACE_PATH, AcademyProgress, load_catalog
from core.learning import LearningSession, workplace_feedback


REQUEST = "business.greetings.request"
PHONE = "business.telephone.take-message"
ABSENCE = "business.attendance.absence"
LATENESS = "business.attendance.lateness"
RESCHEDULE = "business.attendance.reschedule"
CUSTOMER = "keigo.register.customer"
SELF = "keigo.register.self"
POLITE = "keigo.register.polite"
INTERNAL = "keigo.relationships.internal"
EXTERNAL = "keigo.relationships.external"

# An empty target denotes a valid control. An unsupported target records a known
# error outside the deliberately narrow offline rules.
EXAMPLES = (
    (REQUEST, "明朝までに発注書を確認していただけますですか。", "明朝までに発注書を確認していただけますか。"),
    (REQUEST, "下記の見積書を確認しましたです。", "下記の見積書を確認しました。"),
    (REQUEST, "添付した仕様書をまだ受け取っていませんです。", "添付した仕様書をまだ受け取っていません。"),
    (REQUEST, "資料を共有していただけませんでしたですか。", "資料を共有していただけませんでしたか。"),
    (REQUEST, "これは来月分の書類ですですか。", "これは来月分の書類ですか。"),
    (REQUEST, "資料をを確認していただけませんか。", "資料を確認していただけませんか。"),
    (REQUEST, "課長を報告書を提出します。", "課長に報告書を提出します。"),
    (REQUEST, "お客様にに送付します。", "お客様に送付します。"),
    (RESCHEDULE, "事務所に面談を実施します。", "事務所で面談を実施します。"),
    (RESCHEDULE, "第二会議室に会議を開きます。", "第二会議室で会議を開きます。"),
    (REQUEST, "説明書を読むてください。", "説明書を読んでください。"),
    (REQUEST, "資料を八木さんに送るていただけませんか。", "資料を八木さんに送っていただけませんか。"),
    (REQUEST, "この書類を確認するください。", "この書類を確認してください。"),
    (PHONE, "恐れ入りますが、そのまま待ちてください。", "恐れ入りますが、そのまま待ってください。"),
    (SELF, "午後四時に参るます。", "午後四時に参ります。"),
    (SELF, "夕方、貴社を伺います。", "夕方、貴社に伺います。"),
    (ABSENCE, "熱が出たのでので、本日は欠勤いたします。", "熱が出たので、本日は欠勤いたします。"),
    (LATENESS, "道路工事があったためのため、遅刻いたします。", "道路工事があったため、遅刻いたします。"),
    (CUSTOMER, "お客様が見本を拝見いたします。", "お客様が見本をご覧になります。"),
    (CUSTOMER, "お客様は明日、新しい見本をご覧になられますか。", "お客様は明日、新しい見本をご覧になりますか。"),
    (SELF, "わたしが明日の午前十時にお越しになります。", "わたしが明日の午前十時に伺います。"),
    (PHONE, "森課長から折り返しご連絡いたします。", "森から折り返しご連絡いたします。"),
    (INTERNAL, "森部長は受付に伺います。", "森部長は受付にいらっしゃいます。"),
    (EXTERNAL, "弊社の森様が支店にお越しになります。", "弊社の森が支店に伺います。"),
    (POLITE, "月次処理が済んだ。", "月次処理が済みました。"),
    (REQUEST, "この請求書を送っていただけますでしょうか。", ""),
    (REQUEST, "台帳をご確認いただけないでしょうか。", ""),
    (REQUEST, "修正版の資料をお送りいたします。", ""),
    (REQUEST, "検収書は明日までに提出しますね。", ""),
    (REQUEST, "仕様書を読み、変更点を共有します。", ""),
    (REQUEST, "「資料を送りますですか」は研修用の誤文です。", ""),
    (PHONE, "弊社の森は外出中でございます。折り返しお電話いたします。", ""),
    (ABSENCE, "体調が悪いので、本日はお休みをいただけないでしょうか。", ""),
    (LATENESS, "到着は九時十分ごろになる見込みです。", ""),
    (RESCHEDULE, "面談は水曜日の午後四時に変更できないでしょうか。", ""),
    (CUSTOMER, "お客様は先ほど別の資料をご覧になりました。", ""),
    (CUSTOMER, "お客様が席に着いたら私が見本を拝見します。", ""),
    (SELF, "午前十一時に私が伺ってもよろしいですか。", ""),
    (SELF, "私がお電話したとき、お客様はいらっしゃいました。", ""),
    (POLITE, "検品が終わった後、記録を確認しました。", ""),
    (INTERNAL, "森部長には会議室へお越しいただきます。", ""),
    (EXTERNAL, "御社の森様に、こちらから伺う旨をお伝えください。", ""),
    (EXTERNAL, "弊社の森が貴社に参る予定です。", ""),
    (REQUEST, "資料を確認していただけられますか。", None),
    (EXTERNAL, "明日の午後にいらっしゃいます。", ""),
)


def exercise_for(skill):
    lessons = load_catalog(WORKPLACE_PATH, workplace=True).lessons
    lesson_id, activity_id = skill.rsplit(".", 1)
    lesson = next(item for item in lessons if item.id == lesson_id)
    progress = AcademyProgress(lessons, lesson)
    progress.activity_index = next(index for index, item in enumerate(lesson.activities) if item.id == activity_id)
    return progress.exercise()


class WorkplaceGrammarTests(unittest.TestCase):
    def test_unseen_benchmark(self):
        exact = missed = false = controls = unsupported = 0
        failures = []
        for skill, text, expected in EXAMPLES:
            turn = LearningSession(exercise_for(skill)).begin(text, "Strict", "en")
            feedback = workplace_feedback(turn)
            actual = feedback.model_sentence
            if expected is None:
                unsupported += 1
                if feedback.issues:
                    failures.append((text, "expected conservative abstention", actual))
            elif not expected:
                controls += 1
                if feedback.issues:
                    false += 1
                    failures.append((text, "unexpected correction", actual))
            elif actual == expected:
                exact += 1
            else:
                missed += 1
                failures.append((text, expected, actual))
        print(f"Workplace grammar benchmark: {len(EXAMPLES)} examples, {exact} exact corrections, "
              f"{missed} misses on covered patterns, {unsupported} unsupported error cases, "
              f"{false} false corrections across {controls} correct controls.")
        self.assertEqual(failures, [])

    def test_language_and_mode_limits(self):
        text = "資料をを確認していただけますですか。課長を報告書を提出します。会議室に会議を開きます。"
        exercise = exercise_for(REQUEST)
        for mode, code, count, sample in (
            ("Friend", "en", 1, "object"),
            ("Teacher", "ne", 2, "विनम्र"),
            ("Strict", "ja", 4, "丁寧形"),
        ):
            with self.subTest(mode=mode):
                turn = LearningSession(exercise).begin(text, mode, code)
                feedback = workplace_feedback(turn)
                self.assertEqual(len(feedback.issues), count)
                self.assertIn(sample, " ".join(issue.reason for issue in feedback.issues))
                self.assertTrue(turn.workplace()[0])
                review = workplace_feedback(turn, review_language="ja")
                self.assertEqual(len(review.issues), 4 - count)
