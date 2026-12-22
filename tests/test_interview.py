"""Unseen offline interview answers and deterministic rubric checks."""

import re
import unittest

from core.academy import AcademyProgress, interview_catalog
from core.interview import BY_SKILL, DIFFICULTIES, InterviewPractice
from core.learning import LearningSession, interview_feedback


# Expected beginner coverage and exact revised answer where an error is present.
EXAMPLES = (
    ("introduction", "大学では統計を学び、データの可視化に関心があります。", 2, ""),
    ("introduction", "食品会社で品質管理を担当しております。", 1, ""),
    ("introduction", "土曜日は映画館に行きます。", 0, ""),
    ("introduction", "大学で経済を学びましたです。取引の仕組みに関心があります。", 2,
     "大学で経済を学びました。取引の仕組みに関心があります。"),
    ("introduction", "未経験ですが、業務の自動化を専門にしたいです。", 2, ""),
    ("introduction", "物流の分野で働いてきました。今は在庫管理に興味があります。", 2, ""),
    ("strengths", "責任感が強みです。担当の引き継ぎ手順を整理しました。", 2, ""),
    ("strengths", "粘り強いところが長所です。", 1, ""),
    ("strengths", "昨日はカレーを食べました。", 0, ""),
    ("strengths", "工夫する力が強みです。作業の順番を見直しましたです。", 2,
     "工夫する力が強みです。作業の順番を見直しました。"),
    ("motivation", "御社の公共サービスに魅力を感じました。地域の活動で利用者の声を聞いた経験があるからです。", 2, ""),
    ("motivation", "貴社の事業に共感しました。", 1, ""),
    ("motivation", "猫はかわいいです。", 0, ""),
    ("motivation", "御社の開発に興味があります。以前の経験を生かして御社に入学したいです。", 2,
     "御社の開発に興味があります。以前の経験を生かして御社に入社したいです。"),
    ("motivation", "御社の方針に共感しました。学んだことが生かせると考えています。", 2, ""),
    ("strength-weakness", "私の長所は協調性で、短所は慎重になりすぎることです。", 2, ""),
    ("strength-weakness", "予定を立てることが得意です。", 1, ""),
    ("strength-weakness", "急な発表が苦手です。", 1, ""),
    ("strength-weakness", "強みは責任感ですです。細かい点を確認しすぎます。", 2,
     "強みは責任感です。細かい点を確認しすぎます。"),
    ("student", "ゼミでは資料の集計方法を見直し、作業時間が短くなりました。", 2, ""),
    ("student", "サークルで案内図を作りました。", 1, ""),
    ("student", "今朝は早起きしました。", 0, ""),
    ("student", "実習で記録を整理しましたです。報告書は期限に間に合いました。", 2,
     "実習で記録を整理しました。報告書は期限に間に合いました。"),
    ("student", "部活で練習を記録し、成功率が増えました。", 2, ""),
    ("goals", "業務アプリの設計を担いたいです。まず実務でヒアリングを学びます。", 2, ""),
    ("goals", "来年は小さなチームを担当したいです。", 1, ""),
    ("goals", "雨が降っています。", 0, ""),
    ("goals", "保守を担当したいです。運用の研修に取り組みますです。", 2,
     "保守を担当したいです。運用の研修に取り組みます。"),
    ("it-engineer", "同じ操作を再現してログを確認します。改善前後を同じ条件で比較します。", 2, ""),
    ("it-engineer", "最初に応答時間を計測します。", 1, ""),
    ("it-engineer", "まず家に帰ります。", 0, ""),
    ("it-engineer", "ログを確認しますです。直した後に再計測します。", 2,
     "ログを確認します。直した後に再計測します。"),
    ("it-engineer", "利用者に再現条件を確認し、修正後は負荷テストで確かめます。", 2, ""),
    ("system-engineer", "利用部門に目的を聞いて、現状の課題を優先順位付きで共有します。", 2, ""),
    ("system-engineer", "業務の流れを聞き取ります。", 1, ""),
    ("system-engineer", "窓の外に山が見えます。", 0, ""),
    ("system-engineer", "利用者の希望を聞きましたです。受入条件をレビューします。", 2,
     "利用者の希望を聞きました。受入条件をレビューします。"),
    ("manners", "失礼いたします。本日はよろしくお願いいたします。", 2, ""),
    ("manners", "こんにちは。", 1, ""),
    ("manners", "料理が上手です。", 0, ""),
    ("manners", "失礼しますです。どうぞよろしくお願いいたします。", 2,
     "失礼します。どうぞよろしくお願いいたします。"),
    ("closing", "本日は面接のお時間をいただき、ありがとうございました。失礼いたします。", 2, ""),
    ("closing", "本日はありがとうございました。", 1, ""),
    ("closing", "今日は晴れです。", 0, ""),
    ("closing", "ありがとうございましたです。失礼します。", 2, "ありがとうございました。失礼します。"),
    ("closing", "お時間を頂戴し、感謝申し上げます。どうぞよろしくお願いいたします。", 2, ""),
    ("it-engineer", "面接官の方、この画面を拝見してください。ログを確認してテストします。", 2,
     "面接官の方、この画面をご覧ください。ログを確認してテストします。"),
    ("motivation", "御社は支援事業の内容をお聞きする予定です。", 0, ""),
    ("motivation", "御社の理念で共感しました。学生時代の経験と重なるからです。", 2,
     "御社の理念に共感しました。学生時代の経験と重なるからです。"),
    ("goals", "運用設計を担当したいです。研修の後、現場で働きさせていただければと思います。", 2,
     "運用設計を担当したいです。研修の後、現場で働かせていただければと思います。"),
)

UNSUPPORTED = (
    ("system-engineer", "利用者に相談してもらえられますか。", "利用者に相談してもらえますか。"),
)

def exercise_for(category):
    catalog = interview_catalog()
    lesson = next(lesson for lesson in catalog.lessons if lesson.id == f"interview.{category}")
    return AcademyProgress(catalog.lessons, lesson).exercise()


class InterviewTests(unittest.TestCase):
    def test_unseen_answer_benchmark(self):
        exact = expected_errors = false_corrections = consistent = expected_structure = missed = 0
        mismatches = []
        for category, text, coverage, model in EXAMPLES:
            exercise = exercise_for(category)
            practice = InterviewPractice(BY_SKILL[exercise.skill], "Beginner")
            english = interview_feedback(practice, LearningSession(exercise).begin(text, "Teacher", "en"))
            variants = [
                interview_feedback(practice, LearningSession(exercise).begin(text, mode, language))
                for mode, language in (("Friend", "ne"), ("Strict", "ja"), ("Teacher", "en"))
            ]
            scores = re.findall(r"\b[0-9]+/[0-9]+", english.coaching)
            if all((item.covered, item.next_index) == (english.covered, english.next_index)
                   and re.findall(r"\b[0-9]+/[0-9]+", item.coaching) == scores for item in variants):
                consistent += 1
            if len(english.covered) == coverage:
                expected_structure += 1
            else:
                mismatches.append((text, coverage, len(english.covered)))
            if model:
                expected_errors += 1
                if english.model_sentence == model:
                    exact += 1
                else:
                    mismatches.append((text, model, english.model_sentence))
            elif english.issues:
                false_corrections += 1
                mismatches.append((text, "no verified correction expected", english.model_sentence))
        for category, text, expected in UNSUPPORTED:
            exercise = exercise_for(category)
            practice = InterviewPractice(BY_SKILL[exercise.skill], "Beginner")
            feedback = interview_feedback(practice, LearningSession(exercise).begin(text, "Teacher", "en"))
            expected_errors += 1
            if feedback.model_sentence == expected:
                exact += 1
            elif not feedback.issues:
                missed += 1
            else:
                mismatches.append((text, expected, feedback.model_sentence))
        print(f"Interview benchmark: {len(EXAMPLES) + len(UNSUPPORTED)} replies, "
              f"{exact}/{expected_errors} exact corrections, {missed} unsupported miss(es), "
              f"{false_corrections}/{len(EXAMPLES) - expected_errors + len(UNSUPPORTED)} unexpected corrections, "
              f"{expected_structure}/{len(EXAMPLES)} expected structures, "
              f"{consistent}/{len(EXAMPLES)} mode/language-consistent decisions.")
        self.assertEqual(mismatches, [])
        self.assertEqual(consistent, len(EXAMPLES))

    def test_followups_and_star_rubric(self):
        exercise = exercise_for("student")
        item = BY_SKILL[exercise.skill]
        for difficulty, count in DIFFICULTIES.items():
            self.assertEqual(len(InterviewPractice(item, difficulty).checks), count)
        practice = InterviewPractice(item, "Advanced")
        session = LearningSession(exercise)
        questions = {exercise.prompt}
        for answer, expected in (
            ("ゼミの活動です。", {0}),
            ("アンケート集計の担当になりました。", {0, 1}),
            ("データを比較し、発表資料を作成しました。", {0, 1, 2}),
            ("全員が時間内に発表でき、発表を無事に完了しました。", {0, 1, 2, 3}),
        ):
            turn = session.begin(answer, "Teacher", "en")
            feedback = interview_feedback(practice, turn)
            self.assertEqual(feedback.covered, expected)
            self.assertEqual(feedback.next_prompt.count("。"), bool(feedback.next_prompt))
            if feedback.next_prompt:
                self.assertNotIn(feedback.next_prompt, questions)
                questions.add(feedback.next_prompt)
            self.assertTrue(session.finish(turn, feedback))
            practice.record(feedback.covered, feedback.next_index)
            self.assertLessEqual(len(session.history), 2)
        self.assertTrue(practice.complete)
        self.assertEqual(len(questions), 4)
        self.assertIn("Answer structure: 4/4", feedback.coaching)

    def test_no_invented_qualifications_and_bounded_irrelevance(self):
        exercise = exercise_for("introduction")
        practice = InterviewPractice(BY_SKILL[exercise.skill], "Advanced")
        session = LearningSession(exercise)
        turn = session.begin("大学で勉強しましたです。", "Strict", "en")
        feedback = interview_feedback(practice, turn)
        self.assertEqual(feedback.model_sentence, "大学で勉強しました。")
        self.assertIn("[how you would contribute]", feedback.coaching)
        session.finish(turn, feedback)
        practice.record(feedback.covered, feedback.next_index)
        prompts = {feedback.next_prompt}
        first_coverage = practice.covered
        for _ in range(3):
            turn = session.begin("犬が好きです。", "Strict", "en")
            feedback = interview_feedback(practice, turn)
            self.assertEqual(feedback.covered, first_coverage)
            if feedback.next_prompt:
                self.assertNotIn(feedback.next_prompt, prompts)
                prompts.add(feedback.next_prompt)
            session.finish(turn, feedback)
            practice.record(feedback.covered, feedback.next_index)
        self.assertTrue(practice.complete)
