"""Versioned local learning content and in-memory curriculum progress."""

import json
import re
import unicodedata
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from core.academy_roleplay import POLICY_SKILL, meets_policy_objective
from core.learning import Exercise, LANGUAGES, MAX_INPUT
from core.interview import INTERVIEWS
from core.workplace import SCENARIOS

CATALOG_PATH = Path(__file__).resolve().parents[1] / "assets" / "academy" / "lessons-v1.json"
WORKPLACE_PATH = CATALOG_PATH.with_name("workplace-v1.json")
LEVELS = ("N5", "N4", "N3", "N2", "N1")
KINDS = ("grammar", "vocabulary", "reading", "conversation")
TRACKS = ("jlpt", "business", "keigo", "interview")


class CatalogError(ValueError):
    pass


@dataclass(frozen=True)
class Activity:
    id: str
    kind: str
    question: str
    example: str
    answers: tuple[str, ...]
    explanations: Mapping[str, str]
    rubric: str
    speaker_roles: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))


@dataclass(frozen=True)
class Lesson:
    id: str
    track: str
    level: str | None
    title: str
    objective: str
    activities: tuple[Activity, ...]


@dataclass(frozen=True)
class Catalog:
    version: str
    lessons: tuple[Lesson, ...]


@cache
def interview_catalog():
    roles = MappingProxyType({"learner": "a candidate using fictional or non-identifying details",
                              "partner": "a professional Japanese interviewer"})
    notes = MappingProxyType({
        "en": "Use the outline with your own or fictional details. Leave unknown details blank.",
        "ja": "ご自身の経験や架空の設定で答えを組み立てましょう。不明な情報は加えません。",
        "ne": "रूपरेखामा आफ्नो वा काल्पनिक विवरण राख्नुहोस्। थाहा नभएका कुरा खाली छोड्नुहोस्।",
    })
    return Catalog("1.0.0", tuple(
        Lesson(f"interview.{item.id}", "interview", None, item.title,
               "Practice a Japanese interview using fictional or non-identifying details.",
               (Activity("practice", "conversation", item.opening, item.outline(1), (),
                         notes, "Give a relevant answer with concrete supporting detail.", roles),))
        for item in INTERVIEWS
    ))


def _text(record, key, maximum):
    value = record.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise CatalogError(f"Invalid catalog field {key}.")
    return value


def _identifier(record):
    value = _text(record, "id", 70)
    if re.fullmatch(r"[a-z0-9]+(?:[.-][a-z0-9]+)*", value) is None:
        raise CatalogError(f"Invalid catalog ID {value}.")
    return value


def _unique_fields(pairs):
    record = {}
    for key, value in pairs:
        if key in record:
            raise CatalogError(f"Duplicate catalog field {key}.")
        record[key] = value
    return record


def _activity(record):
    kind = _text(record, "kind", 24)
    if kind not in KINDS:
        raise CatalogError(f"Unknown activity type {kind}.")
    answers = record.get("answers", [])
    if not isinstance(answers, list) or any(
        not isinstance(answer, str) or len(answer) > MAX_INPUT or not _answer_key(answer) for answer in answers
    ):
        raise CatalogError("Invalid activity answer list.")
    if bool(answers) == (kind == "conversation"):
        raise CatalogError("Only scored catalog activities require fixed answers.")
    explanations = record.get("explanations")
    if not isinstance(explanations, dict) or explanations.keys() != LANGUAGES.keys():
        raise CatalogError("An activity needs English, Japanese, and Nepali explanations.")
    explanations = MappingProxyType({code: _text(explanations, code, 450) for code in LANGUAGES})
    rubric = _text(record, "rubric", 500) if kind == "conversation" else ""
    roles = record.get("speaker_roles", {})
    if not isinstance(roles, dict) or roles.keys() - {"learner", "partner", "audience"}:
        raise CatalogError("Invalid speaker roles.")
    if kind == "conversation" and not {"learner", "partner"} <= roles.keys():
        raise CatalogError("A conversation needs learner and partner roles.")
    roles = MappingProxyType({key: _text(roles, key, 120) for key in roles})
    return Activity(_identifier(record), kind, _text(record, "question", 1600),
                    _text(record, "example", 450), tuple(answers), explanations, rubric, roles)


@cache
def load_catalog(path=CATALOG_PATH, *, workplace=False):
    try:
        with Path(path).open(encoding="utf-8") as stream:
            raw = stream.read(256_001)
        if len(raw) > 256_000:
            raise CatalogError("The lesson catalog is too large.")
        data = json.loads(raw, object_pairs_hook=_unique_fields)
        if type(data.get("schema_version")) is not int or data["schema_version"] != 1:
            raise CatalogError("Unsupported lesson catalog schema.")
        version = _text(data, "catalog_version", 30)
        lessons = []
        for entry in data["lessons"]:
            track, level = _text(entry, "track", 30), entry.get("level")
            if track not in TRACKS or (level not in LEVELS and (track == "jlpt" or level is not None)):
                raise CatalogError("Invalid catalog track or level.")
            activities = tuple(_activity(activity) for activity in entry["activities"])
            if not activities or len({item.id for item in activities}) != len(activities):
                raise CatalogError("Lessons require activities with distinct IDs.")
            lessons.append(Lesson(_identifier(entry), track, level, _text(entry, "title", 80),
                                  _text(entry, "objective", 180), activities))
        if len({lesson.id for lesson in lessons}) != len(lessons):
            raise CatalogError("Lesson IDs must be distinct.")
        if len({(lesson.track, lesson.level, lesson.title) for lesson in lessons}) != len(lessons):
            raise CatalogError("Lesson titles must be distinct within a track and level.")
        if workplace:
            skills = {f"{lesson.id}.{item.id}" for lesson in lessons for item in lesson.activities}
            if (any(lesson.track not in ("business", "keigo") or lesson.level is not None
                    or any(item.kind != "conversation" for item in lesson.activities) for lesson in lessons)
                    or skills != SCENARIOS.keys()):
                raise CatalogError("The workplace catalog must match the authored scenarios.")
        elif {lesson.level for lesson in lessons if lesson.track == "jlpt"} != set(LEVELS):
            raise CatalogError("The JLPT catalog must offer all five levels.")
    except CatalogError:
        raise
    except (OSError, AttributeError, KeyError, TypeError, ValueError) as error:
        raise CatalogError("The local lesson catalog could not be read.") from error
    return Catalog(version, tuple(lessons))


def _answer_key(text):
    text = unicodedata.normalize("NFKC", text).strip().rstrip("。.!?").strip()
    return text.casefold()


class AcademyProgress:
    """Track completed activities and retries for one catalog session."""

    def __init__(self, lessons, lesson):
        self.lessons = lessons
        self.lesson_index = lessons.index(lesson)
        self.activity_index = 0
        self.completed = set()
        self.attempts = 0

    @property
    def lesson(self):
        return self.lessons[self.lesson_index]

    @property
    def activity(self):
        return self.lesson.activities[self.activity_index]

    @property
    def activity_complete(self):
        return (self.lesson.id, self.activity.id) in self.completed

    @property
    def lesson_complete(self):
        return all((self.lesson.id, item.id) in self.completed for item in self.lesson.activities)

    @property
    def next_label(self):
        if self.activity_index + 1 < len(self.lesson.activities):
            return "Next activity"
        return "Next lesson"

    @property
    def can_advance(self):
        return self.activity_complete and (
            self.next_label == "Next activity" or self.lesson_index + 1 < len(self.lessons)
        )

    def exercise(self):
        lesson, activity = self.lesson, self.activity
        roles = " ".join(f"{key}: {value}." for key, value in activity.speaker_roles.items())
        return Exercise(f"{lesson.id}.{activity.id}", "ja", lesson.title, activity.question,
                        activity.example, f"{roles} {activity.rubric}".strip(),
                        tuple(activity.explanations[code] for code in LANGUAGES),
                        structured_roleplay=activity.kind == "conversation")

    def assess(self, text):
        if not text.strip() or len(text) > MAX_INPUT:
            raise ValueError(f"Enter between 1 and {MAX_INPUT} characters.")
        self.attempts += 1
        matched = _answer_key(text) in {_answer_key(answer) for answer in self.activity.answers}
        if matched:
            self.mark_complete()
        return matched

    def mark_complete(self):
        self.completed.add((self.lesson.id, self.activity.id))

    def assess_conversation(self, turn):
        if turn.detail or self.activity.kind != "conversation" or turn.exercise != self.exercise():
            return False
        workplace = turn.workplace()
        schedule = turn.scheduling()
        if workplace is not None:
            met = workplace[0]
        else:
            met = schedule.complete if schedule is not None else (
                turn.exercise.skill == POLICY_SKILL and meets_policy_objective(turn.text)
            )
        if met:
            self.mark_complete()
        return met

    def advance(self):
        if not self.can_advance:
            return False
        if self.next_label == "Next activity":
            self.activity_index += 1
        else:
            self.lesson_index += 1
            self.activity_index = 0
        return True
