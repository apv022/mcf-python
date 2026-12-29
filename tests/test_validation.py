from __future__ import annotations

import os
from pathlib import Path

import pytest

from mcf_compiler import validate_package
from mcf_compiler.lesson import parse_lesson_source
from mcf_compiler.model import ValidationError, ValidationIssue
from mcf_compiler.parser import parse_course, validate_course
from mcf_compiler.question import FIELDS, question_faults

from .conftest import SPEC_REPOSITORY


@pytest.mark.parametrize(
    ("fixture", "message"),
    [
        ("missing-title", "'title' is a required property"),
        ("unsupported-version", "Unsupported MCF version"),
        ("path-traversal", "Invalid package path"),
        ("duplicate-option", "occurs more than once in options"),
    ],
)
def test_normative_invalid_fixtures_are_rejected(fixture: str, message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        parse_course(SPEC_REPOSITORY / "fixtures/invalid" / fixture)


def test_validation_accumulates_multiple_diagnostics(minimal_course: Path) -> None:
    (minimal_course / "manifest.yaml").write_text(
        "mcf: '2.0'\nid: BAD ID\nchapters: []\n", encoding="utf-8"
    )
    issues = validate_course(minimal_course)
    messages = "\n".join(issue.message for issue in issues)
    assert "Unsupported MCF version" in messages
    assert len(issues) == 1
    assert issues[0].code == "MCF_VERSION_UNSUPPORTED"


def test_invalid_yaml_missing_asset_and_backslash_are_reported(minimal_course: Path) -> None:
    manifest = minimal_course / "manifest.yaml"
    manifest.write_text("mcf: [\n", encoding="utf-8")
    with pytest.raises(ValidationError, match="MCF_YAML_INVALID"):
        parse_course(minimal_course)

    manifest.write_text(
        """mcf: '1.0'
id: example
title: Example
language: en
chapters:
  - source: chapters\\start
""",
        encoding="utf-8",
    )
    with pytest.raises(ValidationError, match="forward slashes"):
        parse_course(minimal_course)


def test_missing_and_symlinked_assets_are_rejected(minimal_course: Path, tmp_path: Path) -> None:
    lesson = minimal_course / "chapters/start/lessons/01-welcome.mcf"
    source = lesson.read_text(encoding="utf-8")
    lesson.write_text(
        source.replace("This is", "![x](../../../assets/missing.png)\n\nThis is"), encoding="utf-8"
    )
    with pytest.raises(ValidationError, match="does not exist"):
        parse_course(minimal_course)

    outside = tmp_path / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    assets = minimal_course / "assets"
    assets.mkdir(exist_ok=True)
    link = assets / "outside.txt"
    os.symlink(outside, link)
    lesson.write_text(
        source.replace("This is", "[outside](../../../assets/outside.txt)\n\nThis is"),
        encoding="utf-8",
    )
    with pytest.raises(ValidationError, match="escapes the course root"):
        parse_course(minimal_course)


def test_activity_and_question_semantics_accumulate() -> None:
    issues: list[ValidationIssue] = []
    parse_lesson_source(
        """---
id: bad
title: Bad
---
:::mcf-activity
type: notes
id: duplicate
passing_score: 2
randomize: yes
question_pool_size: 10
:::
```mcf-question
id: q
type: multiple_select
prompt: Pick
options:
  - {id: a, text: A}
  - {id: a, text: Again}
answer: [a, missing, a]
points: -1
```
:::mcf-end
:::mcf-activity
type: notes
id: duplicate
:::
```mcf-question
id: q
type: essay
prompt: Explain
answer: no
minimum_words: 0
keywords: [Same, same]
minimum_keywords: 3
```
:::mcf-end
""",
        "bad.mcf",
        issues,
    )
    messages = "\n".join(issue.message for issue in issues)
    for expected in (
        "invalid passing_score",
        "invalid randomize",
        "invalid question_pool_size",
        "duplicate option IDs",
        "no option with that ID",
        "duplicate option IDs",
        "points must be non-negative",
        "must not define an objective answer",
        "positive integer",
        "keywords must be distinct",
        "Activity IDs must be unique",
        "Question IDs must be unique",
    ):
        assert expected in messages


FIGURE = (
    "parameters: [{id: a, label: a, value: 0, minimum: 0, maximum: 1}], description: D, "
    "views: [{type: plot, x: {minimum: 0, maximum: 1}, y: {minimum: 0, maximum: 1}, "
    "marks: [{type: function, expression: a}]}]"
)


@pytest.mark.parametrize(
    ("fences", "expected"),
    [
        # Independent faults of one stage are reported together (Section 37.1).
        (
            "figure {id: f, description: D, views: [], model: "
            "{time: {end: 1, step: 0.3}, state: [{id: x, initial: 0, rate: 0}]}}",
            {"MCF_FIGURE_FIELDS_INVALID", "MCF_MODEL_INVALID"},
        ),
        ("figure {id: f, description: D, views: [{type: [plot]}]}", {"MCF_FIGURE_FIELDS_INVALID"}),
        ("figure {id: f, description: D, views: [{type: ''}]}", {"MCF_FIGURE_VIEW_UNSUPPORTED"}),
        # What a question says about a figure that has a fault elsewhere.
        (
            "figure {id: f, " + FIGURE.replace("expression: a", "expression: b") + "}\n"
            "question {id: q, type: manipulative, figure: f, prompt: P, "
            'checks: [{expression: "a > 0"}], answer: {c: 1}}',
            {"MCF_EXPRESSION_INVALID", "MCF_FIGURE_REFERENCE_UNRESOLVED"},
        ),
        # The missing figure may be the one without an ID.
        (
            "figure {" + FIGURE + "}\n"
            "question {id: q, type: true_false, figure: f, prompt: P, answer: true}",
            {"MCF_FIGURE_FIELDS_INVALID"},
        ),
        (
            "question {id: q, type: matrix, prompt: P, answer: [[1], [2]], "
            "feedback_cases: [{answer: [[1]], feedback: F}]}",
            {"MCF_QUESTION_FIELDS_INVALID"},
        ),
        (
            "question {id: Q, type: true_false, prompt: P, answer: true}",
            {"MCF_ID_INVALID"},
        ),
    ],
)
def test_faults_of_new_blocks(tmp_path: Path, fences: str, expected: set[str]) -> None:
    (tmp_path / "manifest.yaml").write_text(
        'mcf: "1.2-rc.1"\nkind: lesson\nid: org.example.one\ntitle: One\nlanguage: en\n'
        "version: 1.0.0\nentry: lesson.mcf\n"
    )
    body = "".join(
        "\n```mcf-{}\n{}\n```\n".format(*fence.split(" ", 1)) for fence in fences.split("\n")
    )
    (tmp_path / "lesson.mcf").write_text(
        "---\nid: one\ntitle: One\n---\n:::mcf-activity\ntype: practice\nid: a\n:::\n"
        f"{body}\n:::mcf-end\n"
    )
    result = validate_package(tmp_path)
    assert {issue.code for issue in result.diagnostics} == expected, result.diagnostics


@pytest.mark.parametrize(
    ("question", "codes"),
    [
        # Only the ID of the question itself has a code of its own.
        ({"id": "q", "options": [{"id": "A 1", "text": "a"}, {"id": "b", "text": "b"}]}, [FIELDS]),
        # A wrong ID hides no other fault of shape.
        ({"id": "Q 1", "nope": 1}, ["MCF_ID_INVALID", FIELDS]),
    ],
)
def test_codes_of_a_1_2_question(question: dict[str, object], codes: list[str]) -> None:
    options = [{"id": "a", "text": "a"}, {"id": "b", "text": "b"}]
    base = {"type": "multiple_choice", "prompt": "P", "options": options, "answer": "b"}
    faults = question_faults({**base, **question}, "1.2-rc.1")
    assert sorted({fault.code for fault in faults}) == sorted(codes)
