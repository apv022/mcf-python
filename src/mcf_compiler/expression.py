"""The expression language of MCF 1.2 (Section 27).

An expression is read once and turned into nested Python closures. Names are resolved while
reading, against an explicit `Scope`, never against Python objects, and no source text ever
reaches a Python evaluator.

Undefined is represented by NaN inside this package. Every operation returns either a finite
float or NaN, so NaN never has another meaning.

The closures read and write an *environment*, a list: item `OPERATIONS` is the remaining
budget, item `LIMIT_REACHED` records that a limit made a value undefined, and the rest are the
slots of names. Because functions cannot be recursive, one fixed slot per name is enough.
"""

from __future__ import annotations

import math
import re
import sys
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import Any, Literal, TypeAlias

UNDEFINED = math.nan
LARGEST = sys.float_info.max

MAXIMUM_CHARACTERS = 2_000
MAXIMUM_NODES = 500
MAXIMUM_PARENTHESES = 64
MAXIMUM_TERMS = 10_000
MAXIMUM_OPERATIONS = 1_000_000
MAXIMUM_NAME_LENGTH = 32
LARGEST_EXACT_INTEGER = 2.0**53

OPERATIONS = 0
LIMIT_REACHED = 1
FIRST_SLOT = 2

Type: TypeAlias = Literal["number", "boolean"]
Environment: TypeAlias = list[Any]
Evaluate: TypeAlias = Callable[[Environment], Any]


class ExpressionError(Exception):
    """An expression that is not valid. `limit` tells a size limit from a syntax fault."""

    def __init__(self, message: str, position: int | None = None, *, limit: bool = False) -> None:
        super().__init__(message if position is None else f"{message} (character {position + 1})")
        self.limit = limit


class _BudgetExceeded(Exception):
    pass


# Values and names


@dataclass(slots=True, frozen=True)
class Value:
    type: Type
    slot: int


@dataclass(slots=True, frozen=True)
class Function:
    arguments: tuple[int, ...]
    body: Expression


@dataclass(slots=True, eq=False)
class Dataset:
    """A table. A missing value is NaN. `rows` may be filled in after expressions are read."""

    id: str
    columns: list[str]
    rows: list[list[float]] = field(default_factory=list)


Symbol: TypeAlias = Value | Function | Dataset


@dataclass(slots=True, frozen=True)
class Expression:
    type: Type
    evaluate: Evaluate
    cost: int
    """Operations that every evaluation needs. Conditional parts charge themselves."""
    depth: int = 1
    uses: frozenset[str] = frozenset()
    """Names of the enclosing scope that occur in the expression."""


class Slots:
    """Hands out environment slots to all expressions that are evaluated together."""

    def __init__(self) -> None:
        self.size = FIRST_SLOT

    def new(self) -> int:
        self.size += 1
        return self.size - 1

    def environment(self) -> Environment:
        return [0, False, *([UNDEFINED] * (self.size - FIRST_SLOT))]


class Scope:
    def __init__(self, slots: Slots | None = None, symbols: dict[str, Symbol] | None = None):
        self.slots = slots or Slots()
        self.symbols = symbols or {}

    def declare(self, name: str, kind: Type = "number") -> int:
        slot = self.slots.new()
        self.symbols[name] = Value(kind, slot)
        return slot

    def inner(self, names: Iterable[str] = ()) -> Scope:
        """A scope with local numbers that hide outer names."""
        scope = Scope(self.slots, dict(self.symbols))
        for name in names:
            scope.declare(name)
        return scope

    def without(self, names: Iterable[str]) -> Scope:
        hidden = set(names)
        return Scope(
            self.slots, {key: value for key, value in self.symbols.items() if key not in hidden}
        )

    def slot(self, name: str) -> int:
        symbol = self.symbols[name]
        assert isinstance(symbol, Value)
        return symbol.slot


# Functions of Section 27.5


def _keep_zero_sign(result: int, x: float) -> float:
    return float(result) if result else math.copysign(0.0, x)


def _floor(x: float) -> float:
    return _keep_zero_sign(math.floor(x), x)


def _ceil(x: float) -> float:
    return _keep_zero_sign(math.ceil(x), x)


def _trunc(x: float) -> float:
    return _keep_zero_sign(math.trunc(x), x)


def _sign(x: float) -> float:
    return x if x != x else float((x > 0) - (x < 0))


def round_half_away(x: float) -> float:
    whole = _trunc(x)
    return whole + _sign(x) if abs(x - whole) >= 0.5 else whole


def _atan2(y: float, x: float) -> float:
    return math.atan2(y, x)


def _mod(a: float, b: float) -> float:
    remainder = math.fmod(a, b)
    return remainder + b if remainder and (remainder < 0) != (b < 0) else remainder


def _clamp(x: float, low: float, high: float) -> float:
    if x != x or low != low or high != high:
        return UNDEFINED
    return min(max(x, low), high)


FUNCTIONS: dict[str, tuple[int, Callable[..., float]]] = {
    "sin": (1, math.sin),
    "cos": (1, math.cos),
    "tan": (1, math.tan),
    "sec": (1, lambda x: 1.0 / math.cos(x)),
    "csc": (1, lambda x: 1.0 / math.sin(x)),
    "cot": (1, lambda x: math.cos(x) / math.sin(x)),
    "asin": (1, math.asin),
    "acos": (1, math.acos),
    "atan": (1, math.atan),
    "atan2": (2, _atan2),
    "sinh": (1, math.sinh),
    "cosh": (1, math.cosh),
    "tanh": (1, math.tanh),
    "exp": (1, math.exp),
    "ln": (1, math.log),
    "log10": (1, math.log10),
    "log2": (1, math.log2),
    "sqrt": (1, math.sqrt),
    "cbrt": (1, math.cbrt),
    "abs": (1, abs),
    "sign": (1, _sign),
    "floor": (1, _floor),
    "ceil": (1, _ceil),
    "round": (1, round_half_away),
    "trunc": (1, _trunc),
    "mod": (2, _mod),
    "hypot": (2, math.hypot),
    "clamp": (3, _clamp),
}
EXTREMES: dict[str, Callable[..., float]] = {"min": min, "max": max}
SPECIAL_FORMS = frozenset({"if", "sum", "product", "count", "cell"})
CONSTANTS: dict[str, Any] = {"pi": math.pi, "e": math.e, "true": True, "false": False}
RESERVED = frozenset({"and", "or", "not", *SPECIAL_FORMS, *CONSTANTS, *FUNCTIONS, *EXTREMES})
NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,31}")


def valid_name(name: Any) -> bool:
    return isinstance(name, str) and NAME.fullmatch(name) is not None and name not in RESERVED


# Reading


TOKEN = re.compile(
    r"(?P<space>[ \t\r\n]+)"
    r"|(?P<number>(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)"
    r"|(?P<name>[A-Za-z][A-Za-z0-9_]*)"
    r"|(?P<operator><=|>=|==|!=|[-+*/^(),<>])"
)
LEARNER_CHARACTERS = str.maketrans(
    {"\u2212": "-", "\u00d7": "*", "\u00b7": "*", "\u22c5": "*", "\u00f7": "/", "\u03c0": " pi "}
)


@dataclass(slots=True, frozen=True)
class Token:
    kind: str
    text: str
    position: int


def _tokens(source: str) -> list[Token]:
    tokens = []
    position = 0
    while position < len(source):
        match = TOKEN.match(source, position)
        if match is None:
            name = unicodedata.name(source[position], "")
            shown = repr(source[position]) + (f" ({name})" if ord(source[position]) > 127 else "")
            raise ExpressionError(f"Unexpected character {shown}", position)
        kind = match.lastgroup
        assert kind is not None
        text = match.group()
        if kind == "name" and len(text) > MAXIMUM_NAME_LENGTH:
            raise ExpressionError("Names have at most 32 characters", position)
        if kind != "space":
            tokens.append(Token(kind, text, position))
        position = match.end()
    tokens.append(Token("end", "", len(source)))
    return tokens


class _Reader:
    """Reads the grammar of Section 27.3 and builds the closures on the way."""

    def __init__(self, source: str, scope: Scope, learner: bool) -> None:
        self.tokens = _tokens(source)
        self.next = 0
        self.scope = scope
        self.outer = scope.symbols
        self.learner = learner
        self.nodes = 0
        self.open = 0
        self.sign_count = 0
        self.uses: set[str] = set()

    @property
    def token(self) -> Token:
        return self.tokens[self.next]

    def advance(self) -> Token:
        token = self.tokens[self.next]
        self.next += 1
        return token

    def at(self, *texts: str) -> bool:
        return self.token.text in texts and self.token.kind != "number"

    def fail(self, message: str, token: Token | None = None) -> ExpressionError:
        return ExpressionError(message, (token or self.token).position)

    def expect(self, text: str) -> Token:
        if not self.at(text):
            found = repr(self.token.text) if self.token.text else "the end"
            raise self.fail(f"Expected {text!r} but found {found}")
        return self.advance()

    def count(self) -> None:
        self.nodes += 1
        if self.nodes > MAXIMUM_NODES:
            raise ExpressionError(f"More than {MAXIMUM_NODES} nodes", limit=True)

    def need(self, node: Expression, kind: Type, token: Token) -> Expression:
        if node.type != kind:
            raise self.fail(f"Expected a {kind} but found a {node.type}", token)
        return node

    def whole(self) -> Expression:
        node = self.expression()
        if self.token.kind != "end":
            raise self.fail(f"Unexpected {self.token.text!r}")
        return replace(node, uses=frozenset(self.uses))

    def expression(self) -> Expression:
        return self.logic("or", lambda: self.logic("and", self.negation))

    def logic(self, word: str, operand: Callable[[], Expression]) -> Expression:
        start = self.token
        left = operand()
        while self.at(word):
            self.advance()
            self.count()
            right_start = self.token
            right = self.need(operand(), "boolean", right_start)
            self.need(left, "boolean", start)
            left = _logic(word, left, right)
        return left

    def negation(self) -> Expression:
        count = 0
        while self.at("not"):
            self.advance()
            self.count()
            count += 1
        start = self.token
        node = self.comparison()
        if count:
            self.need(node, "boolean", start)
        for _ in range(count):
            node = _not(node)
        return node

    def comparison(self) -> Expression:
        start = self.token
        left = self.additive()
        if not self.at(*COMPARISONS):
            return left
        relation = self.advance()
        self.count()
        self.need(left, "number", start)
        right_start = self.token
        right = self.need(self.additive(), "number", right_start)
        if self.at(*COMPARISONS):
            raise self.fail("Comparisons cannot be chained")
        return _binary("boolean", COMPARISONS[relation.text], left, right)

    def additive(self) -> Expression:
        start = self.token
        left = self.term()
        while self.at("+", "-"):
            operator = self.advance()
            left = self.arithmetic(operator.text, left, start, self.term)
        return left

    def term(self) -> Expression:
        start = self.token
        left = self.unary()
        while True:
            if self.at("*", "/"):
                operator = self.advance()
                left = self.arithmetic(operator.text, left, start, self.unary)
            elif self.learner and (
                self.at("(")
                or (self.token.kind == "name" and self.token.text not in {"and", "or", "not"})
            ):
                left = self.arithmetic("*", left, start, self.power)
            else:
                return left

    def arithmetic(
        self, operator: str, left: Expression, start: Token, operand: Callable[[], Expression]
    ) -> Expression:
        self.count()
        self.need(left, "number", start)
        right_start = self.token
        right = self.need(operand(), "number", right_start)
        return _binary("number", ARITHMETIC[operator], left, right)

    def signs(self) -> int:
        """Read unary signs; the result is how many of them are minus."""
        minus = 0
        while self.at("+", "-"):
            minus += self.advance().text == "-"
            self.count()
            self.sign_count += 1
        return minus

    def signed(self, node: Expression, minus: int, count: int, start: Token) -> Expression:
        if not count:
            return node
        self.need(node, "number", start)
        inner = node.evaluate
        evaluate = (lambda e: -inner(e)) if minus % 2 else inner
        return Expression("number", evaluate, node.cost + count, node.depth + 1)

    def unary(self) -> Expression:
        before = self.sign_count
        minus = self.signs()
        count = self.sign_count - before
        start = self.token
        return self.signed(self.power(), minus, count, start)

    def power(self) -> Expression:
        # `^` is right associative, so the operands are collected and combined from the right.
        operands: list[tuple[Expression, int, int, Token]] = []
        minus = count = 0
        while True:
            start = self.token
            operands.append((self.primary(), minus, count, start))
            if not self.at("^"):
                break
            self.advance()
            self.count()
            before = self.sign_count
            minus = self.signs()
            count = self.sign_count - before
        node, minus, count, start = operands.pop()
        while operands:
            exponent = self.need(self.signed(node, minus, count, start), "number", start)
            node, minus, count, start = operands.pop()
            node = _binary("number", _power, self.need(node, "number", start), exponent)
        return node

    def primary(self) -> Expression:
        token = self.advance()
        if token.kind == "number":
            self.count()
            value = float(token.text)
            if not math.isfinite(value):
                raise self.fail("The number is too large", token)
            return _constant(value)
        if token.kind == "name" and token.text not in {"and", "or", "not"}:
            if self.at("(") and not (self.learner and self.is_value(token.text)):
                return self.call(token)
            return self.name(token)
        if token.text == "(":
            self.enter(token)
            node = self.expression()
            self.leave()
            return node
        self.next -= 1
        found = repr(token.text) if token.text else "the end"
        raise self.fail(f"Expected a value but found {found}", token)

    def enter(self, token: Token) -> None:
        self.open += 1
        if self.open > MAXIMUM_PARENTHESES:
            raise ExpressionError(
                f"More than {MAXIMUM_PARENTHESES} open parentheses", token.position, limit=True
            )

    def leave(self) -> None:
        self.expect(")")
        self.open -= 1

    def is_value(self, name: str) -> bool:
        return name in CONSTANTS or isinstance(self.scope.symbols.get(name), Value)

    def lookup(self, token: Token) -> Symbol | None:
        symbol = self.scope.symbols.get(token.text)
        if symbol is not None and self.outer.get(token.text) is symbol:
            self.uses.add(token.text)
        return symbol

    def name(self, token: Token) -> Expression:
        self.count()
        name = token.text
        if name in CONSTANTS:
            return _constant(CONSTANTS[name])
        symbol = self.lookup(token)
        if isinstance(symbol, Value):
            slot = symbol.slot
            return Expression(symbol.type, lambda e: e[slot], 1)
        if isinstance(symbol, Function) or name in RESERVED:
            raise self.fail(f"{name!r} is a function and needs arguments", token)
        if isinstance(symbol, Dataset):
            raise self.fail(f"{name!r} is a dataset, not a value", token)
        raise self.fail(f"Unknown name {name!r}", token)

    def call(self, token: Token) -> Expression:
        name = token.text
        self.count()
        self.enter(self.expect("("))
        if name in {"sum", "product"}:
            node = self.loop(name)
        elif name in {"count", "cell"}:
            node = self.dataset(name)
        else:
            node = self.function(token)
        self.leave()
        return node

    def arguments(self) -> list[tuple[Expression, Token]]:
        found = []
        while True:
            start = self.token
            found.append((self.expression(), start))
            if not self.at(","):
                return found
            self.advance()

    def function(self, token: Token) -> Expression:
        name = token.text
        symbol = self.lookup(token)
        known = isinstance(symbol, Function) or name in FUNCTIONS or name in EXTREMES
        if not known and name != "if":
            if name == "log":
                raise self.fail("'log' is not defined; use 'ln' or 'log10'", token)
            what = "not a function" if name in self.scope.symbols else "an unknown function"
            raise self.fail(f"{name!r} is {what}", token)
        if self.at(")"):
            raise self.fail(f"{name!r} needs arguments")
        arguments = self.arguments()

        def check_count(expected: int) -> None:
            if len(arguments) != expected:
                raise self.fail(f"{name!r} takes {expected} arguments, not {len(arguments)}", token)

        if name == "if":
            check_count(3)
            condition, chosen, other = arguments
            self.need(condition[0], "boolean", condition[1])
            self.need(other[0], chosen[0].type, other[1])
            return _choose(condition[0], chosen[0], other[0])
        nodes = [self.need(node, "number", start) for node, start in arguments]
        if isinstance(symbol, Function):
            check_count(len(symbol.arguments))
            return _call_author(symbol, nodes)
        if name in EXTREMES:
            if len(nodes) < 2:
                raise self.fail(f"{name!r} takes two or more arguments", token)
            return _call_extreme(EXTREMES[name], nodes)
        count, function = FUNCTIONS[name]
        check_count(count)
        return _call(function, nodes)

    def loop(self, form: str) -> Expression:
        index = self.advance()
        if index.kind != "name" or not valid_name(index.text):
            raise self.fail("The index must be a name that is not reserved", index)
        self.expect(",")
        start = self.token
        first = self.need(self.expression(), "number", start)
        self.expect(",")
        start = self.token
        last = self.need(self.expression(), "number", start)
        self.expect(",")
        outer = self.scope
        self.scope = outer.inner([index.text])
        slot = self.scope.slot(index.text)
        start = self.token
        body = self.need(self.expression(), "number", start)
        self.scope = outer
        return _loop(form, slot, first, last, body)

    def dataset(self, form: str) -> Expression:
        token = self.advance()
        dataset = self.lookup(token) if token.kind == "name" else None
        if not isinstance(dataset, Dataset):
            raise self.fail(f"Expected the name of a dataset but found {token.text!r}", token)
        if form == "count":
            return Expression("number", lambda e: float(len(dataset.rows)), 1)
        self.expect(",")
        column = self.advance()
        if column.kind != "name" or column.text not in dataset.columns:
            raise self.fail(f"Dataset {dataset.id!r} has no column {column.text!r}", column)
        self.expect(",")
        start = self.token
        row = self.need(self.expression(), "number", start)
        return _cell(dataset, dataset.columns.index(column.text), row)


# Closures


def _finite(value: float) -> float:
    return value if -LARGEST <= value <= LARGEST else UNDEFINED


def _constant(value: Any) -> Expression:
    kind: Type = "boolean" if isinstance(value, bool) else "number"
    return Expression(kind, lambda e: value, 1)


def _add(a: Evaluate, b: Evaluate) -> Evaluate:
    def evaluate(e: Environment) -> float:
        value = a(e) + b(e)
        return value if -LARGEST <= value <= LARGEST else UNDEFINED

    return evaluate


def _subtract(a: Evaluate, b: Evaluate) -> Evaluate:
    def evaluate(e: Environment) -> float:
        value = a(e) - b(e)
        return value if -LARGEST <= value <= LARGEST else UNDEFINED

    return evaluate


def _multiply(a: Evaluate, b: Evaluate) -> Evaluate:
    def evaluate(e: Environment) -> float:
        value = a(e) * b(e)
        return value if -LARGEST <= value <= LARGEST else UNDEFINED

    return evaluate


def _divide(a: Evaluate, b: Evaluate) -> Evaluate:
    def evaluate(e: Environment) -> float:
        dividend = a(e)
        divisor = b(e)
        if divisor == 0:
            return UNDEFINED
        value = dividend / divisor
        return value if -LARGEST <= value <= LARGEST else UNDEFINED

    return evaluate


def _power(a: Evaluate, b: Evaluate) -> Evaluate:
    def evaluate(e: Environment) -> float:
        base = a(e)
        exponent = b(e)
        if base != base or exponent != exponent:  # IEEE pow(NaN, 0) is 1
            return UNDEFINED
        try:
            return math.pow(base, exponent)
        except (ValueError, OverflowError):
            return UNDEFINED

    return evaluate


ARITHMETIC = {"+": _add, "-": _subtract, "*": _multiply, "/": _divide}

# Comparisons with NaN are false in Python too, except `!=`.
COMPARISONS: dict[str, Callable[[Evaluate, Evaluate], Evaluate]] = {
    "<": lambda a, b: lambda e: a(e) < b(e),
    "<=": lambda a, b: lambda e: a(e) <= b(e),
    ">": lambda a, b: lambda e: a(e) > b(e),
    ">=": lambda a, b: lambda e: a(e) >= b(e),
    "==": lambda a, b: lambda e: a(e) == b(e),
    "!=": lambda a, b: lambda e: abs(a(e) - b(e)) > 0,
}


def _binary(
    kind: Type,
    build: Callable[[Evaluate, Evaluate], Evaluate],
    left: Expression,
    right: Expression,
) -> Expression:
    return Expression(
        kind,
        build(left.evaluate, right.evaluate),
        1 + left.cost + right.cost,
        1 + max(left.depth, right.depth),
    )


def _charged(node: Expression) -> Evaluate:
    """Evaluate a part that is not always needed, and charge for it only then."""
    inner = node.evaluate
    cost = node.cost

    def evaluate(e: Environment) -> Any:
        e[OPERATIONS] -= cost
        if e[OPERATIONS] < 0:
            raise _BudgetExceeded
        return inner(e)

    return evaluate


def _logic(word: str, left: Expression, right: Expression) -> Expression:
    a = left.evaluate
    b = _charged(right)
    evaluate: Evaluate = (lambda e: a(e) and b(e)) if word == "and" else (lambda e: a(e) or b(e))
    return Expression("boolean", evaluate, 1 + left.cost, 2 + max(left.depth, right.depth))


def _not(node: Expression) -> Expression:
    inner = node.evaluate
    return Expression("boolean", lambda e: not inner(e), 1 + node.cost, 1 + node.depth)


def _choose(condition: Expression, chosen: Expression, other: Expression) -> Expression:
    test = condition.evaluate
    a = _charged(chosen)
    b = _charged(other)
    return Expression(
        chosen.type,
        lambda e: a(e) if test(e) else b(e),
        1 + condition.cost,
        2 + max(condition.depth, chosen.depth, other.depth),
    )


def _many(evaluate: Evaluate, nodes: Sequence[Expression]) -> Expression:
    return Expression(
        "number",
        evaluate,
        1 + sum(node.cost for node in nodes),
        2 + max(node.depth for node in nodes),
    )


def _call(function: Callable[..., float], nodes: Sequence[Expression]) -> Expression:
    evaluates = [node.evaluate for node in nodes]
    if len(evaluates) == 1:
        only = evaluates[0]

        def evaluate(e: Environment) -> float:
            value = only(e)
            try:
                value = function(value)
            except (ValueError, ArithmeticError):
                return UNDEFINED
            return value if -LARGEST <= value <= LARGEST else UNDEFINED

        return _many(evaluate, nodes)

    def evaluate_many(e: Environment) -> float:
        values = []
        for item in evaluates:
            values.append(item(e))
        try:
            return _finite(function(*values))
        except (ValueError, ArithmeticError):
            return UNDEFINED

    return _many(evaluate_many, nodes)


def _call_extreme(function: Callable[..., float], nodes: Sequence[Expression]) -> Expression:
    evaluates = [node.evaluate for node in nodes]

    def evaluate(e: Environment) -> float:
        best = evaluates[0](e)
        for item in evaluates[1:]:
            value = item(e)
            best = function(best, value) if value == value and best == best else UNDEFINED
        return float(best)

    return _many(evaluate, nodes)


def _call_author(function: Function, nodes: Sequence[Expression]) -> Expression:
    evaluates = [node.evaluate for node in nodes]
    slots = function.arguments
    body = function.body.evaluate

    def evaluate(e: Environment) -> Any:
        # All arguments first: evaluating one may use the same function.
        values = []
        for item in evaluates:
            values.append(item(e))
        for slot, value in zip(slots, values, strict=True):
            e[slot] = value
        return body(e)

    return Expression(
        function.body.type,
        evaluate,
        1 + function.body.cost + sum(node.cost for node in nodes),
        1 + max(function.body.depth, *(node.depth for node in nodes)),
    )


def whole_number(value: float) -> int | None:
    """The integer that `value` is, or None (Section 27.5, bounds of `sum`)."""
    if not -LARGEST_EXACT_INTEGER <= value <= LARGEST_EXACT_INTEGER or value != math.floor(value):
        return None
    return int(value)


def _loop(
    form: str, slot: int, first: Expression, last: Expression, body: Expression
) -> Expression:
    first_evaluate, last_evaluate, term = first.evaluate, last.evaluate, body.evaluate
    cost = body.cost
    add = form == "sum"

    def evaluate(e: Environment) -> float:
        low = whole_number(first_evaluate(e))
        high = whole_number(last_evaluate(e))
        if low is None or high is None:
            return UNDEFINED
        if high - low >= MAXIMUM_TERMS:
            e[LIMIT_REACHED] = True
            return UNDEFINED
        if high < low:
            return 0.0 if add else 1.0
        e[OPERATIONS] -= cost * (high - low + 1)
        if e[OPERATIONS] < 0:
            raise _BudgetExceeded
        total = 0.0 if add else 1.0
        for index in range(low, high + 1):
            e[slot] = float(index)
            if add:
                total += term(e)
            else:
                total *= term(e)
        # Infinity and NaN persist, so one test at the end is enough.
        return _finite(total)

    return Expression(
        "number",
        evaluate,
        1 + first.cost + last.cost,
        1 + max(first.depth, last.depth, body.depth),
    )


def _cell(dataset: Dataset, column: int, row: Expression) -> Expression:
    number = row.evaluate

    def evaluate(e: Environment) -> float:
        index = whole_number(number(e))
        if index is None or not 1 <= index <= len(dataset.rows):
            return UNDEFINED
        return dataset.rows[index - 1][column]

    return Expression("number", evaluate, 1 + row.cost, 1 + row.depth)


# Public functions


@contextmanager
def _frames(count: int) -> Iterator[None]:
    """Allow `count` more nested Python calls.

    Calls between Python functions use no C stack since Python 3.11, and `count` is bounded by
    the limits of the language, so this is safe.
    """
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(limit + count)
    try:
        yield
    finally:
        sys.setrecursionlimit(limit)


def read_expression(
    source: Any, scope: Scope, expected: Type | None = "number", *, learner: bool = False
) -> Expression:
    """Read an authored expression, or a YAML number or boolean in its place.

    With `learner`, read what a learner typed (Section 27.8). Raises `ExpressionError`.
    """
    if isinstance(source, bool):
        node = _constant(source)
    elif isinstance(source, (int, float)):
        node = _constant(float(source))
    elif isinstance(source, str):
        if len(source) > MAXIMUM_CHARACTERS:
            raise ExpressionError(f"More than {MAXIMUM_CHARACTERS} characters", limit=True)
        if learner:
            source = source.translate(LEARNER_CHARACTERS)
        if source.count("(") <= 20:
            node = _Reader(source, scope, learner).whole()
        else:
            with _frames(20 * MAXIMUM_PARENTHESES):
                node = _Reader(source, scope, learner).whole()
    else:
        raise ExpressionError("An expression is a string, a number, or a boolean")
    if expected is not None and node.type != expected:
        raise ExpressionError(f"The expression is a {node.type}, not a {expected}")
    return node


def declare_function(scope: Scope, name: str, arguments: Sequence[str], source: Any) -> Expression:
    """Read the body of an author-defined function and add the function to `scope`."""
    inner = scope.inner(arguments)
    body = read_expression(source, inner, None)
    outer_uses = frozenset(use for use in body.uses if use not in arguments)
    body = replace(body, uses=outer_uses)
    scope.symbols[name] = Function(tuple(inner.slot(argument) for argument in arguments), body)
    return body


def evaluate(expression: Expression, environment: Environment) -> Any:
    """The value of an expression: a boolean, or a float where NaN stands for undefined.

    Sets `environment[LIMIT_REACHED]` when a limit made a part undefined. An expression that
    uses up its budget is undefined; a boolean one is then false.
    """
    environment[OPERATIONS] = MAXIMUM_OPERATIONS - expression.cost
    if environment[OPERATIONS] >= 0:
        try:
            if expression.depth < 200:
                return expression.evaluate(environment)
            with _frames(3 * expression.depth):
                return expression.evaluate(environment)
        except _BudgetExceeded:
            pass
    environment[LIMIT_REACHED] = True
    return UNDEFINED if expression.type == "number" else False
