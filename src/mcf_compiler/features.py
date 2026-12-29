"""Feature detection and fallback (Section 33 of MCF 1.2)."""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from importlib.resources import files
from typing import Any

from .model import Course, Lesson, McfPackage, Question

READER_QUESTION_TYPES = (
    "multiple_choice",
    "multiple_select",
    "true_false",
    "numeric",
    "short_answer",
    "essay",
    "open_response",
    "matching",
    "ordering",
)
"""What the static reader of this package lets a learner answer."""
READER_FEATURES = ("archive", "completion", "question_banks", "rubrics")
FIGURE_VIEWS = ("plot", "diagram", "space", "flow", "timeline", "circuit", "table")


@dataclass(slots=True)
class Features:
    question_types: list[str]
    features: list[str]


def has_figure_runtime() -> bool:
    """Whether scripts/update_figures.py has added the interactive runtime to the package."""
    return files("mcf_compiler").joinpath("assets", "figures", "figures.js").is_file()


def reader_features() -> list[str]:
    if not has_figure_runtime():
        return list(READER_FEATURES)
    figures = (f"figure.{view}" for view in FIGURE_VIEWS)
    return [*READER_FEATURES, "figure", *figures, "figure.model", "figure.data"]


def figure_features(data: dict[str, Any]) -> set[str]:
    found = {"figure", *(f"figure.{view['type']}" for view in data["views"])}
    if "model" in data:
        found.add("figure.model")
    if "datasets" in data:
        found.add("figure.data")
    return found


def lesson_blocks(lesson: Lesson, kind: str) -> Iterable[dict[str, Any]]:
    for activity in lesson.activities:
        for block in activity.blocks or []:
            if block["kind"] == kind:
                yield block[kind]


def _questions(lesson: Lesson) -> list[Question]:
    questions = [question for activity in lesson.activities for question in activity.questions]
    return [*questions, *lesson.checks.values()]


def _features(questions: Iterable[Question], lessons: Iterable[Lesson]) -> Features:
    types = set()
    found: set[str] = set()
    for question in questions:
        types.add(question.type)
        if question.feedback_cases is not None:
            found.add("feedback_cases")
    for lesson in lessons:
        for data in lesson_blocks(lesson, "figure"):
            found |= figure_features(data)
        if any(True for _ in lesson_blocks(lesson, "steps")):
            found.add("steps")
    return Features(sorted(types), sorted(found))


def lesson_features(lesson: Lesson) -> Features:
    """The feature function of Section 33.1.

    Bank questions count once `parse_package_set` has resolved their references.
    """
    return _features(_questions(lesson), [lesson])


def package_lessons(package: Course | McfPackage) -> list[Lesson]:
    lessons = [lesson for chapter in package.chapters for lesson in chapter.lessons]
    if isinstance(package, McfPackage):
        lessons += package.lessons
        lessons += [package.lesson] if package.lesson else []
    return lessons


def package_features(package: Course | McfPackage) -> Features:
    lessons = package_lessons(package)
    questions = [question for lesson in lessons for question in _questions(lesson)]
    if isinstance(package, McfPackage):
        questions += package.questions
    return _features(questions, lessons)


def needs_figure(question: Question) -> bool:
    """Whether a question cannot be answered without its figure (Section 33.2, rule 5)."""
    if question.type == "manipulative":
        return True
    columns = question.columns or []
    return question.type == "observation" and any("expression" in column for column in columns)


def fallbacks(
    lesson: Lesson, question_types: Collection[str], features: Collection[str]
) -> list[str]:
    """The IDs of the blocks and questions for which a reader must show a fallback."""
    figures = {
        data["id"]
        for data in lesson_blocks(lesson, "figure")
        if not figure_features(data) <= set(features)
    }
    found = sorted(figures)
    if "steps" not in features:
        found += [data["id"] for data in lesson_blocks(lesson, "steps")]
    found += [
        question.id
        for question in _questions(lesson)
        if question.type not in question_types
        or (needs_figure(question) and question.figure in figures)
    ]
    return found
