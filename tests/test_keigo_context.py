"""Held-out Keigo corrections, valid controls, and actor clarification cases."""

import unittest

from core.keigo import CLARIFY_ACTOR
from core.learning import LearningSession, workplace_feedback
from test_workplace_grammar import CUSTOMER, EXTERNAL, INTERNAL, PHONE, POLITE, SELF, exercise_for


ERRORS = (
    (CUSTOMER, "恐れ入りますが、見本を拝見して下さい。", "恐れ入りますが、見本をご覧ください。"),
    (CUSTOMER, "先ほどの図面を拝見して頂けますか。", "先ほどの図面をご覧いただけますか。"),
    (CUSTOMER, "お客さまは昨日、丁寧に東館の模型を拝見いたしました。", "お客さまは昨日、丁寧に東館の模型をご覧になりました。"),
    (CUSTOMER, "お客様が先週の展示を拝見しませんでしたか。", "お客様が先週の展示をご覧になりませんでしたか。"),
    (CUSTOMER, "お客様、申してください。", "お客様、おっしゃってください。"),
    (CUSTOMER, "お客様が先ほど申し上げました。", "お客様が先ほどおっしゃいました。"),
    (CUSTOMER, "お客様が明日の午前に参りますか。", "お客様が明日の午前にお越しになりますか。"),
    (CUSTOMER, "お客様、展示会場に伺ってください。", "お客様、展示会場にお越しください。"),
    (CUSTOMER, "お客様はランチをいただきましたか。", "お客様はランチを召し上がりましたか。"),
    (CUSTOMER, "お客様は紅茶をいただきませんか。", "お客様は紅茶を召し上がりませんか。"),
    (CUSTOMER, "お客さま、説明を拝聴してください。", "お客さま、説明をお聞きください。"),
    (CUSTOMER, "お客様が納期を伺いましたか。", "お客様が納期をお尋ねになりましたか。"),
    (CUSTOMER, "お客様がこの操作をいたしますか。", "お客様がこの操作をなさいますか。"),
    (CUSTOMER, "お客様はロビーにおりますか。", "お客様はロビーにいらっしゃいますか。"),
    (CUSTOMER, "お客様は変更内容を存じていますか。", "お客様は変更内容をご存じですか。"),
    (CUSTOMER, "お客様は新しい規約を存じませんか。", "お客様は新しい規約をご存じではありませんか。"),
    (SELF, "私は見積書をご覧になりました。", "私は見積書を拝見しました。"),
    (SELF, "わたしがその件をおっしゃいました。", "わたしがその件を申しました。"),
    (SELF, "私どもが来月に御社へお越しになります。", "私どもが来月に御社へ伺います。"),
    (SELF, "私はまだ自分の席にいらっしゃいます。", "私はまだ自分の席におります。"),
    (SELF, "私たちは軽食を召し上がりました。", "私たちは軽食をいただきました。"),
    (SELF, "私が講演をお聞きになりました。", "私が講演をお聞きしました。"),
    (SELF, "私が入力をなさいます。", "私が入力をいたします。"),
    (SELF, "私はその件をご存知です。", "私はその件を存じます。"),
    (INTERNAL, "藤田部長は午後に第二会議室へ参ります。", "藤田部長は午後に第二会議室へいらっしゃいます。"),
    (INTERNAL, "課長は事務所におりませんでした。", "課長は事務所にいらっしゃいませんでした。"),
    (EXTERNAL, "弊社の西川課長が御社へお越しになります。", "弊社の西川が御社へ伺います。"),
    (EXTERNAL, "当社の渡辺様が控室にずっといらっしゃいました。", "当社の渡辺が控室にずっとおりました。"),
    (PHONE, "弊社の高橋部長からお電話いたします。", "弊社の高橋からお電話いたします。"),
    (POLITE, "午後の分の伝票を確認した。", "午後の分の伝票を確認しました。"),
    (POLITE, "修正版の見積書を送付した。", "修正版の見積書を送付しました。"),
    (CUSTOMER, "お客様は改訂内容を存じとりますか。", ""),
)

CONTROLS = (
    (CUSTOMER, "お客様、この見本をご覧ください。"),
    (CUSTOMER, "同封の注意事項をご覧いただけませんか。"),
    (CUSTOMER, "その図面を私が拝見してもよろしいでしょうか。"),
    (CUSTOMER, "お客さまはお茶を召し上がりましたか。"),
    (CUSTOMER, "恐れ入りますが、お名前をおっしゃってください。"),
    (CUSTOMER, "「拝見してください」は研修の例文です。"),
    (CUSTOMER, "お客様に資料の番号を伺います。"),
    (CUSTOMER, "お客様はこの支払い方法をご存じではありませんか。"),
    (CUSTOMER, "お客様は新しい担当者をご存じでしたか。"),
    (CUSTOMER, "承認後に私が資料を拝見します。"),
    (CUSTOMER, "お客様が退席したら私が資料を拝見します。"),
    (CUSTOMER, "お客様からご連絡をいただきました。"),
    (CUSTOMER, "お客様は明日の午後、こちらにいらっしゃいますか。"),
    (SELF, "来週の火曜日、私が貴社に参ります。"),
    (SELF, "私が御社に伺ってもよろしいですか。"),
    (SELF, "そちらのご都合はよいと存じます。"),
    (SELF, "私が御社の佐々木様にお電話いたします。"),
    (SELF, "お客様が昨日お越しになったと伺いました。"),
    (INTERNAL, "森部長は十時ごろにいらっしゃいます。"),
    (INTERNAL, "部長がコーヒーを召し上がります。"),
    (EXTERNAL, "弊社の森が先方の支店に参りました。"),
    (EXTERNAL, "御社の森様は会議室にいらっしゃいますか。"),
    (PHONE, "大森様に、森から折り返しご連絡いたします。"),
    (POLITE, "データを確認した後で、上司に報告しました。"),
)

AMBIGUOUS = (
    (CUSTOMER, "光沢の強い方を拝見します。"),
    (CUSTOMER, "担当者がこの見本を拝見しました。"),
    (CUSTOMER, "このファイルは私が拝見してください。"),
    (EXTERNAL, "金曜日の午後一時にいらっしゃいます。"),
)


def feedback_for(skill, text, language="en"):
    turn = LearningSession(exercise_for(skill)).begin(text, "Teacher", language)
    return workplace_feedback(turn)


class KeigoContextTests(unittest.TestCase):
    def test_held_out_keigo(self):
        exact = missed = wrong = false = clarified = 0
        discrepancies = []
        for skill, text, expected in ERRORS:
            feedback = feedback_for(skill, text)
            actual = feedback.model_sentence
            if not actual:
                missed += 1
            elif actual == expected:
                exact += 1
            else:
                wrong += 1
            if expected and actual != expected:
                discrepancies.append((text, expected, actual))
        for skill, text in CONTROLS:
            feedback = feedback_for(skill, text)
            if feedback.issues:
                false += 1
                discrepancies.append((text, "valid control", feedback.model_sentence))
        for skill, text in AMBIGUOUS:
            feedback = feedback_for(skill, text)
            if not feedback.issues and feedback.next_prompt == CLARIFY_ACTOR:
                clarified += 1
            else:
                discrepancies.append((text, "actor clarification", feedback))
        print(f"Keigo benchmark: {len(ERRORS) + len(CONTROLS) + len(AMBIGUOUS)} examples, "
              f"{exact}/{len(ERRORS)} exact, {missed} missed, {wrong} wrong replacements, "
              f"{false}/{len(CONTROLS)} false corrections, {clarified}/{len(AMBIGUOUS)} clarifications.")
        self.assertEqual(discrepancies, [])

    def test_reported_request_and_translations(self):
        for language, phrase in (("en", "listener performs"), ("ja", "動作をするのは相手"), ("ne", "सुन्ने व्यक्तिले")):
            with self.subTest(language=language):
                feedback = feedback_for(CUSTOMER, "お客様、この資料を拝見してください。", language)
                self.assertEqual(feedback.model_sentence, "お客様、この資料をご覧ください。")
                self.assertEqual(feedback.issues[0].original, "拝見してください")
                self.assertIn(phrase, feedback.issues[0].reason)
