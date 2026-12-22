import json
import tempfile
import unittest
from pathlib import Path

from core.academy import CATALOG_PATH, KINDS, LEVELS, AcademyProgress, CatalogError, load_catalog
from core.learning import LANGUAGES, LearningSession


class AcademyTests(unittest.TestCase):
    def setUp(self):
        self.catalog = load_catalog()

    def test_versioned_starters_cover_all_levels_kinds_and_explanation_languages(self):
        self.assertEqual(self.catalog.version, "1.0.0")
        self.assertEqual(tuple(lesson.level for lesson in self.catalog.lessons), LEVELS)
        activities = [activity for lesson in self.catalog.lessons for activity in lesson.activities]
        self.assertEqual(len(activities), 17)
        self.assertEqual({activity.kind for activity in activities}, set(KINDS))
        for activity in activities:
            self.assertEqual(activity.explanations.keys(), LANGUAGES.keys())
            self.assertEqual(bool(activity.answers), activity.kind != "conversation")

    def test_insufficient_answers_do_not_unlock_next_and_retries_do_not_double_count(self):
        progress = AcademyProgress(self.catalog.lessons, self.catalog.lessons[0])
        self.assertFalse(progress.assess("に"))
        self.assertFalse(progress.advance())
        self.assertTrue(progress.assess("で。"))
        self.assertTrue(progress.assess("で"))
        self.assertEqual(len(progress.completed), 1)
        self.assertEqual(progress.attempts, 3)
        self.assertTrue(progress.advance())
        self.assertTrue(progress.assess("昨日"))
        self.assertTrue(progress.advance())
        self.assertTrue(progress.assess("よみました"))
        self.assertTrue(progress.advance())
        self.assertTrue(progress.assess("の"))
        self.assertTrue(progress.lesson_complete)
        self.assertEqual(progress.next_label, "Next lesson")
        self.assertTrue(progress.advance())
        self.assertEqual(progress.lesson.level, "N4")
        self.assertEqual(len(progress.completed), 4)

    def test_roleplay_exposes_speaker_roles_and_uses_no_fixed_answer_key(self):
        progress = AcademyProgress(self.catalog.lessons, self.catalog.lessons[2])
        self.assertTrue(progress.assess("代表者がまとめて印刷します"))
        self.assertTrue(progress.advance())
        self.assertTrue(progress.assess("Ａ"))
        self.assertTrue(progress.advance())
        exercise = progress.exercise()
        self.assertTrue(exercise.structured_roleplay)
        session = LearningSession(exercise)
        turn = session.begin("日曜日なら勉強できます。", "Friend", "ne")
        content = json.loads(turn.messages()[1]["content"])
        self.assertIn("partner: a classmate", content["rubric"])
        self.assertIn("Nepali", content["explanation_language"])
        self.assertEqual(progress.activity.answers, ())

    def test_reading_accepts_authored_sentences_and_rejects_contradictions(self):
        lessons = self.catalog.lessons
        printing = AcademyProgress(lessons, lessons[2])
        for wrong in ("代表者が資料を印刷しません。", "資料は各自で印刷します。",
                      "代表者が資料を印刷します。いいえ、各自で印刷します。"):
            with self.subTest(wrong=wrong):
                self.assertFalse(printing.assess(wrong))
                self.assertFalse(printing.can_advance)
        for right in ("代表者", "だいひょうしゃ", "代表者が資料を印刷します。"):
            with self.subTest(right=right):
                self.assertTrue(printing.assess(right))
        meeting = AcademyProgress(lessons, lessons[1])
        self.assertTrue(meeting.assess("ので"))
        self.assertTrue(meeting.advance())
        self.assertFalse(meeting.assess("駅前で会います。"))
        self.assertTrue(meeting.assess("新しい待ち合わせ場所は駅の中の本屋の前です。"))

    def test_catalog_rejects_missing_explanation_and_unknown_schema(self):
        source = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as directory:
            missing_language = Path(directory) / "missing.json"
            del source["lessons"][0]["activities"][0]["explanations"]["ne"]
            missing_language.write_text(json.dumps(source), encoding="utf-8")
            with self.assertRaisesRegex(CatalogError, "Nepali"):
                load_catalog(missing_language)
            unknown_schema = Path(directory) / "schema.json"
            source["schema_version"] = 2
            unknown_schema.write_text(json.dumps(source), encoding="utf-8")
            with self.assertRaisesRegex(CatalogError, "schema"):
                load_catalog(unknown_schema)

    def test_catalog_rejects_ambiguous_fields_ungradeable_keys_and_missing_roles(self):
        raw = CATALOG_PATH.read_text(encoding="utf-8")
        bad_catalogs = (
            (raw.replace('"schema_version": 1', '"schema_version": 1, "schema_version": 1', 1),
             "Duplicate catalog field"),
            (raw.replace('"schema_version": 1', '"schema_version": true', 1), "schema"),
            (raw.replace('"answers": ["で"]', '"answers": ["。"]', 1), "answer list"),
            (raw.replace('"learner": "a classmate", ', "", 1), "learner and partner"),
        )
        with tempfile.TemporaryDirectory() as directory:
            for index, (contents, error) in enumerate(bad_catalogs):
                with self.subTest(error=error):
                    path = Path(directory) / f"bad-{index}.json"
                    self.assertNotEqual(contents, raw)
                    path.write_text(contents, encoding="utf-8")
                    with self.assertRaisesRegex(CatalogError, error):
                        load_catalog(path)
