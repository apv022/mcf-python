"""Figures of MCF 1.2: datasets, models, and evaluation (Sections 28 to 30).

`figure_check.build_figure` validates the authored mapping and builds a `Figure`. A figure has
one set of environment slots; `Figure.at` fills them for given parameter values and a time.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, TypeAlias

from .expression import (
    LIMIT_REACHED,
    MAXIMUM_OPERATIONS,
    OPERATIONS,
    UNDEFINED,
    Dataset,
    Environment,
    Expression,
    Scope,
    evaluate,
    round_half_away,
    whole_number,
)

MAXIMUM_CSV_BYTES = 4_194_304
MAXIMUM_DATASET_ROWS = 10_000
MAXIMUM_COPIES = 500
MAXIMUM_VIEW_COPIES = 2_000
MAXIMUM_STEPS = 20_000
MAXIMUM_RUN_OPERATIONS = 10_000_000

Tree: TypeAlias = Any
"""An expression, or a list or mapping of trees, in the shape of the authored field."""


# Datasets


class DatasetError(Exception):
    pass


CSV_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")


def read_csv(content: bytes, columns: Sequence[str]) -> list[list[float]]:
    """The declared columns of a CSV file under the profile of Section 28.5."""
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as error:
        raise DatasetError("The file is not UTF-8.") from error
    if text.startswith("\ufeff"):
        raise DatasetError("The file starts with a byte-order mark.")
    if '"' in text:
        raise DatasetError("Quotes are not allowed.")
    text = text.replace("\r\n", "\n")
    if "\r" in text:
        raise DatasetError("Lines must end in LF or CRLF.")
    lines = text.split("\n")
    while lines and not lines[-1].strip(" \t"):
        lines.pop()
    if not lines:
        raise DatasetError("The file has no header.")
    header = [name.strip(" \t") for name in lines[0].split(",")]
    for column in columns:
        if header.count(column) != 1:
            raise DatasetError(f"Column {column!r} occurs {header.count(column)} times.")
    places = [header.index(column) for column in columns]
    rows = []
    for number, line in enumerate(lines[1:], start=2):
        fields = line.split(",")
        if len(fields) != len(header):
            raise DatasetError(f"Line {number} has {len(fields)} fields, not {len(header)}.")
        row = []
        for place in places:
            entry = fields[place].strip(" \t")
            if not entry:
                row.append(UNDEFINED)
                continue
            value = float(entry) if CSV_NUMBER.fullmatch(entry) else UNDEFINED
            if not math.isfinite(value):
                raise DatasetError(f"Line {number}: {entry[:40]!r} is not a finite number.")
            row.append(value)
        rows.append(row)
    return rows


# Structure


@dataclass(slots=True)
class Definition:
    id: str
    slot: int
    expression: Expression


@dataclass(slots=True)
class State:
    id: str
    slot: int
    initial: Expression
    change: Expression
    """`rate` of a continuous model, `next` of a discrete one."""


@dataclass(slots=True)
class Model:
    time_slot: int
    step: float
    steps: int
    cursor: int
    discrete: bool
    states: list[State]
    stop: Expression | None


@dataclass(slots=True)
class Observation:
    label: str
    unit: str | None
    expression: Expression


@dataclass(slots=True)
class Repeat:
    slot: int
    first: Expression
    last: Expression


@dataclass(slots=True)
class Mark:
    """A mark, a circuit component, or the row of a `table` view."""

    data: dict[str, Any]
    fields: dict[str, Tree]
    """Expressions that see the names of Section 28.4 and the repeat index."""
    samples: dict[str, Tree] = field(default_factory=dict)
    """Expressions that also see the variables of the mark."""
    variables: dict[str, int] = field(default_factory=dict)
    when: Expression | None = None
    repeat: Repeat | None = None
    dataset: Dataset | None = None


@dataclass(slots=True)
class Run:
    status: str
    """`complete`, `stopped`, `undefined`, or `limit`; the last has no points."""
    times: list[float]
    states: list[list[float]]
    operations: int = 0


class _RunBudgetExceeded(Exception):
    pass


def is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def settable(parameter: Mapping[str, Any], value: Any) -> bool:
    """Whether a control can reach an authored value (Section 28.2)."""
    if not accepts(parameter, value):
        return False
    if parameter.get("type", "number") != "number":
        return True
    low, high = float(parameter["minimum"]), float(parameter["maximum"])
    step = float(parameter.get("step", (high - low) / 100))
    nearest = low + max(0.0, round_half_away((value - low) / step)) * step
    candidates = [float(parameter["value"]), high]
    if nearest < high:
        candidates.append(nearest)
    return any(abs(value - candidate) <= 1e-9 * (high - low) for candidate in candidates)


def accepts(parameter: Mapping[str, Any], value: Any) -> bool:
    """Whether a value has the right type and range for a parameter."""
    kind = parameter.get("type", "number")
    if kind == "boolean":
        return isinstance(value, bool)
    if not is_number(value):
        return False
    if kind == "choice":
        return any(choice["value"] == value for choice in parameter["choices"])
    return bool(parameter["minimum"] <= value <= parameter["maximum"])


@dataclass(slots=True)
class Figure:
    data: dict[str, Any]
    scope: Scope
    """What observations see: every name of the figure."""
    parameters: dict[str, dict[str, Any]]
    datasets: dict[str, Dataset]
    constant_definitions: list[Definition]
    timed_definitions: list[Definition]
    model: Model | None
    observations: list[Observation]
    views: list[list[Mark]]
    """For each view, its marks, circuit components, or one table row; otherwise empty."""

    @property
    def id(self) -> str:
        return str(self.data["id"])

    def at(
        self,
        values: Mapping[str, Any] | None = None,
        *,
        cursor: int | None = None,
        end: bool = False,
    ) -> Moment:
        """The figure with some parameters changed, at the authored or a given cursor.

        `cursor` is a point number. `end` asks for the end state (Section 30.4).
        """
        environment = self.scope.slots.environment()
        for name, parameter in self.parameters.items():
            value = (values or {}).get(name, parameter["value"])
            environment[self.scope.slot(name)] = value if isinstance(value, bool) else float(value)
        for definition in self.constant_definitions:
            environment[definition.slot] = evaluate(definition.expression, environment)
        moment = Moment(self, environment)
        if self.model is not None:
            moment.run = self._run(self.model, environment)
            last = len(moment.run.times) - 1
            wanted = self.model.cursor if cursor is None else cursor
            moment.move(last if end else min(wanted, last))
        return moment

    def _place(
        self,
        model: Model,
        environment: Environment,
        time: float,
        y: list[float],
        value: Callable[[Expression], Any],
    ) -> None:
        environment[model.time_slot] = time
        for state, number in zip(model.states, y, strict=True):
            environment[state.slot] = number
        for definition in self.timed_definitions:
            environment[definition.slot] = value(definition.expression)

    def _run(self, model: Model, environment: Environment) -> Run:
        spent = 0
        h = model.step
        changes = [state.change for state in model.states]

        def value(expression: Expression) -> Any:
            nonlocal spent
            result = evaluate(expression, environment)
            spent += MAXIMUM_OPERATIONS - environment[OPERATIONS]
            if spent > MAXIMUM_RUN_OPERATIONS:
                raise _RunBudgetExceeded
            return result

        def place(time: float, y: list[float]) -> None:
            self._place(model, environment, time, y, value)

        def slope(time: float, y: list[float]) -> list[float]:
            if not all(map(math.isfinite, y)):
                return [UNDEFINED] * len(y)
            place(time, y)
            return [value(change) for change in changes]

        def moved(y: list[float], factor: float, k: list[float]) -> list[float]:
            return [a + factor * b for a, b in zip(y, k, strict=True)]

        def runge_kutta(time: float, y: list[float]) -> list[float]:
            k1 = [value(change) for change in changes]
            k2 = slope(time + h / 2, moved(y, h / 2, k1))
            k3 = slope(time + h / 2, moved(y, h / 2, k2))
            k4 = slope(time + h, moved(y, h, k3))
            if not all(map(math.isfinite, k4)):
                return [UNDEFINED] * len(y)
            return [
                a + (h / 6) * (b + 2 * c + 2 * d + e)
                for a, b, c, d, e in zip(y, k1, k2, k3, k4, strict=True)
            ]

        times: list[float] = []
        points: list[list[float]] = []
        y = [evaluate(state.initial, environment) for state in model.states]
        try:
            while all(map(math.isfinite, y)):
                n = len(times)
                time = n * h
                times.append(time)
                points.append(y)
                place(time, y)
                if model.stop is not None and value(model.stop):
                    return Run("stopped", times, points, spent)
                if n == model.steps:
                    return Run("complete", times, points, spent)
                if model.discrete:
                    y = [value(change) for change in changes]
                else:
                    y = runge_kutta(time, y)
        except _RunBudgetExceeded:
            environment[LIMIT_REACHED] = True
            return Run("limit", [], [], spent)
        return Run("undefined", times, points, spent)


@dataclass(slots=True)
class Moment:
    """A figure with definite parameter values at a definite time."""

    figure: Figure
    environment: Environment
    run: Run | None = None
    cursor: int = -1

    @property
    def limit_reached(self) -> bool:
        return bool(self.environment[LIMIT_REACHED])

    def move(self, point: int) -> None:
        model = self.figure.model
        assert model is not None and self.run is not None
        self.cursor = point
        if point < 0:
            time, y = UNDEFINED, [UNDEFINED] * len(model.states)
        else:
            time, y = self.run.times[point], self.run.states[point]
        self.figure._place(model, self.environment, time, y, self.value)

    def value(self, tree: Tree) -> Any:
        """The value of an expression, or of each expression of a field."""
        if isinstance(tree, Expression):
            return evaluate(tree, self.environment)
        if isinstance(tree, list):
            return [self.value(item) for item in tree]
        return {key: self.value(item) for key, item in tree.items()}

    def repeat_range(self, repeat: Repeat) -> range | None:
        """The index values of a repeat, or None where nothing is drawn."""
        first = whole_number(self.value(repeat.first))
        last = whole_number(self.value(repeat.last))
        return None if first is None or last is None else range(first, last + 1)

    def copies(self, mark: Mark) -> Iterator[int | None]:
        """Set up each copy of a mark that exists, and yield its index."""
        indices: Sequence[int | None] = [None]
        if mark.repeat is not None:
            found = self.repeat_range(mark.repeat)
            if found is None or len(found) > MAXIMUM_COPIES:
                self.environment[LIMIT_REACHED] |= found is not None
                return
            indices = found
        for index in indices:
            if mark.repeat is not None and index is not None:
                self.environment[mark.repeat.slot] = float(index)
            if mark.when is None or self.value(mark.when):
                yield index

    def sampled(self, mark: Mark, samples: Sequence[Mapping[str, float]]) -> dict[str, list[Any]]:
        """The fields that see the variables of the mark, once for each sample.

        A `data` mark has one sample per row and a `trajectory` one per point up to the
        cursor; for those, `samples` is not used.
        """
        result: dict[str, list[Any]] = {name: [] for name in mark.samples}

        def collect() -> None:
            for name, tree in mark.samples.items():
                result[name].append(self.value(tree))

        if mark.data.get("type") == "trajectory":
            cursor = self.cursor
            for point in range(cursor + 1):
                self.move(point)
                collect()
            self.move(cursor)
        elif mark.dataset is not None:
            slots = list(mark.variables.values())
            for row in mark.dataset.rows:
                for slot, value in zip(slots, row, strict=True):
                    self.environment[slot] = value
                collect()
        else:
            for sample in samples:
                for name, slot in mark.variables.items():
                    self.environment[slot] = float(sample[name])
                collect()
        return result
