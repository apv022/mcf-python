"""The whole of conformance/1.2 except expression-cases.json, which test_expression.py runs."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from mcf_compiler import validate_capability_declaration, validate_package
from mcf_compiler.downlevel import downlevel_package
from mcf_compiler.evaluation import evaluate_response
from mcf_compiler.features import fallbacks, lesson_features
from mcf_compiler.figure import Figure, Moment
from mcf_compiler.figure_check import build_figure
from mcf_compiler.lesson12 import LessonBlocks
from mcf_compiler.lesson_grammar import find_fences
from mcf_compiler.model import Lesson, ValidationIssue
from mcf_compiler.package_files import PackageFiles
from mcf_compiler.parser11 import check_lesson, parse_lesson
from mcf_compiler.question import make_question, question_faults
from mcf_compiler.text_rules import (
    count_keywords,
    count_sentences,
    count_words,
    label_runs,
    normalize_answer,
)
from mcf_compiler.yaml_profile import YamlError, load_yaml

from .conftest import SPEC_REPOSITORY

VERSION = "1.2-rc.1"
DIRECTORY = SPEC_REPOSITORY / "conformance/1.2"
NO_FILES = PackageFiles(None)


def read(name: str) -> Any:
    text = (DIRECTORY / name).read_text(encoding="utf-8")
    return json.loads(text) if name.endswith(".json") else load_yaml(text, version=VERSION)


def cases(name: str, group: str = "cases") -> list[Any]:
    return [pytest.param(case, id=str(case.get("id", ""))) for case in read(name)[group]]


def figure(data: dict[str, Any]) -> Figure:
    built, faults = build_figure(data, NO_FILES)
    assert built is not None, faults
    return built


def expected_codes(case: dict[str, Any]) -> set[str]:
    return set(case.get("expected", []))


def test_every_file_of_the_suite_is_used() -> None:
    suite = read("suite.yaml")
    assert set(suite["cases"]) == {
        "expression-cases.json",
        "model-cases.json",
        "mark-cases.yaml",
        "figure-cases.yaml",
        "limit-cases.json",
        "question-cases.yaml",
        "evaluation-cases.yaml",
        "steps-cases.yaml",
        "text-cases.yaml",
        "lesson-cases.yaml",
        "capability-cases.yaml",
    }


# Models, marks, figures, limits


@pytest.mark.parametrize("case", cases("model-cases.json"))
def test_model(case: dict[str, Any]) -> None:
    run = figure(case["figure"]).at(case.get("parameters")).run
    assert run is not None
    assert (run.status, len(run.times)) == (case["status"], case["points"])
    for sample in case["samples"]:
        n = sample["n"]
        for actual, expected in zip([run.times[n], *run.states[n]], sample["values"], strict=True):
            assert abs(actual - expected) <= 1e-9 + 1e-7 * abs(expected)


def close(actual: Any, expected: Any) -> bool:
    if isinstance(expected, list):
        return len(actual) == len(expected) and all(
            close(a, b) for a, b in zip(actual, expected, strict=True)
        )
    if expected is None:
        return actual != actual
    return bool(abs(actual - expected) <= 1e-12 + 1e-9 * abs(expected))


@pytest.mark.parametrize("case", cases("mark-cases.yaml"))
def test_mark(case: dict[str, Any]) -> None:
    drawn = figure(case["figure"])
    moment: Moment = drawn.at(case.get("parameters"), cursor=case.get("cursor"))
    mark = drawn.views[0][case["mark"]]
    copies = []
    for index in moment.copies(mark):
        found: dict[str, Any] = {} if index is None else {"index": index}
        found |= {name: moment.value(tree) for name, tree in mark.fields.items()}
        found |= moment.sampled(mark, case.get("samples", []))
        copies.append(found)
    assert len(copies) == len(case["expect"])
    for actual, expected in zip(copies, case["expect"], strict=True):
        for key, value in expected.items():
            assert close(actual[key], value), (key, actual[key], value)


@pytest.mark.parametrize("case", cases("figure-cases.yaml"))
def test_figure(case: dict[str, Any]) -> None:
    built, faults = build_figure(case["figure"], NO_FILES)
    assert {fault.code for fault in faults} == expected_codes(case), faults
    assert (built is not None) is case.get("valid", False)


@pytest.mark.parametrize("case", cases("limit-cases.json"))
def test_limit(case: dict[str, Any]) -> None:
    _, faults = build_figure(case["figure"], NO_FILES)
    expected = set() if case["valid"] else {"MCF_FIGURE_LIMIT_EXCEEDED"}
    assert {fault.code for fault in faults} == expected, faults


# Questions and steps


def shared_figures(name: str) -> dict[str, Figure]:
    return {data["id"]: figure(data) for data in read(name)["figures"]}


@pytest.mark.parametrize("case", cases("question-cases.yaml"))
def test_question(case: dict[str, Any]) -> None:
    faults = question_faults(case["question"], VERSION, shared_figures("question-cases.yaml"))
    assert {fault.code for fault in faults} == expected_codes(case), faults


def test_questions_of_1_1_keep_their_results() -> None:
    path = SPEC_REPOSITORY / "conformance/question-cases.yaml"
    for case in load_yaml(path.read_text(encoding="utf-8"))["cases"]:
        faults = question_faults(case["question"], VERSION)
        assert expected_codes(case) <= {fault.code for fault in faults}
        assert bool(faults) is not case.get("valid", False), (case["id"], faults)


@pytest.mark.parametrize("case", cases("steps-cases.yaml"))
def test_steps(case: dict[str, Any]) -> None:
    issues: list[ValidationIssue] = []
    blocks = LessonBlocks("lesson.mcf", issues, set(), VERSION, NO_FILES)
    blocks.figures.update(shared_figures("steps-cases.yaml"))
    blocks.steps.append((case["steps"], 1))
    blocks.finish(Lesson("lesson", "Lesson", "lesson.mcf"))
    assert {issue.code for issue in issues} == expected_codes(case), issues


def evaluation_cases() -> list[Any]:
    return [
        pytest.param(case["question"], response, id=f"{case['id']}-{number}")
        for case in read("evaluation-cases.yaml")["cases"]
        for number, response in enumerate(case["responses"], start=1)
    ]


FIGURES = shared_figures("evaluation-cases.yaml")


@pytest.mark.parametrize(("question", "case"), evaluation_cases())
def test_evaluation(question: dict[str, Any], case: dict[str, Any]) -> None:
    assert not question_faults(question, VERSION, FIGURES)
    result = evaluate_response(make_question(question), case["response"], FIGURES)
    status, fraction = case["result"]
    assert result.status == status, result
    if fraction is None:
        assert result.fraction is None
    else:
        assert result.fraction is not None and math.isclose(
            result.fraction, fraction, abs_tol=1e-12
        )
    assert result.feedback == case.get("feedback", [])


# Text


@pytest.mark.parametrize("case", cases("text-cases.yaml", "labels"))
def test_label(case: dict[str, Any]) -> None:
    assert [[run["script"], run["text"]] for run in label_runs(case["source"])] == case["runs"]


@pytest.mark.parametrize("case", cases("text-cases.yaml", "counts"))
def test_count(case: dict[str, Any]) -> None:
    text = case["text"]
    assert (count_words(text), count_sentences(text)) == (case["words"], case["sentences"])
    assert count_keywords(text, case.get("find", [])) == case.get("keywords", 0)


@pytest.mark.parametrize("case", cases("text-cases.yaml", "normalization"))
def test_normalization(case: dict[str, Any]) -> None:
    assert normalize_answer(case["text"], case["options"]) == case["expected"]


@pytest.mark.parametrize(
    "case",
    [pytest.param(case, id=case["text"]) for case in read("text-cases.yaml")["scalars"]],
)
def test_scalar(case: dict[str, Any]) -> None:
    if case.get("invalid"):
        with pytest.raises(YamlError):
            load_yaml(case["text"], version=VERSION)
        return
    value = load_yaml(case["text"], version=VERSION)["v"]
    assert value == case["json"]
    assert isinstance(value, bool) is isinstance(case["json"], bool)
    assert isinstance(value, str) is isinstance(case["json"], str)


# Lessons


def lesson_source(case: Mapping[str, Any]) -> str:
    if "lesson" in case:
        return str(case["lesson"])
    return (
        "---\nid: lesson\ntitle: Lesson\n---\n\n"
        f":::mcf-activity\ntype: practice\nid: a\n:::\n{case['body']}\n:::mcf-end\n"
    )


def read_lesson_case(case: Mapping[str, Any]) -> tuple[Lesson, set[str]]:
    issues: list[ValidationIssue] = []
    lesson = parse_lesson(lesson_source(case), "lesson.mcf", issues, set(), VERSION, NO_FILES)
    check_lesson(lesson, set(), NO_FILES, issues, VERSION)
    return lesson, {issue.code for issue in issues}


@pytest.mark.parametrize("case", cases("lesson-cases.yaml"))
def test_lesson(case: dict[str, Any]) -> None:
    lesson, found = read_lesson_case(case)
    assert found == expected_codes(case)
    if "blocks" in case:
        assert lesson.activities[0].blocks == case["blocks"]
    if "features" in case:
        features = lesson_features(lesson)
        assert features.question_types == case["question_types"]
        assert features.features == case["features"]


@pytest.mark.parametrize("case", cases("lesson-cases.yaml", "fallbacks"))
def test_fallback(case: dict[str, Any]) -> None:
    lesson, found = read_lesson_case(case)
    assert not found
    reader = case["reader"]
    actual = fallbacks(lesson, reader["question_types"], reader["features"])
    assert sorted(actual) == sorted(case["fallback"])


@pytest.mark.parametrize("case", cases("capability-cases.yaml"))
def test_capability(case: dict[str, Any]) -> None:
    assert (not validate_capability_declaration(case["value"])) is case["valid"]


# Packages


def suite_packages() -> list[Any]:
    entries = read("suite.yaml")["packages"]
    return [pytest.param(entry, id=entry["path"]) for entry in entries]


@pytest.mark.parametrize("entry", suite_packages())
def test_package(entry: dict[str, Any]) -> None:
    result = validate_package(SPEC_REPOSITORY / entry["path"])
    errors = {issue.code for issue in result.diagnostics if issue.severity == "error"}
    assert errors == expected_codes(entry), result.diagnostics
    assert result.valid is not bool(entry.get("expected"))


def decoded(root: Path) -> dict[str, Any]:
    """A package as decoded YAML and exact Markdown, for comparison."""
    found: dict[str, Any] = {}
    for path in sorted(root.rglob("*")):
        name = path.relative_to(root).as_posix()
        if path.suffix == ".yaml":
            found[name] = load_yaml(path.read_text(encoding="utf-8"))
        elif path.suffix == ".mcf":
            parts = path.read_text(encoding="utf-8").split("---\n", 2)
            activities = []
            for part in parts[2].split(":::mcf-activity\n")[1:]:
                header, body = part.split("\n:::\n", 1)
                lines = body.split("\n:::mcf-end")[0].split("\n")
                blocks: list[Any] = []
                done = 0
                for fence in find_fences(lines):
                    if fence.info in {"mcf-question", "mcf-question-ref"}:
                        blocks.append("\n".join(lines[done : fence.first]).strip("\n"))
                        blocks.append(load_yaml(fence.content))
                        done = fence.last
                blocks.append("\n".join(lines[done:]).strip("\n"))
                activities.append((load_yaml(header), [block for block in blocks if block]))
            found[name] = (load_yaml(parts[1]), activities)
        elif path.is_file():
            found[name] = path.read_bytes()
    return found


@pytest.mark.parametrize(
    "entry", [pytest.param(entry, id=entry["input"]) for entry in read("suite.yaml")["downlevel"]]
)
def test_downlevel(entry: dict[str, Any], tmp_path: Path) -> None:
    target = tmp_path / "out"
    report = downlevel_package(SPEC_REPOSITORY / entry["input"], target)
    result = validate_package(target)
    assert result.valid, result.diagnostics
    assert result.version == "1.1"
    if "expected" in entry:
        assert decoded(target) == decoded(SPEC_REPOSITORY / entry["expected"])
    if "report" in entry:
        # What was lost is free text.
        found = [{"file": i.file, "object": i.object, "type": i.type} for i in report]
        assert found == entry["report"]
        assert all(item.lost for item in report)
    for path in target.rglob("*.yaml"):
        text = path.read_text(encoding="utf-8")
        assert load_yaml(text, version="1.1") == load_yaml(text, version="1.2-rc.1")


def test_limits_file_matches_the_implementation() -> None:
    from mcf_compiler import expression, figure_check, lesson12
    from mcf_compiler import figure as figures

    limits = read("limits.yaml")
    assert limits["fence_bytes"] == lesson12.MAXIMUM_FENCE_BYTES
    assert limits["blocks_per_lesson"] == lesson12.MAXIMUM_BLOCKS
    assert limits["axis_ticks"] == figure_check.MAXIMUM_TICKS
    assert limits["steps"] == lesson12.MAXIMUM_STEP_COUNT
    assert limits["csv_bytes"] == figures.MAXIMUM_CSV_BYTES
    assert limits["dataset_rows"] == figures.MAXIMUM_DATASET_ROWS
    assert limits["repeat_copies"] == figures.MAXIMUM_COPIES
    assert limits["view_copies"] == figures.MAXIMUM_VIEW_COPIES
    assert limits["time_steps"] == figures.MAXIMUM_STEPS
    assert limits["run_operations"] == figures.MAXIMUM_RUN_OPERATIONS
    assert limits["expression_characters"] == expression.MAXIMUM_CHARACTERS
    assert limits["expression_nodes"] == expression.MAXIMUM_NODES
    assert limits["expression_parentheses"] == expression.MAXIMUM_PARENTHESES
    assert limits["expression_operations"] == expression.MAXIMUM_OPERATIONS
    assert limits["loop_terms"] == expression.MAXIMUM_TERMS


@pytest.mark.parametrize(
    "case", [pytest.param(c, id=c["id"]) for c in read("text-cases.yaml")["csv"]]
)
def test_csv(case: dict[str, Any]) -> None:
    from mcf_compiler.figure import DatasetError, read_csv

    if case.get("invalid"):
        with pytest.raises(DatasetError):
            read_csv(case["text"].encode(), case["columns"])
        return
    rows = read_csv(case["text"].encode(), case["columns"])
    assert [[None if v != v else v for v in row] for row in rows] == case["rows"]
