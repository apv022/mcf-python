"""What MCF 1.2 adds to lesson bodies: ordered blocks, figures, and worked examples.

Figures may stand after the questions and steps that use them, so a body is read in two
passes: `read_body` decodes every fence and builds the figures, and `finish` checks steps
blocks and questions once all figures of the lesson are known.
"""

from __future__ import annotations

from typing import Any, cast

from .documents import EXTENSION_PATTERN, document_issues, validate_extensions
from .figure import Figure, accepts
from .figure_check import (
    DUPLICATE,
    LIMIT,
    REFERENCE,
    Fault,
    build_figure,
    declared_parameters,
    deepest,
    repeated,
)
from .lesson_grammar import Fence, RawActivity
from .model import Lesson, Question, ValidationIssue
from .package_files import PackageFiles
from .question import Figures, Parameters, parameters_of, parse_question, unknown_figure
from .schema import error_message, schema_errors
from .yaml_profile import diagnostic, parse_mcf_yaml

STEPS = "MCF_STEPS_INVALID"
YAML_CODES = {
    "mcf-figure": "MCF_FIGURE_YAML_INVALID",
    "mcf-steps": STEPS,
    "mcf-question": "MCF_QUESTION_YAML_INVALID",
    "mcf-question-ref": "MCF_QUESTION_YAML_INVALID",
}
MAXIMUM_FENCE_BYTES = 262_144
MAXIMUM_BLOCKS = 64
MAXIMUM_STEP_COUNT = 50


def parse_reference(
    raw: Any,
    file: str,
    issues: list[ValidationIssue],
    supported: set[str],
    version: str,
) -> dict[str, Any] | None:
    """Check a decoded `mcf-question-ref` fence."""
    found = document_issues(
        raw, version, "question-ref.schema.json", file, "MCF_QUESTION_FIELDS_INVALID"
    )
    if found:
        issues.extend(found)
        return None
    validate_extensions(raw.get("extensions"), issues, file, supported)
    return cast(dict[str, Any], raw)


def markdown_block(lines: list[str]) -> str:
    """Body lines without leading and trailing blank lines."""
    start, end = 0, len(lines)
    while start < end and not lines[start].strip():
        start += 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    return "\n".join(lines[start:end])


def steps_shape_faults(data: dict[str, Any]) -> list[Fault]:
    faults = []
    steps = data.get("steps")
    if isinstance(steps, list) and len(steps) > MAXIMUM_STEP_COUNT:
        message = f"The block has {len(steps)} steps; the limit is {MAXIMUM_STEP_COUNT}."
        faults.append(Fault(LIMIT, message))
    for error in schema_errors(data, "1.2-rc.1", "steps.schema.json"):
        extension = error.validator == "pattern" and error.validator_value == EXTENSION_PATTERN
        code = "MCF_EXTENSION_NAME_INVALID" if extension else STEPS
        faults.append(Fault(code, error_message(deepest(error))))
    return faults


def steps_rich_fields(data: dict[str, Any]) -> list[str]:
    fields = [data["title"], data.get("introduction"), data.get("conclusion")]
    for step in data["steps"]:
        fields.extend((step.get("title"), step["content"], step.get("hint")))
    return [text for text in fields if text]


def _steps_reference_faults(data: dict[str, Any], figures: Figures) -> list[Fault]:
    faults = [
        Fault(DUPLICATE, f"The step ID {name!r} occurs more than once.")
        for name in repeated(step["id"] for step in data["steps"])
    ]
    for step in data["steps"]:
        link = step.get("figure")
        if link is None:
            continue
        if unknown_figure(figures, link["id"]):
            faults.append(Fault(REFERENCE, f"The lesson has no figure {link['id']!r}."))
        parameters = parameters_of(figures, link["id"])
        if parameters is None:
            continue  # the figure has faults of its own
        for name, value in link["set"].items():
            parameter = parameters.get(name)
            if parameter is None:
                message = f"The figure {link['id']!r} has no parameter {name!r}."
                faults.append(Fault(REFERENCE, message))
            elif not accepts(parameter, value):
                faults.append(Fault(STEPS, f"{value!r} is not a value of the parameter {name!r}."))
    return faults


class LessonBlocks:
    """Collects the MCF fences of one lesson."""

    def __init__(
        self,
        file: str,
        issues: list[ValidationIssue],
        supported: set[str],
        version: str,
        files: PackageFiles,
    ) -> None:
        self.file = file
        self.issues = issues
        self.supported = supported
        self.version = version
        self.files = files
        self.figures: dict[str, Figure | Parameters | None] = {}
        self.steps: list[tuple[dict[str, Any], int]] = []
        self.pending: list[list[tuple[dict[str, Any], int]]] = []
        """For each activity, its decoded question objects and their lines."""
        self.block_ids: list[tuple[str, int]] = []
        self.block_count = 0

    def add(self, code: str, message: str, line: int, object_id: Any = None) -> None:
        self.issues.append(
            diagnostic(
                code,
                self.file,
                message,
                object_id=object_id if isinstance(object_id, str) else None,
                location={"line": line},
            )
        )

    def decode(self, fence: Fence, line: int) -> dict[str, Any] | None:
        code = YAML_CODES[fence.info]
        if fence.info in {"mcf-figure", "mcf-steps"}:
            self.block_count += 1
            if self.block_count == MAXIMUM_BLOCKS + 1:
                message = f"The lesson has more than {MAXIMUM_BLOCKS} figures and steps blocks."
                self.add(LIMIT, message, line)
            size = len(fence.content.encode("utf-8"))
            if size > MAXIMUM_FENCE_BYTES:
                message = f"The fence has {size} bytes; the limit is {MAXIMUM_FENCE_BYTES}."
                self.add(LIMIT, message, line)
                return None
        count = len(self.issues)
        value = parse_mcf_yaml(
            fence.content,
            self.file,
            self.issues,
            code,
            version=self.version,
            first_line=line + 1,
            duplicate_code=code,
        )
        if len(self.issues) != count:
            return None
        if not isinstance(value, dict):
            self.add(code, "The fence must contain one YAML mapping.", line)
            return None
        return value

    def read_body(
        self,
        raw: RawActivity,
        fences: list[Fence],
        references: list[dict[str, Any]],
        content: list[str],
    ) -> list[dict[str, Any]]:
        """The normalized blocks of a body (Appendix A).

        `content` receives the body with a placeholder element for each MCF fence, the form
        that `Activity.content` has in every version.
        """
        blocks: list[dict[str, Any]] = []
        questions: list[tuple[dict[str, Any], int]] = []
        self.pending.append(questions)

        def markdown(first: int, last: int) -> None:
            lines = raw.body[first:last]
            content.extend(lines)
            text = markdown_block(lines)
            if text:
                blocks.append({"kind": "markdown", "content": text})

        done = 0
        for fence in fences:
            if fence.info not in YAML_CODES or fence.marker != "`":
                continue
            markdown(done, fence.first)
            done = fence.last
            line = raw.body_line + fence.first
            value = self.decode(fence, line)
            if value is None:
                if fence.info == "mcf-figure":
                    self.figures.setdefault("", None)  # any unknown figure may be this one
                continue
            block_id = value.get("id")
            if fence.info == "mcf-question-ref":
                reference = parse_reference(
                    value, self.file, self.issues, self.supported, self.version
                )
                if reference is not None:
                    references.append(reference)
                    bank, question = reference["bank"], reference["question"]
                    blocks.append({"kind": "question_ref", "bank": bank, "question": question})
                    content.append(f'<div data-mcf-question-ref="{bank}:{question}"></div>')
                continue
            if fence.info == "mcf-question":
                questions.append((value, line))
                blocks.append({"kind": "question", "id": block_id})
                content.append(f'<div data-mcf-question="{block_id}"></div>')
                continue
            kind = fence.info.removeprefix("mcf-")
            blocks.append({"kind": kind, kind: value})
            content.append(f'<div data-mcf-{kind}="{block_id}"></div>')
            if isinstance(block_id, str):
                self.block_ids.append((block_id, line))
            if kind == "steps":
                self.steps.append((value, line))
            else:
                self.read_figure(value, line)
        markdown(done, len(raw.body))
        return blocks

    def report(self, faults: list[Fault], line: int, object_id: Any) -> None:
        for fault in faults:
            self.add(fault.code, fault.message, line, object_id)

    def read_figure(self, data: dict[str, Any], line: int) -> None:
        figure, faults = build_figure(data, self.files, self.file)
        self.report(faults, line, data.get("id"))
        validate_extensions(data.get("extensions"), self.issues, self.file, self.supported)
        name = data.get("id")
        found = figure or declared_parameters(data)
        self.figures.setdefault(name if isinstance(name, str) else "", found)

    def read_question(self, data: dict[str, Any], line: int) -> Question | None:
        question = parse_question(
            data,
            self.file,
            self.issues,
            self.version,
            figures=self.figures,
            files=self.files,
            line=line,
        )
        if question is not None:
            validate_extensions(question.extensions, self.issues, self.file, self.supported)
        return question

    def finish(self, lesson: Lesson) -> None:
        checks: list[tuple[dict[str, Any], int]] = []
        for data, line in self.steps:
            faults = steps_shape_faults(data)
            if not faults:
                checks += [(step["check"], line) for step in data["steps"] if "check" in step]
                faults = _steps_reference_faults(data, self.figures)
                for text in steps_rich_fields(data):
                    found = self.files.rich_faults(text, self.file)
                    faults.extend(Fault(error.code, str(error)) for error in found)
            self.report(faults, line, data.get("id"))
            validate_extensions(data.get("extensions"), self.issues, self.file, self.supported)
        ids: list[str] = []
        for activity, pending in zip(lesson.activities, self.pending, strict=True):
            for data, line in pending:
                question = self.read_question(data, line)
                if question is not None:
                    activity.questions.append(question)
                    ids.append(question.id)
        for data, line in checks:
            question = self.read_question(data, line)
            if question is not None:
                lesson.checks.setdefault(question.id, question)
                ids.append(question.id)
        for name in repeated(ids):
            self.issues.append(
                diagnostic(DUPLICATE, self.file, f'Question ID "{name}" repeats.', object_id=name)
            )
        for name in repeated(name for name, _ in self.block_ids):
            line = next(line for other, line in reversed(self.block_ids) if other == name)
            self.add(DUPLICATE, f'The figure or steps ID "{name}" repeats.', line, name)
        lesson.figures = {
            key: figure for key, figure in self.figures.items() if isinstance(figure, Figure)
        }
