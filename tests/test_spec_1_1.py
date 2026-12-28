"""Points where version 1.1.0 of this package differed from the text of MCF 1.0 and 1.1."""

from __future__ import annotations

import io
import time
import zipfile
from pathlib import Path
from typing import Any

import pytest
import yaml

from mcf_compiler import validate_package
from mcf_compiler.documents import document_issues
from mcf_compiler.language import valid_language
from mcf_compiler.model import McfPackage, ValidationIssue
from mcf_compiler.parser11 import (
    parse_lesson11,
    parse_question11,
    validate_asset11,
    validate_completion11,
    validate_rubric11,
)
from mcf_compiler.yaml_profile import parse_mcf_yaml

from .conftest import SPEC_REPOSITORY

QUESTION = "```mcf-question\n{id: q, type: true_false, prompt: P, answer: true}\n```\n"


def lesson(body: str = "Text.\n", header: str = "type: practice\nid: a", front: str = "") -> str:
    return (
        f"---\nid: lesson\ntitle: Lesson\n{front}---\n\n"
        f":::mcf-activity\n{header}\n:::\n{body}:::mcf-end\n"
    )


def package(
    root: Path, *lessons: str | bytes, manifest: str = "", version: str = "1.1", kind: str = ""
) -> Path:
    """A course with one chapter and the given lessons."""
    chapter = root / "chapters/one"
    (chapter / "lessons").mkdir(parents=True)
    (root / "manifest.yaml").write_text(
        f'mcf: "{version}"\n{kind}id: course\ntitle: Course\nlanguage: en\n'
        f"chapters: [{{source: chapters/one}}]\n{manifest}",
        encoding="utf-8",
    )
    names = [f"lessons/{number}.mcf" for number in range(len(lessons))]
    (chapter / "chapter.yaml").write_text(
        f"id: one\ntitle: One\nlessons: [{', '.join(names)}]\n", encoding="utf-8"
    )
    for name, source in zip(names, lessons, strict=True):
        data = source.encode() if isinstance(source, str) else source
        (chapter / name).write_bytes(data)
    return root


def codes(path: Path) -> set[str]:
    return {issue.code for issue in validate_package(path).diagnostics if issue.severity == "error"}


def lesson_codes(source: str) -> set[str]:
    issues: list[ValidationIssue] = []
    parse_lesson11(source, "lesson.mcf", issues, set())
    return {issue.code for issue in issues}


def question_codes(source: str) -> set[str]:
    issues: list[ValidationIssue] = []
    parse_question11(yaml.safe_load(source), "lesson.mcf", issues)
    return {issue.code for issue in issues}


# Packages and activities


def test_kind_defaults_to_course(tmp_path: Path) -> None:
    result = validate_package(package(tmp_path, lesson()))
    assert result.valid, result.diagnostics
    assert result.kind == "course"


@pytest.mark.parametrize("kind", ["practice", "assignment"])
def test_practice_and_assignments_may_be_ungraded(tmp_path: Path, kind: str) -> None:
    header = f"type: {kind}\nid: a\nevaluation: ungraded"
    if kind == "assignment":
        header += "\nsubmission: {modes: [text]}"
    assert codes(package(tmp_path, lesson(header=header))) == set()


def test_an_assessment_may_not_be_ungraded() -> None:
    source = lesson(header="type: assessment\nid: a\nevaluation: ungraded")
    assert lesson_codes(source) == {"MCF_ACTIVITY_HEADER_INVALID"}


def test_file_limits_of_a_submission() -> None:
    header = (
        "type: assignment\nid: a\n"
        "submission: {{modes: [file], minimum_files: {}, maximum_files: 2}}"
    )
    assert lesson_codes(lesson(header=header.format(2))) == set()
    assert lesson_codes(lesson(header=header.format(3))) == {"MCF_ACTIVITY_HEADER_INVALID"}


def test_repeated_lesson_and_bank_question_ids(tmp_path: Path) -> None:
    assert codes(package(tmp_path / "a", lesson(), lesson())) == {"MCF_ID_DUPLICATE"}
    bank = tmp_path / "bank"
    bank.mkdir()
    (bank / "manifest.yaml").write_text(
        'mcf: "1.1"\nkind: question_bank\nid: b\ntitle: B\nlanguage: en\nentry: q.yaml\n'
    )
    question = "  - {id: q, type: true_false, prompt: P, answer: true}\n"
    (bank / "q.yaml").write_text(f"id: b\ntitle: Bank\nquestions:\n{question}")
    result = validate_package(bank)
    assert result.valid, result.diagnostics
    assert isinstance(result.package, McfPackage)
    assert result.package.bank == {"id": "b", "title": "Bank"}
    (bank / "q.yaml").write_text(f"id: b\ntitle: Bank\nquestions:\n{question * 2}")
    assert codes(bank) == {"MCF_ID_DUPLICATE"}


def test_a_reference_keeps_its_extensions() -> None:
    issues: list[ValidationIssue] = []
    extension = "org.example.note: {required: false, data: 1}"
    body = f"```mcf-question-ref\nbank: b\nquestion: q\nextensions: {{{extension}}}\n```\n"
    parsed = parse_lesson11(lesson(body), "lesson.mcf", issues, set())
    assert [issue.code for issue in issues] == ["MCF_EXTENSION_OPTIONAL_UNSUPPORTED"]
    [reference] = parsed.activities[0].question_references or []
    assert reference["extensions"] == {"org.example.note": {"required": False, "data": 1}}


def test_asset_records(tmp_path: Path) -> None:
    asset = {"id": "a", "source": "a.mp4"}
    assert not validate_asset11(asset)
    bad = validate_asset11({**asset, "language": "en_US"})
    assert {issue.code for issue in bad} == {"MCF_LANGUAGE_INVALID"}
    root = package(
        tmp_path,
        lesson(),
        manifest="assets: [{id: a, source: a.mp4, transcript: {source: a.md},"
        " captions: [{source: a.vtt, language: en, kind: captions}]}]\n",
    )
    for name in ("a.mp4", "a.md"):
        (root / name).write_text("x")
    assert codes(root) == {"MCF_FILE_MISSING"}
    (root / "a.vtt").write_text("x")
    assert codes(root) == set()


# Questions, rubrics, completion


def test_choice_weights() -> None:
    source = "{{id: q, type: multiple_choice, prompt: P, answer: a, options: [{}, {}]}}"
    right = source.format("{id: a, text: A, weight: 1}", "{id: b, text: B, weight: 0}")
    wrong = source.format("{id: a, text: A, weight: 0.5}", "{id: b, text: B, weight: 0}")
    assert question_codes(right) == set()
    assert question_codes(wrong) == {"MCF_QUESTION_FIELDS_INVALID"}


def test_a_matching_answer_repeats_responses_only_on_request() -> None:
    source = (
        "{id: q, type: matching, prompt: P, premises: [{id: p1, text: A}, {id: p2, text: B}],"
        " responses: [{id: r1, text: C}, {id: r2, text: D}], answer: {p1: r1, p2: r1}%s}"
    )
    assert question_codes(source % "") == {"MCF_QUESTION_FIELDS_INVALID"}
    assert question_codes(source % ", reuse_responses: true") == set()


def test_tolerances_of_the_answer_zero() -> None:
    source = "{id: q, type: numeric, prompt: P, answer: 0, tolerance: {%s}}"
    assert question_codes(source % "relative: 0.1") == {"MCF_QUESTION_FIELDS_INVALID"}
    assert question_codes(source % "relative: 0.1, absolute: 0.1") == set()


def test_rubric_levels() -> None:
    def rubric(points: tuple[int, int], ids: tuple[str, str] = ("x", "y")) -> dict[str, Any]:
        levels = [
            {"id": name, "description": "D", "points": value}
            for name, value in zip(ids, points, strict=True)
        ]
        criterion = {"id": "c", "description": "D", "levels": levels}
        return {"id": "r", "title": "R", "criteria": [criterion]}

    assert not validate_rubric11(rubric((1, 0)))
    assert [i.code for i in validate_rubric11(rubric((1, 1)))] == ["MCF_RUBRIC_INVALID"]
    assert [i.code for i in validate_rubric11(rubric((1, 0), ("x", "x")))] == ["MCF_ID_DUPLICATE"]


def test_completion_depth() -> None:
    def nested(depth: int) -> dict[str, Any]:
        value: dict[str, Any] = {"activity": "a", "requirement": "viewed"}
        for _ in range(depth):
            value = {"all": [value]}
        return value

    assert not validate_completion11(nested(8), {"a"}, set(), "lesson.mcf")
    found = validate_completion11(nested(9), {"a"}, set(), "lesson.mcf")
    assert [issue.code for issue in found] == ["MCF_COMPLETION_INVALID"]


# YAML


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("yes", "yes"),
        ("off", "off"),
        ("010", 10),
        ("0o17", 15),
        ("1_000", "1_000"),
        ("1:30", "1:30"),
        ("2026-01-05", "2026-01-05"),
        ("1e3", 1000.0),
        ("True", True),
        ("!!str 12", "12"),
        ("a\u2028b", "a\u2028b"),
        ("what\tnow", "what\tnow"),
        ("[Really?, no]", ["Really?", "no"]),
    ],
)
def test_yaml_1_2_scalars(text: str, value: object) -> None:
    issues: list[ValidationIssue] = []
    assert parse_mcf_yaml(f"v: {text}\n\t\nw: 1", "x.yaml", issues) == {"v": value, "w": 1}
    assert not issues


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("a: .nan", "MCF_YAML_INVALID"),
        ("a: 1e999", "MCF_YAML_INVALID"),
        ("a: !point 1", "MCF_YAML_INVALID"),
        ("a: &x 1", "MCF_YAML_INVALID"),
        ("<<: {a: 1}", "MCF_YAML_INVALID"),
        ("1: a", "MCF_YAML_INVALID"),
        ("a:\n\tb: 1", "MCF_YAML_INVALID"),
        ("a: 1\n---\nb: 1", "MCF_YAML_INVALID"),
        ("a: 1\na: 2", "MCF_YAML_DUPLICATE_KEY"),
        ("a: " + "[" * 5000 + "]" * 5000, "MCF_SECURITY_POLICY_REJECTED"),
    ],
)
def test_yaml_that_the_profile_refuses(text: str, code: str) -> None:
    issues: list[ValidationIssue] = []
    parse_mcf_yaml(text, "x.yaml", issues)
    assert [issue.code for issue in issues] == [code]


def test_yaml_errors_have_their_line_in_the_file() -> None:
    issues: list[ValidationIssue] = []
    parse_lesson11(lesson("Text\n\n```mcf-question\nid: q\n b: 1\n```\n"), "l.mcf", issues, set())
    [issue] = issues
    assert issue.code == "MCF_QUESTION_YAML_INVALID"
    assert issue.location is not None and issue.location["line"] == 14


def test_a_repeated_manifest_key_is_reported(tmp_path: Path) -> None:
    root = package(tmp_path / "a", lesson(), manifest="title: Again\n")
    assert codes(root) == {"MCF_YAML_DUPLICATE_KEY"}
    old = package(tmp_path / "b", lesson(), manifest="title: Again\n", version="1.0")
    assert codes(old) == {"MCF_YAML_DUPLICATE_KEY"}


def test_unquoted_dates_and_aliases_in_1_0(tmp_path: Path) -> None:
    root = package(
        tmp_path,
        lesson(),
        manifest="version: 2026-01-05\ndescription: &d Text\nlicense: *d\n",
        version="1.0",
    )
    result = validate_package(root)
    assert result.valid, result.diagnostics
    assert result.package is not None
    assert result.package.version == "2026-01-05"
    assert result.package.license == "Text"


@pytest.mark.parametrize("version", ["1.0", "1.1"])
@pytest.mark.parametrize("value", ["[a]", "{a: 1}", "null", "3"])
def test_lists_and_mappings_in_place_of_names(tmp_path: Path, version: str, value: str) -> None:
    for number, source in enumerate(
        (
            lesson(header=f"type: {value}\nid: a"),
            lesson(header=f"type: practice\nid: {value}"),
            lesson(QUESTION.replace("id: q", f"id: {value}")),
            lesson(QUESTION.replace("true_false", value)),
            lesson(
                f"```mcf-question\n{{id: q, type: multiple_select, prompt: P, answer: [{value}],"
                f" options: [{{id: a, text: A}}, {{id: {value}, text: B}}]}}\n```\n"
            ),
        )
    ):
        assert codes(package(tmp_path / str(number), source, version=version))
    for key in ("mcf", "kind", "id", "language", "chapters", "assets", "rubrics"):
        root = package(tmp_path / key, lesson(), version=version)
        text = (root / "manifest.yaml").read_text()
        kept = [line for line in text.splitlines() if not line.startswith(f"{key}:")]
        (root / "manifest.yaml").write_text("\n".join([*kept, f"{key}: {value}\n"]))
        assert codes(root), key


# Lesson grammar


def test_a_lone_carriage_return_is_refused(tmp_path: Path) -> None:
    assert codes(package(tmp_path / "a", lesson("A\rB\n"))) == {"MCF_LESSON_FRONTMATTER_INVALID"}
    assert codes(package(tmp_path / "b", lesson().replace("\n", "\r\n"))) == set()


def test_fences_inside_other_blocks_are_content() -> None:
    issues: list[ValidationIssue] = []
    body = f"````markdown\n{QUESTION}````\n\n> ```\n:::mcf-end\n"
    source = lesson(QUESTION + body)
    parsed = parse_lesson11(source[: -len(":::mcf-end\n")], "lesson.mcf", issues, set())
    assert not issues
    assert [question.id for question in parsed.activities[0].questions] == ["q"]


def test_what_may_stand_outside_activities() -> None:
    assert lesson_codes(lesson() + "<!-- a\n\n:::mcf-activity\nb --> <!-- c -->\n") == set()
    for outside in ("<!-- a --> text\n", "text\n", "<!-- never closed\n"):
        expected = {"MCF_LESSON_CONTENT_OUTSIDE_ACTIVITY"}
        assert lesson_codes(lesson() + outside) == expected
        assert lesson_codes(lesson().replace("---\n\n", f"---\n{outside}")) == expected


def test_many_markers_inside_a_fence_are_read_quickly() -> None:
    start = time.perf_counter()
    body = "```\n" + ":::mcf-end\n" * 50_000 + "```\n"
    assert lesson_codes(lesson(body)) == set()
    assert time.perf_counter() - start < 5


def test_links(tmp_path: Path) -> None:
    root = package(
        tmp_path,
        lesson(
            "![A](../../../assets/a%20b.svg) `[x](missing.md)` $[a](b)$ [web](https://e.org/x)\n"
            "\n[part](../../../assets/a%20b.svg#top) @[video](youtube:abc)\n"
        ),
    )
    (root / "assets").mkdir()
    (root / "assets/a b.svg").write_text("<svg/>")
    assert codes(root) == set()


def test_links_in_feedback_are_checked(tmp_path: Path) -> None:
    body = (
        "```mcf-question\n{id: q, type: multiple_choice, prompt: P, answer: a, options: "
        "[{id: a, text: A, feedback: '![x](no.svg)'}, {id: b, text: B}]}\n```\n"
    )
    assert codes(package(tmp_path, lesson(body))) == {"MCF_FILE_MISSING"}


# MCF 1.0


def test_1_0_accepts_empty_descriptions_and_activities(tmp_path: Path) -> None:
    source = (
        "---\nid: l\ntitle: L\ndescription: ''\n---\n:::mcf-activity\ntype: notes\nid: a\n:::\n"
    )
    root = package(tmp_path, source + ":::mcf-end\n", version="1.0")
    result = validate_package(root)
    assert result.valid, result.diagnostics


def test_1_0_refuses_fields_it_does_not_have(tmp_path: Path) -> None:
    body = QUESTION.replace("prompt: P", "prompt: P, evaluation: automatic")
    root = package(tmp_path, lesson(body), version="1.0")
    assert codes(root) == {"MCF_QUESTION_FIELDS_INVALID"}


# Archives


def archive(tmp_path: Path, change: Any = None) -> Path:
    buffer = io.BytesIO()
    root = package(tmp_path / "source", lesson("Text. " * 200 + "\n"))
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as target:
        for file in sorted(root.rglob("*")):
            if file.is_file():
                target.write(file, file.relative_to(root).as_posix())
    data = buffer.getvalue()
    path = tmp_path / "package.mcf.zip"
    path.write_bytes(change(data) if change else data)
    return path


def test_damaged_archives_are_refused(tmp_path: Path) -> None:
    assert codes(archive(tmp_path / "good")) == set()

    def damage(data: bytes) -> bytes:
        place = data.index(b"0.mcf") + 5
        return data[:place] + b"\xff\xff\xff\xff" + data[place + 4 :]

    assert codes(archive(tmp_path / "bad", damage)) == {"MCF_ARCHIVE_INVALID"}
    hidden = archive(tmp_path / "nul", lambda data: data.replace(b"0.mcf", b"0\0mcf"))
    assert codes(hidden) == {"MCF_PATH_INVALID"}


# Speed, languages, and the remaining corpus


def test_a_schema_is_prepared_once(tmp_path: Path) -> None:
    """Version 1.1.0 checked every schema against its meta-schema for every object."""
    questions = "".join(QUESTION.replace("id: q", f"id: q{n}") for n in range(300))
    root = package(tmp_path, lesson(questions))
    start = time.perf_counter()
    assert codes(root) == set()
    assert time.perf_counter() - start < 5


def test_language_tags() -> None:
    for tag in ("en", "zh-Hant-TW", "sl-rozaj-biske", "de-CH-1901", "x-a", "I-Klingon", "zh-min"):
        assert valid_language(tag), tag
    for tag in ("en_US", "a", "en-", "e1", "en-a", "de-1901-1901", "en-a-bb-a-cc", "english-x"):
        assert not valid_language(tag), tag


def test_question_reference_cases() -> None:
    path = SPEC_REPOSITORY / "conformance/question-reference-cases.yaml"
    for case in yaml.safe_load(path.read_text(encoding="utf-8"))["cases"]:
        issues = document_issues(case["value"], "1.1", "question-ref.schema.json", "x")
        assert (not issues) is case["valid"], case


def test_rich_content_cases() -> None:
    path = SPEC_REPOSITORY / "conformance/rich-content-cases.yaml"
    for case in yaml.safe_load(path.read_text(encoding="utf-8"))["cases"]:
        issues: list[ValidationIssue] = []
        assert parse_mcf_yaml(case["source"], "x", issues)[case["field"]] == case["expected"]
        assert not issues
