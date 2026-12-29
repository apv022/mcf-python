"""The static form of figures, worked examples, and the question types of MCF 1.2.

This reader does not evaluate the new types, so it follows Section 33.2: everything is shown,
nothing is counted as wrong. If the interactive runtime is packaged with the compiler, it takes
over the figures in the browser; the static form stays in the page for print and as fallback.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Iterable
from typing import Any

from .downlevel import answer_text, code_block, number, option_lists, test_text
from .features import READER_QUESTION_TYPES, has_figure_runtime, lesson_blocks
from .figure_check import figure_rich_fields
from .html_text import escape
from .model import Lesson, Question
from .question import make_question

Rich = Callable[[str], str]
Url = Callable[[str], str]
"""The address, seen from the page, of a package path or `asset:ID`."""


def inline(html: str) -> str:
    """Rendered rich content without the paragraph around a single one."""
    if html.startswith("<p>") and html.endswith("</p>\n") and html.count("<p>") == 1:
        return html[3:-5]
    return html


def _part(name: str, content: str) -> str:
    return f'<div class="{name}">{content}</div>\n' if content else ""


def _table(data: dict[str, Any], rich: Rich) -> str:
    def cell(value: Any) -> str:
        return inline(rich(value)) if isinstance(value, str) else number(value)

    head = "".join(f'<th scope="col">{cell(value)}</th>' for value in data["columns"])
    rows = "".join(
        f"<tr>{''.join(f'<td>{cell(value)}</td>' for value in row)}</tr>" for row in data["rows"]
    )
    return (
        '<div class="mcf-figure-table" tabindex="0" role="group">'
        f"<table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table></div>\n"
    )


def _runtime_data(data: dict[str, Any], lesson: Lesson, rich: Rich, url: Url) -> str:
    """What boot.js needs besides the figure: rendered text, addresses, and CSV rows."""
    targets = [data.get("fallback", {}).get("image")]
    for view in data["views"]:
        targets.extend(mark["source"] for mark in view.get("marks", []) if mark["type"] == "image")
    figure = lesson.figures.get(data["id"])
    rows = {
        name: [[None if math.isnan(value) else value for value in row] for row in dataset.rows]
        for name, dataset in (figure.datasets if figure else {}).items()
    }
    context = {
        "rich": {text: rich(text) for text in figure_rich_fields(data)},
        "assets": {target: url(target) for target in targets if isinstance(target, str)},
        "rows": rows,
    }
    return " ".join(
        f'{name}="{escape(json.dumps(value, ensure_ascii=False, separators=(",", ":")))}"'
        for name, value in (("data-figure", data), ("data-figure-context", context))
    )


def figure_html(data: dict[str, Any], lesson: Lesson, rich: Rich, url: Url) -> str:
    fallback = data.get("fallback", {})
    anchor = f"figure-{escape(lesson.id)}-{escape(data['id'])}"
    picture = ""
    if fallback.get("image"):
        source = escape(url(fallback["image"]))
        picture = f'<img src="{source}" alt="{escape(data["description"])}">\n'
    static = (
        (_part("mcf-figure-title", inline(rich(data["title"]))) if data.get("title") else "")
        + picture
        + f'<p class="mcf-figure-description" id="{anchor}-description">'
        f"{escape(data['description'])}</p>\n"
        + (_table(fallback["table"], rich) if "table" in fallback else "")
        + (_part("mcf-figure-text", rich(fallback["text"])) if fallback.get("text") else "")
        + (_part("mcf-figure-caption", rich(data["caption"])) if data.get("caption") else "")
    )
    mount = f" {_runtime_data(data, lesson, rich, url)}" if has_figure_runtime() else ""
    return (
        f'<div class="mcf-figure" id="{anchor}" role="group" '
        f'aria-describedby="{anchor}-description" data-mcf-figure="{escape(data["id"])}"{mount}>\n'
        f"{static}</div>"
    )


def _solution(question: Question, lesson: Lesson, rich: Rich) -> str:
    """The answer and the explanation, for a learner who checks the work alone."""
    figure = lesson.figures.get(question.figure or "")
    parts = []
    if question.type == "code":
        if question.solution:
            parts.append(
                f"<p><strong>Solution:</strong></p>\n{rich(code_block(question.solution))}"
            )
    elif question.type not in {"observation", "essay", "open_response"}:
        answer = answer_text(question, figure.data if figure else None)
        parts.append(rich(f"**Answer:** {answer}"))
    if question.explanation:
        parts.append(rich(question.explanation))
    return "".join(parts)


def _task(question: Question, rich: Rich) -> str:
    """What the learner has to see of a question besides its prompt."""
    if question.type == "observation":
        columns = "".join(
            f'<th scope="col">{inline(rich(column["label"]))}'
            + (f" ({escape(column['unit'])})" if "unit" in column else "")
            + "</th>"
            for column in question.columns or []
        )
        blank = "<td>&nbsp;</td>" * len(question.columns or [])
        rows = f"<tr>{blank}</tr>" * min(question.minimum_rows or 1, 20)
        table = f"<table><thead><tr>{columns}</tr></thead><tbody>{rows}</tbody></table>"
        return _part("mcf-figure-table", table)
    if question.type == "code":
        parts = [f"<p>Language: {escape(question.language)}</p>"]
        if question.starter:
            parts.append(rich(code_block(question.starter)))
        if question.tests:
            tests = "\n".join(f"- {test_text(test)}" for test in question.tests)
            parts.append(rich(f"Tests:\n\n{tests}"))
        return "".join(parts)
    lists = option_lists(question)
    return rich(lists) if lists else ""


def unsupported_question_html(
    question: Question, lesson: Lesson, rich: Rich, figure_link: str
) -> str:
    """Section 33.2, rule 4. The browser runtime does not know this question."""
    solution = _solution(question, lesson, rich)
    return (
        f'<section class="mcf-static-question" data-static-question="{escape(question.id)}" '
        f'data-type="{escape(question.type)}">\n'
        f'<div class="prompt">{rich(question.prompt)}</div>\n{figure_link}{_task(question, rich)}\n'
        '<p class="evaluation-fallback">This question cannot be answered or checked in this '
        "reader. Work it out yourself, then compare.</p>\n"
        + (
            f"<details><summary>Hint</summary>{rich(question.hint)}</details>\n"
            if question.hint
            else ""
        )
        + (f"<details><summary>Answer</summary>{solution}</details>\n" if solution else "")
        + "</section>"
    )


def steps_html(data: dict[str, Any], lesson: Lesson, rich: Rich) -> str:
    """Every step in full and in order, as Section 31 asks of a static reader."""
    steps = []
    for index, step in enumerate(data["steps"], 1):
        title = f": {inline(rich(step['title']))}" if step.get("title") else ""
        check = ""
        if "check" in step:
            question = make_question(step["check"])
            check = (
                f'<div class="mcf-step-check"><p><strong>Check</strong></p>{rich(question.prompt)}'
                f"{_task(question, rich)}{_solution(question, lesson, rich)}</div>"
            )
        hint = (
            f'<div class="mcf-step-hint"><p><strong>Hint</strong></p>{rich(step["hint"])}</div>'
            if step.get("hint")
            else ""
        )
        steps.append(
            f'<li class="mcf-step" data-step="{escape(step["id"])}">'
            f"<p><strong>Step {index}{title}</strong></p>"
            f"{rich(step['content'])}{hint}{check}</li>"
        )
    introduction = rich(data["introduction"]) if data.get("introduction") else ""
    conclusion = rich(data["conclusion"]) if data.get("conclusion") else ""
    return (
        f'<div class="mcf-steps" data-mcf-steps="{escape(data["id"])}">\n'
        f'<div class="mcf-figure-title">{inline(rich(data["title"]))}</div>\n{introduction}'
        f"<ol>{''.join(steps)}</ol>\n{conclusion}</div>"
    )


def supported(question: Question) -> bool:
    return question.type in READER_QUESTION_TYPES


def pending_notice(questions: Iterable[Question]) -> str:
    """Points that this page cannot award still count as available (Sections 15 and 17)."""
    points = sum(
        question.points
        for question in questions
        if not supported(question) and question.evaluation in {"automatic", "manual"}
    )
    if not points:
        return ""
    return (
        '<p class="evaluation-fallback">The result shown here is provisional: it leaves out '
        f"questions with {number(points)} more points, which this page cannot check.</p>"
    )


def rich_strings(lesson: Lesson) -> Iterable[str]:
    """The rich content of figures and worked examples, whose files a reader must copy."""
    for data in lesson_blocks(lesson, "figure"):
        yield from figure_rich_fields(data)
    for data in lesson_blocks(lesson, "steps"):
        for item in (data, *data["steps"]):
            keys = ("title", "introduction", "conclusion", "content", "hint")
            yield from (item[key] for key in keys if item.get(key))


def package_targets(lesson: Lesson) -> Iterable[str]:
    """Package paths and asset references in the fields of figures."""
    for data in lesson_blocks(lesson, "figure"):
        if image := data.get("fallback", {}).get("image"):
            yield image
        for view in data["views"]:
            yield from (m["source"] for m in view.get("marks", []) if m["type"] == "image")


def reader_lesson(data: dict[str, Any]) -> dict[str, Any]:
    """The data of a lesson for the browser runtime, which cannot handle the new types.

    Their status is pending, never incorrect: an activity with one has no pass or fail here.
    """
    activities = []
    for activity in data["activities"]:
        known = [q for q in activity["questions"] if q["type"] in READER_QUESTION_TYPES]
        changed = {
            key: value for key, value in activity.items() if key not in {"blocks", "content"}
        }
        if len(known) != len(activity["questions"]):
            changed["questions"] = known
            changed.pop("passing_score", None)
        activities.append(changed)
    return {**data, "activities": activities}
