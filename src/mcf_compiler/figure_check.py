"""Validation of figures in the stages of Section 37.1.

`build_figure` returns the faults of the first stage that finds any, or the `Figure`.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable
from itertools import pairwise
from typing import Any, NamedTuple

from jsonschema.exceptions import ValidationError  # type: ignore[import-untyped]

from .documents import EXTENSION_PATTERN
from .expression import (
    UNDEFINED,
    Dataset,
    Expression,
    ExpressionError,
    Scope,
    Type,
    Value,
    declare_function,
    evaluate,
    read_expression,
    round_half_away,
)
from .figure import (
    MAXIMUM_COPIES,
    MAXIMUM_CSV_BYTES,
    MAXIMUM_DATASET_ROWS,
    MAXIMUM_STEPS,
    MAXIMUM_VIEW_COPIES,
    DatasetError,
    Definition,
    Figure,
    Mark,
    Model,
    Observation,
    Repeat,
    State,
    Tree,
    accepts,
    read_csv,
)
from .package_files import FileError, PackageFiles
from .schema import error_message, schema_errors

VERSION = "1.2-rc.1"
FIELDS = "MCF_FIGURE_FIELDS_INVALID"
MODEL = "MCF_MODEL_INVALID"
DATASET = "MCF_DATASET_INVALID"
LIMIT = "MCF_FIGURE_LIMIT_EXCEEDED"
REFERENCE = "MCF_FIGURE_REFERENCE_UNRESOLVED"
EXPRESSION = "MCF_EXPRESSION_INVALID"
DUPLICATE = "MCF_ID_DUPLICATE"

PLANE_VIEWS = {"plot", "diagram"}
MARK_VIEWS = {*PLANE_VIEWS, "space"}
VIEW_TYPES = {*MARK_VIEWS, "flow", "timeline", "circuit", "table"}
PLANE_MARKS = {
    "function",
    "parametric",
    "area",
    "contour",
    "vector_field",
    "data",
    "trajectory",
    "point",
    "segment",
    "arrow",
    "line",
    "polyline",
    "polygon",
    "circle",
    "ellipse",
    "arc",
    "rectangle",
    "angle",
    "text",
    "image",
}
SPACE_MARKS = {
    "surface",
    "curve",
    "trajectory",
    "point",
    "segment",
    "arrow",
    "polygon",
    "text",
}

# Fields of a mark that see its variables. Every other expression sees Section 28.4 only.
SAMPLED_FIELDS: dict[str, tuple[str, ...]] = {
    "function": ("expression",),
    "area": ("expression", "to"),
    "parametric": ("x", "y"),
    "curve": ("x", "y", "z"),
    "contour": ("expression",),
    "surface": ("expression",),
    "vector_field": ("x", "y"),
    "data": ("x", "y"),
    "trajectory": ("x", "y", "z"),
}
EXPRESSION_FIELDS = (
    "x",
    "y",
    "z",
    "expression",
    "domain",
    "from",
    "to",
    "at",
    "through",
    "slope",
    "points",
    "center",
    "radius",
    "rx",
    "ry",
    "rotation",
    "start",
    "end",
    "vertex",
    "value",
)


class Fault(NamedTuple):
    code: str
    message: str


def repeated(values: Iterable[Any]) -> list[Any]:
    counts = Counter(value for value in values if value is not None)
    return [value for value, count in counts.items() if count > 1]


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _dicts(value: Any) -> list[dict[str, Any]]:
    return [item for item in _list(value) if isinstance(item, dict)]


def deepest(error: ValidationError) -> ValidationError:
    """The most telling error below a failed `oneOf` or `anyOf`."""
    while error.context:
        error = max(error.context, key=lambda item: len(item.absolute_path))
    return error


# Stage 2: types


def type_faults(data: dict[str, Any]) -> list[Fault]:
    faults = []
    for view in _dicts(data.get("views")):
        kind = view.get("type")
        if not isinstance(kind, str):
            continue  # a fault of shape
        if kind not in VIEW_TYPES:
            faults.append(Fault("MCF_FIGURE_VIEW_UNSUPPORTED", f"Unknown view type {kind!r}."))
            continue
        if kind not in MARK_VIEWS:
            continue
        known = SPACE_MARKS if kind == "space" else PLANE_MARKS
        for mark in _dicts(view.get("marks")):
            name = mark.get("type")
            if isinstance(name, str) and name not in known:
                message = f"A {kind} view has no mark of type {name!r}."
                faults.append(Fault("MCF_FIGURE_VIEW_UNSUPPORTED", message))
    return faults


# Stage 3: shape


MAXIMUM_TICKS = 100


def _tick_faults(view: dict[str, Any]) -> Iterable[Fault]:
    """The length of a list of ticks, or how often their spacing fits on the axis."""
    for name in ("x", "y"):
        axis = view.get(name)
        if not isinstance(axis, dict):
            continue
        ticks = axis.get("ticks")
        count = float(len(_list(ticks)))
        numbers = [ticks, axis.get("minimum"), axis.get("maximum")]
        if all(isinstance(n, int | float) and not isinstance(n, bool) for n in numbers):
            spacing, low, high = (float(n) for n in numbers if n is not None)
            count = (high - low) / spacing if spacing > 0 else 0
        if count > MAXIMUM_TICKS:
            yield Fault(LIMIT, f"Axis {name} has more than {MAXIMUM_TICKS} ticks.")


def _count_faults(data: dict[str, Any]) -> list[Fault]:
    faults = []

    def limit(owner: Any, key: str, maximum: int, where: str = "a figure") -> None:
        count = len(_list(owner.get(key))) if isinstance(owner, dict) else 0
        if count > maximum:
            message = f"{count} {key} in {where}; the limit is {maximum}."
            faults.append(Fault(LIMIT, message))

    limit(data, "parameters", 24)
    limit(data, "definitions", 64)
    limit(data, "datasets", 8)
    limit(data, "observations", 24)
    limit(data, "views", 8)
    limit(data.get("model"), "state", 24, "a model")
    for parameter in _dicts(data.get("parameters")):
        limit(parameter, "choices", 24, "a parameter")
    rows = 0
    for dataset in _dicts(data.get("datasets")):
        limit(dataset, "columns", 32, "a dataset")
        rows += len(_list(dataset.get("rows")))
    if rows > MAXIMUM_DATASET_ROWS:
        faults.append(Fault(LIMIT, f"The datasets have more than {MAXIMUM_DATASET_ROWS} rows."))
    for view in _dicts(data.get("views")):
        kind = view.get("type")
        if not isinstance(kind, str):
            continue
        if kind == "plot":
            faults.extend(_tick_faults(view))
        if kind in MARK_VIEWS:
            limit(view, "marks", 100, "a view")
            for mark in _dicts(view.get("marks")):
                if mark.get("type") in ("polyline", "polygon"):
                    limit(mark, "points", 200, "a mark")
        elif kind == "flow":
            limit(view, "nodes", 100, "a flow")
            limit(view, "edges", 200, "a flow")
        elif kind == "timeline":
            limit(view, "events", 200, "a timeline")
        elif kind == "circuit":
            limit(view, "components", 200, "a circuit")
        elif kind == "table":
            limit(view, "columns", 12, "a table view")
    return faults


Path = tuple[str | int, ...]
Sound = Callable[..., bool]


def _schema_faults(data: dict[str, Any]) -> list[tuple[Path, Fault]]:
    """The faults with the place in the figure to which each belongs."""
    faults = []
    for error in schema_errors(data, VERSION, "figure.schema.json"):
        place: Path = tuple(error.absolute_path)
        if error.validator == "pattern" and error.validator_value == EXTENSION_PATTERN:
            code = "MCF_EXTENSION_NAME_INVALID"
        else:
            code = {"model": MODEL, "datasets": DATASET}.get(str(place[0]) if place else "", FIELDS)
        faults.append((place, Fault(code, error_message(deepest(error)))))
    return faults


def _parameter_faults(parameter: dict[str, Any]) -> Iterable[str]:
    name = parameter["id"]
    kind = parameter.get("type", "number")
    if kind == "number":
        low, high = parameter["minimum"], parameter["maximum"]
        if not low < high:
            yield f"Parameter {name!r}: minimum must be below maximum."
        elif parameter.get("step", 0) > high - low:
            yield f"Parameter {name!r}: step is larger than the range."
        elif not accepts(parameter, parameter["value"]):
            yield f"Parameter {name!r}: value is outside the range."
    elif kind == "choice":
        if repeated(choice["value"] for choice in parameter["choices"]):
            yield f"Parameter {name!r}: two choices have the same value."
        elif not accepts(parameter, parameter["value"]):
            yield f"Parameter {name!r}: value is not one of the choices."


def _axis_faults(view: dict[str, Any], sound: Sound) -> Iterable[str]:
    for name in ("x", "y", "z"):
        axis = view.get(name)
        if not isinstance(axis, dict) or not sound(name):
            continue
        low, high = axis.get("minimum"), axis.get("maximum")  # missing if no axis belongs here
        if low is not None and high is not None and not low < high:
            yield f"Axis {name}: minimum must be below maximum."
    extent = view.get("extent") if view["type"] == "diagram" else None  # unknown elsewhere
    for name in ("x", "y"):
        if isinstance(extent, dict) and name in extent and sound("extent", name):
            low, high = extent[name]
            if not low < high:
                yield f"Extent {name}: the first number must be below the second."


def _mark_faults(
    mark: dict[str, Any], view: dict[str, Any], data: dict[str, Any], names: dict[str, Any]
) -> Iterable[str]:
    kind = mark["type"]
    if kind == "trajectory" and "model" not in data:
        yield "A trajectory needs a model."
    if kind == "contour":
        levels = mark["levels"]
        if any(a >= b for a, b in pairwise(levels)):
            yield "The levels of a contour must increase."
    if kind in {"contour", "vector_field"} and any(
        isinstance(view.get(axis), dict) and view[axis].get("scale") == "log" for axis in ("x", "y")
    ):
        yield f"A {kind} needs linear axes."
    index = mark.get("repeat", {}).get("index")
    for axis in mark.get("drag", []):
        coordinate = mark[axis]
        name = coordinate.strip(" \t\r\n") if isinstance(coordinate, str) else None
        if name is None or name == index or names.get(name) != "number":
            yield f"The dragged coordinate {axis} must be the bare name of a number parameter."


def _view_faults(
    view: dict[str, Any], data: dict[str, Any], names: dict[str, Any], sound: Sound
) -> Iterable[str]:
    kind = view.get("type")
    if not isinstance(kind, str):
        return
    if kind in MARK_VIEWS:
        yield from _axis_faults(view, sound)
        for index, mark in enumerate(_list(view.get("marks"))):
            if sound("marks", index):
                yield from _mark_faults(mark, view, data, names)
    elif kind == "timeline":
        for index, event in enumerate(_list(view.get("events"))):
            if not sound("events", index) or "range" not in event:
                continue
            if not event["range"]["from"] < event["range"]["to"]:
                yield f"Event {event['id']!r}: the range must run from earlier to later."
    elif kind == "circuit":
        for index, component in enumerate(_list(view.get("components"))):
            if sound("components", index) and "from" in component:
                pairs = zip(component["from"], component["to"], strict=True)
                if sum(a != b for a, b in pairs) != 1:
                    yield f"The ends of a {component['type']} must differ in one coordinate."


def _model_faults(model: dict[str, Any], sound: Sound) -> Iterable[Fault]:
    if sound("time") and "time" in model:
        end, step = model["time"]["end"], model["time"]["step"]
        if end / step > MAXIMUM_STEPS + 0.5:
            yield Fault(LIMIT, f"The run has more than {MAXIMUM_STEPS} steps.")
        else:
            steps = round_half_away(end / step)
            if steps < 1 or abs(steps * step - end) > 1e-9 * end:
                yield Fault(MODEL, "time.end must be a multiple of time.step.")
        if model["time"].get("cursor", 0) > end:
            yield Fault(MODEL, "time.cursor must not be after time.end.")
    if any(state.get("id") == "t" for state in _dicts(model.get("state"))):
        yield Fault(MODEL, "A state cannot be named t, which is the model time.")


def _names(data: dict[str, Any]) -> dict[str, Any]:
    """The declared names, each with its kind or the type of its parameter."""
    names: dict[str, Any] = {}
    for parameter in _dicts(data.get("parameters")):
        names[str(parameter.get("id"))] = parameter.get("type", "number")
    for key in ("definitions", "datasets"):
        names.update({str(item.get("id")): key for item in _dicts(data.get(key))})
    model = data.get("model")
    if isinstance(model, dict):
        names["t"] = "time"
        names.update({str(state.get("id")): "state" for state in _dicts(model.get("state"))})
    return names


def shape_faults(data: dict[str, Any]) -> list[Fault]:
    faults = _count_faults(data)
    found = _schema_faults(data)
    faults.extend(fault for _, fault in found)
    places = [place for place, _ in found]

    def within(*start: str | int) -> Sound:
        """Whether a part, given by its path from `start`, has the form of its schema.

        The rules below look only at such parts: a fault inside one was reported already.
        """

        def sound(*rest: str | int) -> bool:
            path = start + rest
            return not any(place[: len(path)] == path for place in places)

        return sound

    names = _names(data)
    for index, parameter in enumerate(_list(data.get("parameters"))):
        if within("parameters", index)():
            faults.extend(Fault(FIELDS, message) for message in _parameter_faults(parameter))
    model = data.get("model")
    if "model" in data:
        if isinstance(model, dict):
            faults.extend(_model_faults(model, within("model")))
        for key, code in (("parameters", FIELDS), ("definitions", FIELDS), ("datasets", DATASET)):
            if any(item.get("id") == "t" for item in _dicts(data.get(key))):
                faults.append(Fault(code, "t is the model time and cannot be declared."))
    for dataset in _dicts(data.get("datasets")):
        width = len(_list(dataset.get("columns")))
        if any(isinstance(r, list) and len(r) != width for r in _list(dataset.get("rows"))):
            message = f"Dataset {dataset.get('id')!r}: every row needs {width} entries."
            faults.append(Fault(DATASET, message))
    for index, view in enumerate(_list(data.get("views"))):
        if isinstance(view, dict):
            messages = _view_faults(view, data, names, within("views", index))
            faults.extend(Fault(FIELDS, message) for message in messages)
    fallback = data.get("fallback")
    table = fallback.get("table") if isinstance(fallback, dict) else None
    if isinstance(table, dict):
        width = len(_list(table.get("columns")))
        if any(isinstance(row, list) and len(row) != width for row in _list(table.get("rows"))):
            message = "Every row of the fallback table needs one entry per column."
            faults.append(Fault(FIELDS, message))
    return faults


# Stage 4: identity, files, and references


def _identity_faults(data: dict[str, Any]) -> Iterable[Fault]:
    def ids(items: Iterable[dict[str, Any]], where: str) -> Iterable[Fault]:
        for name in repeated(item.get("id") for item in items):
            yield Fault(DUPLICATE, f"{name!r} is declared more than once in {where}.")

    names = [
        *data.get("parameters", []),
        *data.get("definitions", []),
        *data.get("datasets", []),
        *data.get("model", {}).get("state", []),
    ]
    yield from ids(names, "the figure")
    yield from ids(data["views"], "the views")
    for view in data["views"]:
        for key in ("marks", "nodes", "events", "components"):
            yield from ids(view.get(key, []), f"the {key} of a view")


def _load_datasets(data: dict[str, Any], files: PackageFiles, faults: list[Fault]) -> list[Dataset]:
    datasets = []
    count = 0
    for item in data.get("datasets", []):
        dataset = Dataset(item["id"], item["columns"])
        datasets.append(dataset)
        if "rows" in item:
            dataset.rows = [
                [UNDEFINED if entry is None else float(entry) for entry in row]
                for row in item["rows"]
            ]
        else:
            try:
                path = files.target(item["source"])
                if path.stat().st_size > MAXIMUM_CSV_BYTES:
                    message = f"{item['source']} is larger than {MAXIMUM_CSV_BYTES} bytes."
                    faults.append(Fault(LIMIT, message))
                    continue
                dataset.rows = read_csv(path.read_bytes(), item["columns"])
            except FileError as error:
                faults.append(Fault(error.code, str(error)))
            except (OSError, DatasetError) as error:
                faults.append(Fault(DATASET, f"{item['source']}: {error}"))
        count += len(dataset.rows)
    if count > MAXIMUM_DATASET_ROWS:
        faults.append(Fault(LIMIT, f"The datasets have more than {MAXIMUM_DATASET_ROWS} rows."))
    return datasets


def _reference_faults(data: dict[str, Any], files: PackageFiles) -> Iterable[Fault]:
    images = [data.get("fallback", {}).get("image")]
    datasets = {dataset["id"] for dataset in data.get("datasets", [])}
    for view in data["views"]:
        for mark in view.get("marks", []):
            if mark["type"] == "image":
                images.append(mark["source"])
            if mark["type"] == "data" and mark["dataset"] not in datasets:
                yield Fault(REFERENCE, f"There is no dataset {mark['dataset']!r}.")
        nodes = {node["id"] for node in view.get("nodes", [])}
        for edge in view.get("edges", []):
            for end in ("from", "to"):
                if edge[end] not in nodes:
                    yield Fault(REFERENCE, f"An edge names the unknown node {edge[end]!r}.")
    for image in images:
        if image is not None:
            try:
                files.target(image)
            except FileError as error:
                yield Fault(error.code, str(error))


# Stage 5: expressions


class _Expressions:
    """Reads the expressions of a figure and collects their faults."""

    def __init__(self, data: dict[str, Any], datasets: list[Dataset]) -> None:
        self.data = data
        self.faults: list[Fault] = []
        self.scope = Scope()
        for parameter in data.get("parameters", []):
            kind: Type = "boolean" if parameter.get("type") == "boolean" else "number"
            self.scope.declare(parameter["id"], kind)
        for dataset in datasets:
            self.scope.symbols[dataset.id] = dataset
        self.timed: set[str] = set()
        if "model" in data:
            for name in ("t", *(state["id"] for state in data["model"]["state"])):
                self.scope.declare(name)
                self.timed.add(name)
        self.constant_definitions: list[Definition] = []
        self.timed_definitions: list[Definition] = []
        self.broken: set[str] = set()
        """Definitions with faults, so that their uses are not reported again."""

    def fault(self, where: str, error: ExpressionError) -> None:
        self.faults.append(Fault(LIMIT if error.limit else EXPRESSION, f"{where}: {error}"))

    def read(
        self, source: Any, scope: Scope, where: str, expected: Type | None = "number"
    ) -> Expression:
        try:
            return read_expression(source, scope, expected)
        except ExpressionError as error:
            self.fault(where, error)
            return read_expression(0, scope)

    def tree(self, value: Any, scope: Scope, where: str) -> Tree:
        if isinstance(value, list):
            return [self.tree(item, scope, where) for item in value]
        if isinstance(value, dict):
            return {key: self.tree(item, scope, where) for key, item in value.items()}
        return self.read(value, scope, where)

    def definitions(self) -> None:
        for item in self.data.get("definitions", []):
            name = item["id"]
            arguments = item.get("arguments")
            try:
                if arguments:
                    body = declare_function(self.scope, name, arguments, item["expression"])
                else:
                    body = read_expression(item["expression"], self.scope, None)
                    slot = self.scope.declare(name, body.type)
                    timed = bool(body.uses & self.timed)
                    target = self.timed_definitions if timed else self.constant_definitions
                    target.append(Definition(name, slot, body))
                if body.uses & self.timed:
                    self.timed.add(name)
            except ExpressionError as error:
                self.fault(f"Definition {name!r}", error)
                self.broken.add(name)
                if arguments:
                    declare_function(self.scope, name, arguments, 0)
                else:
                    self.scope.declare(name)

    def model(self) -> Model | None:
        data = self.data.get("model")
        if data is None:
            return None
        constant = self.scope.without(self.timed)
        change = "rate" if "rate" in data["state"][0] else "next"
        states = [
            State(
                state["id"],
                self.scope.slot(state["id"]),
                self.read(state["initial"], constant, f"State {state['id']!r}, initial"),
                self.read(state[change], self.scope, f"State {state['id']!r}, {change}"),
            )
            for state in data["state"]
        ]
        step = float(data["time"]["step"])
        return Model(
            time_slot=self.scope.slot("t"),
            step=step,
            steps=int(round_half_away(data["time"]["end"] / step)),
            cursor=int(round_half_away(data["time"].get("cursor", 0) / step)),
            discrete=change == "next",
            states=states,
            stop=self.read(data["stop"], self.scope, "stop", "boolean") if "stop" in data else None,
        )

    def observation_faults(self) -> Iterable[Fault]:
        """Observations that name something without a numeric value (stage 4)."""
        for item in self.data.get("observations", []):
            if isinstance(item, str) and item not in self.broken:
                symbol = self.scope.symbols.get(item)
                if not isinstance(symbol, Value) or symbol.type != "number":
                    yield Fault(REFERENCE, f"The observation {item!r} is not a numeric value.")

    def observations(self) -> list[Observation]:
        model = self.data.get("model", {"time": {}, "state": []})
        named = {
            item["id"]: item
            for item in (
                *self.data.get("parameters", []),
                *self.data.get("definitions", []),
                *model["state"],
            )
        }
        result = []
        for item in self.data.get("observations", []):
            if isinstance(item, str):
                source = {"label": "Time", **model["time"]} if item == "t" else named[item]
                label, unit = source.get("label", item), source.get("unit")
                expression = self.read(item, self.scope, f"Observation {item!r}")
            else:
                label, unit = item["label"], item.get("unit")
                expression = self.read(item["expression"], self.scope, f"Observation {label!r}")
            result.append(Observation(label, unit, expression))
        return result

    def repeat(self, data: dict[str, Any], where: str) -> tuple[Repeat | None, Scope]:
        repeat = data.get("repeat")
        if repeat is None:
            return None, self.scope
        first = self.read(repeat["from"], self.scope, f"{where}, repeat.from")
        last = self.read(repeat["to"], self.scope, f"{where}, repeat.to")
        inner = self.scope.inner([repeat["index"]])
        return Repeat(inner.slot(repeat["index"]), first, last), inner

    def mark(self, data: dict[str, Any], where: str) -> Mark:
        kind = data["type"]
        repeat, scope = self.repeat(data, where)
        dataset = None
        if kind in {"function", "area", "parametric", "curve"}:
            names = [data.get("variable", "x")]
        elif kind in {"contour", "vector_field", "surface"}:
            names = ["x", "y"]
        elif kind == "data":
            symbol = self.scope.symbols[data["dataset"]]
            assert isinstance(symbol, Dataset)
            dataset = symbol
            names = dataset.columns
        else:
            names = []
        inner = scope.inner(names)
        sampled = SAMPLED_FIELDS.get(kind, ())
        if kind == "area":
            data = {"to": 0, **data}
        elif kind == "ellipse":
            data = {"rotation": 0, **data}
        mark = Mark(data, {}, repeat=repeat, dataset=dataset)
        mark.variables = {name: inner.slot(name) for name in names}
        for name in EXPRESSION_FIELDS:
            if name in data:
                place = f"{where}, {name}"
                if name in sampled:
                    mark.samples[name] = self.tree(data[name], inner, place)
                else:
                    mark.fields[name] = self.tree(data[name], scope, place)
        if "when" in data:
            mark.when = self.read(data["when"], scope, f"{where}, when", "boolean")
        return mark

    def component(self, data: dict[str, Any], where: str) -> Mark:
        mark = Mark(data, {})
        if "value" in data:
            mark.fields["value"] = self.read(data["value"], self.scope, f"{where}, value")
        if "closed" in data:
            mark.fields["closed"] = self.read(
                data["closed"], self.scope, f"{where}, closed", "boolean"
            )
        return mark

    def view(self, view: dict[str, Any], number: int) -> list[Mark]:
        kind = view["type"]
        if kind in MARK_VIEWS:
            return [
                self.mark(mark, f"View {number}, mark {index} ({mark['type']})")
                for index, mark in enumerate(view["marks"], start=1)
            ]
        if kind == "circuit":
            return [
                self.component(item, f"View {number}, component {index} ({item['type']})")
                for index, item in enumerate(view["components"], start=1)
            ]
        if kind == "table":
            repeat, scope = self.repeat(view, f"View {number}")
            columns = [
                self.read(column["expression"], scope, f"View {number}, column {index}")
                for index, column in enumerate(view["columns"], start=1)
            ]
            return [Mark(view, {"columns": columns}, repeat=repeat)]
        return []


# Stage 6: initial evaluation


def _evaluation_faults(figure: Figure) -> Iterable[Fault]:
    moment = figure.at()
    run = moment.run
    if run is not None and run.status == "limit":
        yield Fault(LIMIT, "The run needs more operations than a run may use.")
        return
    if moment.limit_reached:
        yield Fault(LIMIT, "A definition or the model exceeds the limits of an expression.")
        return
    if run is not None and not run.times:
        yield Fault(MODEL, "A state is undefined at the start.")
        return
    for observation in figure.observations:
        evaluate(observation.expression, moment.environment)
    for number, marks in enumerate(figure.views, start=1):
        copies = 0
        for mark in marks:
            if mark.repeat is None:
                copies += 1
                continue
            indices = moment.repeat_range(mark.repeat)
            count = 0 if indices is None else len(indices)
            if count > MAXIMUM_COPIES:
                yield Fault(LIMIT, f"View {number}: a repeat makes {count} copies.")
            copies += count
        if copies > MAXIMUM_VIEW_COPIES:
            yield Fault(LIMIT, f"View {number} has {copies} mark copies.")
    if moment.limit_reached:
        yield Fault(LIMIT, "An observation or a repeat exceeds the limits of an expression.")


def figure_rich_fields(data: dict[str, Any]) -> list[str]:
    """Every rich-content string of a figure whose shape is valid."""
    found: list[Any] = [data.get("title"), data.get("caption")]
    model = data.get("model", {"time": {}, "state": []})
    labelled = [
        *data.get("parameters", []),
        *data.get("definitions", []),
        *model["state"],
        model["time"],
        *(item for item in data.get("observations", []) if isinstance(item, dict)),
    ]
    for parameter in data.get("parameters", []):
        labelled.extend(parameter.get("choices", []))
    for view in data["views"]:
        found.append(view.get("title"))
        for key in ("marks", "nodes", "events", "components"):
            found.extend(item.get("detail") for item in view.get(key, []))
        if view["type"] == "table":
            labelled.extend(view["columns"])
    found.extend(item.get("label") for item in labelled)
    fallback = data.get("fallback", {})
    table = fallback.get("table", {"columns": [], "rows": []})
    found.extend((fallback.get("text"), *table["columns"]))
    found.extend(entry for row in table["rows"] for entry in row)
    return [text for text in found if isinstance(text, str) and text]


def declared_parameters(data: dict[str, Any]) -> dict[str, dict[str, Any]] | None:
    """The parameters of a figure with faults, or nothing if its shape is one of them."""
    if type_faults(data) or shape_faults(data):
        return None
    return {parameter["id"]: parameter for parameter in data.get("parameters", [])}


def _unknown_observations(data: dict[str, Any]) -> Iterable[Fault]:
    """Observations without a numeric value whichever of the repeated names is meant."""
    names = {p["id"] for p in data.get("parameters", []) if p.get("type") != "boolean"}
    names |= {item["id"] for item in data.get("definitions", []) if "arguments" not in item}
    if "model" in data:
        names |= {"t", *(state["id"] for state in data["model"]["state"])}
    for item in data.get("observations", []):
        if isinstance(item, str) and item not in names:
            yield Fault(REFERENCE, f"The observation {item!r} is not a numeric value.")


def build_figure(
    data: dict[str, Any], files: PackageFiles, file: str | None = None
) -> tuple[Figure | None, list[Fault]]:
    """Validate one figure mapping of the lesson `file`.

    Its uniqueness in the lesson is not checked here. Without `file`, links in rich content are
    not checked either.
    """
    stages: tuple[Callable[[dict[str, Any]], list[Fault]], ...] = (type_faults, shape_faults)
    for stage in stages:
        faults = stage(data)
        if faults:
            return None, faults
    faults = list(_identity_faults(data))
    datasets = _load_datasets(data, files, faults)
    faults.extend(_reference_faults(data, files))
    if file is not None:
        for text in figure_rich_fields(data):
            faults.extend(Fault(e.code, str(e)) for e in files.rich_faults(text, file))
    reader = _Expressions(data, datasets)
    if not any(fault.code == DUPLICATE for fault in faults):
        reader.definitions()
        faults.extend(reader.observation_faults())
    else:
        faults.extend(_unknown_observations(data))
    if faults:
        return None, faults
    figure = Figure(
        data=data,
        scope=reader.scope,
        parameters={item["id"]: item for item in data.get("parameters", [])},
        datasets={dataset.id: dataset for dataset in datasets},
        constant_definitions=reader.constant_definitions,
        timed_definitions=reader.timed_definitions,
        model=reader.model(),
        observations=reader.observations(),
        views=[reader.view(view, number) for number, view in enumerate(data["views"], start=1)],
    )
    if reader.faults:
        return None, reader.faults
    faults = list(_evaluation_faults(figure))
    return (None if faults else figure), faults
