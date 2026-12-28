"""Section 27 against conformance/1.2/expression-cases.json, and what the cases leave open."""

from __future__ import annotations

import json
import math
from typing import Any

import pytest

from mcf_compiler.expression import (
    LIMIT_REACHED,
    Dataset,
    ExpressionError,
    Scope,
    declare_function,
    evaluate,
    read_expression,
)

from .conftest import SPEC_REPOSITORY

CASES = json.loads(
    (SPEC_REPOSITORY / "conformance/1.2/expression-cases.json").read_text(encoding="utf-8")
)


def outcome(case: dict[str, Any], *, learner: bool = False) -> tuple[Any, bool]:
    """The value of a case, or `invalid` or `limit`, and whether a limit was reached."""
    scope = Scope()
    values = case.get("values", {})
    for name, value in values.items():
        scope.declare(name, "boolean" if isinstance(value, bool) else "number")
    for data in case.get("datasets", []):
        rows = [[math.nan if cell is None else float(cell) for cell in row] for row in data["rows"]]
        scope.symbols[data["id"]] = Dataset(data["id"], data["columns"], rows)
    definitions = []
    try:
        for definition in case.get("definitions", []):
            if "arguments" in definition:
                declare_function(
                    scope, definition["id"], definition["arguments"], definition["expression"]
                )
            else:
                expression = read_expression(definition["expression"], scope, None)
                slot = scope.declare(definition["id"], expression.type)
                definitions.append((slot, expression))
        expression = read_expression(
            case["source"], scope, "number" if learner else None, learner=learner
        )
    except ExpressionError as error:
        return ("limit" if error.limit else "invalid"), False
    environment = scope.slots.environment()
    for name, value in values.items():
        environment[scope.slot(name)] = value if isinstance(value, bool) else float(value)
    for slot, definition in definitions:
        environment[slot] = evaluate(definition, environment)
    environment[LIMIT_REACHED] = False
    value = evaluate(expression, environment)
    return ("undefined" if value != value else value), environment[LIMIT_REACHED]


@pytest.mark.parametrize(
    ("group", "case"),
    [
        pytest.param(group, case, id=f"{group}-{case['id']}")
        for group in ("authored", "context", "limits", "learner")
        for case in CASES[group]
    ],
)
def test_conformance_case(group: str, case: dict[str, Any]) -> None:
    actual, _ = outcome(case, learner=group == "learner")
    if case.get("invalid"):
        assert actual == "invalid"
    elif case.get("limit") and "expected" not in case:
        assert actual == "limit"
    else:
        expected = case["expected"]
        if isinstance(expected, (bool, str)):
            assert actual is expected or actual == expected
            assert isinstance(actual, type(expected))
        else:
            assert isinstance(actual, float)
            assert abs(actual - expected) <= 1e-12 + 1e-9 * abs(expected)


def value(source: str, **values: float) -> Any:
    return outcome({"source": source, "values": values})[0]


def test_signs_of_powers() -> None:
    assert value("2^-3^2") == 2.0**-9
    assert value("-2^2") == -4
    assert value("2^--1") == 2
    assert value("--2^-+-1") == 2


def test_rounding_keeps_the_sign_of_zero() -> None:
    assert value("atan2(ceil(-0.5), -1)") == -math.pi
    assert value("round(-2.5)") == -3
    assert value("round(0.49999999999999994)") == 0
    assert value("mod(-1, 3)") == 2


def test_an_overflow_does_not_come_back() -> None:
    assert value("1/(1e308*10)") == "undefined"
    assert value("product(i, 1, 200, i) * 0") == "undefined"
    assert value("min(1, 0/0)") == "undefined"
    assert value("(0/0)^0") == "undefined"


def test_budget() -> None:
    inside = "sum(i, 1, 1000, sum(j, 1, 190, i + j - 1))"
    outside = "sum(i, 1, 1000, sum(j, 1, 10000, i + j - 1))"
    expected = sum(i + j - 1 for i in range(1, 1001) for j in range(1, 191))
    assert outcome({"source": inside}) == (expected, False)
    assert outcome({"source": outside}) == ("undefined", True)
    assert outcome({"source": "sum(i, 1, 10001, 1)"}) == ("undefined", True)
    assert outcome({"source": "sum(i, 1, 1/2, 1)"}) == ("undefined", False)
    assert outcome({"source": f"{outside} > 0"}) == (False, True)
    assert outcome({"source": f"if(1 > 2, {outside}, 5)"}) == (5.0, False)


def test_deepest_expressions_do_not_exhaust_the_stack() -> None:
    nested = "(" * 64 + "1" + ")" * 64
    assert value(nested) == 1
    assert value("^".join(["1"] * 250)) == 1
    assert value("abs(" * 64 + "-1" + ")" * 64) == 1
    definitions: list[dict[str, Any]] = [
        {"id": "f0", "arguments": ["x"], "expression": "x + 1"},
        *(
            {
                "id": f"f{n}",
                "arguments": ["x"],
                "expression": f"-(-({'+'.join(['1'] * 200)}+f{n - 1}(x)))",
            }
            for n in range(1, 64)
        ),
    ]
    assert outcome({"source": "f63(0)", "definitions": definitions})[0] == 63 * 200 + 1


def test_errors_say_where_and_what() -> None:
    for source, message in {
        "2x": "Unexpected 'x' (character 2)",
        "log(2)": "use 'ln' or 'log10'",
        "x": "Unknown name 'x'",
        "sin(1, 2)": "takes 1 arguments, not 2",
        "1 + true": "Expected a number but found a boolean (character 5)",
        "a \u2212 b": "MINUS SIGN",
    }.items():
        with pytest.raises(ExpressionError) as error:
            read_expression(source, Scope())
        assert message in str(error.value)
