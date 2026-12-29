"""Section 36 beyond the fixtures of the specification."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mcf_compiler import ParseOptions, ValidationError, downlevel_package, validate_package
from mcf_compiler.cli import main
from mcf_compiler.downlevel import code_span, inserted, number, plain, table, write_yaml
from mcf_compiler.yaml_profile import load_yaml

EXPRESSION = """```mcf-question
id: q
type: expression
prompt: "Type $2x$."
answer: "2*x"
variables: [{id: x, minimum: -2, maximum: 2}]
```"""


def lesson_package(root: Path, body: str, *, header: str = "", front: str = "") -> Path:
    root.mkdir()
    (root / "manifest.yaml").write_text(
        'mcf: "1.2-rc.1"\nkind: lesson\nid: org.example.one\ntitle: One\nlanguage: en\n'
        "version: 1.0.0\nentry: lesson.mcf\n",
        encoding="utf-8",
    )
    (root / "lesson.mcf").write_text(
        f"---\nid: one\ntitle: One\n{front}---\n\n:::mcf-activity\ntype: assessment\nid: test\n"
        f"{header}:::\n\n{body}\n\n:::mcf-end\n",
        encoding="utf-8",
    )
    return root


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (0, "0"),
        (-0.0, "0"),
        (0.1, "0.1"),
        (-12.5, "-12.5"),
        (100, "100"),
        (1e-6, "0.000001"),
        (1.5e-7, "1.5e-7"),
        (1e20, "100000000000000000000"),
        (1e21, "1e+21"),
        (123456789012345680000, "123456789012345680000"),
        (1.25e25, "1.25e+25"),
        (5e-324, "5e-324"),
    ],
)
def test_numbers_are_written_as_in_ecmascript(value: float, text: str) -> None:
    assert number(value) == text


def test_inline_text() -> None:
    assert plain(" a_b\n  *c* ~ 1 < 2 & `d` ") == r"a\_b \*c\* \~ 1 \< 2 \& \`d\`"
    assert code_span("a") == "`a`"
    assert code_span("a`b") == "``a`b``"
    assert code_span("``a`") == "``` ``a` ```"
    assert table({"columns": ["a"], "rows": [["x|y\nz"], [0.5]]}) == (
        "| a |\n| --- |\n| x\\|y z |\n| 0.5 |"
    )


def test_inserted_text_cannot_be_read_as_structure() -> None:
    source = "a\n:::\n```mcf-question\n:::mcf-end\n```\n:::mcf-end"
    assert inserted(source) == "a\n&#58;::\n```text\n:::mcf-end\n```\n&#58;::mcf-end"
    assert inserted("a\n\n~~~\n:::") == "a\n\n~~~\n:::\n~~~"
    assert inserted("- a\n\n  ~~~mcf-other") == "- a\n\n  ~~~text"
    assert inserted(" \n") is None


@pytest.mark.parametrize(
    "text",
    [
        "0x1F",
        "1e3",
        "yes",
        "null",
        "",
        " a ",
        "a: b",
        "- a",
        "it's",
        "a\n",
        "a\nb\n\n",
        " a\nb",
        "\t$\\frac{1}{2}$",
        "a #b",
        "\u2028x",
        "1:30",
        "x" * 300,
        "é → ü",
        "a\n  b\n c",
        "---",
        "\x85\na",
        "a\tb",
    ],
)
def test_strings_survive_in_both_yaml_profiles(text: str) -> None:
    written = write_yaml({"a": text, "b": [text]})
    for version in ("1.1", "1.2-rc.1"):
        assert load_yaml(written, version=version) == {"a": text, "b": [text]}


def test_scalars_that_1_1_reads_differently_are_quoted(tmp_path: Path) -> None:
    body = "```mcf-question\nid: q\ntype: short_answer\nprompt: 0x1F\nanswer: True\n```"
    source = lesson_package(tmp_path / "in", body)
    assert downlevel_package(source, tmp_path / "out") == []
    package = validate_package(tmp_path / "out").package
    question = package.lesson.activities[0].questions[0]
    assert (question.prompt, question.answer) == ("0x1F", "True")


def test_a_reference_to_an_unknown_bank_keeps_the_score(tmp_path: Path) -> None:
    reference = "```mcf-question-ref\nbank: org.example.bank\nquestion: q\n```"
    source = lesson_package(
        tmp_path / "in", f"{EXPRESSION}\n\n{reference}", header="passing_score: 0.5\n"
    )
    with (source / "manifest.yaml").open("a") as manifest:
        manifest.write(
            'relationships:\n  - {type: requires, package: org.example.bank, version: "1.0.0"}\n'
        )
    bank = tmp_path / "bank"
    bank.mkdir()
    (bank / "manifest.yaml").write_text(
        'mcf: "1.2-rc.1"\nkind: question_bank\nid: org.example.bank\ntitle: Bank\nlanguage: en\n'
        "version: 1.0.0\nentry: bank.yaml\n"
    )
    question = EXPRESSION.split("\n", 2)[2].rsplit("\n", 1)[0].replace("\n", "\n    ")
    (bank / "bank.yaml").write_text(
        f"id: bank\ntitle: Bank\nquestions:\n  - id: q\n    {question}\n"
    )
    alone = downlevel_package(source, tmp_path / "alone")
    assert [change.type for change in alone] == ["expression"]
    options = ParseOptions(package_inputs=[bank])
    together = downlevel_package(source, tmp_path / "together", options)
    assert [change.lost for change in together] == ["automatic evaluation", "passing_score"]
    assert [change.file for change in downlevel_package(bank, tmp_path / "bank11")] == ["bank.yaml"]


def test_a_code_block_does_not_become_a_question(tmp_path: Path) -> None:
    block = "~~~mcf-question\nid: example\n~~~"
    source = lesson_package(tmp_path / "in", f"{EXPRESSION}\n\n{block}")
    downlevel_package(source, tmp_path / "out")
    text = (tmp_path / "out/lesson.mcf").read_text()
    assert "~~~text\nid: example\n~~~" in text


def test_output_is_never_overwritten_and_only_1_2_is_converted(tmp_path: Path) -> None:
    source = lesson_package(tmp_path / "in", EXPRESSION)
    out = tmp_path / "out"
    downlevel_package(source, out)
    with pytest.raises(ValueError, match="not an empty directory"):
        downlevel_package(source, out)
    with pytest.raises(ValueError, match=r"not 1\.1"):
        downlevel_package(out, tmp_path / "again")
    with pytest.raises(ValueError, match="inside the source"):
        downlevel_package(source, source / "out")
    (source / "lesson.mcf").write_text("broken")
    with pytest.raises(ValidationError):
        downlevel_package(source, tmp_path / "broken")
    assert sorted(path.name for path in tmp_path.iterdir()) == ["in", "out"]


def test_command(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    front = "completion:\n  all:\n    - {question: q, requirement: passed, minimum_score: 0.5}\n"
    source = lesson_package(tmp_path / "in", EXPRESSION, front=front)
    out = tmp_path / "out"
    assert main(["downlevel", str(source), "-o", str(out), "--format", "json"]) == 0
    changes = json.loads(capsys.readouterr().out)["changes"]
    assert [(item["object"], item["type"]) for item in changes] == [
        ("q", "expression"),
        ("q", "completion"),
    ]
    assert main(["validate", str(out), "--expected-version", "1.1"]) == 0
    assert main(["downlevel", str(source), "-o", str(out)]) == 1
