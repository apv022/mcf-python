"""Write an MCF 1.1 package from an MCF 1.2 package (Section 36 of MCF 1.2).

Only what 1.1 cannot express is rewritten. Every other byte of the package stays as it is.
"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from posixpath import dirname, relpath
from typing import Any, cast

import yaml

from .evaluation import default_evaluation
from .features import package_lessons
from .lesson_grammar import BLOCKS, find_fences, read_lesson
from .model import Course, McfPackage, Question, ValidationError
from .package import ParseOptions, parse_package, validate_package
from .question import make_question
from .yaml_profile import load_yaml

SOURCE_VERSION = "1.2-rc.1"
CONTAINER_MARKERS = {":::mcf-activity", ":::", ":::mcf-end"}
KEPT_FIELDS = ("id", "prompt", "hint", "required", "learning_outcomes", "extensions")
SELF_CHECKED = {"expression", "matrix", "manipulative"}
SAFE_PLAIN = re.compile(r"[A-Za-z][A-Za-z0-9_./-]*(?: [A-Za-z0-9_./-]+)*")
YAML_WORDS = {"null", "true", "false", "yes", "no", "on", "off", "y", "n"}


@dataclass(frozen=True)
class DownlevelChange:
    """One entry of the report."""

    file: str
    object: str
    type: str
    lost: str


# YAML


class _Dumper(yaml.SafeDumper):
    def ignore_aliases(self, data: Any) -> bool:
        return True


def _represent_text(dumper: yaml.SafeDumper, value: str) -> yaml.Node:
    style: str | None = "'"
    if re.search("[\x85\u2028\u2029]", value):
        style = '"'
    elif "\n" in value:
        style = "|"
    elif SAFE_PLAIN.fullmatch(value) and value.lower() not in YAML_WORDS:
        style = None
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style=style)


_Dumper.add_representer(str, _represent_text)


def write_yaml(value: Any) -> str:
    return yaml.dump(value, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=float("inf"))


def _read_yaml(source: str) -> tuple[Any, bool]:
    """The decoded value, and whether MCF 1.1 decodes the same text differently.

    The plain-scalar rules of 1.1 are wider: `0x1F` is a number there and a string in 1.2.
    """
    value = load_yaml(source, version=SOURCE_VERSION)
    return value, json.dumps(value) != json.dumps(load_yaml(source, version="1.1"))


# Markdown


def number(value: float) -> str:
    """A number as ECMAScript's `Number.prototype.toString` writes it."""
    value = float(value)
    if value == 0:
        return "0"
    sign = "-" if value < 0 else ""
    mantissa, _, power = f"{abs(value)!r}".partition("e")
    whole, _, part = mantissa.partition(".")
    digits = (whole + part).lstrip("0")
    point = len(whole) + int(power or 0) - (len(whole + part) - len(digits))
    digits = digits.rstrip("0")
    if len(digits) <= point <= 21:
        return sign + digits + "0" * (point - len(digits))
    if 0 < point <= 21:
        return f"{sign}{digits[:point]}.{digits[point:]}"
    if -6 < point <= 0:
        return f"{sign}0.{'0' * -point}{digits}"
    tail = f".{digits[1:]}" if len(digits) > 1 else ""
    return f"{sign}{digits[0]}{tail}e{point - 1:+d}"


def plain(text: str) -> str:
    """Plain text as Markdown."""
    return re.sub(r"[\\`*_\[\]<>$#|~&]", r"\\\g<0>", re.sub(r"\s+", " ", text)).strip()


def _longest_run(text: str) -> int:
    return max(map(len, re.findall("`+", text)), default=0)


def code_span(text: str) -> str:
    ticks = "`"
    while re.search(f"(?<!`){ticks}(?!`)", text):
        ticks += "`"
    pad = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{ticks}{pad}{text}{pad}{ticks}"


def code_block(text: str, info: str = "") -> str:
    ticks = "`" * max(3, _longest_run(text) + 1)
    end = "" if text.endswith("\n") or not text else "\n"
    return f"{ticks}{info}\n{text}{end}{ticks}"


def bullets(items: Iterable[str]) -> str:
    return "\n".join("- " + item.replace("\n", "\n  ") for item in items)


def join(*parts: str | None) -> str:
    """Paragraph blocks. Empty parts are left out."""
    return "\n\n".join(part.rstrip() for part in parts if part and part.strip())


def safe_block(text: str) -> str:
    """Text inserted into a lesson body, without lines that the lesson grammar would read."""
    lines = text.split("\n")
    tokens = [token for token in BLOCKS.parse(text) if token.type == "fence" and token.map]
    inside: set[int] = set()
    for token in tokens:
        first, last = cast(list[int], token.map)
        inside.update(range(first, last))
        if token.info.strip().startswith("mcf-"):
            opening = re.match(r"(.*?(?:`{3,}|~{3,}))", lines[first])
            if opening:
                lines[first] = opening[1] + "text"
    for index, line in enumerate(lines):
        if line in CONTAINER_MARKERS and index not in inside:
            lines[index] = "&#58;" + line[1:]
    return "\n".join(lines)


def table(data: Mapping[str, Any]) -> str:
    def row(cells: Iterable[Any]) -> str:
        texts = (cell if isinstance(cell, str) else number(cell) for cell in cells)
        joined = " | ".join(re.sub(r"\r?\n", " ", t.rstrip()).replace("|", "\\|") for t in texts)
        return f"| {joined} |"

    separator = " | ".join("---" for _ in data["columns"])
    rows = [row(cells) for cells in data["rows"]]
    return "\n".join([row(data["columns"]), f"| {separator} |", *rows])


# Conversion of objects


def figure_markdown(data: Mapping[str, Any], file: str) -> str:
    """The Markdown that replaces a figure of the lesson `file`."""
    fallback = data.get("fallback", {})
    description = plain(data["description"])
    image = fallback.get("image")
    if image:
        target = image if image.startswith("asset:") else relpath(image, dirname(file) or ".")
        if re.search(r"[\s()]", target):
            target = f"<{target}>"
        description = f"![{description}]({target})"
    return join(
        f"**{data['title'].rstrip()}**" if data.get("title", "").strip() else None,
        description,
        table(fallback["table"]) if "table" in fallback else None,
        fallback.get("text"),
        data.get("caption"),
    )


def answer_text(question: Question, figure: Mapping[str, Any] | None) -> str:
    """The answer of an automatically evaluated question, as Markdown."""
    answer = question.answer
    if question.type in {"multiple_choice", "multiple_select"}:
        chosen = {answer} if isinstance(answer, str) else set(answer)
        return "; ".join(o.text.rstrip() for o in question.options or [] if o.id in chosen)
    if question.type == "true_false":
        return "True" if answer else "False"
    if question.type == "numeric":
        return number(answer) + (f" {plain(question.unit)}" if question.unit else "")
    if question.type == "short_answer":
        return plain(question.answers[0] if question.answers else answer)
    if question.type == "matching":
        texts = {item.id: item.text.rstrip() for item in question.responses or []}
        pairs = [(p.text.rstrip(), texts[answer[p.id]]) for p in question.premises or []]
        return "; ".join(f"{premise} → {response}" for premise, response in pairs)
    if question.type == "ordering":
        texts = {item.id: item.text.rstrip() for item in question.items or []}
        return " → ".join(texts[item] for item in answer)
    if question.type == "expression":
        return code_span(answer if isinstance(answer, str) else number(answer))
    if question.type == "matrix":
        entries = [[e if isinstance(e, str) else number(e) for e in row] for row in answer]
        return code_span("[" + "; ".join(", ".join(row) for row in entries) + "]")
    order = [parameter["id"] for parameter in (figure or {}).get("parameters", [])]
    return ", ".join(f"{name} = {_parameter(answer[name])}" for name in order if name in answer)


def _parameter(value: Any) -> str:
    return str(value).lower() if isinstance(value, bool) else number(value)


def option_lists(question: Question) -> str | None:
    lists = [question.options, question.premises, question.responses, question.items]
    return join(*(bullets(item.text.rstrip() for item in items) for items in lists if items))


def steps_markdown(data: Mapping[str, Any], figures: Mapping[str, Any]) -> str:
    parts: list[str | None] = [f"**{data['title'].rstrip()}**", data.get("introduction")]
    for index, step in enumerate(data["steps"], 1):
        title = step.get("title", "").rstrip()
        parts.append(f"**Step {index}: {title}**" if title else f"**Step {index}**")
        parts.append(step["content"])
        if step.get("hint", "").strip():
            parts.append(f"*Hint:* {step['hint']}")
        if "check" in step:
            check = make_question(step["check"])
            parts += [
                f"*Check:* {check.prompt}",
                option_lists(check),
                f"*Answer:* {answer_text(check, figures.get(check.figure or ''))}",
                check.explanation,
            ]
    parts.append(data.get("conclusion"))
    return join(*parts)


def test_text(test: Mapping[str, Any]) -> str:
    def exact(value: str) -> str:
        return code_span(value.replace("\r\n", "\n").replace("\n", "\\n"))

    parts = [test["description"].rstrip()] if test.get("description", "").strip() else []
    if "input" in test:
        parts.append(f"input {exact(test['input'])}")
    parts.append(f"expected {exact(test['expected'])}")
    return "; ".join(parts)


def convert_question(
    data: dict[str, Any], figures: Mapping[str, Any]
) -> tuple[dict[str, Any], str] | None:
    """The question for 1.1 and what it lost, or nothing if it stays as it is."""
    kind = data["type"]
    kept = {key: data[key] for key in KEPT_FIELDS if key in data}
    prompt, explanation = data["prompt"], data.get("explanation")
    if kind in SELF_CHECKED:
        question = make_question(data)
        answer = answer_text(question, figures.get(question.figure or ""))
        explanation = join(f"**Answer:** {answer}", explanation)
        converted = {**kept, "type": "open_response", "points": 0, "explanation": explanation}
        return converted, "automatic evaluation"
    if kind == "observation":
        labels = [
            column["label"].rstrip() + (f" ({plain(column['unit'])})" if "unit" in column else "")
            for column in data["columns"]
        ]
        prompt = join(prompt, "*Record:*", bullets(labels))
        converted = {**kept, "prompt": prompt, "type": "open_response", "points": 0}
        if explanation is not None:
            converted["explanation"] = explanation
        return converted, "structured response"
    if kind == "code":
        prompt = join(
            prompt,
            f"*Language:* {plain(data['language'])}",
            code_block(data["starter"]) if data.get("starter") else None,
            "*Tests:*" if "tests" in data else None,
            bullets(map(test_text, data["tests"])) if "tests" in data else None,
        )
        converted = {**kept, "prompt": prompt, "type": "essay"}
        if "points" in data:
            converted["points"] = data["points"]
        converted["evaluation"] = data.get("evaluation", "manual")
        if data.get("solution"):
            explanation = join("**Solution:**", code_block(data["solution"]), explanation)
        if explanation is not None:
            converted["explanation"] = explanation
        return converted, "structured response"
    if "feedback_cases" in data or "figure" in data:
        rest = {k: v for k, v in data.items() if k not in {"feedback_cases", "figure"}}
        return rest, "feedback_cases or figure link"
    return None


def _graded(data: Mapping[str, Any]) -> bool:
    if data.get("points", 1) <= 0:
        return False
    mode = data.get("evaluation") or default_evaluation(make_question(dict(data)))
    return mode in {"automatic", "manual"}


# Conversion of files


def _fence(info: str, value: Any) -> str:
    return code_block(write_yaml(value), info)


def _relax(
    condition: dict[str, Any], activities: set[str], questions: set[str], found: list[str]
) -> dict[str, Any]:
    """Completion conditions that converted questions can still meet (Section 36.5)."""
    for key in ("all", "any"):
        if key in condition:
            entries = [_relax(entry, activities, questions, found) for entry in condition[key]]
            return {**condition, key: entries}
    if condition.get("requirement") != "passed":
        return condition
    if condition.get("question") in questions:
        found.append(condition["question"])
        requirement = "answered"
    elif condition.get("activity") in activities:
        found.append(condition["activity"])
        requirement = "attempted"
    else:
        return condition
    kept = {key: value for key, value in condition.items() if key != "minimum_score"}
    return {**kept, "requirement": requirement}


Banks = Mapping[tuple[str, str], dict[str, Any]]


def convert_lesson(source: str, file: str, banks: Banks) -> tuple[str, list[DownlevelChange]]:
    """A valid 1.2 lesson as a 1.1 lesson."""
    report: list[DownlevelChange] = []

    def lost(name: str, kind: str, what: str) -> None:
        report.append(DownlevelChange(file, name, kind, what))

    raw = read_lesson(source, lambda *_: None)
    assert raw is not None
    lines = source.replace("\r\n", "\n").split("\n")
    edits: list[tuple[int, int, str]] = []
    """First line, line after the last, and the new text."""
    bodies = [(item, find_fences(item.body)) for item in raw.activities]
    figures: dict[str, Any] = {}
    for _, fences in bodies:
        for fence in fences:
            if fence.info == "mcf-figure" and fence.marker == "`":
                value = load_yaml(fence.content, version=SOURCE_VERSION)
                figures[value["id"]] = value
    ungraded_questions: set[str] = set()
    ungraded_activities: set[str] = set()
    for activity, fences in bodies:
        header, header_differs = _read_yaml(activity.header)
        graded_before = graded_after = False
        for fence in fences:
            first = activity.body_line - 1 + fence.first
            if fence.marker == "~" and fence.info in {"mcf-question", "mcf-question-ref"}:
                # An ordinary code block in 1.2, which a 1.1 reader takes for a question.
                edits.append((first, first + 1, lines[first].replace(fence.info, "text")))
            if fence.marker != "`" or not fence.info.startswith("mcf-"):
                continue
            last = activity.body_line - 1 + fence.last
            if fence.info in {"mcf-figure", "mcf-steps"}:
                value = load_yaml(fence.content, version=SOURCE_VERSION)
                if fence.info == "mcf-figure":
                    text = figure_markdown(value, file)
                    lost(value["id"], "figure", "interaction")
                else:
                    text = steps_markdown(value, figures)
                    lost(value["id"], "steps", "step-by-step display")
                # A blank line keeps the new paragraphs apart from their neighbours.
                before = "\n" if fence.first and activity.body[fence.first - 1].strip() else ""
                follows = fence.last < len(activity.body) and activity.body[fence.last].strip()
                edits.append((first, last, before + safe_block(text) + ("\n" if follows else "")))
            elif fence.info in {"mcf-question", "mcf-question-ref"}:
                value, differs = _read_yaml(fence.content)
                if fence.info == "mcf-question-ref":
                    question = banks.get((value["bank"], value["question"]))
                    converted = convert_question(question, {}) if question else None
                    # Nothing is known about a bank that was not given, so nothing changes.
                    graded_before |= question is None or _graded(question)
                    after = converted[0] if converted else question
                    graded_after |= after is None or _graded(after)
                    if differs:
                        edits.append((first, last, _fence(fence.info, value)))
                    continue
                converted = convert_question(value, figures)
                graded_before |= _graded(value)
                graded_after |= _graded(converted[0] if converted else value)
                if converted:
                    lost(value["id"], value["type"], converted[1])
                    if value["type"] in SELF_CHECKED:
                        ungraded_questions.add(value["id"])
                if converted or differs:
                    new = converted[0] if converted else value
                    edits.append((first, last, _fence(fence.info, new)))
        scored = header["type"] in {"assessment", "practice"}
        if scored and graded_before and not graded_after:
            ungraded_activities.add(header["id"])
            if "passing_score" in header:
                header = {key: value for key, value in header.items() if key != "passing_score"}
                header_differs = True
                lost(header["id"], header["type"], "passing_score")
        if header_differs:
            start = activity.header_line - 1
            size = len(activity.header.split("\n"))
            edits.append((start, start + size, write_yaml(header).rstrip("\n")))
    front, front_differs = _read_yaml(raw.frontmatter)
    relaxed: list[str] = []
    if "completion" in front:
        completion = _relax(front["completion"], ungraded_activities, ungraded_questions, relaxed)
        front = {**front, "completion": completion}
    for name in relaxed:
        lost(name, "completion", "passed condition")
    if relaxed or front_differs:
        edits.append((1, 1 + len(raw.frontmatter.split("\n")), write_yaml(front).rstrip("\n")))
    if not edits:
        return source, report
    for first, last, text in sorted(edits, reverse=True):
        lines[first:last] = text.split("\n")
    return "\n".join(lines), report


def convert_bank(source: str, file: str) -> tuple[str, list[DownlevelChange]]:
    data, differs = _read_yaml(source)
    report = []
    questions = []
    for question in data["questions"]:
        converted = convert_question(question, {})
        questions.append(converted[0] if converted else question)
        if converted:
            report.append(DownlevelChange(file, question["id"], question["type"], converted[1]))
    if not report and not differs:
        return source, report
    return write_yaml({**data, "questions": questions}), report


def _rewrite(path: Path, convert: Callable[[str], str]) -> None:
    source = path.read_bytes().decode("utf-8")
    result = convert(source)
    if result != source:
        path.write_bytes(result.encode("utf-8"))


def _same_value(source: str) -> str:
    value, differs = _read_yaml(source)
    return write_yaml(value) if differs else source


def _manifest(source: str) -> str:
    value, _ = _read_yaml(source)
    return write_yaml({**value, "mcf": "1.1"})


def _bank_questions(inputs: Iterable[str | Path], options: ParseOptions) -> Banks:
    found: dict[tuple[str, str], dict[str, Any]] = {}
    for path in inputs:
        package = parse_package(path, options)
        if isinstance(package, McfPackage) and package.kind == "question_bank" and package.entry:
            text = (package.root / package.entry).read_text(encoding="utf-8")
            for question in load_yaml(text, version=package.mcf)["questions"]:
                found[package.id, question["id"]] = question
    return found


def _convert_files(package: Course | McfPackage, root: Path, banks: Banks) -> list[DownlevelChange]:
    report: list[DownlevelChange] = []
    _rewrite(root / "manifest.yaml", _manifest)
    for chapter in package.chapters:
        _rewrite(root / chapter.source / "chapter.yaml", _same_value)
    for lesson in package_lessons(package):
        path = root / lesson.source
        text, changes = convert_lesson(path.read_bytes().decode("utf-8"), lesson.source, banks)
        path.write_bytes(text.encode("utf-8"))
        report += changes
    if isinstance(package, McfPackage) and package.kind == "question_bank" and package.entry:
        path = root / package.entry
        text, changes = convert_bank(path.read_bytes().decode("utf-8"), package.entry)
        path.write_bytes(text.encode("utf-8"))
        report += changes
    return report


def downlevel_package(
    input_path: str | Path, output: str | Path, options: ParseOptions | None = None
) -> list[DownlevelChange]:
    """Write the package as MCF 1.1 into the new directory `output` and report every loss.

    Give referenced question banks as `options.package_inputs`: whether an activity still has a
    score depends on them. A bank that is not given is taken to give a score.
    """
    settings = options or ParseOptions()
    alone = ParseOptions(supported_extensions=settings.supported_extensions)
    package = parse_package(input_path, alone)
    if package.mcf != SOURCE_VERSION:
        raise ValueError(f"Only MCF {SOURCE_VERSION} packages are converted, not {package.mcf}.")
    target = Path(output).expanduser().resolve()
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise ValueError(f"The output {target} exists and is not an empty directory.")
    if target.is_relative_to(package.root.resolve()):
        raise ValueError("The output lies inside the source package.")
    banks = _bank_questions(settings.package_inputs, alone)
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{target.name}.", dir=target.parent))
    try:
        shutil.copytree(package.root, staging, dirs_exist_ok=True)
        report = _convert_files(package, staging, banks)
        result = validate_package(staging, alone)
        if not result.valid:
            raise ValidationError(result.diagnostics)
        if target.exists():
            target.rmdir()
        staging.chmod(0o755)
        staging.rename(target)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return report
