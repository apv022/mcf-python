"""Question objects of MCF 1.1 and 1.2 (Sections 13 and 14).

A question is checked in stages, and a stage runs only when the one before found nothing:
type, shape, identity and references, expressions, and rules that need evaluation. MCF 1.1
has only the first three.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

from .documents import EXTENSION_PATTERN, ID_PATTERN
from .evaluation import (
    LimitReached,
    authored_answer_is_correct,
    default_evaluation,
    enough_points,
    expression_answer,
    has_completion_rules,
    matrix_entry,
    unmet_checks,
    with_case_answer,
)
from .expression import ExpressionError, Scope, Type, read_expression
from .figure import Figure, accepts, settable
from .figure_check import DUPLICATE, EXPRESSION, LIMIT, REFERENCE, Fault, deepest, repeated
from .model import Option, Question, ValidationIssue
from .package_files import PackageFiles
from .schema import error_message, schema_errors
from .yaml_profile import diagnostic

FIELDS = "MCF_QUESTION_FIELDS_INVALID"
ANSWER = "MCF_QUESTION_ANSWER_REFERENCE_INVALID"
OPTION = "MCF_QUESTION_DUPLICATE_OPTION_ID"
ITEM = "MCF_QUESTION_DUPLICATE_ITEM_ID"

TYPES_11 = {
    "multiple_choice": "multipleChoice",
    "multiple_select": "multipleSelect",
    "true_false": "trueFalse",
    "numeric": "numeric",
    "short_answer": "shortAnswer",
    "essay": "essay",
    "open_response": "openResponse",
    "matching": "matching",
    "ordering": "ordering",
}
TYPES_12 = {
    **TYPES_11,
    "expression": "expression",
    "matrix": "matrix",
    "manipulative": "manipulative",
    "observation": "observation",
    "code": "code",
}
AUTOMATIC_TYPES = frozenset(TYPES_12) - {"essay", "open_response", "observation", "code"}

PLAIN_FIELDS = (
    "answer",
    "answers",
    "tolerance",
    "unit",
    "normalization",
    "scoring",
    "hint",
    "explanation",
    "minimum_words",
    "minimum_sentences",
    "keywords",
    "minimum_keywords",
    "rubric",
    "reuse_responses",
    "learning_outcomes",
    "extensions",
    "figure",
    "feedback_cases",
    "variables",
    "equivalence",
    "row_labels",
    "column_labels",
    "checks",
    "columns",
    "minimum_rows",
    "language",
    "starter",
    "solution",
    "tests",
)

Parameters = dict[str, dict[str, Any]]
Figures = Mapping[str, Figure | Parameters | None]
"""The figures of a lesson. Of one with faults only the parameters are known, or nothing."""


def sound_figure(figures: Figures, name: Any) -> Figure | None:
    figure = figures.get(name)
    return figure if isinstance(figure, Figure) else None


def parameters_of(figures: Figures, name: Any) -> Parameters | None:
    figure = figures.get(name)
    return figure.parameters if isinstance(figure, Figure) else figure


def unknown_figure(figures: Figures, name: str) -> bool:
    """Whether a figure does not exist. One that lacks its ID, stored as "", may be the one."""
    return name not in figures and "" not in figures


"""The figures of the lesson; None for one that has faults of its own."""


def question_types(version: str) -> dict[str, str]:
    return TYPES_11 if version == "1.1" else TYPES_12


# Stage: shape


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _limit_faults(data: dict[str, Any]) -> Iterable[Fault]:
    def over(value: Any, maximum: int, what: str) -> Iterable[Fault]:
        if isinstance(value, list) and len(value) > maximum:
            yield Fault(LIMIT, f"The question has {len(value)} {what}; the limit is {maximum}.")

    kind = data["type"]
    yield from over(data.get("feedback_cases"), 20, "feedback cases")
    if kind == "expression":
        yield from over(data.get("variables"), 8, "variables")
    elif kind == "manipulative":
        yield from over(data.get("checks"), 20, "checks")
    elif kind == "observation":
        yield from over(data.get("columns"), 12, "columns")
    elif kind == "matrix":
        cases = data.get("feedback_cases")
        answers = [data.get("answer")]
        answers += [c.get("answer") for c in _list(cases) if isinstance(c, dict)]
        for answer in answers:
            yield from over(answer, 20, "rows")
            rows = answer if isinstance(answer, list) else []
            longest = max((row for row in rows if isinstance(row, list)), key=len, default=None)
            yield from over(longest, 20, "columns")


def _id_faults(data: dict[str, Any], version: str) -> Iterable[Fault]:
    """From 1.2 on, only the ID of the question itself has a code of its own."""
    name = data.get("id")
    if version != "1.1" and isinstance(name, str) and not re.fullmatch(ID_PATTERN, name):
        yield Fault("MCF_ID_INVALID", f"{name!r} is not a valid ID.")


def _schema_faults(data: dict[str, Any], version: str) -> Iterable[Fault]:
    definition = question_types(version)[data["type"]]
    wrong_id = list(_id_faults(data, version))
    if wrong_id:  # the schema does not reach unknown fields beside a wrong ID
        yield from wrong_id
        data = {**data, "id": "q"}
    for error in schema_errors(data, version, "question.schema.json", definition):
        code = FIELDS
        pattern = error.validator_value if error.validator == "pattern" else None
        if pattern == EXTENSION_PATTERN:
            code = "MCF_EXTENSION_NAME_INVALID"
        elif pattern == ID_PATTERN and version == "1.1":
            code = "MCF_ID_INVALID"
        yield Fault(code, error_message(deepest(error)))


def _relative_alone(tolerance: Any) -> bool:
    return isinstance(tolerance, dict) and "relative" in tolerance and "absolute" not in tolerance


def _field_faults(data: dict[str, Any]) -> Iterable[str]:
    """Rules of shape that the schema cannot express."""
    kind = data["type"]
    if kind == "multiple_choice":
        weights = {option["id"]: option.get("weight") for option in data["options"]}
        if any(weight is not None for weight in weights.values()):
            if any(weight is None for weight in weights.values()):
                yield "When one option has a weight, every option needs one."
            elif weights.get(data["answer"], 1) != 1:
                yield "The answer option must have weight 1."
    elif kind == "numeric":
        if data["answer"] == 0 and _relative_alone(data.get("tolerance")):
            yield "A relative tolerance alone cannot be used with the answer 0."
    elif kind == "matching":
        chosen = list(data["answer"].values())
        if not data.get("reuse_responses", False) and len(set(chosen)) != len(chosen):
            yield "The answer uses a response twice without reuse_responses."
    elif kind == "expression":
        for variable in data.get("variables", []):
            if not variable["minimum"] < variable["maximum"]:
                yield f"Variable {variable['id']!r}: minimum must be below maximum."
    elif kind == "matrix":
        answers = [data["answer"], *(case["answer"] for case in data.get("feedback_cases", []))]
        if any(len(row) != len(answers[0][0]) for answer in answers for row in answer):
            yield "All rows of a matrix must have the same length."
        if any(len(answer) != len(answers[0]) for answer in answers):
            yield "The answer of a feedback case needs the shape of the answer."
        for key, size in (("row_labels", len(answers[0])), ("column_labels", len(answers[0][0]))):
            if key in data and len(data[key]) != size:
                yield f"{key} needs {size} entries."
    if "minimum_keywords" in data and data["minimum_keywords"] > len(data["keywords"]):
        yield "minimum_keywords is larger than the number of keywords."
    if kind == "open_response" and data.get("evaluation") == "completion":
        rules = ("minimum_words", "minimum_sentences", "keywords")
        if not any(rule in data for rule in rules):
            yield "Completion evaluation needs a completion rule."


# Stage: identity and references


def _identity_faults(data: dict[str, Any]) -> Iterable[Fault]:
    kind = data["type"]
    for key, code in (
        ("options", OPTION),
        ("premises", ITEM),
        ("responses", ITEM),
        ("items", ITEM),
        ("variables", DUPLICATE),
    ):
        for name in repeated(item["id"] for item in data.get(key, [])):
            yield Fault(code, f"{name!r} occurs more than once in {key}.")
    if kind == "observation":
        for name in repeated(column["id"] for column in data["columns"]):
            yield Fault(DUPLICATE, f"Column {name!r} occurs more than once.")


def _answer_faults(data: dict[str, Any]) -> Iterable[Fault]:
    kind = data["type"]
    answer = data.get("answer")
    if kind in {"multiple_choice", "multiple_select"}:
        known = {option["id"] for option in data["options"]}
        for name in [answer] if isinstance(answer, str) else answer or []:
            if name not in known:
                yield Fault(ANSWER, f"The answer names the unknown option {name!r}.")
    elif kind == "matching":
        assert isinstance(answer, dict)
        premises = {item["id"] for item in data["premises"]}
        responses = {item["id"] for item in data["responses"]}
        if set(answer) != premises:
            yield Fault(ANSWER, "The answer must match every premise and nothing else.")
        if not set(answer.values()) <= responses:
            yield Fault(ANSWER, "The answer names an unknown response.")
    elif kind == "ordering":
        assert isinstance(answer, list)
        items = [item["id"] for item in data["items"]]
        # With repeated items only unknown names are a fault of the answer itself.
        if not set(answer) <= set(items) or (
            not repeated(items) and sorted(answer) != sorted(items)
        ):
            yield Fault(ANSWER, "The answer must contain every item exactly once.")


def _figure_faults(data: dict[str, Any], figures: Figures, in_bank: bool) -> Iterable[Fault]:
    name = data.get("figure")
    if name is None:
        return
    if in_bank:
        yield Fault(REFERENCE, "A question in a question bank cannot refer to a figure.")
        return
    if unknown_figure(figures, name):
        yield Fault(REFERENCE, f"The lesson has no figure {name!r}.")
    if data["type"] != "manipulative":
        return
    parameters = parameters_of(figures, name)
    if parameters is None:
        return
    for key in data["answer"]:
        if key not in parameters:
            yield Fault(REFERENCE, f"The figure {name!r} has no parameter {key!r}.")


def _value_faults(data: dict[str, Any], figures: Figures) -> Iterable[Fault]:
    """Values that a parameter cannot take, also when the figure has a later fault."""
    parameters = parameters_of(figures, data.get("figure"))
    if data["type"] != "manipulative" or parameters is None:
        return
    for key, value in data["answer"].items():
        if not accepts(parameters[key], value) or not settable(parameters[key], value):
            yield Fault(FIELDS, f"The answer sets {key!r} to a value that cannot be set.")


# Stages: expressions and evaluation


def _expression_faults(data: dict[str, Any], figure: Figure | None) -> Iterable[Fault]:
    kind = data["type"]
    sources: list[tuple[Any, Scope, Type]] = []
    if kind == "expression":
        scope = Scope().inner(variable["id"] for variable in data.get("variables", []))
        answers = [data["answer"], *(case["answer"] for case in data.get("feedback_cases", []))]
        sources = [(answer, scope, "number") for answer in answers]
    elif kind == "matrix":
        answers = [data["answer"], *(case["answer"] for case in data.get("feedback_cases", []))]
        entries = [entry for answer in answers for row in answer for entry in row]
        sources = [(entry, Scope(), "number") for entry in entries]
    elif figure is not None and kind == "manipulative":
        sources = [(check["expression"], figure.scope, "boolean") for check in data["checks"]]
    elif figure is not None and kind == "observation":
        columns = [column for column in data["columns"] if "expression" in column]
        sources = [(column["expression"], figure.scope, "number") for column in columns]
    for source, scope, expected in sources:
        try:
            read_expression(source, scope, expected)
        except ExpressionError as error:
            yield Fault(LIMIT if error.limit else EXPRESSION, f"{source!r}: {error}")


def _evaluation_faults(question: Question, figure: Figure | None) -> Iterable[Fault]:
    kind = question.type
    cases = [with_case_answer(question, case) for case in question.feedback_cases or []]
    if kind == "expression":
        for candidate in (question, *cases):
            if not enough_points(candidate, expression_answer(candidate)):
                yield Fault(
                    FIELDS, f"The answer {candidate.answer!r} is undefined where it is used."
                )
                return
    elif kind == "matrix":
        for candidate in (question, *cases):
            values = [matrix_entry(entry) for row in candidate.answer for entry in row]
            if any(value != value for value in values):
                yield Fault(FIELDS, "An entry of the answer is undefined.")
                return
            if candidate is question and 0 in values and _relative_alone(question.tolerance):
                yield Fault(FIELDS, "A relative tolerance alone cannot be used with the answer 0.")
                return
    for case in question.feedback_cases or []:
        if authored_answer_is_correct(question, case["answer"]):
            yield Fault(FIELDS, f"The feedback case {case['answer']!r} matches the answer.")
    if kind == "manipulative" and figure is not None:
        if unmet_checks(question, figure, question.answer):
            yield Fault(FIELDS, "The answer does not satisfy every check.")
        if not unmet_checks(question, figure, {}):
            yield Fault(FIELDS, "The authored values of the figure already satisfy every check.")


def make_question(data: dict[str, Any]) -> Question:
    """The model of a question object, with the default evaluation filled in."""

    def items(key: str) -> list[Option] | None:
        entries = data.get(key)
        if not isinstance(entries, list):
            return None
        return [
            Option(
                item["id"],
                item["text"],
                item.get("feedback"),
                float(item["weight"]) if "weight" in item else None,
            )
            for item in entries
        ]

    question = Question(
        id=data["id"],
        type=data["type"],
        prompt=data["prompt"],
        options=items("options"),
        premises=items("premises"),
        responses=items("responses"),
        items=items("items"),
        points=data.get("points", 1),
        required=data.get("required", True),
        evaluation=data.get("evaluation"),
        **{key: data[key] for key in PLAIN_FIELDS if key in data},
    )
    question.evaluation = default_evaluation(question)
    return question


def question_faults(
    data: dict[str, Any],
    version: str,
    figures: Figures | None = None,
    *,
    in_bank: bool = False,
    files: PackageFiles | None = None,
    file: str = "",
) -> list[Fault]:
    """The faults of the first stage that finds any.

    With `files`, links in rich content are resolved as those of `file`.
    """
    kind = data.get("type")
    if not isinstance(kind, str):
        return [Fault(FIELDS, "A question needs a type."), *_id_faults(data, version)]
    if kind not in question_types(version):
        return [Fault("MCF_QUESTION_TYPE_UNSUPPORTED", f"Unsupported question type {kind!r}.")]
    candidate = version != "1.1"
    faults = list(_limit_faults(data)) if candidate else []
    shape = list(_schema_faults(data, version))
    faults.extend(shape)
    if all(fault.code == "MCF_ID_INVALID" for fault in shape) if candidate else not shape:
        faults.extend(Fault(FIELDS, message) for message in _field_faults(data))
    if faults:
        return faults
    faults = [*_identity_faults(data), *_answer_faults(data)]
    known = figures or {}
    if candidate:
        faults.extend(_figure_faults(data, known, in_bank))
    if files is not None:
        for text in question_rich_fields(make_question(data)):
            faults.extend(Fault(e.code, str(e)) for e in files.rich_faults(text, file))
    if candidate and not faults:
        faults.extend(_value_faults(data, known))
    if faults or not candidate:
        return faults
    figure = sound_figure(known, data.get("figure"))
    faults = list(_expression_faults(data, figure))
    if faults:
        return faults
    try:
        return list(_evaluation_faults(make_question(data), figure))
    except LimitReached:
        return [Fault(LIMIT, "The answer needs more computation than the limits allow.")]


def parse_question(
    value: Any,
    file: str,
    issues: list[ValidationIssue],
    version: str,
    *,
    figures: Figures | None = None,
    in_bank: bool = False,
    files: PackageFiles | None = None,
    line: int | None = None,
) -> Question | None:
    """Validate a question object and return its model.

    After reporting faults the result is None, or for a question whose ID is known a bare
    `Question`, so that references to it are not reported as well.
    """
    location = {"line": line} if line is not None else None
    if not isinstance(value, dict):
        message = "A question must be a mapping."
        issues.append(diagnostic(FIELDS, file, message, location=location))
        return None
    faults = question_faults(value, version, figures, in_bank=in_bank, files=files, file=file)
    name = value.get("id")
    object_id = name if isinstance(name, str) else None
    for fault in faults:
        issues.append(
            diagnostic(fault.code, file, fault.message, object_id=object_id, location=location)
        )
    if not faults:
        return make_question(value)
    return Question(object_id, str(value.get("type")), "") if object_id else None


def question_rich_fields(question: Question) -> list[str]:
    """Every rich-content string of a question."""
    fields: list[str | None] = [question.prompt, question.hint, question.explanation]
    for items in (question.options, question.premises, question.responses, question.items):
        for item in items or []:
            fields.extend((item.text, item.feedback))
    for entry in (*(question.feedback_cases or []), *(question.checks or [])):
        fields.append(entry.get("feedback"))
    fields.extend((*(question.row_labels or []), *(question.column_labels or [])))
    fields.extend(column["label"] for column in question.columns or [])
    fields.extend(test.get("description") for test in question.tests or [])
    return [text for text in fields if text]


__all__ = [
    "AUTOMATIC_TYPES",
    "has_completion_rules",
    "make_question",
    "parse_question",
    "question_faults",
    "question_rich_fields",
    "question_types",
]
