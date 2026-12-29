"""Evaluation of responses (Section 32 of MCF 1.2).

    evaluate_response(question, response, figures) -> Evaluation

A response is the JSON value of Section 32.1. `figures` maps figure IDs to `Figure` objects,
as `Lesson.figures` does; only `manipulative` questions need it.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from fractions import Fraction
from typing import Any

from .expression import (
    LIMIT_REACHED,
    Environment,
    Expression,
    ExpressionError,
    Scope,
    evaluate,
    read_expression,
)
from .figure import Figure, accepts, is_number
from .model import Question
from .text_rules import (
    WHITE_SPACE,
    count_keywords,
    count_sentences,
    count_words,
    is_blank,
    normalize_answer,
)

COMPUTED_TOLERANCE = {"absolute": 1e-9, "relative": 1e-6}
PRIMES = (2, 3, 5, 7, 11, 13, 17, 19)
CANDIDATES = 32
MINIMUM_USABLE = 8


@dataclass(slots=True)
class Evaluation:
    status: str
    """`correct`, `partial`, `incorrect`, `complete`, `incomplete`, `unanswered`, `invalid`,
    `pending`, or `ungraded`."""
    fraction: float | None = None
    feedback: list[str] = field(default_factory=list)
    reason: str | None = None
    """For `invalid` responses: what is wrong, to be shown to the learner."""


class InvalidResponse(Exception):
    pass


class LimitReached(Exception):
    """The canonical limits stop the evaluation of authored source."""


def default_evaluation(question: Question) -> str:
    if question.evaluation is not None:
        return question.evaluation
    if question.type in {"essay", "code"}:
        return "manual"
    if question.type == "observation":
        return "completion"
    if question.type == "open_response":
        return "completion" if has_completion_rules(question) else "ungraded"
    return "automatic"


def has_completion_rules(question: Question) -> bool:
    rules = (question.minimum_words, question.minimum_sentences, question.keywords)
    return any(rule is not None for rule in (*rules, question.minimum_keywords))


def decimal(value: float) -> Fraction:
    """The shortest decimal that reads back as the same number: 0.1 is one tenth."""
    return Fraction(repr(float(value)))


def matches(value: float, expected: float, tolerance: Any) -> bool:
    """Whether a number matches an expected one, exactly in decimal (Section 32.3)."""
    if value == expected:
        return True
    if not isinstance(tolerance, dict):
        tolerance = {} if tolerance is None else {"absolute": tolerance}
    if not math.isfinite(value) or not math.isfinite(expected):
        return False
    wanted = decimal(expected)
    distance = abs(decimal(value) - wanted)
    absolute = tolerance.get("absolute")
    relative = tolerance.get("relative")
    return (absolute is not None and distance <= decimal(absolute)) or (
        relative is not None and distance <= decimal(relative) * abs(wanted)
    )


# Expressions


@dataclass(slots=True)
class ExpressionAnswer:
    """The authored answer of an `expression` question at its usable candidate points."""

    scope: Scope
    points: list[tuple[list[float], float]]


def _candidates(variables: list[dict[str, Any]]) -> list[list[float]]:
    if not variables:
        return [[]]
    points = []
    for k in range(1, CANDIDATES + 1):
        point = []
        for variable, prime in zip(variables, PRIMES, strict=False):
            m = 0.5 + k * math.sqrt(prime)
            u = m - math.floor(m)
            low, high = float(variable["minimum"]), float(variable["maximum"])
            if variable.get("integer", False):
                point.append(low + math.floor((high - low + 1) * u))
            else:
                point.append(low + (high - low) * u)
        points.append(point)
    return points


def _at_point(
    expression: Expression, scope: Scope, variables: list[dict[str, Any]], point: list[float]
) -> tuple[float, Environment]:
    environment = scope.slots.environment()
    for variable, value in zip(variables, point, strict=True):
        environment[scope.slot(variable["id"])] = value
    if "C" in scope.symbols and not any(variable["id"] == "C" for variable in variables):
        environment[scope.slot("C")] = 0.0
    return evaluate(expression, environment), environment


def expression_answer(question: Question) -> ExpressionAnswer:
    """Raises `ExpressionError` or `LimitReached`."""
    variables = question.variables or []
    scope = Scope()
    for variable in variables:
        scope.declare(variable["id"])
    answer = read_expression(question.answer, scope)
    points = []
    for point in _candidates(variables):
        value, environment = _at_point(answer, scope, variables, point)
        if environment[LIMIT_REACHED]:
            raise LimitReached
        if not math.isnan(value):
            points.append((point, value))
    return ExpressionAnswer(scope, points)


def enough_points(question: Question, answer: ExpressionAnswer) -> bool:
    return len(answer.points) >= (MINIMUM_USABLE if question.variables else 1)


def _expression_correct(question: Question, response: Any, learner: bool) -> bool:
    if learner and not isinstance(response, str):
        raise InvalidResponse("The response must be a formula.")
    variables = question.variables or []
    answer = expression_answer(question)
    constant = question.equivalence == "constant"
    scope = answer.scope.inner()
    if constant and learner and "C" not in scope.symbols:
        scope.declare("C")
    try:
        expression = read_expression(response, scope, learner=learner)
    except ExpressionError as error:
        raise InvalidResponse(str(error)) from error
    if not enough_points(question, answer):
        return False
    tolerance = COMPUTED_TOLERANCE if question.tolerance is None else question.tolerance
    offset = 0.0
    correct = True
    for index, (point, expected) in enumerate(answer.points):
        value, environment = _at_point(expression, scope, variables, point)
        if environment[LIMIT_REACHED] and learner:
            raise InvalidResponse("The formula needs too much computation.")
        if constant and index == 0:
            offset = value - expected
        correct = correct and matches(value - offset, expected, tolerance)
    return correct


def matrix_entry(entry: Any, *, learner: bool = False) -> float:
    """The value of a matrix entry; NaN if undefined. Raises `ExpressionError`."""
    scope = Scope()
    expression = read_expression(entry, scope, learner=learner)
    environment = scope.slots.environment()
    value = float(evaluate(expression, environment))
    if environment[LIMIT_REACHED]:
        if learner:
            raise ExpressionError("The entry needs too much computation", limit=True)
        raise LimitReached
    return value


def _matrix_fraction(question: Question, response: Any, learner: bool) -> float:
    expected = question.answer
    if (
        not isinstance(response, list)
        or len(response) != len(expected)
        or not all(
            isinstance(row, list) and len(row) == len(expected_row)
            for row, expected_row in zip(response, expected, strict=True)
        )
    ):
        if learner:
            raise InvalidResponse("The grid does not have the shape of the answer.")
        return 0.0
    tolerance = COMPUTED_TOLERANCE if question.tolerance is None else question.tolerance
    right = total = 0
    for row, expected_row in zip(response, expected, strict=True):
        for entry, wanted in zip(row, expected_row, strict=True):
            total += 1
            if entry is None:
                continue
            if isinstance(entry, bool):
                raise InvalidResponse("An entry must be a number or a formula.")
            try:
                value = matrix_entry(entry, learner=learner)
            except ExpressionError as error:
                raise InvalidResponse(str(error)) from error
            right += matches(value, matrix_entry(wanted), tolerance)
    return right / total if question.scoring == "partial" else float(right == total)


# Other automatic types


def _numeric_correct(question: Question, response: Any) -> bool:
    unit = None
    if isinstance(response, dict):
        if "value" not in response or set(response) - {"value", "unit"}:
            raise InvalidResponse("The response must have a value and may have a unit.")
        unit = response.get("unit")
        if "unit" in response and not isinstance(unit, str):
            raise InvalidResponse("The unit must be text.")
        response = response["value"]
    if not is_number(response) or not math.isfinite(response):
        raise InvalidResponse("The response must be a number.")
    unit = unit.strip(WHITE_SPACE) if unit is not None else ""
    if question.unit is not None and unit and unit != question.unit.strip(WHITE_SPACE):
        return False
    return matches(float(response), float(question.answer), question.tolerance)


def _short_answer_correct(question: Question, response: Any) -> bool:
    accepted = question.answers if question.answers is not None else [question.answer]
    normalized = normalize_answer(response, question.normalization)
    return any(
        normalize_answer(answer, question.normalization) == normalized for answer in accepted
    )


def _distinct_ids(response: Any, known: list[str]) -> list[str]:
    if not isinstance(response, list) or not all(isinstance(item, str) for item in response):
        raise InvalidResponse("The response must be a list of IDs.")
    if len(set(response)) != len(response) or not set(response) <= set(known):
        raise InvalidResponse("The response has a repeated or unknown ID.")
    return response


def _multiple_select_fraction(question: Question, response: Any) -> float:
    options = [option.id for option in question.options or []]
    selected = set(_distinct_ids(response, options))
    right = set(question.answer)
    if question.scoring != "partial":
        return float(selected == right)
    wrong = len(options) - len(right)
    lost = len(selected - right) / wrong if wrong else 0.0
    return max(0.0, len(selected & right) / len(right) - lost)


def _matching_fraction(question: Question, response: Any) -> float:
    premises = [premise.id for premise in question.premises or []]
    responses = {item.id for item in question.responses or []}
    if (
        not isinstance(response, dict)
        or not set(response) <= set(premises)
        or not all(isinstance(value, str) and value in responses for value in response.values())
    ):
        raise InvalidResponse("The response must match premises to responses.")
    if not question.reuse_responses and len(set(response.values())) != len(response):
        raise InvalidResponse("Each response can be used only once.")
    right = sum(response.get(premise) == question.answer[premise] for premise in premises)
    if question.scoring == "partial":
        return right / len(premises)
    return float(right == len(premises))


def _ordering_fraction(question: Question, response: Any) -> float:
    items = [item.id for item in question.items or []]
    order = _distinct_ids(response, items)
    right = sum(a == b for a, b in zip(order, question.answer, strict=False))
    return right / len(items) if question.scoring == "partial" else float(right == len(items))


def unmet_checks(question: Question, figure: Figure, values: Mapping[str, Any]) -> list[int]:
    """The checks of a manipulative question that are false in the end state."""
    checks = [
        read_expression(check["expression"], figure.scope, "boolean")
        for check in question.checks or []
    ]
    moment = figure.at(values, end=True)
    if moment.run is not None and moment.run.status == "limit":
        raise LimitReached
    return [index for index, check in enumerate(checks) if not moment.value(check)]


def _manipulative(
    question: Question, response: Any, figures: Mapping[str, Figure]
) -> tuple[float, list[int]]:
    figure = figures.get(question.figure or "")
    if figure is None:
        raise KeyError(f"The figure {question.figure!r} of question {question.id!r} is needed.")
    if not isinstance(response, dict):
        raise InvalidResponse("The response must give values of parameters.")
    for name, value in response.items():
        if name not in figure.parameters or not accepts(figure.parameters[name], value):
            raise InvalidResponse(f"{name!r} is not a parameter or its value is out of range.")
    unmet = unmet_checks(question, figure, response)
    if question.scoring != "partial":
        return float(not unmet), unmet
    weights = [check.get("weight", 1) for check in question.checks or []]
    met = [weight for index, weight in enumerate(weights) if index not in unmet]
    return sum(met) / sum(weights), unmet


# Everything


def _is_unanswered(question: Question, response: Any) -> bool:
    if response is None:
        return True
    if question.type in {"short_answer", "essay", "open_response", "code", "expression"}:
        return isinstance(response, str) and is_blank(response)
    if question.type in {"multiple_select", "ordering", "observation"}:
        return bool(response == [])
    if question.type == "matching":
        return bool(response == {})
    if question.type == "matrix":
        return (
            isinstance(response, list)
            and len(response) == len(question.answer)
            and all(
                isinstance(row, list)
                and len(row) == len(expected)
                and all(entry is None for entry in row)
                for row, expected in zip(response, question.answer, strict=True)
            )
        )
    return False


def _automatic(
    question: Question, response: Any, figures: Mapping[str, Figure], learner: bool = True
) -> tuple[float, list[str | None]]:
    kind = question.type
    feedback: list[str | None] = []
    if kind == "multiple_choice":
        chosen = [option for option in question.options or [] if option.id == response]
        if not chosen or not isinstance(response, str):
            raise InvalidResponse("The response must be the ID of an option.")
        weight = chosen[0].weight
        fraction = float(response == question.answer) if weight is None else float(weight)
        feedback = [chosen[0].feedback]
    elif kind == "multiple_select":
        fraction = _multiple_select_fraction(question, response)
        feedback = [option.feedback for option in question.options or [] if option.id in response]
    elif kind == "true_false":
        if not isinstance(response, bool):
            raise InvalidResponse("The response must be true or false.")
        fraction = float(response == question.answer)
    elif kind == "numeric":
        fraction = float(_numeric_correct(question, response))
    elif kind == "short_answer":
        if not isinstance(response, str):
            raise InvalidResponse("The response must be text.")
        fraction = float(_short_answer_correct(question, response))
    elif kind == "matching":
        fraction = _matching_fraction(question, response)
        by_id = {item.id: item.feedback for item in question.responses or []}
        feedback = [
            by_id[response[premise.id]]
            for premise in question.premises or []
            if premise.id in response
        ]
    elif kind == "ordering":
        fraction = _ordering_fraction(question, response)
    elif kind == "expression":
        fraction = float(_expression_correct(question, response, learner))
    elif kind == "matrix":
        fraction = _matrix_fraction(question, response, learner)
    elif kind == "manipulative":
        fraction, unmet = _manipulative(question, response, figures)
        feedback = [(question.checks or [])[index].get("feedback") for index in unmet]
    else:
        raise ValueError(f"Question type {kind!r} is not evaluated automatically.")
    return fraction, feedback


def with_case_answer(question: Question, case: dict[str, Any]) -> Question:
    """The question with the answer and tolerance of a feedback case in place of its own."""
    return replace(
        question,
        answer=case["answer"],
        answers=None,
        tolerance=case.get("tolerance", question.tolerance),
        feedback_cases=None,
    )


def authored_answer_is_correct(question: Question, answer: Any) -> bool:
    """Whether an authored answer, given as a response, would be correct."""
    return _automatic(question, answer, {}, learner=False)[0] == 1


def _complete(question: Question, response: Any) -> bool:
    if question.type == "observation":
        return _observation_complete(question, response)
    if question.type == "code":
        starter = (question.starter or "").rstrip(WHITE_SPACE)
        return bool(response.rstrip(WHITE_SPACE) != starter)
    keywords = question.keywords or []
    wanted = question.minimum_keywords
    return (
        count_words(response) >= (question.minimum_words or 0)
        and count_sentences(response) >= (question.minimum_sentences or 0)
        and count_keywords(response, keywords) >= (len(keywords) if wanted is None else wanted)
    )


def _observation_complete(question: Question, response: Any) -> bool:
    columns = question.columns or []
    ids = {column["id"] for column in columns}
    if not isinstance(response, list) or not all(
        isinstance(row, dict)
        and set(row) <= ids
        and all(
            value is None or isinstance(value, str) or (is_number(value) and math.isfinite(value))
            for value in row.values()
        )
        for row in response
    ):
        raise InvalidResponse("The response must be a list of rows of the table.")

    def filled(column: dict[str, Any], value: Any) -> bool:
        if column.get("type", "number") == "text":
            return isinstance(value, str) and not is_blank(value)
        return is_number(value)

    rows = sum(all(filled(column, row.get(column["id"])) for column in columns) for row in response)
    return rows >= (question.minimum_rows or 1)


def evaluate_response(
    question: Question, response: Any, figures: Mapping[str, Figure] | None = None
) -> Evaluation:
    """Evaluate one response to a question of a valid package.

    Raises `KeyError` when a `manipulative` question is evaluated without its figure.
    """
    if _is_unanswered(question, response):
        return Evaluation("unanswered", 0.0)
    mode = default_evaluation(question)
    try:
        if mode == "automatic":
            return _evaluate_automatic(question, response, figures or {})
        if question.type == "observation":
            complete = _observation_complete(question, response)
        elif not isinstance(response, str):
            raise InvalidResponse("The response must be text.")
        else:
            complete = mode == "completion" and _complete(question, response)
    except InvalidResponse as error:
        return Evaluation("invalid", None, reason=str(error))
    except LimitReached:
        return Evaluation("pending", None, reason="A canonical limit stops the evaluation.")
    if mode == "completion":
        return Evaluation("complete" if complete else "incomplete")
    return Evaluation("ungraded" if mode == "ungraded" else "pending")


def _evaluate_automatic(
    question: Question, response: Any, figures: Mapping[str, Figure]
) -> Evaluation:
    fraction, found = _automatic(question, response, figures)
    feedback = [text for text in found if text]
    if fraction == 1:
        return Evaluation("correct", fraction, feedback)
    for case in question.feedback_cases or []:
        try:
            matched = _automatic(with_case_answer(question, case), response, figures)[0] == 1
        except InvalidResponse:  # a matrix of another shape
            matched = False
        if matched:
            feedback.append(case["feedback"])
            break
    return Evaluation("incorrect" if fraction == 0 else "partial", fraction, feedback)
